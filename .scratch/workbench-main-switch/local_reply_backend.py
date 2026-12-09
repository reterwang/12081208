"""Explicit local test replies over fixed sample inventory and fresh native purchases."""

from __future__ import annotations

import argparse
import hashlib
import ipaddress
import re
import threading
from dataclasses import replace
from pathlib import Path

import main_backend
from middle_platform import server
from middle_platform.config import read_secret
from middle_platform.contracts import IntegrationUnavailable, JsonEndpoint
from middle_platform.inbound import is_wecom_recovery
from middle_platform.phone_catalog import PhoneCatalog
from middle_platform.recognition import CatalogPurchaseTradeRecognizer
from middle_platform.wecom_new_seller import WeComNewSeller
from middle_platform.wecom_test_purchase_quote import WeComTestPurchaseQuotes


USER_CONFIG = {
    "config_file": str(Path(__file__).with_name("deployment.json")),
    "host": "127.0.0.1",
    "port": 19484,
    "poll_seconds": 1,
    "max_batches_per_tick": 20,
    "check": False,
    "purchase_followup_enabled": False,
}
REPLY_FIELDS = {"enabled", "inventory_file", "inventory_sha256", "roles_file", "roles_sha256",
                "quote_url", "quote_key_file", "poll_seconds", "max_batches_per_tick"}


def _fixed_file(filename, digest):
    path = main_backend._absolute(filename)
    if not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
        raise ValueError("a full reviewed sample digest is required")
    if hashlib.sha256(path.read_bytes()).hexdigest() != digest:
        raise ValueError("the reviewed local sample or role file changed")
    return path


def validate_config(filename):
    base = main_backend.validate_config(filename)
    reply = main_backend._json(filename).get("local_reply")
    if not isinstance(reply, dict) or set(reply) != REPLY_FIELDS or reply["enabled"] is not True:
        raise ValueError("local sample replies require explicit complete authorization settings")
    for name in ("inventory", "roles"):
        _fixed_file(reply[name + "_file"], reply[name + "_sha256"])
    roles = main_backend._json(reply["roles_file"])
    if (roles.get("schema_version") != 1 or roles.get("data_source") != "sample"
            or roles.get("route") != base["route"] or not isinstance(roles.get("members"), dict)
            or not roles["members"] or roles["members"].get(base["route"]["account_id"]) != "employee"
            or any(role not in {"employee", "merchant"} for role in roles["members"].values())):
        raise ValueError("reviewed local roles do not match the original route")
    if reply["quote_url"] != "http://127.0.0.1:18082":
        raise ValueError("local sample replies require the existing SCRM loopback origin")
    key = main_backend._absolute(reply["quote_key_file"])
    if type(reply["poll_seconds"]) not in (int, float) or not 0.5 <= reply["poll_seconds"] <= 10:
        raise ValueError("invalid local sample polling interval")
    if type(reply["max_batches_per_tick"]) is not int or not 1 <= reply["max_batches_per_tick"] <= 20:
        raise ValueError("invalid local sample batch limit")
    settings = base["settings"]
    if not settings.model_url.startswith("https://") or not settings.model_name or not settings.model_key_file:
        raise ValueError("the previously authorized recognition model must remain configured")
    main_backend._absolute(settings.phone_catalog_file)
    references = {Path(value).resolve() for value in (settings.api_key_file, settings.internal_key_file,
                  settings.operator_key_file, settings.model_key_file) if value}
    if key in references:
        raise ValueError("local sample quoting requires an independent private machine key")
    return {**base, "reply": reply, "roles": roles}


class LocalSampleQuotes(WeComTestPurchaseQuotes):
    def __init__(self, trade, configuration):
        super().__init__(trade)
        self.configuration = dict(configuration)
        credential = read_secret(configuration["quote_key_file"])
        if (not 32 <= len(credential) <= 256 or any(not 33 <= ord(char) <= 126 for char in credential)
                or credential in {read_secret(filename) for filename in (
                    trade.settings.api_key_file, trade.settings.internal_key_file,
                    trade.settings.operator_key_file, trade.settings.model_key_file)}):
            raise ValueError("the local reply machine key is invalid or reused")
        self.key_digest = hashlib.sha256(credential.encode()).hexdigest()
        self.endpoint = JsonEndpoint(configuration["quote_url"], configuration["quote_key_file"], timeout=18)

    @property
    def configured(self):
        settings = self.trade.settings
        patrol = getattr(self.trade, "local_test_patrol", None)
        patrol_compatible = (isinstance(patrol, dict)
            and set(patrol) == {"enabled", "reminders_enabled", "route"}
            and patrol["enabled"] is True and patrol["reminders_enabled"] is True
            and settings.posting_compliance_enabled is True and patrol["route"] == self.trade.backend.route)
        try:
            credential = read_secret(self.configuration["quote_key_file"])
            if hashlib.sha256(credential.encode()).hexdigest() != self.key_digest:
                return False
        except ValueError:
            return False
        return bool(self.configuration["enabled"] is True and self.endpoint
            and settings.wecom_group_mode == "test" and not settings.send_enabled
            and not settings.reply_planning_enabled and (not settings.posting_reminders_enabled or patrol_compatible)
            and self.trade.group_rules.backend is self.trade.backend
            and self.trade.group_rules.test_inventory.route == self.trade.backend.route
            and self.endpoint.url == self.configuration["quote_url"]
            and self.endpoint.key_file == self.configuration["quote_key_file"])

    def run(self):
        if not self.configured:
            return
        self.reconcile()
        for row in self.store.list(self.trade.group_rules.decision_kind):
            if (row["state"] in ("matched", "empty") and "test_quote_gate" in row
                    and row["occurred_at"] > self.started_at and row["created_at"] > self.started_at):
                self._attempt(row)


class FreshPurchaseRunner:
    def __init__(self, application, configuration):
        self.application = application
        self.service = application.extensions["trade_service"]
        self.manager = application.extensions["workbench_bridge"]
        self.configuration = configuration
        self.started_at = self.service.test_purchase_quotes.started_at
        self.route = self.service.backend.route
        self.native_runner = application.extensions.get("native_group_runner")
        previous = self.manager.action_allowed

        def allowed(action):
            from middle_platform.wecom_purchase_followup import is_followup

            if is_followup(action):
                return self.service.purchase_followup.action_allowed(action) and previous(action)
            if action["kind"] in ("posting_check", "posting_reminder"):
                return self.patrol_action_allowed(action) and previous(action)
            if action["kind"] != "batch_work":
                return False
            batch = self.service.store.get("batch", action["payload"]["batch_id"])
            if self.native_runner and batch and batch["group_id"] != self.route["group_id"]:
                return self.native_runner.action_allowed(action)
            return self.eligible(batch) and previous(action)

        self.service.store.action_guard = allowed

    def patrol_action_allowed(self, action):
        patrol = getattr(self.service, "local_test_patrol", None)
        if (not patrol or patrol["enabled"] is not True or patrol["route"] != self.route
                or action.get("group_id") != self.route["group_id"]):
            return False
        if action["kind"] == "posting_check":
            if action["payload"].get("activation") != self.service.posting.activation:
                return False
            batch_id = action["payload"].get("batch_id", "")
        elif action["kind"] == "posting_reminder":
            from middle_platform.posting_compliance import CORRECTION_VIOLATIONS

            record = self.service.store.get("posting_record", action["subject"])
            if (not record or record["activation"] != self.service.posting.activation
                    or record["reason"] not in CORRECTION_VIOLATIONS or record["state"] != "violation"
                    or record.get("action_key") != action["action_key"]):
                return False
            batch_id = record["batch_id"]
        else:
            return False
        batch = self.service.store.get("batch", batch_id)
        return bool(self.eligible(batch)
            and any(event["event_id"] == action["subject"] for event in batch["events"]))

    def eligible(self, batch):
        return bool(batch and batch["type"] == "wechat.message" and batch["created_at"] > self.started_at
            and batch.get("events") and self.service.group_work_current(batch)
            and all(event.get("sender_id") == batch["sender_id"] and event.get("type") == "wechat.message"
                and event.get("direction") == "in" and not is_wecom_recovery(event)
                and all(event.get(field) == value for field, value in self.route.items())
                and event.get("conversation_id") == self.route["group_id"]
                and type(event.get("occurred_at")) is int and event["occurred_at"] > self.started_at
                for event in batch["events"]))

    def run(self, _context=None):
        runtime = getattr(self.service, "local_test_patrol_runtime", None)
        if runtime is not None:
            runtime["last_started_at"] = self.service.clock()
            runtime["last_error"] = ""
        try:
            return self._run(_context)
        except Exception as error:
            if runtime is not None:
                runtime["last_error"] = type(error).__name__
            raise
        finally:
            if runtime is not None:
                runtime["last_finished_at"] = self.service.clock()

    def _run(self, _context=None):
        processed = 0
        service, store = self.service, self.service.store
        with self.manager.lock:
            for batch in store.list("batch"):
                if (processed >= self.configuration["max_batches_per_tick"] or batch["state"] != "waiting"
                        or not self.eligible(batch) or batch["quiet_at"] > service.clock() or batch.get("human_paused")):
                    continue
                key = service._work_key(batch)
                action = store.claim(key)
                if not action:
                    continue
                try:
                    member = (service._resolve(batch["sender_id"], batch["group_id"], event=batch["events"][0])
                              if self.native_runner else service.backend.resolve_member(batch["sender_id"], batch["group_id"]))
                    if member.get("approved") is not True:
                        store.put("batch", batch["id"], {**batch, "state": "processed",
                            "recognition": {"intents": [], "purchase_intake": {"status": "no_draft",
                                "reason": "local_test_employee_or_unapproved_member"}}})
                    else:
                        service._process_batch(batch)
                except Exception as error:
                    service._issue("batch", batch["id"], "local_sample_processing_unavailable",
                                   type(error).__name__, batch)
                    current = store.get("batch", batch["id"])
                    store.put("batch", batch["id"], {**current, "state": "blocked"})
                    store.settle(key, "blocked", {"reason": "local_sample_processing_unavailable"}, token=action["lease_token"])
                else:
                    store.settle(key, "confirmed", {"processed": True}, token=action["lease_token"])
                processed += 1
            if getattr(service, "local_test_patrol", None):
                service.posting.run(maintenance=False, action_filter=self.patrol_action_allowed)
            service.group_rules.run()
            service.test_purchase_quotes.run()
            if self.native_runner:
                processed += self.native_runner.run(excluded_group=self.route["group_id"])["processed"]
        service.new_seller.run()
        if service.group_arrival_push.local is not None:
            service.group_arrival_push.run()
        service.purchase_followup.run()
        return {"outcome": "done" if processed else "nothing", "summary": f"已处理 {processed} 个新测试群批次；样本查货与引用回执见群规则"}


def create_app(filename, *, members_reader=None, recognizer=None, start_worker=True, group_directory=None,
               new_seller_exposure_enabled=False, new_seller_reader=None, group_product_reader=None,
               purchase_followup_enabled=False):
    from sample_inventory import LocalSampleInventoryBackend, LocalSampleRules

    if type(new_seller_exposure_enabled) is not bool:
        raise ValueError("local new seller exposure requires an explicit boolean")
    if type(purchase_followup_enabled) is not bool:
        raise ValueError("local purchase followup requires an explicit boolean")
    config = validate_config(filename)
    if members_reader is None:
        from wecom_members import WeComMembers

        reader = WeComMembers(config["members_options"])
        members_reader = lambda route: reader(route, force_refresh=True)
        if config["native"]:
            group_directory = reader.group_directory
    application = main_backend.create_app(filename, members_reader=members_reader, group_directory=group_directory, start_worker=False)
    service = application.extensions["trade_service"]
    manager = application.extensions["workbench_bridge"]
    reply = config["reply"]
    service.backend = LocalSampleInventoryBackend(reply["inventory_file"], reply["inventory_sha256"],
                                                 config["route"], config["roles"], members_reader,
                                                 other_groups=service.backend if config["native"] else None)
    service.group_rules = LocalSampleRules(service, service.backend)
    service.test_purchase_quotes = LocalSampleQuotes(service, reply)
    service.group_product_posts.test_route = config["route"]
    service.group_product_posts.evidence.reader = group_product_reader
    local = None
    if new_seller_exposure_enabled:
        from local_new_seller_exposure import LocalNewSellerExposure

        service.group_rules.available_rules += ("new_seller",)
        local = LocalNewSellerExposure(service)
    service.new_seller = WeComNewSeller(service, new_seller_reader, local=local)
    service.recognizer = recognizer or CatalogPurchaseTradeRecognizer(
        JsonEndpoint(service.settings.model_url, service.settings.model_key_file,
                     timeout=service.settings.request_timeout_seconds), service.settings.model_name,
        PhoneCatalog.from_file(service.settings.phone_catalog_file),
        max_calls=service.settings.model_max_calls, max_tokens=service.settings.model_max_tokens)
    if patrol := config["local_patrol"]:
        service.settings = replace(service.settings, posting_compliance_enabled=True,
                                   posting_reminders_enabled=patrol["reminders_enabled"])
        service.local_test_patrol = {**patrol, "route": dict(patrol["route"])}
        from local_posting_remediation import LocalPostingRemediation

        service.posting.test_remediation = LocalPostingRemediation(service, reply, config["route"])
        service.local_test_patrol_runtime = {
            "scope": "publication_violations_only", "group_id": patrol["route"]["group_id"],
            "started_at": service.posting.started_at, "last_started_at": None, "last_finished_at": None,
            "last_error": "", "generic_reminders_effective": False,
            "blocked_by": ["generic_sender_missing"],
        }
    if purchase_followup_enabled:
        from local_purchase_followup import LocalPurchaseFollowup

        service.group_rules.available_rules += ("purchase_followup",)
        service.purchase_followup.local = LocalPurchaseFollowup(service)
    runner = FreshPurchaseRunner(application, reply)
    service.run = runner.run
    application.extensions.update(local_processing_hold={"active": False, "historical_processing_held": True,
        "source_commit": config["source_commit"]}, local_sample_reply={"enabled": True,
        "inventory_source": "sample-miniapp-json", "product_count": len(service.backend._products),
        "dataset_id": service.backend.dataset_id, "started_at": runner.started_at}, local_sample_runner=runner)
    @application.after_request
    def local_reply_health(response):
        from flask import request

        if request.path == "/healthz" and response.status_code == 200 and response.is_json:
            response.set_data(application.json.dumps({**response.get_json(),
                "local_sample_reply": application.extensions["local_sample_reply"],
                **({"local_patrol": service.posting.state()["runtime"]}
                   if getattr(service, "local_test_patrol_runtime", None) else {})}))
        return response

    stop = threading.Event()
    application.extensions["local_sample_stop"] = stop
    if start_worker:
        def poll():
            while not stop.wait(reply["poll_seconds"]):
                try:
                    runner.run()
                except Exception:
                    server.LOGGER.exception("local sample purchase polling failed; no replay was attempted")

        worker = threading.Thread(target=poll, name="local-sample-purchases", daemon=True)
        application.extensions["local_sample_worker"] = worker
        worker.start()
    return application


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=USER_CONFIG["config_file"])
    parser.add_argument("--host", default=USER_CONFIG["host"])
    parser.add_argument("--port", type=int, default=USER_CONFIG["port"])
    parser.add_argument("--check", action="store_true", default=USER_CONFIG["check"])
    parser.add_argument("--purchase-followup", action=argparse.BooleanOptionalAction,
                        default=USER_CONFIG["purchase_followup_enabled"])
    arguments = parser.parse_args(argv)
    try:
        if not ipaddress.ip_address(arguments.host).is_loopback or arguments.port != 19484:
            raise ValueError("retain the original local backend host and port")
        if arguments.check:
            validate_config(arguments.config)
            print("Local sample reply configuration validated; no application or sender was started.")
            return
        application = create_app(arguments.config, purchase_followup_enabled=arguments.purchase_followup)
    except (ValueError, OSError, KeyError, TypeError, IntegrationUnavailable) as error:
        parser.error(type(error).__name__ + ": local sample reply preflight failed")
    application.run(host=arguments.host, port=arguments.port, debug=False, use_reloader=False)


if __name__ == "__main__":
    main()

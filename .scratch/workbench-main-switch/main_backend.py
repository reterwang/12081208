"""Run the main APIs over the preserved local deployment."""

from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import math
import os
import re
import sqlite3
import threading
import time
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from flask import request

from middle_platform import server
from middle_platform.business import NATIVE_MAX_INTAKE_DELAY
from middle_platform.config import Settings
from middle_platform.contracts import IntegrationUnavailable
from middle_platform.inbound import SCRM_HANDOFF_PROBE, SCRM_ONBOARDING_PROBE
from middle_platform.posting_compliance import valid_id, wecom_event_id
from middle_platform.wecom_group_whitelist import (
    ROUTE_FIELDS, WeComGroupWhitelist, route_key, wecom_group_route_file_reader,
)
from middle_platform.workbench_runtime import DEFAULT_POLICIES


USER_CONFIG = {
    "config_file": str(Path(__file__).with_name("deployment.json")),
    "host": "127.0.0.1",
    "port": 19484,
    "check": False,
    "native_poll_seconds": 1,
    "native_batch_limit": 20,
    "hold_reason": "Business identity configuration is pending; historical and new processing remain on hold.",
}
BLOCKED_ACTIONS = frozenset({"message", "backend", "refresh", "orchestrator", "batch_work"})
TABLES = ("trade_entities", "trade_events", "trade_actions", "trade_evidence")
DORIS_CONFIG_FIELDS = {"enabled", "host", "port", "user", "password", "database"}
BRIDGE_CONFIG_FIELDS = {"aes_key"}


def doris_settings(deployment):
    doris = deployment.get("doris")
    bridge = deployment.get("supply_bridge")
    if doris is None and bridge is None:
        return {"enabled": False}
    if (not isinstance(doris, dict) or set(doris) != DORIS_CONFIG_FIELDS
            or doris.get("enabled") is not True
            or not isinstance(bridge, dict) or set(bridge) != BRIDGE_CONFIG_FIELDS):
        raise ValueError("Doris supply checks require explicit doris and supply_bridge settings")
    if (not isinstance(doris["host"], str) or not doris["host"]
            or type(doris["port"]) is not int or not 1 <= doris["port"] <= 65535
            or not isinstance(doris["user"], str) or not doris["user"]
            or not isinstance(doris["password"], str)
            or not isinstance(doris["database"], str) or not doris["database"]
            or not isinstance(bridge["aes_key"], str) or not re.fullmatch(r"[0-9a-fA-F]{32}", bridge["aes_key"])):
        raise ValueError("invalid Doris or supply bridge settings")
    return {"enabled": True, "conn": {field: doris[field] for field in ("host", "port", "user", "password", "database")},
            "aes_key": bridge["aes_key"].lower()}


def _json(filename):
    with Path(filename).open(encoding="utf-8-sig") as source:
        value = json.load(source)
    if not isinstance(value, dict):
        raise ValueError("deployment settings must be a JSON object")
    return value


def _absolute(value, *, directory=False):
    if not isinstance(value, str) or not Path(value).is_absolute():
        raise ValueError("deployment paths must be absolute")
    resolved = Path(value).resolve(strict=True)
    if not (resolved.is_dir() if directory else resolved.is_file()):
        raise ValueError("deployment path has the wrong type")
    return resolved


def _database(path, scope):
    filename = _absolute(str(path))
    with closing(sqlite3.connect(filename.as_uri() + "?mode=ro", uri=True)) as connection:
        connection.execute("PRAGMA query_only=ON")
        scopes = set()
        for table in TABLES:
            scopes.update(row[0] for row in connection.execute("SELECT DISTINCT scope FROM " + table))
        if scopes != {scope}:
            raise ValueError("existing database scope does not match the deployment")
        row = connection.execute(
            "SELECT body FROM trade_entities WHERE scope=? AND kind='policy' AND id='current'", (scope,)
        ).fetchone()
    return json.loads(row[0]) if row else None


def _route_reader(filename, route):
    read = wecom_group_route_file_reader(str(filename))

    def limited():
        catalog = read()
        if (not isinstance(catalog, list) or len(catalog) < 1 or not isinstance(catalog[0], dict)
                or catalog[0].get("route") != route
                or any(not isinstance(item, dict) or "route" not in item for item in catalog)):
            raise ValueError("the original authorized route must appear first in the group catalog")
        return catalog

    return limited


def validate_config(config_file=None):
    """Read configuration and database metadata without constructing an app or reading secrets."""
    filename = _absolute(str(config_file or os.environ.get("WORKBENCH_MAIN_CONFIG", USER_CONFIG["config_file"])))
    deployment = _json(filename)
    required = {"original_settings_file", "source_directory", "source_commit", "group_routes_file", "members_options"}
    optional = {"hold_reason", "python_executable", "backend_port", "ui_port", "frontend",
                "original_settings_sha256", "snapshot_archive_sha256", "local_reply", "local_patrol",
                "native_group_onboarding", "native_scrm", "doris", "supply_bridge", "alliance_onsale", "alliance_shortlink"}
    if not required <= deployment.keys() or set(deployment) - required - optional:
        raise ValueError("invalid main deployment settings")
    source = _absolute(deployment["source_directory"], directory=True)
    if Path(server.__file__).resolve() != source / "middle_platform" / "server.py":
        raise ValueError("imported server does not come from the fixed main source snapshot")
    if not isinstance(deployment["source_commit"], str) or not re.fullmatch(r"[0-9a-f]{40}", deployment["source_commit"]):
        raise ValueError("a full source commit is required")
    original_file = _absolute(deployment["original_settings_file"])
    if "original_settings_sha256" in deployment and hashlib.sha256(original_file.read_bytes()).hexdigest() != deployment["original_settings_sha256"]:
        raise ValueError("original deployment settings changed after review")
    original = _json(original_file)
    params = _json(_absolute(original["authorized_route_params_file"]))
    environment = original["environment"]
    if not isinstance(environment, dict):
        raise ValueError("original environment must be an object")
    settings = Settings.from_env(environment)
    doris = doris_settings(deployment)
    doris_enabled = doris["enabled"]
    alliance_enabled = all(isinstance(deployment.get(section), dict) and deployment[section].get("enabled") is True
                           for section in ("alliance_onsale", "alliance_shortlink"))
    # A configured alliance keeps its production routes even with outbound paused.
    production = doris_enabled and (alliance_enabled or settings.send_enabled)
    if any(getattr(settings, field) for field in (
        "reply_planning_enabled", "sandbox_enabled", "feishu_enabled",
        "posting_compliance_enabled", "posting_reminders_enabled", "wecom_test_quote_enabled",
    )) or settings.group_test_inventory_file or settings.send_enabled and not doris_enabled:
        raise ValueError("automatic rules, CSV integration and all external sends must remain disabled")
    route = {"scope": settings.scope, **{field: params["Q13_WECOM_" + field.upper()]
              for field in ROUTE_FIELDS if field != "scope"}}
    patrol = deployment.get("local_patrol")
    if "local_patrol" in deployment and (
            not isinstance(patrol, dict) or set(patrol) != {"enabled", "reminders_enabled", "route"}
            or patrol["enabled"] is not True or type(patrol["reminders_enabled"]) is not bool
            or patrol["route"] != route):
        raise ValueError("local patrol requires explicit switches and the original authorized route")
    start_at = params["Q13_WECOM_START_AT"]
    if (type(start_at) not in (int, float) or not math.isfinite(start_at)
            or not 0 < start_at <= time.time()):
        raise ValueError("the original Q13 activation timestamp is required")
    routes_file = _absolute(deployment["group_routes_file"])
    reader = _route_reader(routes_file, route)
    catalog = reader()
    probe = object.__new__(WeComGroupWhitelist)
    probe.mode, probe.reader = "test", reader
    probe.store = type("Scope", (), {"scope": settings.scope})()
    entries = probe._catalog()
    if entries is None or route_key(route) not in entries or catalog[0]["route"] != route:
        raise ValueError("the original authorized route must appear first in the approved catalog")
    options = deployment["members_options"]
    if not isinstance(options, dict) or options.get("route") != route:
        raise ValueError("member source must match the original route")
    native = deployment.get("native_group_onboarding", False)
    if type(native) is not bool or "native_groups" in options or "native_instance" in options:
        raise ValueError("native group onboarding must be explicitly enabled by the managed configuration")
    if "native_scrm" in deployment:
        if not native:
            raise ValueError("native SCRM requires native group onboarding")
        from wecom_members import native_scrm_options

        options = native_scrm_options(options, deployment["native_scrm"], deployment.get("backend_port", USER_CONFIG["port"]))
    elif native:
        options = {**options, "native_groups": True, "cache_seconds": 0}
    alliance = deployment.get("alliance_onsale")
    if alliance is not None:
        if (not isinstance(alliance, dict) or set(alliance) != {"enabled", "refresh_seconds", "db_file"}
                or type(alliance.get("enabled")) is not bool or "doris" not in deployment):
            raise ValueError("alliance_onsale requires enabled, refresh_seconds, db_file and doris settings")
        if alliance["enabled"]:
            refresh = alliance.get("refresh_seconds", 600)
            if type(refresh) is not int or not 120 <= refresh <= 86400:
                raise ValueError("alliance_onsale refresh_seconds must be between 120 and 86400")
            db_file = alliance.get("db_file")
            if db_file is not None and not isinstance(db_file, str):
                raise ValueError("alliance_onsale db_file must be an absolute path string")
    directory = _absolute(settings.data_dir, directory=True)
    _database(directory / "trade.sqlite3", settings.scope)
    policy = _database(directory / "workbench-management.sqlite3", settings.scope + ":workbench")
    defaults = {"automation_enabled": True, **{field: getattr(settings, field)
                for field in DEFAULT_POLICIES if field != "automation_enabled"}}
    if policy is None or not policy.get("history") and policy.get("values") != defaults:
        raise ValueError("main initialization would replace the existing policy")
    hold_reason = deployment.get("hold_reason", USER_CONFIG["hold_reason"])
    if not isinstance(hold_reason, str) or not hold_reason.strip() or len(hold_reason) > 2000:
        raise ValueError("a concise processing hold reason is required")
    settings = replace(settings, wecom_group_mode="production" if production else "test", wecom_group_routes_file=str(routes_file),
        posting_account_id=route["account_id"], posting_binding_id=route["binding_id"], posting_group_id=route["group_id"])
    return {"settings": settings, "route": route, "start_at": start_at,
            "native": native, "members_options": options,
            "hold_reason": hold_reason, "source_commit": deployment["source_commit"], "local_patrol": patrol,
            "doris_connection": doris.get("conn")}


def create_app(config_file=None, *, members_reader=None, group_directory=None, start_worker=True,
               poll_seconds=USER_CONFIG["native_poll_seconds"], batch_limit=USER_CONFIG["native_batch_limit"]):
    config = validate_config(config_file)
    settings, route = config["settings"], config["route"]
    if members_reader is None:
        from wecom_members import WeComMembers

        members_reader = WeComMembers(config["members_options"])
    native = config["native"]
    binding = config["members_options"]["route"]
    reader = (group_directory or members_reader.group_directory) if native else _route_reader(settings.wecom_group_routes_file, route)
    application = server.create_app(replace(settings, background_enabled=False), group_route_reader=reader,
                                    posting_roster_reader=members_reader, native_groups=native,
                                    native_binding=binding if "native_instance" in config["members_options"] else None)
    service = application.extensions["trade_service"]
    manager = application.extensions["workbench_bridge"]
    if config.get("doris_connection"):
        from middle_platform.doris_supply import DorisClient
        from middle_platform.signup_directory import DorisSignupReader

        manager.tag_signup_reader = DorisSignupReader(DorisClient(config["doris_connection"]))
    service.run = lambda _context: {"outcome": "nothing", "summary": config["hold_reason"]}
    previous_guard = service.store.action_guard
    service.store.action_guard = lambda action: action["kind"] not in BLOCKED_ACTIONS and previous_guard(action)
    service.settings = replace(service.settings, background_enabled=settings.background_enabled)
    manager.settings = replace(manager.settings, background_enabled=settings.background_enabled)
    application.extensions.update(settings=settings, local_processing_hold={
        "active": True, "reason": config["hold_reason"], "source_commit": config["source_commit"],
        "background_threads_started": False,
    })
    snapshot = service.group_whitelist.snapshot() if not native else None
    if snapshot is not None and snapshot["version"] == 0:
        selections = [{"route": row["route"], "category": "test" if row["route"] == route else "off"}
                      for row in snapshot["routes"]]
        service.group_whitelist.save({"expected_version": snapshot["version"],
            "route_revision": snapshot["route_revision"], "selections": selections},
            "authorized-local-main-switch")

    @application.before_request
    def restrict_ingress():
        if request.path != "/api/events" or request.method != "POST":
            return None
        event = request.get_json(silent=True)
        if isinstance(event, dict) and event.get("type") == SCRM_HANDOFF_PROBE:
            return None
        if native:
            if (not isinstance(event, dict) or any(event.get(field) != binding[field] for field in ROUTE_FIELDS[:-1])
                    or not valid_id(event.get("group_id")) or not event["group_id"].startswith("R:")):
                raise PermissionError("inbound event is outside the managed binding")
            if event.get("type") == SCRM_ONBOARDING_PROBE:
                return None
            if (event.get("type") != "wechat.message" or event.get("direction") != "in"
                    or event.get("conversation_id") != event["group_id"] or not valid_id(event.get("message_id"))
                    or event.get("event_id") != wecom_event_id(binding["binding_id"], binding["account_id"],
                                                               event["group_id"], event["message_id"])
                    or type(event.get("occurred_at")) is not int or not 0 < event["occurred_at"] <= time.time() + 5):
                raise PermissionError("native onboarding requires exact original inbound evidence")
            return None
        if (not isinstance(event, dict) or event.get("scope") != route["scope"]
                or event.get("type") != "wechat.message" or event.get("direction") != "in"
                or type(event.get("occurred_at")) not in (int, float)
                or not math.isfinite(event["occurred_at"])):
            raise PermissionError("inbound event is outside the original authorized route or activation period")
        event_route = {field: event.get(field) for field in ROUTE_FIELDS}
        if event_route == route:
            if not config["start_at"] < event["occurred_at"] <= time.time() + 5:
                raise PermissionError("inbound event is outside the original authorized route or activation period")
            epoch = service.group_whitelist.epoch(route)
        else:
            epoch = service.group_whitelist.epoch(event_route)
            if epoch is None or not event["occurred_at"] > epoch["started_at"]:
                raise PermissionError("inbound event is outside the whitelisted group activation period")
        if epoch is not None:
            event["wecom_onboarding_epoch"] = epoch["id"]
        return None

    if native:
        runner = NativeBatchRunner(service, manager, batch_limit)
        service.run = runner.run
        service.store.action_guard = runner.action_allowed
        application.extensions.update(native_group_runner=runner, local_processing_hold={
            "active": False, "historical_processing_held": True, "source_commit": config["source_commit"],
            "background_threads_started": start_worker,
        })
        if start_worker:
            start_native_worker(application, runner, poll_seconds)
    return application


class NativeBatchRunner:
    def __init__(self, service, manager, limit):
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("invalid native batch limit")
        self.service, self.manager, self.limit = service, manager, limit

    def eligible(self, batch):
        return bool(batch and batch["created_at"] > self.service.native_started_at
                    and batch["type"] == "wechat.message" and self.service.clock() <= batch["quiet_at"] + NATIVE_MAX_INTAKE_DELAY
                    and self.service.group_work_current(batch))

    def action_allowed(self, action):
        return (action["kind"] == "batch_work" and self.manager.action_allowed(action)
                and self.eligible(self.service.store.get("batch", action["payload"]["batch_id"])))

    def run(self, _context=None, *, excluded_group=""):
        service, store = self.service, self.service.store
        processed = 0
        with self.manager.lock:
            for batch in store.list("batch"):
                if (processed >= self.limit or batch["group_id"] == excluded_group or batch["state"] != "waiting"
                        or batch["quiet_at"] > service.clock() or not self.eligible(batch)):
                    continue
                key = service._work_key(batch)
                action = store.claim(key)
                if not action:
                    continue
                try:
                    service._process_batch(batch)
                except (IntegrationUnavailable, OSError, ValueError, TypeError, KeyError, PermissionError) as error:
                    service._issue("batch", batch["id"], "native_business_processing_unavailable", type(error).__name__, batch)
                    current = store.get("batch", batch["id"])
                    store.put("batch", batch["id"], {**current, "state": "blocked"})
                    store.settle(key, "blocked", {"reason": "native_business_processing_unavailable"}, token=action["lease_token"])
                else:
                    store.settle(key, "confirmed", {"processed": True}, token=action["lease_token"])
                processed += 1
        return {"outcome": "done" if processed else "nothing", "summary": f"Processed {processed} current WeCom batches",
                "processed": processed}


def start_native_worker(application, runner, poll_seconds):
    if not 0.1 <= poll_seconds <= 30:
        raise ValueError("invalid native polling interval")
    stop = threading.Event()

    def poll():
        while not stop.wait(poll_seconds):
            try:
                runner.run()
            except Exception:
                server.LOGGER.exception("Native WeCom batch processing failed")

    worker = threading.Thread(target=poll, name="wecom-native-batches", daemon=True)
    application.extensions.update(native_group_stop=stop, native_group_worker=worker)
    worker.start()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=os.environ.get("WORKBENCH_MAIN_CONFIG", USER_CONFIG["config_file"]))
    parser.add_argument("--host", default=USER_CONFIG["host"])
    parser.add_argument("--port", type=int, default=USER_CONFIG["port"])
    parser.add_argument("--check", action="store_true", default=USER_CONFIG["check"])
    parser.add_argument("--native-poll-seconds", type=float, default=USER_CONFIG["native_poll_seconds"])
    parser.add_argument("--native-batch-limit", type=int, default=USER_CONFIG["native_batch_limit"])
    arguments = parser.parse_args(argv)
    try:
        if arguments.host != "localhost" and not ipaddress.ip_address(arguments.host).is_loopback:
            raise ValueError("the backend must listen on loopback")
        if not 1 <= arguments.port <= 65535:
            raise ValueError("invalid backend port")
        if arguments.check:
            validate_config(arguments.config)
            print("Main backend configuration validated; no application or worker was started.")
            return
        application = create_app(arguments.config, poll_seconds=arguments.native_poll_seconds, batch_limit=arguments.native_batch_limit)
    except (ValueError, OSError, KeyError, TypeError, sqlite3.Error) as error:
        parser.error(str(error))
    application.run(host=arguments.host, port=arguments.port, debug=False, use_reloader=False)


if __name__ == "__main__":
    main()

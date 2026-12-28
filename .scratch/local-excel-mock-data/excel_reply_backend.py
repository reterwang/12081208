from __future__ import annotations

import argparse
import concurrent.futures
import ipaddress
import json
import logging
from pathlib import Path
import sqlite3
import threading
import time

import local_reply_backend
from main_backend import _absolute, doris_settings
from middle_platform import server
from middle_platform.alliance_echo import PurchaseEchoMonitor
from middle_platform.alliance_shortlink import AllianceShortlinkClient
from middle_platform.alliance_weiling import alliance_outbound
from middle_platform.alliance_onsale import MAX_POOL_ROWS, AllianceOnsalePool
from middle_platform.alliance_recall import DEEPSEEK_FLASH_MODEL, RECOMMENDATION_LOGGER, AllianceDemandRecall
from middle_platform.contracts import IntegrationUnavailable
from middle_platform.doris_supply import DATASET_ID, DorisClient, DorisSupplyBackend
from middle_platform.group_message_supplies import GroupMessageSupplies
from middle_platform.inbound import is_wecom_recovery
from middle_platform.recognition import PURCHASE_LOGGER, CatalogTradeRecognizer
from middle_platform.posting_compliance import valid_id
from middle_platform.sale_facts import DorisSaleReader
from sample_inventory import LocalSampleInventoryBackend
from middle_platform.supply_bridge import SupplyBridge
from middle_platform.pricing_text import PricingText
from excel_inventory import (EXCEL_SOURCE, ExcelInventory, ExcelMessageSupplies, ExcelPostingProductLinks,
                             ExcelSupplyRules, USER_CONFIG as EXCEL_CONFIG)


USER_CONFIG = {
    "config_file": str(Path(__file__).with_name("deployment.json")),
    "excel_config": str(Path(__file__).with_name("excel-source.json")),
    "host": "127.0.0.1",
    "port": 19484,
    "multigroup_workers": 8,
    "multigroup_batch_limit": 20,
    "multigroup_lease_seconds": 1800,
    "batch_busy_delay_seconds": 2,
    "settlement_busy_retries": 3,
    "group_directory_cache_seconds": 2.0,
    "alliance_recommendation_model": DEEPSEEK_FLASH_MODEL,
    "alliance_workers": 8,
    "alliance_send_workers": 4,
    "alliance_send_limit": None,
    "check": False,
}


ALLIANCE_CONFIG_FIELDS = {"enabled", "refresh_seconds", "db_file"}


def _database_busy(error):
    return (getattr(error, "sqlite_errorcode", 0) & 0xff) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)


def alliance_settings(deployment, config_path):
    """Optional local on-sale mirror; requires the Doris source to be enabled."""
    alliance = deployment.get("alliance_onsale")
    if alliance is None:
        return {"enabled": False}
    if (not isinstance(alliance, dict) or set(alliance) != ALLIANCE_CONFIG_FIELDS
            or type(alliance.get("enabled")) is not bool):
        raise ValueError("alliance_onsale settings require enabled, refresh_seconds and db_file")
    if not alliance["enabled"]:
        return {"enabled": False}
    refresh = alliance.get("refresh_seconds", 600)
    if type(refresh) is not int or not 120 <= refresh <= 86400:
        raise ValueError("alliance_onsale refresh_seconds must be between 120 and 86400")
    db_file = alliance.get("db_file") or str(Path(config_path).with_name("alliance-onsale.sqlite3"))
    if not isinstance(db_file, str) or not db_file or not Path(db_file).is_absolute():
        raise ValueError("alliance_onsale db_file must be an absolute path")
    if not deployment.get("doris"):
        raise ValueError("alliance_onsale requires the doris source settings")
    return {"enabled": True, "refresh_seconds": refresh, "db_file": db_file}


def shortlink_settings(deployment):
    shortlink = deployment.get("alliance_shortlink")
    if shortlink is None:
        return {"enabled": False}
    if (not isinstance(shortlink, dict) or not {"enabled", "base_url", "timeout_seconds"} <= set(shortlink)
            or set(shortlink) - {"enabled", "base_url", "cookie", "timeout_seconds", "auth_mode", "zzcli_path"}
            or type(shortlink.get("enabled")) is not bool):
        raise ValueError("invalid alliance shortlink settings")
    if not shortlink["enabled"]:
        return {"enabled": False}
    auth_mode = shortlink.get("auth_mode", "cookie" if "cookie" in shortlink else "zzcli")
    fields = {"base_url": shortlink["base_url"], "timeout_seconds": shortlink["timeout_seconds"],
              "auth_mode": auth_mode}
    if "cookie" in shortlink:
        fields["cookie"] = shortlink["cookie"]
    if "zzcli_path" in shortlink:
        fields["zzcli_path"] = shortlink["zzcli_path"]
    return {"enabled": True, "client": AllianceShortlinkClient(fields)}


def validate_config(filename, excel_config=None):
    config = local_reply_backend.validate_config(filename)
    deployment = json.loads(Path(filename).read_text(encoding="utf-8-sig"))
    shortlink_settings(deployment)
    doris = doris_settings(deployment)
    if doris["enabled"]:
        return config, None, doris
    if excel_config is None:
        raise ValueError("the Excel test source path is required without Doris settings")
    path = Path(excel_config).resolve(strict=True)
    source = json.loads(path.read_text(encoding="utf-8-sig"))
    if (set(source) != {"schema_version", "enabled", "route", "workbook", "goods_sha256", "dataset_id", "seller_binding"}
            or source["schema_version"] != 1 or source["enabled"] is not True or source["route"] != config["route"]
            or source["dataset_id"] != EXCEL_CONFIG["dataset_id"] or source["seller_binding"] != "first_verified_test_post"
            or not Path(source["workbook"]).is_absolute() or len(source["goods_sha256"]) != 64):
        raise ValueError("invalid single-route Excel test source")
    inventory = ExcelInventory(source["workbook"], goods_sha256=source["goods_sha256"])
    inventory.snapshot()
    return config, inventory, doris


class ExcelIdentityBackend(LocalSampleInventoryBackend):
    def resolve_member(self, wechat_id, group_id):
        if group_id == self.group_id or not self._whitelist_group_active(group_id):
            return super().resolve_member(wechat_id, group_id)
        denied = {"approved": False, "merchant_id": "", "data_source": "sample",
                  "dataset_id": self.roles_dataset_id}
        if not valid_id(wechat_id):
            return denied
        binding = self.group_whitelist.native_binding
        same_account = not binding or all(self.route[field] == value for field, value in binding.items())
        merchant = self._sender_merchants.get(wechat_id) if same_account else None
        if merchant is None:
            merchant = "native-merchant:" + group_id + ":" + wechat_id
        return {**denied, "approved": True, "merchant_id": merchant, "member_role": "merchant",
                "membership_state": "joined"}

    def _whitelist_group_active(self, group_id):
        snapshot = self.group_whitelist.snapshot()
        if snapshot.get("available") is not True:
            return False
        return any(row.get("active") and row.get("intake") is True and row["route"]["group_id"] == group_id
                   for row in snapshot["routes"])

    def query_goods(self, viewer_id, filters, *, seller_id="", group_id=""):
        self._require_current_merchant(viewer_id)
        raise IntegrationUnavailable("本测试只从本群已登记货源匹配，不直接查询旧JSON或整张Excel")

    def summary(self):
        try:
            snapshot = self.excel_inventory.snapshot()
        except (IntegrationUnavailable, AttributeError):
            snapshot = None
        return {"inventory_source": EXCEL_SOURCE, "data_source": "sample", "dataset_id": EXCEL_CONFIG["dataset_id"],
                "product_count": len(snapshot["products"]) if snapshot else None, "inventory_available": snapshot is not None}


class DorisIdentityBackend(ExcelIdentityBackend):
    """Doris supply backend with the same multigroup identity fallback."""

    def query_goods(self, viewer_id, filters, *, seller_id="", group_id=""):
        self._require_current_merchant(viewer_id)
        return self.supply_backend.query_goods(viewer_id, filters, seller_id=seller_id, group_id=group_id)

    def supply_check(self, post):
        return self.supply_backend.supply_check(post)

    def member_rows(self):
        return self.supply_backend.member_rows()

    def product_link(self, product_ids, viewer_id, **kwargs):
        return self.supply_backend.product_link(product_ids, viewer_id, **kwargs)

    def verify_product_link(self, product_ids, **kwargs):
        return self.supply_backend.verify_product_link(product_ids, **kwargs)

    def summary(self):
        return {"inventory_source": "doris_alliance", "data_source": "doris",
                "dataset_id": DATASET_ID, "inventory_available": True}


class MultigroupSupplyRunner:
    """Process fresh batches from every whitelisted group and maintain supply checks."""

    def __init__(self, application, service, manager, supply, started_at, *, limit=20, repair_seconds=86400,
                 alliance=None, stop_event=None, workers=8, lease_seconds=1800):
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("invalid multigroup batch limit")
        if type(workers) is not int or not 1 <= workers <= 16:
            raise ValueError("invalid multigroup worker count")
        if type(lease_seconds) is not int or not 300 <= lease_seconds <= 86400:
            raise ValueError("invalid multigroup batch lease")
        if type(repair_seconds) is not int or not 3600 <= repair_seconds <= 7 * 86400:
            raise ValueError("invalid bridge repair interval")
        self.application = application
        self.service = service
        self.manager = manager
        self.supply = supply
        self.started_at = started_at
        self.limit = limit
        self.workers = workers
        self.lease_seconds = lease_seconds
        self.repair_seconds = repair_seconds
        self.alliance = alliance
        self.stop_event = stop_event
        self.next_repair_at = 0
        self.next_alliance_refresh_at = 0
        self._refresh_lock = threading.Lock()
        self._refresh_wake = threading.Event()
        self._refresh_worker = None
        self._sale_wake = threading.Event()
        self._sale_worker = None
        self._batch_wake = threading.Event()
        self._batch_deadlines = {}
        self._deadline_lock = threading.Lock()
        self._executor = concurrent.futures.ThreadPoolExecutor(max_workers=workers,
                                                               thread_name_prefix="trade-batch")
        self._running = {}
        self._maintenance = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="trade-maintenance")
        self._maintenance_job = None
        self.echo_monitor = None

    @property
    def store(self):
        return self.service.store

    def recover_stale(self):
        """Requeue orphaned batch work left by a previous process before claiming."""
        with self.manager.lock:
            self.store.recover_batch_work(startup=True, running=self._running)

    def start_alliance_refresh_worker(self):
        if self.alliance is None or self._refresh_worker is not None:
            return
        self._refresh_worker = threading.Thread(target=self._alliance_refresh_loop,
                                               name="alliance-onsale-refresh", daemon=True)
        self._refresh_worker.start()

    def _request_alliance_refresh(self):
        self._refresh_wake.set()

    def start_sale_worker(self, poll_seconds):
        if self._sale_worker is not None:
            return

        def poll_sales():
            while not self.stop_event.is_set():
                # A newly processed batch wakes the poll early. Multiple batches
                # during a slow query only request one subsequent check.
                self._sale_wake.wait(poll_seconds)
                self._sale_wake.clear()
                if self.stop_event.is_set():
                    return
                try:
                    self.service.sale_announcements.run()
                except Exception:
                    server.LOGGER.exception("Sale announcement check failed")

        self._sale_worker = threading.Thread(target=poll_sales, name="trade-sale-announcements", daemon=True)
        self._sale_worker.start()

    def _alliance_refresh_loop(self):
        while not (self.stop_event is not None and self.stop_event.is_set()):
            self._refresh_wake.wait(1.0)
            self._refresh_wake.clear()
            with self._refresh_lock:
                if self.alliance is None or self.service.clock() < self.next_alliance_refresh_at:
                    continue
                try:
                    self.alliance.pool.refresh()
                    self.next_alliance_refresh_at = self.service.clock() + self.alliance.pool.refresh_seconds
                except (IntegrationUnavailable, OSError, ValueError, TypeError, KeyError):
                    self.next_alliance_refresh_at = self.service.clock() + 120

    def eligible(self, batch):
        return (batch.get("type") == "wechat.message" and batch.get("created_at", 0) > self._batch_started_at(batch)
                and batch.get("events") and self.service.group_work_current(batch)
                and all(isinstance(event, dict) and event.get("type") == "wechat.message"
                        and event.get("direction") == "in" and not is_wecom_recovery(event)
                        for event in batch["events"]))

    def _batch_started_at(self, batch):
        source = next(iter(batch.get("events") or ()), None)
        if isinstance(source, dict):
            route = {field: source.get(field) for field in ("scope", "account_id", "binding_id", "group_id")}
            epoch = self.service.group_whitelist.epoch(route)
            if epoch and epoch.get("started_at"):
                return epoch["started_at"]
        return self.started_at

    def _managed_production_groups(self):
        snapshot = self.service.group_whitelist.snapshot()
        if snapshot.get("available") is not True:
            return []
        return [row["route"]["group_id"] for row in snapshot["routes"]
                if row.get("active") and row.get("category") == "production"]

    def _process_claimed(self, batch, key, action):
        failure = None
        try:
            self.service._process_batch(batch)
        except sqlite3.OperationalError as error:
            if not _database_busy(error):
                raise
            failure = "sqlite_busy"
        except (IntegrationUnavailable, OSError, ValueError, TypeError, KeyError, PermissionError) as error:
            failure = type(error).__name__
        retries = USER_CONFIG["settlement_busy_retries"]
        while True:
            try:
                if not self._settle_claimed(batch, key, action, failure):
                    return False
                break
            except sqlite3.OperationalError as error:
                if not _database_busy(error) or retries <= 0:
                    raise
                retries -= 1
                time.sleep(0.1)
        if self._sale_worker is not None:
            self._sale_wake.set()
        if self.alliance is not None and batch.get("assistant_mentioned") is True:
            self.alliance.schedule_due(batch_id=batch["id"])
        return True

    def _settle_claimed(self, batch, key, action, failure):
        service, store = self.service, self.store
        with store.transaction():
            current = store.get("batch", batch["id"])
            if (not current or current.get("human_paused") or current.get("human_dismissed")
                    or service._work_key(current) != key or current["state"] == "cancelled"):
                store.settle(key, "cancelled", {"reason": "batch_changed"}, token=action["lease_token"])
                return False
            if failure == "sqlite_busy":
                if current["state"] == "processed":
                    return store.settle(key, "confirmed", {"processed": True}, token=action["lease_token"])
                if (action["attempts"] == 1 and current["state"] == "processing"
                        and current["_version"] == batch["_version"] and "recognition" not in current):
                    if store.settle(key, "queued", {"reason": failure}, token=action["lease_token"]):
                        store.reschedule(key, service.clock() + USER_CONFIG["batch_busy_delay_seconds"])
                    return False
            if failure:
                if store.settle(key, "blocked", {"reason": "doris_supply_processing_unavailable"},
                                token=action["lease_token"]):
                    service._issue("batch", batch["id"], "doris_supply_processing_unavailable", failure, current)
                    store.put("batch", batch["id"], {**current, "state": "blocked"})
                return False
            return store.settle(key, "confirmed", {"processed": True}, token=action["lease_token"])

    def _submit_batches(self):
        capacity = self.workers if self.alliance is not None else self.limit
        reserve = int(self.alliance is not None and capacity > 1)
        if len(self._running) >= capacity:
            return
        self.store.recover_batch_work(running=self._running)
        submitted = 0
        for key, batch_id, priority in self.store.pending_batch_work(started_after=self.service.native_started_at):
            if submitted >= self.limit or len(self._running) >= capacity - (0 if priority else reserve):
                break
            if not priority and self.alliance is not None and self._batch_wake.is_set():
                with self._deadline_lock:
                    if any(deadline <= self.service.clock() for deadline in self._batch_deadlines.values()):
                        break
            if key in self._running:
                continue
            started = time.monotonic()
            with self.service._catalog_transaction():
                batch = self.store.get("batch", batch_id)
                if (not batch or batch["state"] not in {"waiting", "processing"} or batch.get("human_paused")
                        or self.service._work_key(batch) != key or not self.eligible(batch)):
                    continue
                action = self.store.claim(key, lease_seconds=self.lease_seconds)
                if not action:
                    continue
                if priority:
                    batch["claim_ms"] = round(1000 * (time.monotonic() - started))
                batch = self.store.put("batch", batch_id, {**batch, "state": "processing"})
            self._running[key] = self._executor.submit(self._process_claimed, batch, key, action)
            if self.alliance is not None:
                self._running[key].add_done_callback(lambda future: self._batch_wake.set())
            submitted += 1

    def notify_batch(self, receipt):
        if (self.alliance is None or not isinstance(receipt, dict) or not receipt.get("batch_id")
                or receipt.get("duplicate") or type(receipt.get("quiet_at")) not in (int, float)):
            return
        with self._deadline_lock:
            self._batch_deadlines[receipt["batch_id"]] = receipt["quiet_at"]
        self._batch_wake.set()

    def poll(self, poll_seconds):
        maintenance_at = self.service.clock() + poll_seconds
        while not self.stop_event.is_set():
            with self._deadline_lock:
                next_due = min(self._batch_deadlines.values(), default=maintenance_at)
            delay = max(0, min(maintenance_at, next_due) - self.service.clock())
            self._batch_wake.wait(delay)
            self._batch_wake.clear()
            if self.stop_event.is_set():
                return
            now = self.service.clock()
            with self._deadline_lock:
                due = [key for key, deadline in self._batch_deadlines.items() if deadline <= now]
                for key in due:
                    del self._batch_deadlines[key]
            try:
                if now >= maintenance_at:
                    maintenance_at = now + poll_seconds
                    self.run()
                elif self.alliance is not None:
                    with self.manager.lock:
                        if due or any(future.done() for future in self._running.values()):
                            completed = self._dispatch_batches()
                            for future in completed:
                                future.result()
            except Exception:
                server.LOGGER.exception("Doris multigroup supply polling failed; no replay was attempted")

    def _maintain(self):
        if self.echo_monitor is not None:
            try:
                self.echo_monitor.reconcile(self.service.clock())
            except Exception as error:
                server.LOGGER.warning("Purchase echo check unavailable: %s", type(error).__name__)
        self.service.group_product_posts.maintain()
        if self.service.clock() >= self.next_repair_at:
            for group_id in self._managed_production_groups():
                try:
                    self.supply.repair_pairings(group_id)
                except Exception:
                    continue
            self.next_repair_at = self.service.clock() + self.repair_seconds

    def _dispatch_batches(self):
        completed = [self._running.pop(key) for key in list(self._running) if self._running[key].done()]
        self._submit_batches()
        return completed

    def run(self, _context=None):
        with self.manager.lock:
            completed = self._dispatch_batches()
            if self.alliance is None:
                completed.extend(self._running.values())
                self._running.clear()
            elif self._maintenance_job is None or self._maintenance_job.done():
                if self._maintenance_job is not None and self._maintenance_job.exception():
                    server.LOGGER.error("Doris supply maintenance failed")
                self._maintenance_job = self._maintenance.submit(self._maintain)
        if self.alliance is None:
            self._maintain()
        else:
            if self.service.clock() >= self.next_alliance_refresh_at:
                self._request_alliance_refresh()
            self.alliance.schedule_due()
        processed = sum(future.result() for future in completed)
        if self._sale_worker is None:
            self.service.sale_announcements.run()
        return {"outcome": "done" if processed else "nothing",
                "summary": f"已处理 {processed} 个白名单群新批次", "processed": processed}


def create_doris_application(filename, config, doris, *, members_reader=None, recognizer=None,
                             start_worker=True, purchase_arrival_enabled=False):
    if type(purchase_arrival_enabled) is not bool:
        raise ValueError("local purchase arrival requires an explicit boolean")
    group_directory = None
    directory_reader = None
    if members_reader is None:
        from wecom_members import WeComMembers

        reader = WeComMembers(config["members_options"])
        members_reader = lambda route: reader(route, force_refresh=True)
        if config["native"]:
            directory_reader = WeComMembers({"group_directory_cache_seconds": USER_CONFIG["group_directory_cache_seconds"],
                                            **config["members_options"]})
            group_directory = directory_reader.group_directory
    deployment = json.loads(Path(filename).read_text(encoding="utf-8-sig"))
    alliance = alliance_settings(deployment, filename)
    shortlink = shortlink_settings(deployment)
    application = local_reply_backend.create_app(filename, members_reader=members_reader,
                                                 group_directory=group_directory,
                                                 recognizer=recognizer, start_worker=False)
    service = application.extensions["trade_service"]
    if directory_reader is not None:
        service.group_whitelist.refresh_reader = lambda: directory_reader.group_directory(force_refresh=True)
        application.extensions["native_readers"] = {"directory": directory_reader, "members": reader}
    manager = application.extensions["workbench_bridge"]
    previous_backend = service.backend
    backend = object.__new__(DorisIdentityBackend)
    backend.__dict__.update(previous_backend.__dict__)
    backend.group_whitelist = service.group_whitelist
    import pymysql

    key_file = service.settings.purchase_internal_parse_key_file
    pricing = PricingText(key_file) if alliance["enabled"] and key_file else None
    if recognizer is None:
        purchase = service.recognizer
        service.recognizer = CatalogTradeRecognizer(purchase.endpoint, purchase.model, purchase.catalog,
            max_calls=purchase.max_calls, max_tokens=purchase.max_tokens, pricing=pricing)

    def dict_connect(**keywords):
        return pymysql.connect(**keywords, cursorclass=pymysql.cursors.DictCursor)

    client = DorisClient(doris["conn"], connect=dict_connect)

    def group_route(group_id):
        fallback = None
        for route in service.group_whitelist.routes().values():
            if route["group_id"] != group_id:
                continue
            if service.group_whitelist.epoch(route) is not None:
                return route
            fallback = fallback or route
        if config["native"]:
            return None
        return fallback or {**config["route"], "group_id": group_id}

    def supply_directory(group_id):
        try:
            route = group_route(group_id)
            if not route:
                return {}
            return {member["member_id"]: member["nickname"]
                    for member in members_reader(route)["members"]}
        except Exception:
            return {}

    bridge = SupplyBridge(service.store, service.clock, aes_key_hex=doris["aes_key"],
        member_reader=backend.member_rows, directory_reader=supply_directory)
    backend.supply_backend = DorisSupplyBackend(client, bridge, service.clock,
        catalog=getattr(service.recognizer, "catalog", None), whitelist=service.group_whitelist,
        shortlink=shortlink.get("client"))
    service.sale_announcements.reader = DorisSaleReader(client)
    outbound = None
    if service.settings.send_enabled:
        import wecom_members

        members_options = {**wecom_members.USER_CONFIG, **config["members_options"]}
        service.sale_announcements.outbound = alliance_outbound(
            service, members_options, directory=wecom_members, purpose="sale_announcement")
        if alliance["enabled"] and shortlink["enabled"]:
            outbound = alliance_outbound(service, members_options, directory=wecom_members, purpose="demand_reply")
    if alliance["enabled"]:
        recognition_model = getattr(service.recognizer, "model", "") or ""
        pool = AllianceOnsalePool(alliance["db_file"], client, service.clock,
            max_rows=None if service.settings.purchase_agent_enabled else MAX_POOL_ROWS,
            catalog=getattr(service.recognizer, "catalog", None), pricing=pricing,
            sku_enabled=service.settings.alliance_sku_enabled, pricing_budget=service.settings.alliance_pricing_budget,
            endpoint=getattr(service.recognizer, "endpoint", None),
            model=recognition_model,
            refresh_seconds=alliance["refresh_seconds"])
        service.alliance_recall = AllianceDemandRecall(service, pool, outbound=outbound,
            live_since=service.posting.started_at,
            endpoint=getattr(service.recognizer, "endpoint", None),
            model=USER_CONFIG["alliance_recommendation_model"] if recognition_model else "",
            workers=USER_CONFIG["alliance_workers"],
            send_workers=USER_CONFIG["alliance_send_workers"],
            send_limit=USER_CONFIG["alliance_send_limit"])
        if service.settings.purchase_agent_enabled:
            server.configure_purchase_agent(service)
    service.backend = backend
    service.recognizer.direct_seller_supply = False
    service.message_supplies = GroupMessageSupplies(service)
    if service.alliance_recall:
        def alliance_refresh(demand, *, initial, request_key="", conversation="", reply_group_id=None):
            return None

        service._refresh = alliance_refresh
    stop = application.extensions["local_sample_stop"]
    runner = MultigroupSupplyRunner(application, service, manager, backend.supply_backend, service.posting.started_at,
                                    alliance=service.alliance_recall, stop_event=stop,
                                    workers=USER_CONFIG["multigroup_workers"],
                                    limit=USER_CONFIG["multigroup_batch_limit"],
                                    lease_seconds=USER_CONFIG["multigroup_lease_seconds"])
    service.run = runner.run
    if outbound is not None and config["members_options"].get("native_instance"):
        options = config["members_options"]
        database = Path(options["runtime_state_file"]).parent.parent / "customer_service.db"
        runner.echo_monitor = PurchaseEchoMonitor(service.store, database, options["route"], service.posting.started_at)
    runner.recover_stale()
    previous_guard = service.store.action_guard

    def allowed(action):
        if action["kind"] != "batch_work":
            return previous_guard(action)
        batch = service.store.get("batch", action["payload"]["batch_id"])
        return bool(batch and runner.eligible(batch) and manager.action_allowed(action))

    service.store.action_guard = allowed
    application.extensions.update(local_doris_source={"enabled": True, "inventory_source": "doris_alliance",
        "data_source": "doris", "dataset_id": DATASET_ID, "match_from": "bridged_merchant_uid",
        "recheck_before_reply": service.alliance_recall is not None, "historical_processing_held": True,
        "pending_batch_scope": "fresh_whitelisted_groups", "bridge": "decrypted_nickname_exact_match"})
    application.extensions["alliance_shortlink"] = {"enabled": shortlink["enabled"]}

    @application.after_request
    def doris_health(response):
        from flask import request

        if start_worker and request.path == "/api/events" and response.status_code == 202 and response.is_json:
            runner.notify_batch(response.get_json())
        if request.path == "/healthz" and response.status_code == 200 and response.is_json:
            response.set_data(application.json.dumps({**response.get_json(),
                "local_doris_source": application.extensions["local_doris_source"],
                "native_reads": {name: source.metrics() for name, source in application.extensions.get("native_readers", {}).items()},
                "alliance_onsale": service.alliance_recall.status() if service.alliance_recall else {"enabled": False},
                "alliance_shortlink": application.extensions["alliance_shortlink"]}))
        return response

    if start_worker:
        server.start_purchase_knowledge_sync(application)
        runner.start_alliance_refresh_worker()
        runner.start_sale_worker(config["reply"]["poll_seconds"])

        worker = threading.Thread(target=runner.poll, args=(config["reply"]["poll_seconds"],),
                                  name="local-doris-supplies", daemon=True)
        application.extensions["local_sample_worker"] = worker
        worker.start()
    return application


def create_app(filename, *, excel_config=None, members_reader=None, recognizer=None, start_worker=True,
               purchase_arrival_enabled=False):
    if type(purchase_arrival_enabled) is not bool:
        raise ValueError("local purchase arrival requires an explicit boolean")
    config, inventory, doris = validate_config(filename, excel_config or Path(filename).with_name("excel-source.json"))
    if doris["enabled"]:
        return create_doris_application(filename, config, doris, members_reader=members_reader,
                                        recognizer=recognizer, start_worker=start_worker,
                                        purchase_arrival_enabled=purchase_arrival_enabled)
    application = local_reply_backend.create_app(filename, members_reader=members_reader,
        recognizer=recognizer, start_worker=False)
    service = application.extensions["trade_service"]
    previous_backend = service.backend
    backend = object.__new__(ExcelIdentityBackend)
    backend.__dict__.update(previous_backend.__dict__)
    backend.excel_inventory = inventory
    backend.group_whitelist = service.group_whitelist
    service.backend = backend
    service.group_product_posts.test_route = config["route"]
    service.group_rules = ExcelSupplyRules(service, backend)
    service.message_supplies = ExcelMessageSupplies(service, inventory,
        pending_batch_eligible=application.extensions["local_sample_runner"].eligible)
    if purchase_arrival_enabled:
        from local_arrival_push import LocalArrivalPush

        if recognizer is None:
            purchase = service.recognizer
            service.recognizer = CatalogTradeRecognizer(purchase.endpoint, purchase.model, purchase.catalog,
                max_calls=purchase.max_calls, max_tokens=purchase.max_tokens)
        service.group_rules.available_rules += ("purchase_followup",)
        service.group_arrival_push.local = LocalArrivalPush(service)
    if getattr(service, "local_test_patrol", None):
        service.posting.publication.reader = ExcelPostingProductLinks(service, inventory, config["route"])
    if getattr(service.recognizer, "direct_seller_supply", False) is not True:
        raise ValueError("the active recognizer does not support source-bound supplies")
    runner = application.extensions["local_sample_runner"]
    original_run = runner.run

    def run(context=None):
        with application.extensions["workbench_bridge"].lock:
            service.message_supplies.refresh()
            return original_run(context)

    service.run = run
    snapshot = inventory.snapshot()
    application.extensions["local_sample_reply"].update(inventory_source=EXCEL_SOURCE,
        product_count=len(snapshot["products"]), dataset_id=EXCEL_CONFIG["dataset_id"])
    application.extensions["local_excel_source"] = {"enabled": True, "inventory_source": EXCEL_SOURCE,
        "data_source": "sample", "dataset_id": EXCEL_CONFIG["dataset_id"], "product_count": len(snapshot["products"]),
        "match_from": "registered_group_supplies", "recheck_before_reply": True,
        "historical_processing_held": True, "pending_batch_scope": "fresh_eligible_runtime",
        "seller_binding": "first_verified_test_post",
        "posting_link_check": "known_excel_test_product_url" if getattr(service, "local_test_patrol", None) else "disabled"}

    @application.after_request
    def excel_health(response):
        from flask import request

        if request.path == "/healthz" and response.status_code == 200 and response.is_json:
            response.set_data(application.json.dumps({**response.get_json(),
                "local_excel_source": application.extensions["local_excel_source"]}))
        return response

    stop = application.extensions["local_sample_stop"]
    if start_worker:
        def poll():
            while not stop.wait(config["reply"]["poll_seconds"]):
                try:
                    run()
                except Exception:
                    server.LOGGER.exception("Excel test supply polling failed; no replay was attempted")

        worker = threading.Thread(target=poll, name="local-excel-supplies", daemon=True)
        application.extensions["local_sample_worker"] = worker
        worker.start()
    return application


def main(argv=None):
    parser = argparse.ArgumentParser(description="Connect a single local Excel test source to the existing workbench")
    parser.add_argument("--config", default=USER_CONFIG["config_file"])
    parser.add_argument("--excel-config", default=USER_CONFIG["excel_config"])
    parser.add_argument("--host", default=USER_CONFIG["host"])
    parser.add_argument("--port", type=int, default=USER_CONFIG["port"])
    parser.add_argument("--check", action="store_true", default=USER_CONFIG["check"])
    options = parser.parse_args(argv)
    if not ipaddress.ip_address(options.host).is_loopback or options.port != USER_CONFIG["port"]:
        parser.error("retain the existing loopback backend port")
    if options.check:
        validate_config(options.config, options.excel_config)
        print("Excel test source validated; no application, worker, or sender was started.")
        return
    for logger in (RECOMMENDATION_LOGGER, PURCHASE_LOGGER):
        logger.setLevel(logging.INFO)
        logger.propagate = False
        if not logger.handlers:
            handler = logging.StreamHandler()
            handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
            logger.addHandler(handler)
    create_app(options.config, excel_config=options.excel_config).run(
        host=options.host, port=options.port, debug=False, use_reloader=False)


if __name__ == "__main__":
    main()

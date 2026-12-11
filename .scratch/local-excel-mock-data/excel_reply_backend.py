from __future__ import annotations

import argparse
import ipaddress
import json
from pathlib import Path
import threading

import local_reply_backend
from middle_platform import server
from middle_platform.contracts import IntegrationUnavailable
from middle_platform.recognition import CatalogTradeRecognizer
from middle_platform.posting_compliance import valid_id
from sample_inventory import LocalSampleInventoryBackend
from excel_inventory import (EXCEL_SOURCE, ExcelInventory, ExcelMessageSupplies, ExcelPostingProductLinks,
                             ExcelSupplyRules, USER_CONFIG as EXCEL_CONFIG)


USER_CONFIG = {
    "config_file": str(Path(__file__).with_name("deployment.json")),
    "excel_config": str(Path(__file__).with_name("excel-source.json")),
    "host": "127.0.0.1",
    "port": 19484,
    "check": False,
}


def validate_config(filename, excel_config):
    config = local_reply_backend.validate_config(filename)
    path = Path(excel_config).resolve(strict=True)
    source = json.loads(path.read_text(encoding="utf-8-sig"))
    if (set(source) != {"schema_version", "enabled", "route", "workbook", "goods_sha256", "dataset_id", "seller_binding"}
            or source["schema_version"] != 1 or source["enabled"] is not True or source["route"] != config["route"]
            or source["dataset_id"] != EXCEL_CONFIG["dataset_id"] or source["seller_binding"] != "first_verified_test_post"
            or not Path(source["workbook"]).is_absolute() or len(source["goods_sha256"]) != 64):
        raise ValueError("invalid single-route Excel test source")
    inventory = ExcelInventory(source["workbook"], goods_sha256=source["goods_sha256"])
    inventory.snapshot()
    return config, inventory


class ExcelIdentityBackend(LocalSampleInventoryBackend):
    def resolve_member(self, wechat_id, group_id):
        if group_id == self.group_id or not self._whitelist_group_active(group_id):
            return super().resolve_member(wechat_id, group_id)
        denied = {"approved": False, "merchant_id": "", "data_source": "sample",
                  "dataset_id": self.roles_dataset_id}
        if not valid_id(wechat_id):
            return denied
        merchant = self._sender_merchants.get(wechat_id)
        if merchant is None:
            merchant = "native-merchant:" + group_id + ":" + wechat_id
        return {**denied, "approved": True, "merchant_id": merchant, "member_role": "merchant",
                "membership_state": "joined"}

    def _whitelist_group_active(self, group_id):
        return self.group_whitelist.permit({**self.route, "group_id": group_id})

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


def create_app(filename, *, excel_config=None, members_reader=None, recognizer=None, start_worker=True,
               purchase_arrival_enabled=False):
    if type(purchase_arrival_enabled) is not bool:
        raise ValueError("local purchase arrival requires an explicit boolean")
    config, inventory = validate_config(filename, excel_config or Path(filename).with_name("excel-source.json"))
    application = local_reply_backend.create_app(filename, members_reader=members_reader,
        recognizer=recognizer, start_worker=False)
    service = application.extensions["trade_service"]
    previous_backend = service.backend
    backend = object.__new__(ExcelIdentityBackend)
    backend.__dict__.update(previous_backend.__dict__)
    backend.excel_inventory = inventory
    backend.group_whitelist = service.group_whitelist
    service.backend = backend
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
    create_app(options.config, excel_config=options.excel_config).run(
        host=options.host, port=options.port, debug=False, use_reloader=False)


if __name__ == "__main__":
    main()

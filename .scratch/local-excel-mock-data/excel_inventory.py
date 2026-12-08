from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import io
import json
import math
from pathlib import Path
import zipfile

from openpyxl import load_workbook

from middle_platform.contracts import IntegrationUnavailable, match_conditions, validate_filters
from middle_platform.group_message_supplies import GroupMessageSupplies, SOURCE
from middle_platform.group_product_csv import PREVIEW_NOTICE
from middle_platform.inbound import is_wecom_recovery
from middle_platform.posting_compliance import wecom_event_id
from middle_platform.posting_publication import UNPARSED_REFERENCE, _link_candidates
from middle_platform.store import encode
from middle_platform.wecom_group_rules import EVIDENCE_ERRORS, SOURCE_FIELDS, _coordinates
from sample_inventory import LocalSampleRules


USER_CONFIG = {
    "workbook": "",
    "dataset_id": "local-excel-mock-v1",
    "max_bytes": 10 * 1024 * 1024,
    "max_uncompressed_bytes": 100 * 1024 * 1024,
    "max_rows": 200,
    "link_base": "https://mock-goods.example.test/product/",
    "sku": "",
}
EXCEL_SOURCE = "local-excel-group-supplies"
GOODS_HEADERS = ("SKU", "模拟卖家", "品牌", "型号", "内存", "容量", "颜色", "成色", "单价（元）", "模拟商品链接")
STOCK_HEADERS = ("SKU", "在架状态", "库存（台）", "订单状态", "订单数量", "订单记录完整", "模拟扣1", "认领记录完整", "版本", "更新于北京时间", "本地判定")
ORDER_STATES = {"无订单", "待付款", "待发货", "已发货", "已取消", "已退款", "未知"}


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def decide(state):
    if state["listing"] == "下架":
        return "off_shelf", "Excel模拟商品已下架"
    if state["claim"] == "已认领":
        return "out_of_stock", "Excel模拟扣1已认领，暂停推荐"
    if state["order"] in {"待发货", "已发货"}:
        return "out_of_stock", "Excel模拟订单" + state["order"] + "，整条商品帖暂停推荐"
    if state["stock"] == 0:
        return "out_of_stock", "Excel模拟库存为0"
    if ("未知" in (state["listing"], state["order"], state["claim"])
            or state["orders_complete"] != "是" or state["claims_complete"] != "是"):
        return "pending", "Excel模拟在架、订单或认领记录待核"
    if state["order"] == "待付款":
        return "pending", "Excel模拟订单待付款，占用情况待核"
    if state["order"] == "已退款":
        return "pending", "Excel模拟订单已退款，货是否退回可售待核"
    return "available", "Excel模拟在架有货，订单与模拟认领均通过"


class ExcelInventory:
    def __init__(self, filename, *, goods_sha256=""):
        require(bool(filename) and Path(filename).is_absolute(), "Excel source requires an explicit absolute workbook path")
        self.path = Path(filename).resolve(strict=True)
        require(self.path.is_file(), "Excel source must be a workbook file")
        self.goods_sha256 = goods_sha256

    @staticmethod
    def table(workbook, name, headers):
        sheet = workbook[name]
        require(tuple(sheet.cell(6, column).value for column in range(2, len(headers) + 2)) == headers,
                name + "表头已改变")
        result, ended = [], False
        for row in sheet.iter_rows(min_row=7, max_row=7 + USER_CONFIG["max_rows"], min_col=2, max_col=len(headers) + 1):
            values = tuple(cell.value for cell in row)
            if all(value in (None, "") for value in values):
                ended = True
                continue
            if ended:
                require(not isinstance(values[0], str) or not values[0].startswith("TEST-"), name + "商品行中间有空行")
                continue
            require(len(result) < USER_CONFIG["max_rows"], "Excel商品超出行数限制")
            require(not any(cell.data_type == "f" for cell in row[:10]), "Excel输入字段不能使用公式")
            result.append(values)
        require(ended and result, name + "没有可核实的连续商品行")
        return result

    def snapshot(self):
        try:
            require(not self.path.with_suffix(self.path.suffix + ".lock").exists(), "Excel正在切换场景")
            with self.path.open("rb") as source:
                raw = source.read(USER_CONFIG["max_bytes"] + 1)
            require(len(raw) <= USER_CONFIG["max_bytes"], "Excel文件超过大小限制")
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                require(sum(item.file_size for item in archive.infolist()) <= USER_CONFIG["max_uncompressed_bytes"],
                        "Excel解压大小超过限制")
            workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=False, keep_links=False)
            try:
                goods = self.table(workbook, "商品资料", GOODS_HEADERS)
                stock = self.table(workbook, "库存订单", STOCK_HEADERS)
            finally:
                workbook.close()
            goods_digest = hashlib.sha256(encode(goods).encode("utf-8")).hexdigest()
            require(not self.goods_sha256 or goods_digest == self.goods_sha256, "Excel商品资料发生未核对的变化")
            states = {}
            for values in stock:
                sku, listing, count, order, order_count, orders_complete, claim, claims_complete, version, updated_at = values[:10]
                require(isinstance(sku, str) and sku.startswith("TEST-") and sku not in states, "Excel库存SKU无效或重复")
                require(listing in {"在架", "下架", "未知"} and order in ORDER_STATES, "Excel在架或订单状态无效")
                require(claim in {"未认领", "已认领", "未知"}, "Excel认领状态无效")
                require(orders_complete in {"是", "否"} and claims_complete in {"是", "否"}, "Excel记录完整性无效")
                require(type(count) is int and 0 <= count <= 1000000 and type(order_count) is int
                        and 0 <= order_count <= 1000000, "Excel库存或订单数量无效")
                require(order != "无订单" or order_count == 0, "无订单时数量必须为0")
                require(order in {"无订单", "未知"} or order_count > 0, "Excel当前订单缺少数量")
                require(type(version) is int and version > 0 and isinstance(updated_at, str) and updated_at.strip(), "Excel版本或更新时间缺失")
                states[sku] = dict(listing=listing, stock=count, order=order, order_quantity=order_count,
                    orders_complete=orders_complete, claim=claim, claims_complete=claims_complete,
                    version=version, updated_at=updated_at)
            products, links = {}, set()
            for values in goods:
                sku, seller, brand, model, memory, capacity, color, condition, price, link = values
                require(isinstance(sku, str) and sku.startswith("TEST-") and sku not in products, "Excel商品SKU无效或重复")
                require(all(isinstance(value, str) and value.strip() for value in (seller, brand, model, capacity, color, condition)),
                        "Excel商品字段不完整")
                require(memory in (None, "") or isinstance(memory, str), "Excel内存字段无效")
                require(type(price) in (int, float) and math.isfinite(price) and price >= 0, "Excel报价无效")
                require(link == USER_CONFIG["link_base"] + sku and link not in links, "Excel商品链接无效或重复")
                require(sku in states, "Excel商品没有唯一库存订单记录")
                links.add(link)
                specs = validate_filters({"brand": brand, "model": model, "capacity": capacity, "color": color,
                    "condition": condition, **({"memory": memory} if memory else {})})
                status, reason = decide(states[sku])
                products[sku] = {"sku": sku, "seller": seller, "link": link, "specs": {**specs, "price": price},
                    "state": states[sku], "status": status, "reason": reason}
            require(set(products) == set(states), "Excel库存和商品SKU未一一对应")
            require(self.path.read_bytes() == raw and not self.path.with_suffix(self.path.suffix + ".lock").exists(),
                    "读取期间Excel发生变化")
            return {"sha256": hashlib.sha256(raw).hexdigest(), "goods_sha256": goods_digest, "products": products,
                    "synthetic": True, "data_source": "sample", "dataset_id": USER_CONFIG["dataset_id"]}
        except (OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as error:
            raise IntegrationUnavailable("Excel模拟库存未能核实") from error


class ExcelPostingProductLinks:
    def __init__(self, trade, inventory, route):
        self.trade, self.inventory, self.route = trade, inventory, dict(route)

    def __call__(self, route, event_id, links):
        patrol = getattr(self.trade, "local_test_patrol", None)
        if (not isinstance(patrol, dict) or patrol.get("enabled") is not True
                or patrol.get("route") != self.route or route != self.route
                or not isinstance(event_id, str) or not isinstance(links, list) or len(links) != 1
                or not isinstance(links[0], str)):
            return None
        source = self.trade.store.event_record(event_id)
        if (not source or source["result"].get("accepted") is not True or source["result"].get("ignored")
                or source["result"].get("event_id") != event_id):
            return None
        event = source["payload"]
        content = event.get("content", {})
        if (event.get("event_id") != event_id or event.get("type") != "wechat.message"
                or event.get("direction") != "in" or is_wecom_recovery(event)
                or any(event.get(field) != value for field, value in self.route.items())
                or event.get("conversation_id") != self.route["group_id"]
                or not isinstance(event.get("message_id"), str) or not event["message_id"]
                or event_id != wecom_event_id(self.route["binding_id"], self.route["account_id"],
                                             self.route["group_id"], event["message_id"])
                or not isinstance(content, dict) or content.get("media")
                or content.get("wecom_posting") != {"quote_status": "none"}
                or not isinstance(content.get("text"), str) or _link_candidates(content["text"]) != links
                or UNPARSED_REFERENCE.search(content["text"].replace(links[0], " "))):
            return None
        try:
            snapshot = self.inventory.snapshot()
        except EVIDENCE_ERRORS:
            return None
        matches = [product for product in snapshot["products"].values() if product["link"] == links[0]]
        if len(matches) != 1:
            return None
        return {"route": dict(self.route), "event_id": event_id, "links": list(links),
            "status": "verified_product_link", "source": EXCEL_SOURCE, "data_source": "sample", "synthetic": True,
            "dataset_id": USER_CONFIG["dataset_id"], "basis": "known_excel_test_product_url"}


class ExcelMessageSupplies(GroupMessageSupplies):
    binding_kind = "local_excel_mock_seller_binding"

    def __init__(self, trade, inventory, *, pending_batch_eligible):
        super().__init__(trade)
        self.inventory = inventory
        self.pending_batch_eligible = pending_batch_eligible

    def publish(self, intent, batch, key):
        super().publish(intent, batch, key)
        self.refresh()

    def _check(self, supply, snapshot):
        pending = {"status": "pending", "quantity": None, "source": EXCEL_SOURCE,
                   "synthetic": True, "data_source": "sample", "dataset_id": USER_CONFIG["dataset_id"]}
        if snapshot is None:
            return {**pending, "reason": "Excel模拟库存读取失败，不能当作无货"}
        products = [product for product in snapshot["products"].values() if supply["source_links"] == [product["link"]]]
        if len(products) != 1:
            return {**pending, "reason": "原帖完整商品链接在Excel中没有唯一SKU"}
        product, = products
        proof = {**pending, "sku": product["sku"], "mock_seller": product["seller"], "excel_sha256": snapshot["sha256"],
                 "excel_version": product["state"]["version"], "excel_state": deepcopy(product["state"])}
        if (not supply["filters"].get("brand") or not supply["filters"].get("model")
                or match_conditions(product["specs"], supply["filters"]) is not True
                or supply.get("quoted_price") != product["specs"]["price"]
                or type(supply.get("quantity")) is not int or supply["quantity"] <= 0):
            return {**proof, "reason": "原帖规格、报价或明确数量与Excel未能核对"}
        original = self.store.event_record(supply["event_id"])
        if (not original or not self.trade.group_rules._accepted(original["payload"])
                or self.trade.group_rules._member(original["payload"], supply["merchant_id"]) != supply["merchant_id"]):
            return {**proof, "reason": "原帖或当前发言商户身份未能核实"}
        binding_id = hashlib.sha256(encode([_coordinates(supply), USER_CONFIG["dataset_id"], product["seller"]]).encode()).hexdigest()[:40]
        binding = self.store.get(self.binding_kind, binding_id)
        if binding is None:
            binding = self.store.put(self.binding_kind, binding_id, {"route": _coordinates(supply),
                "mock_seller": product["seller"], "merchant_id": supply["merchant_id"], "sender_id": supply["sender_id"],
                "first_event_id": supply["event_id"], "data_source": "sample", "dataset_id": USER_CONFIG["dataset_id"]}, expected_version=0)
            self.store.audit("excel-seller:" + binding_id, "excel_mock_seller_bound", supply["group_id"], binding_id,
                             EXCEL_SOURCE, {"first_event_id": supply["event_id"], "mock_seller": product["seller"]})
        if binding["merchant_id"] != supply["merchant_id"] or binding["sender_id"] != supply["sender_id"]:
            return {**proof, "reason": "该模拟卖家已绑定另一位测试群商户，原帖归属待核"}
        if self._claim_pending(supply):
            return {**proof, "native_claim_pending": True, "reason": "群内已接受的原生引用扣1待核，暂停推荐"}
        status = product["status"]
        count = min(product["state"]["stock"], supply["quantity"]) if status == "available" else 0 if status in {"out_of_stock", "off_shelf"} else None
        return {**proof, "status": status, "quantity": count, "reason": product["reason"], "native_claim_pending": False}

    def refresh(self):
        try:
            snapshot = self.inventory.snapshot()
        except EVIDENCE_ERRORS:
            snapshot = None
        with self.store.transaction():
            self._reconcile_claims()
            for supply in self.store.list("publication"):
                if (supply.get("source") != SOURCE or not supply.get("local_excel_managed", False)
                        and not any(link.startswith(USER_CONFIG["link_base"]) for link in supply.get("source_links", []))
                        or supply["state"] != "reported"
                        or _coordinates(supply) != self.trade.backend.route or not self.trade._entity_group_current(supply)):
                    continue
                result = self._check(supply, snapshot)
                before = {field: value for field, value in supply.get("inventory_check", {}).items() if field != "checked_at"}
                if result == before and supply.get("local_excel_managed"):
                    continue
                self.store.put("publication", supply["id"], {**supply, "local_excel_managed": True,
                    "synthetic_inventory": True, "inventory_source": EXCEL_SOURCE,
                    "inventory_check": {**result, "checked_at": self.trade.clock()}}, expected_version=supply["_version"])
                self.store.audit("excel-check:" + supply["id"] + ":" + str(supply["_version"]), "excel_inventory_checked",
                    supply["group_id"], supply["id"], EXCEL_SOURCE, result)
        return snapshot

    def lookup(self, row, filters, quantity, *, links=None):
        snapshot = self.refresh()
        if snapshot is None:
            return "unknown", "excel_inventory_unavailable", []
        state, reason, matches = super().lookup(row, filters, quantity, links=links,
            pending_batch_eligible=self.pending_batch_eligible)
        latest = {}
        for match in matches:
            supply = self.store.get("publication", match["supply_id"])
            check = supply.get("inventory_check", {})
            if not supply.get("local_excel_managed") or check.get("source") != EXCEL_SOURCE:
                return "unknown", "excel_supply_source_unverified", []
            latest.setdefault(check["sku"], {**match, "specs": {**supply["filters"], "price": supply["quoted_price"],
                "quantity": match["quantity"]}, "sku": check["sku"], "excel_version": check["excel_version"],
                "excel_sha256": check["excel_sha256"], "synthetic": True, "data_source": "sample", "dataset_id": USER_CONFIG["dataset_id"]})
        return state, reason, list(latest.values())


class ExcelSupplyRules(LocalSampleRules):
    def _lookup(self, row, filters, quantity, *, links=None):
        if _coordinates(row) != self.backend.route or quantity is not None and (type(quantity) is not int or quantity <= 0):
            return "unknown", "excel_supply_route_or_quantity_unverified", []
        try:
            self._authorize(_coordinates(row))
            self.backend._require_current_merchant(row["merchant_id"])
            return self.trade.message_supplies.lookup(row, validate_filters(filters), quantity, links=links)
        except EVIDENCE_ERRORS:
            return "unknown", "excel_supply_read_unverified", []

    def _test_reply_preview(self, row, state):
        demand, filters, reason = self._current(row)
        accepted = self.store.event_record(row["event_id"])
        event = accepted["payload"] if accepted else None
        if (reason or not event or not self._accepted(event) or any(event[field] != row[field] for field in SOURCE_FIELDS)
                or accepted["result"].get("event_id") != row["event_id"] or state not in {"matched", "empty"}):
            return None
        current, _, matches = self._lookup(row, filters, self._remaining(demand))
        if current != state:
            return None
        lines = [PREVIEW_NOTICE]
        if state == "empty":
            lines.append("查过本群已登记的测试货源，目前没有符合这些条件的可推荐商品。")
        else:
            lines.append("本群已登记的测试商品，刚按Excel核过库存和订单：")
            for index, match in enumerate(matches, 1):
                specs = match["specs"]
                details = [str(specs[field]) for field in ("model", "memory", "capacity", "color", "condition") if specs.get(field)]
                details.extend((format(specs["price"], ".2f").rstrip("0").rstrip(".") + "元一台", str(specs["quantity"]) + "台可推荐"))
                lines.extend((str(index) + ". " + "，".join(details), match["short_link"]))
            lines.append("上面是模拟商品链接，只用于本次测试，不下单。")
        text = "\n".join(lines)
        if len(text) > 2000:
            return None
        return {"source": EXCEL_SOURCE, "data_source": "sample", "dataset_id": USER_CONFIG["dataset_id"],
            "sendable": False, "operation": "native_quote", "route": _coordinates(row),
            "quote": {**{field: event[field] for field in ("event_id", "message_id", "sender_id")}, "text": event["content"]["text"]},
            "product_ids": [match["product_id"] for match in matches],
            "inventory_versions": [{field: match[field] for field in ("sku", "excel_version", "excel_sha256")} for match in matches],
            "text": text}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Read the local mock Excel without modifying it")
    parser.add_argument("--file", default=USER_CONFIG["workbook"])
    parser.add_argument("--sku", default=USER_CONFIG["sku"])
    options = parser.parse_args(argv)
    if not options.file or not Path(options.file).is_absolute():
        parser.error("provide an explicit absolute workbook path with --file or USER_CONFIG")
    snapshot = ExcelInventory(options.file).snapshot()
    if options.sku:
        require(options.sku in snapshot["products"], "SKU未找到，不能当作无货")
        snapshot["products"] = {options.sku: snapshot["products"][options.sku]}
    print(json.dumps(snapshot, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

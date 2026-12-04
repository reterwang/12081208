"""Synthetic checks for local JSON inventory and native-purchase preview boundaries."""

from copy import deepcopy
import hashlib
import importlib.util
import json
from pathlib import Path
import socket
from types import SimpleNamespace
import urllib.request

import pytest

from middle_platform.business import TradeService, stable_id
from middle_platform.config import Settings
from middle_platform.contracts import IntegrationUnavailable
from middle_platform.group_product_csv import PREVIEW_NOTICE
from middle_platform.posting_compliance import wecom_event_id
from middle_platform.store import TradeStore
from middle_platform.wecom_group_rules import SETTINGS, WeComGroupRules, route_key
from middle_platform.wecom_test_purchase_quote import WeComTestPurchaseQuotes
from tests.test_trade_business import Clock, Messenger, Recognizer


SPEC = importlib.util.spec_from_file_location("local_sample_inventory", Path(__file__).with_name("sample_inventory.py"))
sample = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sample)
ROUTE = {"scope": "q13-local-sample-tests", "account_id": "synthetic-account",
         "binding_id": "synthetic-binding", "group_id": "R:synthetic-group"}
FILTERS = {"model": "15 Pro", "memory": "8G", "capacity": "256G", "condition": "靓机", "price_max": 3000}


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def forbidden(*_arguments, **_keywords):
        pytest.fail("local sample tests must not contact a real service")

    monkeypatch.setattr(socket, "create_connection", forbidden)
    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    monkeypatch.setattr(urllib.request.OpenerDirector, "open", forbidden)


class Members:
    def __init__(self, roles):
        self.fail = False
        self.members = [{"member_id": sender, "membership_id": "synthetic-join:" + sender,
                         "nickname": "Synthetic member", "verified": True, "current": True}
                        for sender in roles["members"]]

    def __call__(self, route):
        if self.fail:
            raise OSError("synthetic roster unavailable")
        return {"route": deepcopy(route), "members": deepcopy(self.members)}


@pytest.fixture
def inventory(tmp_path):
    roles = {"schema_version": 1, "data_source": "sample", "dataset_id": "synthetic-roles-v1", "route": ROUTE,
             "members": {ROUTE["account_id"]: "employee", "synthetic-employee": "employee",
                         **{"synthetic-member-" + str(index): "merchant" for index in range(8)}}}
    products = [{"id": "synthetic-product-" + str(index), "stock_id": "synthetic-stock-" + str(index),
                 "seller_id": "synthetic-seller-" + str(index), "brand": "苹果", "model": "15 Pro", "memory": "8G",
                 "capacity": "256G", "condition": "靓机", "color": "黑色", "price": 2800 + index,
                 "quantity": 4, "status": "available", "version": 1} for index in range(7)]
    products[4].update(quantity=0, status="sold")
    products[5].update(quantity=0, status="available")
    products[6].update(model="16 Pro", capacity="512G", condition="小花", price=5000)
    manifest = {"schema_version": 1, "dataset_id": "synthetic-inventory-v1", "products": products}
    path = tmp_path / "inventory.json"
    path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    fingerprint = hashlib.sha256(path.read_bytes()).hexdigest()
    members = Members(roles)
    backend = sample.LocalSampleInventoryBackend(path, fingerprint, ROUTE, roles, members)
    return SimpleNamespace(backend=backend, members=members, roles=roles, manifest=manifest, path=path,
                           fingerprint=fingerprint, sender="synthetic-member-0")


def merchant(inventory):
    return inventory.backend.resolve_member(inventory.sender, ROUTE["group_id"])["merchant_id"]


def test_current_original_merchants_keep_old_stable_identity_and_employee_unknown_are_denied(inventory):
    backend = inventory.backend
    resolved = backend.resolve_member(inventory.sender, ROUTE["group_id"])
    assert resolved["approved"] is True and resolved["member_role"] == "merchant"
    assert resolved["merchant_id"] == "q13-test-merchant-" + stable_id(ROUTE, inventory.roles["dataset_id"], inventory.sender)
    assert resolved["membership_verified"] is True and resolved["membership_state"] == "joined"
    assert sum(backend.resolve_member(sender, ROUTE["group_id"])["approved"] for sender in inventory.roles["members"]) == 8
    for sender in (ROUTE["account_id"], "synthetic-employee", "unknown-member", " "):
        assert backend.resolve_member(sender, ROUTE["group_id"])["approved"] is False
    assert backend.resolve_member(inventory.sender, "R:wrong-group")["approved"] is False
    with pytest.raises(PermissionError):
        backend.query_goods("q13-test-merchant-forged", FILTERS)
    with pytest.raises(PermissionError):
        backend.query_goods(resolved["merchant_id"], FILTERS, seller_id="synthetic-seller-0")
    with pytest.raises(PermissionError):
        backend.query_goods(resolved["merchant_id"], FILTERS, group_id="R:wrong-group")


@pytest.mark.parametrize("change", ["left", "rejoined", "unverified"])
def test_startup_membership_is_revoked_on_leaving_rejoin_or_unverified_proof(inventory, change):
    identifier = merchant(inventory)
    original = deepcopy(inventory.members.members)
    member = next(row for row in inventory.members.members if row["member_id"] == inventory.sender)
    if change == "left":
        inventory.members.members.remove(member)
    elif change == "rejoined":
        member["membership_id"] += ":rejoined"
    else:
        member["verified"] = False
    assert inventory.backend.resolve_member(inventory.sender, ROUTE["group_id"])["approved"] is False
    with pytest.raises((PermissionError, IntegrationUnavailable)):
        inventory.backend.query_goods(identifier, FILTERS)
    if change != "unverified":
        inventory.members.members = original
        assert inventory.backend.resolve_member(inventory.sender, ROUTE["group_id"])["approved"] is False


def test_roster_read_failure_and_absent_startup_members_never_grant_access(inventory):
    identifier = merchant(inventory)
    inventory.members.fail = True
    assert inventory.backend.resolve_member(inventory.sender, ROUTE["group_id"])["approved"] is False
    with pytest.raises(IntegrationUnavailable):
        inventory.backend.query_goods(identifier, FILTERS)
    unopened = sample.LocalSampleInventoryBackend(inventory.path, inventory.fingerprint, ROUTE, inventory.roles, inventory.members)
    inventory.members.fail = False
    assert unopened.resolve_member(inventory.sender, ROUTE["group_id"])["approved"] is False
    assert inventory.backend.resolve_member(inventory.sender, ROUTE["group_id"])["approved"] is True


def test_query_uses_fingerprinted_available_positive_exact_samples_and_parent_scoped_ids(inventory):
    backend = inventory.backend
    result = backend.query_goods(merchant(inventory), FILTERS, group_id=ROUTE["group_id"])
    assert len(result["products"]) == 4
    assert result["complete"] is True and result["permission_checked"] is True and result["quantity_reliable"] is True
    assert result["source"] == sample.SOURCE and result["data_source"] == "sample"
    for product in result["products"]:
        assert product["id"].startswith("sample-product-") and product["seller_id"].startswith("sample-seller-")
        assert product["data_source"] == "sample" and product["dataset_id"] == backend.dataset_id
        assert product["quantity"] > 0 and product["status"] == "available"
    result["products"][0]["quantity"] = 0
    assert backend.query_goods(merchant(inventory), FILTERS)["products"][0]["quantity"] == 4
    assert backend.query_goods(merchant(inventory), {**FILTERS, "memory": "12G"})["products"] == []
    with pytest.raises(ValueError):
        backend.query_goods(merchant(inventory), {"unsupported": "must keep"})
    inventory.path.write_bytes(inventory.path.read_bytes() + b"\n")
    with pytest.raises(IntegrationUnavailable):
        backend.query_goods(merchant(inventory), FILTERS)
    assert backend.summary()["inventory_available"] is False


def test_missing_explicit_source_spec_is_unknown_before_exact_filtering(inventory):
    inventory.manifest["products"][0].pop("memory")
    inventory.path.write_text(json.dumps(inventory.manifest), encoding="utf-8")
    fingerprint = hashlib.sha256(inventory.path.read_bytes()).hexdigest()
    backend = sample.LocalSampleInventoryBackend(inventory.path, fingerprint, ROUTE, inventory.roles, inventory.members)
    member = backend.resolve_member(inventory.sender, ROUTE["group_id"])
    with pytest.raises(IntegrationUnavailable, match="every explicit condition"):
        backend.query_goods(member["merchant_id"], FILTERS)


def test_unrelated_model_missing_memory_does_not_block_huawei_matches_or_empty(inventory):
    inventory.manifest["products"][0].pop("memory")
    inventory.manifest["products"][6].update(brand="华为", model="华为 Mate X6 典藏版", memory="16G", capacity="512G")
    inventory.path.write_text(json.dumps(inventory.manifest), encoding="utf-8")
    fingerprint = hashlib.sha256(inventory.path.read_bytes()).hexdigest()
    backend = sample.LocalSampleInventoryBackend(inventory.path, fingerprint, ROUTE, inventory.roles, inventory.members)
    member = backend.resolve_member(inventory.sender, ROUTE["group_id"])
    filters = {"brand": "华为", "model": "华为 Mate X6 典藏版", "memory": "16G", "capacity": "512G"}
    product, = backend.query_goods(member["merchant_id"], filters)["products"]
    assert product["model"] == filters["model"] and product["memory"] == "16G"
    assert backend.query_goods(member["merchant_id"], {**filters, "memory": "12G"})["products"] == []


def test_same_model_missing_memory_still_blocks_even_with_a_verified_matching_product(inventory):
    inventory.manifest["products"][0].pop("memory")
    inventory.manifest["products"][1].update(memory="12G")
    inventory.path.write_text(json.dumps(inventory.manifest), encoding="utf-8")
    fingerprint = hashlib.sha256(inventory.path.read_bytes()).hexdigest()
    backend = sample.LocalSampleInventoryBackend(inventory.path, fingerprint, ROUTE, inventory.roles, inventory.members)
    member = backend.resolve_member(inventory.sender, ROUTE["group_id"])
    with pytest.raises(IntegrationUnavailable, match="every explicit condition"):
        backend.query_goods(member["merchant_id"], {**FILTERS, "memory": "12G"})


@pytest.fixture
def case(inventory, tmp_path):
    clock = Clock()
    store = TradeStore(tmp_path / "trade.sqlite3", ROUTE["scope"], clock=clock)
    settings = Settings(scope=ROUTE["scope"], data_dir=str(tmp_path), background_enabled=False,
                        send_enabled=False, reply_planning_enabled=False, wecom_group_mode="test")
    trade = TradeService(store, inventory.backend, Messenger(), Recognizer(), settings, clock=clock,
                         group_route_reader=lambda: [{"route": ROUTE, "name": "Synthetic sample group"}])
    whitelist = trade.group_whitelist.snapshot()
    trade.group_whitelist.save({"expected_version": whitelist["version"], "route_revision": whitelist["route_revision"],
                               "selections": [{"route": ROUTE, "category": "test"}]}, "synthetic-admin")
    rules = sample.LocalSampleRules(trade, inventory.backend)
    trade.group_rules = rules
    rules.save({"route": ROUTE, "settings": {**SETTINGS, "purchase_wait_minutes": 1}}, "synthetic-admin")
    rules.activate({"route": ROUTE, "rule": "purchase_lookup", "enabled": True}, "synthetic-admin")
    clock.advance(1)
    event = {**ROUTE, "event_id": wecom_event_id(ROUTE["binding_id"], ROUTE["account_id"], ROUTE["group_id"], "synthetic-buy"),
             "message_id": "synthetic-buy", "sender_id": inventory.sender, "occurred_at": int(clock()),
             "conversation_id": ROUTE["group_id"], "type": "wechat.message", "direction": "in",
             "content": {"text": "求购 15 Pro 8G 256G 靓机三台", "media": [], "wecom_posting": {"quote_status": "none"}}}
    epoch = trade.group_whitelist.epoch(ROUTE)["id"]
    store.finish_event(event["event_id"], event, {"accepted": True, "event_id": event["event_id"],
                                               "batch_id": "synthetic-batch", "wecom_epoch": epoch})
    demand = store.put("demand", "synthetic-demand", {"merchant_id": merchant(inventory), "state": "partial",
        "filters": FILTERS, "quantity": 6, "completed_quantity": 3, "condition_version": 1,
        "group_rule_source": event["event_id"], "group_id": ROUTE["group_id"]})
    rules.register(event, demand)
    row = store.get(rules.decision_kind, event["event_id"])
    assert row is not None
    return SimpleNamespace(inventory=inventory, trade=trade, rules=rules, store=store, clock=clock,
                           event=event, demand=demand, row=row)


def test_rules_matched_empty_remaining_and_synthetic_matches_without_native_post_fabrication(case):
    rules, row = case.rules, case.row
    state, _, matches = rules._lookup(row, FILTERS, 3)
    assert state == "matched" and len(matches) == 3
    assert all(match["event_id"].startswith("sample-inventory:") and match["source"] == sample.SOURCE for match in matches)
    assert all(not {"short_link", "message_id", "merchant_id", "sender_id", "occurred_at"} & set(match) for match in matches)
    assert rules._lookup(row, FILTERS, 5)[0] == "empty"
    assert rules._lookup(row, {**FILTERS, "memory": "12G"}, 1)[0] == "empty"
    assert rules._lookup(row, FILTERS, 1, links=["https://example.invalid/original"])[0] == "unknown"
    assert rules._lookup({**row, "group_id": "R:wrong"}, FILTERS, 1)[0] == "unknown"
    assert not case.store.list("group_product_post")
    assert all(getattr(rules, name).endswith("_local_sample") for name in (
        "settings_kind", "activation_kind", "decision_kind", "replies_kind"))
    case.clock.advance(60)
    rules.run()
    decision = case.store.get(rules.decision_kind, row["event_id"])
    assert decision["state"] == "matched" and decision["quantity"] == 3
    assert "first_reply_gate" not in decision
    case.trade.group_replies.run()
    assert not case.trade.messenger.sends and not case.store.list(case.trade.group_replies.kind)
    route, = rules.snapshot()["routes"]
    assert route["inventory_source"] == sample.SOURCE and route["dataset_id"] == case.inventory.backend.dataset_id
    assert route["product_count"] == 7 and route["inventory_available"] is True


@pytest.mark.parametrize("failure", ["exception", "incomplete", "unverified", "fingerprint", "malformed"])
def test_query_failure_or_incomplete_coverage_never_becomes_empty(case, monkeypatch, failure):
    backend = case.inventory.backend
    original = backend.query_goods

    def failed(*arguments, **keywords):
        if failure == "exception":
            raise IntegrationUnavailable("synthetic read failed")
        result = original(*arguments, **keywords)
        result["products"] = [{}] if failure == "malformed" else []
        result["complete"] = failure != "incomplete"
        result["permission_checked"] = failure != "unverified"
        return result

    if failure == "fingerprint":
        case.inventory.path.write_bytes(case.inventory.path.read_bytes() + b"\n")
    else:
        monkeypatch.setattr(backend, "query_goods", failed)
    assert case.rules._lookup(case.row, FILTERS, 1)[0] == "unknown"
    assert case.rules._test_reply_preview(case.row, "empty") is None


def test_preview_preserves_native_purchase_quote_and_verified_sample_details(case):
    preview = case.rules._test_reply_preview(case.row, "matched")
    assert preview["source"] == sample.SOURCE and preview["sendable"] is False and preview["operation"] == "native_quote"
    assert preview["quote"] == {"event_id": case.event["event_id"], "message_id": "synthetic-buy",
                                "sender_id": case.inventory.sender, "text": case.event["content"]["text"]}
    assert preview["text"].startswith(PREVIEW_NOTICE) and len(preview["product_ids"]) == 3
    assert "型号 15 Pro｜内存 8G｜容量 256G｜成色 靓机｜价格 2800 元｜库存 4 台" in preview["text"]
    assert "4. " not in preview["text"] and "https://" not in preview["text"]
    assert case.rules._test_reply_preview({**case.row, "message_id": "forged"}, "matched") is None
    demand = case.store.get("demand", case.demand["id"])
    case.store.put("demand", demand["id"], {**demand, "filters": {**FILTERS, "memory": "12G"}})
    empty = case.rules._test_reply_preview(case.row, "empty")
    assert empty["text"].startswith(PREVIEW_NOTICE) and "暂无符合条件" in empty["text"] and empty["product_ids"] == []
    assert case.rules._test_reply_preview(case.row, "matched") is None


def test_parent_current_activation_and_pause_guards_remain_in_force(case):
    assert sample.LocalSampleRules._current is WeComGroupRules._current
    assert sample.LocalSampleRules.before_send is WeComGroupRules.before_send
    assert sample.LocalSampleRules.observe is WeComGroupRules.observe
    assert case.rules._current(case.row)[2] is None
    demand = case.store.get("demand", case.demand["id"])
    case.store.put("demand", demand["id"], {**demand, "human_paused": True})
    assert case.rules._test_reply_preview(case.row, "matched") is None
    case.store.put("demand", demand["id"], {**demand, "human_paused": False})
    case.rules.activate({"route": ROUTE, "rule": "purchase_lookup", "enabled": False}, "synthetic-admin")
    assert case.rules._current(case.row)[2] == "activation_changed"


@pytest.mark.parametrize("old_field", ["occurred_at", "created_at", "restart"])
def test_rule_run_preserves_waiting_records_outside_current_process(case, old_field):
    if old_field == "restart":
        case.clock.advance(1)
        case.trade.group_rules = sample.LocalSampleRules(case.trade, case.inventory.backend)
        rules = case.trade.group_rules
    else:
        rules = case.rules
        with case.store.transaction() as connection:
            if old_field == "created_at":
                connection.execute("UPDATE trade_entities SET created_at=? WHERE scope=? AND kind=?",
                                   (rules.started_at, ROUTE["scope"], rules.decision_kind))
            else:
                previous = case.store.get(rules.decision_kind, case.row["event_id"])
                case.store.put(rules.decision_kind, previous["id"], {**previous, "occurred_at": rules.started_at})
    previous = case.store.get(rules.decision_kind, case.row["event_id"])
    case.clock.advance(120)
    assert rules.run() == []
    assert case.store.get(rules.decision_kind, case.row["event_id"]) == previous


@pytest.mark.parametrize("quantity", [True, -1, 0, "3"])
def test_match_rejects_unverified_remaining_quantity(quantity):
    assert sample.LocalSampleRules._match({"model": "15 Pro", "quantity": 4, "status": "available"},
                                          {"model": "15 Pro"}, quantity) is None


def reply_event(case, *, sender="synthetic-member-1", **changes):
    case.clock.advance(1)
    event = {**case.event, "event_id": wecom_event_id(ROUTE["binding_id"], ROUTE["account_id"], ROUTE["group_id"],
                                                    "synthetic-reply"), "message_id": "synthetic-reply",
             "sender_id": sender, "occurred_at": int(case.clock()), "content": {"text": "稍等，我看看",
                 "media": [], "wecom_posting": {"quote_status": "linked", "reply_text": "稍等，我看看",
                 "quoted_message_id": case.event["message_id"], "quoted_sender_id": case.event["sender_id"]}}}
    for field, value in changes.items():
        if field == "quote":
            event["content"]["wecom_posting"].update(value)
        elif field == "text":
            event["content"]["text"] = value
        else:
            event[field] = value
    epoch = case.trade.group_whitelist.epoch(ROUTE)["id"]
    case.store.finish_event(event["event_id"], event, {"accepted": True, "event_id": event["event_id"],
        "batch_id": "synthetic-reply-batch", "wecom_epoch": epoch})
    case.rules.observe(event)
    return event


def test_verified_native_reply_is_seen_conservatively_without_claiming_stock(case):
    event = reply_event(case)
    reply = case.rules._reply(case.row, FILTERS, 3)
    assert reply["source"] == "local_sample_native_reply_seen" and reply["event_id"] == event["event_id"]
    assert reply["availability_verified"] is False and "product" not in reply and "post" not in reply
    case.clock.advance(60)
    case.rules.run()
    decision = case.store.get(case.rules.decision_kind, case.row["event_id"])
    assert decision["state"] == "skipped" and decision["reply"]["availability_verified"] is False
    assert decision["reason"] == "native_quote_seen_stock_unverified"
    assert "reply_preview" not in decision and "test_quote_gate" not in decision


@pytest.mark.parametrize("change", ["employee", "unknown", "self", "robot", "empty", "wrong_sender",
                                    "wrong_target", "wrong_route", "unverified_text", "left"])
def test_unverified_or_unmapped_native_reply_does_not_block_sample_decision(case, change):
    arguments = {}
    if change in ("employee", "unknown", "self", "robot"):
        arguments["sender"] = {"employee": "synthetic-employee", "unknown": "unknown-member",
                               "self": case.inventory.sender, "robot": ROUTE["account_id"]}[change]
    elif change == "empty":
        arguments.update(text=" ", quote={"reply_text": " "})
    elif change == "wrong_sender":
        arguments["quote"] = {"quoted_sender_id": "wrong-purchase-sender"}
    elif change == "wrong_target":
        arguments["quote"] = {"quoted_message_id": "wrong-purchase-message"}
    elif change == "wrong_route":
        arguments["quote"] = {"quoted_group_id": "R:wrong-group"}
    elif change == "unverified_text":
        arguments["text"] = "different unexplained body"
    reply_event(case, **arguments)
    if change == "left":
        case.inventory.members.members = [member for member in case.inventory.members.members
                                          if member["member_id"] != "synthetic-member-1"]
    assert case.rules._reply(case.row, FILTERS, 3) is None


class OfflineQuotes(WeComTestPurchaseQuotes):
    @property
    def configured(self):
        return True


def quote_decision(case):
    quotes = OfflineQuotes(case.trade)
    quotes.started_at = case.clock() - 1
    case.trade.test_purchase_quotes = quotes
    case.trade.workbench_control = SimpleNamespace(group_allowed=lambda _group: True,
                                                   demand_group=lambda demand: demand["group_id"])
    case.clock.advance(60)
    case.rules.run()
    row = case.store.get(case.rules.decision_kind, case.row["event_id"])
    assert row["state"] == "matched" and row["test_quote_gate"]["reason"] is None
    body, reason = quotes._prepare(row)
    assert reason is None and body["message_id"] == case.event["message_id"]
    assert body["text"] == row["reply_preview"]["text"]
    return quotes, row


@pytest.mark.parametrize("change", ["fingerprint", "matches", "preview"])
def test_special_quote_rechecks_close_on_changed_inventory_ids_or_preview(case, monkeypatch, change):
    quotes, row = quote_decision(case)
    if change == "fingerprint":
        case.inventory.path.write_bytes(case.inventory.path.read_bytes() + b"\n")
    elif change == "matches":
        lookup = case.rules._lookup

        def changed(*arguments, **keywords):
            state, reason, matches = lookup(*arguments, **keywords)
            return state, reason, [{**match, "event_id": match["event_id"] + ":changed"} for match in matches]

        monkeypatch.setattr(case.rules, "_lookup", changed)
    else:
        preview = case.rules._test_reply_preview
        monkeypatch.setattr(case.rules, "_test_reply_preview", lambda *arguments: {
            **preview(*arguments), "text": row["reply_preview"]["text"] + "changed"})
    body, reason = quotes._prepare(row)
    assert body is None
    assert reason == ("test_quote_preview_changed" if change == "preview" else "lookup_result_changed")


@pytest.mark.parametrize("change", ["paused", "expired", "native_reply", "recovery"])
def test_special_quote_retains_pause_native_reply_recovery_and_freshness_guards(case, change):
    quotes, row = quote_decision(case)
    if change == "paused":
        case.trade.workbench_control = SimpleNamespace(group_allowed=lambda _group: False,
                                                       demand_group=lambda demand: demand["group_id"])
    elif change == "expired":
        case.clock.advance(60)
    elif change == "native_reply":
        reply_event(case)
    else:
        receipt = case.store.event_record(row["event_id"])
        payload = {**receipt["payload"], "delivery_mode": "recovery"}
        with case.store.transaction() as connection:
            connection.execute("UPDATE trade_events SET payload=? WHERE scope=? AND event_key=?",
                               (json.dumps(payload), ROUTE["scope"], row["event_id"]))
    body, reason = quotes._prepare(row)
    assert body is None
    assert reason == {"paused": "automation_paused", "expired": "test_quote_window_elapsed",
                      "native_reply": "verified_native_reply", "recovery": "wecom_recovery_no_send"}[change]


def test_cli_configuration_overrides_use_only_synthetic_files_and_print_counts(inventory, tmp_path, capsys):
    paths = {}
    for name, value in {"route": ROUTE, "roles": inventory.roles, "members": inventory.members(ROUTE)}.items():
        path = tmp_path / (name + ".json")
        path.write_text(json.dumps(value), encoding="utf-8")
        paths[name] = str(path)
    sample.main(["--inventory-file", str(inventory.path), "--expected-sha256", inventory.fingerprint,
                 "--route-file", paths["route"], "--roles-file", paths["roles"], "--members-file", paths["members"],
                 "--sender-id", inventory.sender, "--filters-json", json.dumps(FILTERS), "--query"])
    output = capsys.readouterr().out
    assert json.loads(output)["matching_products"] == 4
    assert inventory.sender not in output and ROUTE["account_id"] not in output

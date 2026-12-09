"""Exercise source-post extraction, durable supply records and local matching offline."""

import pytest

from middle_platform.recognition import CatalogTradeRecognizer
from tests.test_catalog_purchase_trade import ScriptedModel, tool_call
from tests.test_catalog_seller_trade import SAMPLES, catalog, seller
from tests.test_group_posting_compliance import ACCOUNT, BINDING, GROUP, PostingHarness, forbid_network
from tests.test_workbench_group_product_posts import LINK, start
from tests.test_workbench_wecom_group_rules import enable, records, run


@pytest.fixture
def case(tmp_path, catalog):
    harness = PostingHarness(tmp_path)
    harness.route = {"scope": harness.settings.scope, "group_id": GROUP, "account_id": ACCOUNT, "binding_id": BINDING}
    harness.recognizer = CatalogTradeRecognizer(ScriptedModel(), "offline-seller-model", catalog,
                                               max_calls=12, max_tokens=4096)
    harness.inventory_path = tmp_path / "intentionally-missing-external-inventory.csv"
    start(harness, send_enabled=False, group_test_inventory_file=str(harness.inventory_path))
    harness.service = harness.client.application.extensions["trade_service"]

    def external_forbidden(*args, **kwargs):
        pytest.fail("structured group supplies must not read or write external product sources")

    for name in ("query_goods", "resolve_product_reference", "product_link", "execute"):
        setattr(harness.backend, name, external_forbidden)
    harness.service.group_rules.test_inventory._rows = external_forbidden
    enable(harness)
    return harness


def plan_sells(case, events, intents, *, needs_review=False):
    case.recognizer.endpoint = ScriptedModel(tool_call("finish", {"intents": []}),
        *(tool_call("lookup_phone_models", {"query": intent["model_name"]}) for intent in intents),
        tool_call("finish", {"intents": intents, "needs_review": needs_review}))
    for event in events:
        case.ingest(event)


def report(case, sample=SAMPLES[1], *, quantity=None, link=LINK, **event_fields):
    text = sample[0] + (f" 共{quantity}台" if quantity is not None else "") + (" " + link if link else "")
    event = case.event(text, sender=event_fields.pop("sender", "seller"), **event_fields)
    intent = seller(sample, event["event_id"])
    intent["source_links"] = [link] if link else []
    if quantity is not None:
        intent["quantity"] = quantity
    if sample == SAMPLES[1]:
        intent.update(attributes={"battery_health": 94, "location": "国行"},
                      attribute_evidence={"battery_health": "🔋94", "location": "国行"})
    plan_sells(case, [event], [intent])
    case.run()
    return event


def verify_inventory(case, *, quantity=2, status="available"):
    supply, = case.state()["publications"]
    return case.service.decide("publication", supply["id"], {"decision": "correct",
        "expected_version": supply["_version"], "reason": "已核对原帖并向商家确认当前库存",
        "inventory_status": status, "inventory_quantity": quantity}, "offline-reviewer")


def buy(case, *, quantity=None, filters=None):
    text = "求购国行13 256白色" + (f" {quantity}台" if quantity is not None else "")
    event = case.event(text, sender="buyer")
    intent = {"intent": "buy", "brand_source": "catalog", "model_name": "13", "catalog_model_id": "13",
              "filters": {"brand": "苹果", "model": "iPhone 13", "capacity": "256G", "color": "白色", **(filters or {})}}
    if quantity is not None:
        intent["quantity"] = quantity
    case.recognizer.endpoint = ScriptedModel(tool_call("lookup_phone_models", {"query": "13"}),
                                             tool_call("finish", {"intents": [intent]}))
    case.ingest(event)
    run(case, 300)
    return records(case)[event["event_id"]]


def completion_evidence(case):
    return [item for item in case.store.evidence() if item["name"] == "supply_completed"]


def quote_claim(case, original, *, reply_text=None, **overrides):
    event = case.event(overrides.pop("text", "1"), sender=overrides.pop("sender", "claiming-buyer"),
                       quote_status=overrides.pop("quote_status", "linked"), quoted=original, **overrides)
    if reply_text is not None:
        event["content"]["wecom_posting"]["reply_text"] = reply_text
    case.ingest(event)
    return event


def claim_fact(event):
    return {"kind": "claim", "source": "wecom_native_quote", "event_id": event["event_id"],
            "message_id": event["message_id"], "occurred_at": event["occurred_at"],
            "buyer_id": event["sender_id"], "sender_id": event["sender_id"], "reply": "1"}


def test_linked_post_is_a_supply_before_inventory_check_with_original_damage_and_no_invented_stock(case):
    original = report(case)
    supply, = case.state()["publications"]
    assert supply["source"] == supply["data_source"] == "group_message"
    assert supply["state"] == "reported" and supply["product_ids"] == []
    assert supply["filters"] == {"brand": "苹果", "model": "iPhone 13", "capacity": "256G", "color": "白色"}
    assert supply["quantity"] is None and supply["quoted_price"] == 1350
    assert supply["attributes"] == {"battery_health": 94, "location": "国行"}
    assert supply["text"] == original["content"]["text"]
    assert "换电芯" in supply["condition_notes"]
    assert supply["source_links"] == [LINK] and supply["message_id"] == original["message_id"]
    assert supply["inventory_check"]["status"] == "pending"
    detail = case.matter("publication", supply["id"])
    assert detail["source_batches"][0]["events"][0] == original
    assert case.state()["group_product_posts"][0]["event_id"] == original["event_id"]
    assert not case.state()["issues"] and not case.messenger.sends


@pytest.mark.parametrize("identity", ["merchant", "employee", "unapproved", "retired_epoch"])
def test_native_group_seller_supply_preserves_current_identity_and_source(case, monkeypatch, identity):
    from middle_platform.business import TradeService
    from tests import test_group_posting_compliance as posting

    revision = "synthetic-native-binding"
    joined_at = int(case.clock()) - 100

    def members(route):
        return {"route": route, "binding_revision": revision, "members": [
            {"member_id": sender, "membership_id": sender + "-membership", "nickname": "合成商户",
             "current": True, "verified": True, "joined_at": joined_at}
            for sender in ("seller", "unapproved", ACCOUNT)]}

    def native_service(*arguments, **keywords):
        return TradeService(*arguments, **{**keywords, "native_groups": True, "posting_roster_reader": members,
            "group_route_reader": lambda: [{"route": case.route, "name": "合成群", "binding_revision": revision}]})

    monkeypatch.setattr(posting, "TradeService", native_service)
    start(case, send_enabled=False, group_test_inventory_file=str(case.inventory_path), wecom_group_mode="test")
    whitelist = case.service.group_whitelist

    def select(category):
        current = whitelist.snapshot()
        whitelist.save({"expected_version": current["version"], "route_revision": current["route_revision"],
                        "selections": [{"route": case.route, "category": category}]}, "synthetic-admin")

    select("test")
    epoch = whitelist.epoch(case.route)["id"]
    if identity == "employee":
        domain, = case.service.posting.roster.global_snapshot()["domains"]
        case.service.posting.roster.save_global({"domain_id": domain["domain_id"],
            "expected_version": domain["version"], "roster_revision": domain["roster_revision"],
            "employee_ids": ["seller"]}, "synthetic-admin")
    if identity == "retired_epoch":
        select("off")
        select("test")
    case.clock.advance(1)
    original = report(case, sender="unapproved" if identity == "unapproved" else "seller",
                      wecom_onboarding_epoch=epoch)
    supplies = case.store.list("publication")
    if identity == "merchant":
        supply, = supplies
        assert supply["state"] == "reported" and supply["source"] == "group_message"
        assert supply["event_id"] == original["event_id"] and supply["source_message_ids"] == [original["event_id"]]
        assert supply["text"] == original["content"]["text"] and supply["source_links"] == [LINK]
        assert supply["merchant_id"] == original["sender_id"] == "seller"
        assert not case.state()["issues"]
    else:
        assert not supplies and not case.store.list("demand")
        assert not case.store.list("group_product_post")
    assert not case.messenger.sends and not case.channel.calls


def test_supply_publish_rechecks_the_exact_intent_event_in_a_multi_post_batch(case, monkeypatch):
    enable(case, enabled=False)
    events = [case.event(sample[0] + " " + LINK, sender="seller") for sample in SAMPLES[:2]]
    intents = [{**seller(sample, event["event_id"]), "source_links": [LINK]}
               for sample, event in zip(SAMPLES, events)]
    plan_sells(case, events, intents)
    case.run()
    publications = case.store.list("publication")
    assert len(publications) == 2 and {row["event_id"] for row in publications} == {event["event_id"] for event in events}
    batch, = case.store.list("batch")
    calls = []
    resolve = case.service._resolve

    def resolve_source(sender, group, *, event=None):
        calls.append(event)
        return resolve(sender, group, event=event)

    monkeypatch.setattr(case.service, "_resolve", resolve_source)
    case.service.message_supplies.publish(intents[1], batch, "synthetic-intent:1")
    assert calls and all(event == events[1] for event in calls)
    assert case.store.list("publication") == publications
    assert not case.messenger.sends and not case.channel.calls


def test_linkless_seller_preserves_extraction_for_review_but_enters_neither_posts_nor_supplies(case):
    report(case, link=None)
    assert not case.state()["group_product_posts"] and not case.state()["publications"]
    assert "product_link_missing" in case.state()["batches"][0]["recognition"]["seller_intake"]["reasons"]
    assert case.state()["batches"][0]["state"] == "blocked"


def test_two_products_from_one_message_are_independent_and_remain_after_restart(case):
    event = case.event(SAMPLES[0][0] + "\n" + SAMPLES[1][0] + " " + LINK, sender="seller")
    intents = [{**seller(sample, event["event_id"]), "source_links": [LINK]} for sample in SAMPLES[:2]]
    plan_sells(case, [event], intents)
    case.run()
    before = case.state()["publications"]
    assert len(before) == 2 and len({item["id"] for item in before}) == 2
    assert {item["quoted_price"] for item in before} == {9666, 1350}
    assert case.ingest(event)["status"] == "duplicate"
    start(case, send_enabled=False, group_test_inventory_file=str(case.inventory_path))
    case.run()
    assert case.state()["publications"] == before
    assert not case.messenger.sends


def test_separate_posts_keep_separate_seller_source_price_and_attributes(case):
    events = [case.event(sample[0] + " " + LINK, sender="seller") for sample in SAMPLES]
    for sample, event in zip(SAMPLES, events):
        plan_sells(case, [event], [{**seller(sample, event["event_id"]), "source_links": [LINK]}])
        case.run()
    by_source = {item["event_id"]: item for item in case.state()["publications"]}
    assert len(by_source) == 3
    for sample, event in zip(SAMPLES, events):
        assert by_source[event["event_id"]]["text"] == sample[0] + " " + LINK
        assert by_source[event["event_id"]]["quoted_price"] == sample[6]


@pytest.mark.parametrize("source", [{"sender": "employee"}, {"sender": "role-unknown"}, {"sender": "unapproved"},
    {"group": "R:other"}, {"binding": "other"}, {"account": "other"}, {"event_id": "not-native"},
    {"quote_status": "linked"}])
def test_unverified_roles_routes_or_quoted_messages_do_not_become_supplies(case, source):
    report(case, **source)
    assert case.state()["publications"] == []
    assert any(batch["state"] == "blocked" for batch in case.state()["batches"])
    assert case.state()["issues"] and not case.messenger.sends


def test_ambiguous_product_relationship_stays_visible_and_is_not_a_supply(case):
    event = case.event(SAMPLES[1][0], sender="seller")
    plan_sells(case, [event], [seller(SAMPLES[1], event["event_id"])], needs_review=True)
    case.run()
    assert not case.state()["publications"]
    assert case.state()["batches"][0]["state"] == "blocked"
    assert case.state()["issues"][0]["reason"] == "seller_conditions_need_review"


def test_purchase_uses_verified_local_supply_even_with_missing_external_csv(case):
    original = report(case, quantity=2)
    verify_inventory(case)
    row = buy(case, quantity=1)
    assert row["state"] == "matched"
    match, = row["matches"]
    assert match["message_id"] == original["message_id"] and match["supply_id"] == case.state()["publications"][0]["id"]
    assert row["reply_preview"]["source"] == "group_message"
    assert "商家自报" in row["reply_preview"]["text"] and "样本库存" not in row["reply_preview"]["text"]
    demand = case.matter("demand", row["demand_id"])
    assert demand["match_status"] == "checked" and demand["data_source"] == "group_message"
    assert demand["match_check"]["products"][0]["supply_id"] == match["supply_id"]
    assert not case.messenger.sends


def test_unverified_inventory_is_unknown_instead_of_empty_or_default_one(case):
    report(case)
    row = buy(case, quantity=1)
    assert row["state"] == "unknown" and row["matches"] == []
    assert "reply_preview" not in row
    assert any(item["reason"] == "matching_unavailable" for item in case.state()["issues"])


def test_pause_resume_and_manual_correction_keep_source_without_linking_external_inventory(case):
    report(case)
    supply, = case.state()["publications"]
    for decision in ("pause", "resume", "correct"):
        supply = case.service.decide("publication", supply["id"], {"decision": decision,
            "expected_version": supply["_version"], "reason": "核对原帖数量", "quantity": 2}, "offline-reviewer")
    assert supply["state"] == "reported" and supply["quantity"] == 2
    assert supply["corrected_by"] == "offline-reviewer"
    case.run()
    assert case.state()["publications"][0]["state"] == "reported" and not case.messenger.sends


def test_seller_report_with_missing_required_battery_stays_unknown(case):
    original = report(case, quantity=2)
    verify_inventory(case)
    supply, = case.state()["publications"]
    case.store.put("publication", supply["id"], {**supply, "attributes": {}})
    row = {**{field: original[field] for field in ("scope", "group_id", "account_id", "binding_id")},
           "event_id": "purchase-to-check"}
    verdict = case.service.message_supplies.lookup(row, {"model": "iPhone 13", "battery_min": 70}, 1)
    assert verdict == ("unknown", "group_message_supply_needs_review", [])


def test_multiple_acceptable_models_match_local_supply_without_other_source_queries(case):
    original = report(case, quantity=2)
    verify_inventory(case)
    row = {**{field: original[field] for field in ("scope", "group_id", "account_id", "binding_id")},
           "event_id": "purchase-to-check"}
    verdict, _, matches = case.service.message_supplies.lookup(row, {"model_options": [
        {"brand": "苹果", "model": "iPhone 17 Pro Max"}, {"brand": "苹果", "model": "iPhone 13"}],
        "capacity": "256G", "battery_min": 70}, 1)
    assert verdict == "matched" and matches[0]["message_id"] == original["message_id"]


@pytest.mark.parametrize("text_template", ["1", "[引用消息] 1", "引用：{original}\n1"])
def test_quoted_claim_completes_supply_without_marking_it_sold_or_reducing_inventory(case, text_template):
    original = report(case, quantity=4)
    supply = verify_inventory(case, quantity=4)
    claim = quote_claim(case, original, text=text_template.format(original=original["content"]["text"]), reply_text="1")
    row = {**{field: original[field] for field in ("scope", "group_id", "account_id", "binding_id")},
           "event_id": "purchase-to-check"}
    assert case.service.message_supplies.lookup(row, {"model": "iPhone 13"}, 1)[0] == "unknown"
    assert case.state()["publications"][0]["state"] == "reported"
    case.run()
    completed, = case.state()["publications"]
    assert completed["state"] == "completed" and completed["end_reason"] == "native_quote_claim"
    assert completed["ended_at"] == claim["occurred_at"]
    assert completed["end_claim"] == claim_fact(claim)
    assert completed["quantity"] == supply["quantity"] == 4
    assert completed["inventory_check"] == supply["inventory_check"]
    assert completed["inventory_check"]["quantity"] == 4 and not completed.get("sold_quantity")
    evidence, = completion_evidence(case)
    assert evidence["event_key"] == "supply-claimed:" + supply["id"]
    assert evidence["subject"] == supply["id"]
    assert evidence["data"]["source_event_id"] == original["event_id"]
    assert evidence["data"]["claim_event_id"] == claim["event_id"]
    assert not case.backend.executions and not case.messenger.sends
    assert not [action for action in case.store.actions() if action["kind"] == "backend"]


@pytest.mark.parametrize("text, posting", [
    ("[伪引用消息] 1", {}), ("[引用消息]1", {}), ("[引用消息]  1", {}), ("[引用消息] 11", {}),
    ("[引用消息] 1 请留给我", {}), ("[引用消息] 1\n另外一台", {}),
    ("正文 [引用消息] 1", {}), ("[引用消息] 1", {"quote_status": "none"}),
    ("[引用消息] 1", {"quote_status": "unavailable"}),
    ("[引用消息] 1", {"quoted_message_id": "missing-original"}),
    ("[引用消息] 1", {"quoted_event_id": "other-event"}),
    ("[引用消息] 1", {"quoted_sender_id": "other-seller"}),
    ("[引用消息] 1", None),
])
def test_scrm_display_text_cannot_replace_verified_native_claim_evidence(case, text, posting):
    original = report(case, quantity=4)
    case.recognizer.endpoint = ScriptedModel(tool_call("finish", {"intents": []}),
                                             tool_call("finish", {"intents": []}))
    event = case.event(text, sender="claiming-buyer", quote_status="linked", quoted=original)
    if posting is None:
        event["content"].pop("wecom_posting")
    else:
        event["content"]["wecom_posting"].update(reply_text="1", **posting)
    case.ingest(event)
    case.run()
    supply, = case.store.list("publication")
    assert supply["state"] == "reported" and supply["quantity"] == 4 and "end_claim" not in supply
    assert not completion_evidence(case) and not case.backend.executions and not case.messenger.sends


@pytest.mark.parametrize("overrides, quoted_fields", [
    ({"quote_status": "none"}, {}), ({"text": "1 请留给我"}, {}),
    ({"group": "R:other"}, {}), ({"binding": "other"}, {}), ({"account": "other"}, {}),
    ({"sender": "seller"}, {}), ({"sender": "role-unknown"}, {}), ({"sender": "unapproved"}, {}),
    ({}, {"quoted_event_id": "other-event"}), ({}, {"quoted_sender_id": "other-seller"}),
    ({}, {"quoted_group_id": "R:other"}), ({}, {"quoted_binding_id": "other"}),
    ({}, {"quoted_account_id": "other"}),
])
def test_unverified_claim_cannot_complete_a_supply(case, overrides, quoted_fields):
    original = report(case, quantity=4)
    case.recognizer.endpoint = ScriptedModel(tool_call("finish", {"intents": []}),
                                             tool_call("finish", {"intents": []}))
    event = case.event(overrides.get("text", "1"), sender=overrides.get("sender", "claiming-buyer"),
        quoted=original, quote_status=overrides.get("quote_status", "linked"),
        **{key: value for key, value in overrides.items() if key not in {"text", "sender", "quote_status"}})
    event["content"]["wecom_posting"].update(quoted_fields)
    case.ingest(event)
    case.run()
    supply, = case.store.list("publication")
    assert supply["state"] == "reported" and supply["quantity"] == 4 and "end_claim" not in supply
    assert not completion_evidence(case) and not case.backend.executions and not case.messenger.sends


def test_claim_without_its_original_cannot_complete_another_post(case):
    report(case, quantity=4)
    missing = case.event(SAMPLES[1][0] + " " + LINK, sender="seller")
    claim = quote_claim(case, missing)
    case.run()
    pending = case.store.get("group_product_claims", missing["event_id"])
    assert pending["pending"][claim["event_id"]] == claim_fact(claim)
    supply, = case.store.list("publication")
    assert supply["state"] == "reported" and supply["event_id"] != missing["event_id"]
    assert not completion_evidence(case)


def test_claim_completion_is_idempotent_read_only_on_get_and_durable_after_restart(case):
    original = report(case, quantity=4)
    verify_inventory(case, quantity=4)
    claim = quote_claim(case, original)
    before = (case.store.list("publication"), case.store.list("group_product_claims"), case.store.evidence())
    for _read in range(2):
        state = case.state()
        case.matter("publication", state["publications"][0]["id"])
    assert (case.store.list("publication"), case.store.list("group_product_claims"), case.store.evidence()) == before
    case.run()
    completed, = case.store.list("publication")
    evidence = completion_evidence(case)
    assert completed["state"] == "completed" and len(evidence) == 1
    assert case.ingest(claim)["status"] == "duplicate"
    quote_claim(case, original)
    case.run()
    start(case, send_enabled=False, group_test_inventory_file=str(case.inventory_path))
    case.service = case.client.application.extensions["trade_service"]
    case.run()
    assert case.ingest(original)["status"] == "duplicate"
    for _read in range(2):
        projected, = case.state()["publications"]
        assert {field: projected[field] for field in completed} == completed
    assert case.store.list("publication") == [completed]
    assert completion_evidence(case) == evidence
    assert not case.backend.executions and not case.messenger.sends


def test_claim_received_before_original_closes_only_after_source_is_collected(case):
    original = case.event(SAMPLES[1][0] + " 共4台 " + LINK, sender="seller")
    case.clock.advance(1)
    claim = quote_claim(case, original)
    case.run()
    assert not case.store.list("publication") and not completion_evidence(case)
    assert case.store.get("group_product_claims", original["event_id"])["pending"][claim["event_id"]] == claim_fact(claim)
    intent = {**seller(SAMPLES[1], original["event_id"]), "source_links": [LINK], "quantity": 4}
    plan_sells(case, [original], [intent])
    case.run()
    supply, = case.store.list("publication")
    assert supply["state"] == "completed" and supply["quantity"] == 4
    assert supply["end_claim"] == claim_fact(claim)
    assert len(completion_evidence(case)) == 1 and not case.backend.executions and not case.messenger.sends


def test_claim_is_reconciled_when_publication_is_created_after_its_post(case, monkeypatch):
    publish = case.service.message_supplies.publish
    with monkeypatch.context() as delayed:
        delayed.setattr(case.service.message_supplies, "publish", lambda *args: None)
        original = report(case, quantity=4)
    post, = case.state()["group_product_posts"]
    assert post["event_id"] == original["event_id"] and not case.store.list("publication")
    claim = quote_claim(case, original)
    case.run()
    assert case.store.get("group_product_claims", original["event_id"])["by_buyer"][claim["sender_id"]] == claim_fact(claim)
    batch_id = case.store.event(original["event_id"])["batch_id"]
    batch = case.store.get("batch", batch_id)
    publish(batch["recognition"]["intents"][0], batch, f"intent:{batch_id}:0:0")
    supply, = case.store.list("publication")
    assert supply["state"] == "completed" and supply["end_claim"] == claim_fact(claim)
    assert supply["quantity"] == 4 and len(completion_evidence(case)) == 1


@pytest.mark.parametrize("claim_first", [False, True])
def test_one_quote_cannot_complete_ambiguous_products_from_the_same_post(case, monkeypatch, claim_first):
    original = case.event(SAMPLES[0][0] + "\n" + SAMPLES[1][0] + " " + LINK, sender="seller")
    case.clock.advance(1)
    if claim_first:
        quote_claim(case, original)
        case.run()
    transitions = []
    put = case.store.put

    def observe_put(kind, identifier, body, **options):
        result = put(kind, identifier, body, **options)
        if kind == "publication":
            transitions.append(result["state"])
        return result

    monkeypatch.setattr(case.store, "put", observe_put)
    intents = [{**seller(sample, original["event_id"]), "source_links": [LINK], "quantity": 4}
               for sample in SAMPLES[:2]]
    plan_sells(case, [original], intents)
    case.run()
    if not claim_first:
        quote_claim(case, original)
        case.run()
    supplies = case.store.list("publication")
    assert len(supplies) == 2 and all(supply["state"] == "reported" for supply in supplies)
    assert "completed" not in transitions and not completion_evidence(case)
    assert not case.backend.executions and not case.messenger.sends


@pytest.mark.parametrize("reason", ["unknown", "off_shelf", "withdrawn", "shipment"])
def test_recommendation_unknown_or_excluded_without_native_claim_does_not_complete_supply(case, reason):
    original = report(case, quantity=4)
    if reason != "unknown":
        def reader(key):
            return {"key": key, "source": "offline-status-reader", "observed_at": int(case.clock()),
                "product_id": "offline-associated-product", "orders_complete": True, "claims_complete": True,
                "availability": "off_shelf" if reason == "off_shelf" else "sellable",
                "original_status": "withdrawn" if reason == "withdrawn" else "active",
                "orders": [{"order_id": "offline-order", "product_id": "offline-associated-product",
                    "status": "shipped", "occurred_at": original["occurred_at"]}] if reason == "shipment" else []}

        case.service.group_product_posts.recheck(original["event_id"], reader=reader)
    case.run()
    post, = case.state()["group_product_posts"]
    assert post["recommendation"]["state"] == ("unknown" if reason == "unknown" else "excluded")
    supply, = case.store.list("publication")
    assert supply["state"] == "reported" and supply["quantity"] == 4
    assert not completion_evidence(case) and not case.backend.executions and not case.messenger.sends


@pytest.mark.parametrize("missing", ["original", "claim"])
def test_persisted_claim_without_accepted_source_cannot_complete_supply(case, monkeypatch, missing):
    original = report(case, quantity=4)
    case.recognizer.endpoint = ScriptedModel(tool_call("finish", {"intents": []}),
                                             tool_call("finish", {"intents": []}))
    claim = quote_claim(case, original)
    case.store.put("group_product_claims", original["event_id"],
                   {"pending": {}, "by_buyer": {claim["sender_id"]: claim_fact(claim)}})
    record = case.store.event_record
    missing_id = (original if missing == "original" else claim)["event_id"]
    monkeypatch.setattr(case.store, "event_record", lambda identifier: None if identifier == missing_id else record(identifier))
    case.run()
    supply, = case.store.list("publication")
    assert supply["state"] == "reported" and "end_claim" not in supply
    assert not completion_evidence(case) and not case.backend.executions and not case.messenger.sends


def test_claim_in_new_activation_cannot_complete_a_supply_from_a_retired_epoch(case):
    whitelist = case.service.group_whitelist
    whitelist.mode = "test"
    whitelist.reader = lambda: [{"route": case.route, "name": "合成货源测试群"}]

    def select(category):
        snapshot = whitelist.snapshot()
        whitelist.save({"expected_version": snapshot["version"], "route_revision": snapshot["route_revision"],
                        "selections": [{"route": case.route, "category": category}]}, "offline-reviewer")
        case.clock.advance(1)

    select("test")
    original = report(case, quantity=4)
    epoch = case.store.event(original["event_id"])["wecom_epoch"]
    select("off")
    select("test")
    claim = quote_claim(case, original)
    assert case.store.event(claim["event_id"])["wecom_epoch"] != epoch
    case.run()
    supply, = case.store.list("publication")
    assert supply["state"] == "reported" and not case.service._entity_group_current(supply)
    assert not completion_evidence(case) and not case.backend.executions and not case.messenger.sends


@pytest.mark.parametrize("status", ["out_of_stock", "off_shelf"])
def test_verified_unavailable_inventory_is_excluded(case, status):
    report(case, quantity=2)
    verify_inventory(case, quantity=0, status=status)
    assert buy(case, quantity=1)["state"] == "empty"


def test_correcting_supply_specs_invalidates_previous_inventory_confirmation(case):
    report(case, quantity=2)
    supply = verify_inventory(case)
    corrected = case.service.decide("publication", supply["id"], {"decision": "correct",
        "expected_version": supply["_version"], "reason": "原帖实际库存变化", "quantity": 3}, "offline-reviewer")
    assert corrected["inventory_check"]["status"] == "pending"
    assert buy(case, quantity=1)["state"] == "unknown"


@pytest.mark.parametrize("count", [None, 0, -1, True, 1.5])
def test_available_stock_requires_an_explicit_positive_integer(case, count):
    report(case)
    with pytest.raises(ValueError):
        verify_inventory(case, quantity=count)
    assert case.state()["publications"][0]["inventory_check"]["status"] == "pending"


def test_inventory_verification_keeps_csrf_and_version_checks_and_reads_back(case):
    report(case)
    supply, = case.state()["publications"]
    path = f"/api/matters/publication/{supply['id']}/decisions"
    body = {"decision": "correct", "expected_version": supply["_version"], "reason": "已向商家核实当前两台可售",
            "inventory_status": "available", "inventory_quantity": 2}
    assert case.client.post(path, json=body).status_code == 403
    result = case.client.post(path, json=body, headers=case.csrf)
    assert result.status_code == 200 and result.json["inventory_check"]["quantity"] == 2
    assert result.json["quantity"] is None
    assert case.client.post(path, json=body, headers=case.csrf).status_code == 409
    assert case.matter("publication", supply["id"])["inventory_check"] == result.json["inventory_check"]
    assert not case.messenger.sends


def test_inventory_confirmation_survives_restart_without_replaying_the_original(case):
    original = report(case)
    supply = verify_inventory(case)
    start(case, send_enabled=False, group_test_inventory_file=str(case.inventory_path))
    case.service = case.client.application.extensions["trade_service"]
    case.run()
    assert case.store.list("publication") == [supply]
    assert case.state()["publications"][0]["inventory_check"] == supply["inventory_check"]
    assert case.ingest(original)["status"] == "duplicate"
    assert not case.messenger.sends

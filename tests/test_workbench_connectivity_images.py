"""Trusted original images reach the normal full business and connected evidence."""

import base64
import copy
from dataclasses import replace
import hashlib
import http.client
import json
import os
from pathlib import Path
import time

import pytest

from middle_platform.contracts import IntegrationUnavailable
from middle_platform.posting_compliance import wecom_event_id
from tests.test_catalog_purchase_trade import tool_call
from tests.test_seller_intake import ITEM_15, ITEM_16, LINK_15, LINK_16, seller_intent
from tests.test_trade_media import image_bytes
from tests.test_wecom_workbench_ingress import ACCOUNT, BINDING, BUYER, GROUP, callback, wecom_workbench
from tests.test_workbench_connectivity_seller_intake import SellerCase, second_intent
from tests.test_workbench_connectivity_matched_native_reply import MatchedCase, MatchedHarness, native_http


BUY_TEXT = "求购iPhone 15 Pro 256G 数量2台"


class ImageCase(SellerCase):
    def __init__(self, source, patch, directory):
        (directory / "scoped-media").mkdir(exist_ok=True)
        patch.setenv("MIDDLE_PLATFORM_WECOM_MEDIA_DIR", str(directory / "scoped-media"))
        self.downloads = {}
        self.download_calls = []
        super().__init__(source, patch, directory)
        source.scrm.CONFIG["MIDDLE_PLATFORM_WECOM_POSTING_EVIDENCE_ENABLED"] = True
        patch.setattr(source.scrm, "weiling_exec_command_bytes", self.download)
        patch.setattr(source.scrm, "probe_client", lambda *arguments, **options: {"user_id": ACCOUNT})

    def start(self):
        self.settings = replace(self.settings, media_dir=str(self.directory / "scoped-media"),
            vision_model_name=getattr(self, "vision_model", "synthetic-image-model"))
        super().start()

    def download(self, command, payload, **options):
        assert command == 11171 and payload["download_type"] == 1
        assert options.get("bound_only") is True
        self.download_calls.append(payload["url"])
        return self.downloads[payload["url"]]

    def image(self, *, text="", image_format="PNG", count=1, duplicate=False, deliver=True, sender=BUYER):
        assert self.source.deliver_once() is False
        self.serial += 1
        self.clock.advance(1)
        native_id = str(self.serial)
        raw = callback(native_id, int(self.clock()), text=text, sender=sender)
        images = []
        for index in range(count):
            content = image_bytes(image_format, size=(32 if duplicate else 32 + index, 24))
            url = f"https://synthetic.invalid/original/{native_id}/{index}"
            self.downloads[url] = (content, "image/png" if image_format == "PNG" else "image/jpeg")
            images.append({"cdn_type": 1, "cdn": {"url": url, "size": len(content)}})
        raw["type"] = 11042
        raw["data"].update(content_type=14, image_list=images, reply_conversation_id=GROUP, clientMsgId=self.serial + 100001)
        assert self.source.submit(raw) == self.source.submit(raw) == (200, b"ok")
        event_id = wecom_event_id(BINDING, ACCOUNT, GROUP, native_id)
        deadline = time.monotonic() + 3
        while time.monotonic() < deadline:
            rows = [row for row in self.source.rows("middle_platform_source_outbox") if row["event_id"] == event_id]
            if rows and rows[0]["status"] != "media_pending":
                break
            time.sleep(0.01)
        rows = [row for row in self.source.rows("middle_platform_source_outbox") if row["event_id"] == event_id]
        assert len(rows) == 1, "trusted original image needs its original stable source outbox"
        payload = json.loads(rows[0]["payload_json"])
        assert len(payload["content"]["media"]) == count, rows[0]
        assert payload["content"]["text"] == text
        if deliver:
            self.deliver()
        return event_id, raw, payload

    def proposals(self, event_id, payload, texts, *, statuses=None):
        return [{"source_message_id": event_id, "image_index": index,
            "image_reference": descriptor["reference"], "text": texts[index],
            "status": (statuses or ["readable"] * len(payload["content"]["media"]))[index]}
            for index, descriptor in enumerate(payload["content"]["media"])]

    def run_responses(self, responses):
        self.model.responses = iter(responses)
        self.clock.advance(self.settings.batch_seconds + 1)
        self.case.worker()

    def recognize_image(self, event_id, payload, text, intent, *, statuses=None):
        texts = [text, *["补充图片，无新增商品条件"] * (len(payload["content"]["media"]) - 1)]
        self.run_responses([tool_call("record_image_evidence", {"images": self.proposals(event_id, payload, texts, statuses=statuses)}),
            tool_call("lookup_phone_models", {"query": "iPhone 15 Pro"}), tool_call("finish", {"intents": [intent]})])

    def batch(self, event_id):
        return next(batch for batch in self.case.store.list("batch")
                    if any(event["event_id"] == event_id for event in batch["events"]))


def image_buy(event_id):
    return {"intent": "buy", "brand_source": "explicit", "model_name": "iPhone 15 Pro",
        "catalog_model_id": "apple-15-pro", "version": "Pro",
        "filters": {"brand": "苹果", "model": "iPhone 15 Pro", "capacity": "256G"},
        "quantity": 2, "source_message_ids": [event_id]}


class MatchedImageCase(MatchedCase):
    image = ImageCase.image
    download = ImageCase.download
    proposals = ImageCase.proposals
    run_responses = ImageCase.run_responses
    recognize_image = ImageCase.recognize_image
    batch = ImageCase.batch

    def __init__(self, source, patch, directory, native, origin):
        (directory / "scoped-media").mkdir(exist_ok=True)
        patch.setenv("MIDDLE_PLATFORM_WECOM_MEDIA_DIR", str(directory / "scoped-media"))
        self.downloads, self.download_calls = {}, []
        super().__init__(source, patch, directory, native, origin)
        patch.setattr(source.scrm, "weiling_exec_command_bytes", self.download)

    def start(self):
        self.settings = replace(self.settings, media_dir=str(self.directory / "scoped-media"), vision_model_name="synthetic-image-model")
        super().start()


def test_original_image_callback_reaches_full_purchase_and_connected_evidence_after_restart(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    case = ImageCase(source, patch, tmp_path)
    event_id, raw, payload = case.image()
    case.recognize_image(event_id, payload, BUY_TEXT, image_buy(event_id))
    demand, = case.case.store.list("demand")
    assert demand["quantity"] == 2 and demand["filters"]["model"] == "15 Pro"
    detail = case.detail("demand", demand["id"])
    batch, = detail["source_batches"]
    original, = batch["events"]
    assert original["content"]["text"] == raw["data"]["content"] == ""
    evidence = batch["original_recognition"]["image_evidence"]
    assert evidence["status"] == "recognized"
    image, = evidence["images"]
    assert image["event_id"] == event_id and image["message_id"] == raw["data"]["server_id"]
    assert image["image_index"] == 0 and image["image_count"] == 1 and image["text"] == BUY_TEXT
    assert image["reference"] == payload["content"]["media"][0]["reference"]
    assert evidence["calls"][0]["model"] == "synthetic-image-model"
    parts = case.model.requests[0]["messages"][1]["content"]
    content = base64.b64decode(next(part["image_url"]["url"].split(",", 1)[1] for part in parts if part["type"] == "image_url"))
    assert hashlib.sha256(content).hexdigest() == image["reference"][7:]
    assert batch["purchase_intake"]["model"] == "synthetic-image-model"
    before = copy.deepcopy(detail)
    case.start()
    case.case.worker()
    assert case.detail("demand", demand["id"]) == before
    assert len(source.rows("messages")) == len(source.rows("middle_platform_source_outbox")) == 1
    assert source.rows("middle_platform_outbound") == [] and case.case.messenger.sends == []


def test_original_jpeg_seller_and_multi_image_products_keep_native_links_and_separate_items(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    case = ImageCase(source, patch, tmp_path)
    event_id, raw, payload = case.image(text=LINK_15, image_format="JPEG")
    case.recognize_image(event_id, payload, ITEM_15, seller_intent(source_message_ids=[event_id]))
    single = case.detail("batch", case.batch(event_id)["id"])
    post, = case.state()["group_product_posts"]
    assert post["event_id"] == event_id and post["text"] == raw["data"]["content"] == LINK_15
    assert post["short_link"] == LINK_15 and post["seller_status"] == "recognized"
    item, = single["seller_intake"]["items"]
    assert item["source_text"] == LINK_15 and item["source_kind"] == "image" and item["source_image_indexes"] == [0]
    assert item["raw_intent"]["quoted_price"] == 3000 and item["effective_intent"]["quantity"] == 2

    multi_id, _, multi_payload = case.image(text=LINK_16, count=2)
    items = [seller_intent(source_message_ids=[multi_id], source_links=[LINK_16]), second_intent(multi_id)]
    case.run_responses([tool_call("record_image_evidence", {"images": case.proposals(multi_id, multi_payload, [ITEM_15, ITEM_16])}),
        tool_call("lookup_phone_models", {"query": "iPhone 15 Pro"}), tool_call("lookup_phone_models", {"query": "iPhone 16 Pro"}),
        tool_call("finish", {"intents": items})])
    multi = case.detail("batch", case.batch(multi_id)["id"])
    assert multi["state"] == "blocked" and multi["seller_intake"]["reasons"] == ["multiple_products_need_review"]
    assert [item["source_image_indexes"] for item in multi["seller_intake"]["items"]] == [[0], [1]]
    assert [item["raw_intent"]["quoted_price"] for item in multi["seller_intake"]["items"]] == [3000, 4000]
    assert [item["source_links"] for item in multi["seller_intake"]["items"]] == [[LINK_16], [LINK_16]]
    assert case.case.store.list("publication") == [] and case.backend.products == []
    assert source.rows("middle_platform_outbound") == [] and case.case.messenger.sends == []


@pytest.mark.parametrize("problem", ["cross_image", "cross_seller", "conflict", "unreadable", "wrong_source", "missing_image", "duplicate_digest", "image_url"])
def test_image_evidence_is_complete_source_bound_and_never_crosses_items(wecom_workbench, tmp_path, problem):
    source, patch = wecom_workbench
    case = ImageCase(source, patch, tmp_path)
    event_id, _, payload = case.image(text=LINK_15 if problem == "cross_seller" else "", count=2, duplicate=problem == "duplicate_digest")
    texts = [BUY_TEXT, "补充图片，无新增商品条件"]
    intent = image_buy(event_id)
    statuses = None
    if problem == "cross_image":
        texts = ["求购iPhone 15 Pro", "容量256G 数量2台"]
    elif problem == "cross_seller":
        texts, intent = [ITEM_15.split(" 报价")[0], "报价3000 数量2台 电池90 全原"], seller_intent(source_message_ids=[event_id])
    elif problem == "conflict":
        texts, statuses = [BUY_TEXT, "同一求购改为512G 数量3台，尚未确认"], ["conflict", "conflict"]
    elif problem == "unreadable":
        statuses = ["readable", "unreadable"]
    elif problem == "image_url":
        texts, intent = [ITEM_15 + " " + LINK_15, "补充图片"], seller_intent(source_message_ids=[event_id])
    proposals = case.proposals(event_id, payload, texts, statuses=statuses)
    if problem == "wrong_source":
        proposals[1]["source_message_id"] = "foreign-event"
    elif problem == "missing_image":
        proposals.pop()
    responses = [tool_call("record_image_evidence", {"images": proposals}),
        tool_call("lookup_phone_models", {"query": "iPhone 15 Pro"}), tool_call("finish", {"intents": [intent]})]
    case.run_responses(responses)
    batch = case.detail("batch", case.batch(event_id)["id"])
    evidence = batch["source_batches"][0]["original_recognition"]["image_evidence"]
    assert len(evidence["images"]) == 2
    assert [image["image_index"] for image in evidence["images"]] == [0, 1]
    if problem == "duplicate_digest":
        assert len(case.case.store.list("demand")) == 1
        assert evidence["images"][0]["reference"] == evidence["images"][1]["reference"]
        assert evidence["status"] == "recognized"
    else:
        assert batch["state"] == "blocked" and case.case.store.list("demand") == []
        if problem in {"cross_image", "cross_seller", "image_url"}:
            assert evidence["status"] == "recognized"
        else:
            assert evidence["status"] == "needs_review"
        assert not any(post["seller_status"] == "recognized" for post in case.state()["group_product_posts"])
    assert case.case.store.list("publication") == [] and source.rows("middle_platform_outbound") == []


@pytest.mark.parametrize("failure", ["vision", "media", "filter", "length", "missing_finish", "budget", "provider"])
def test_image_failure_is_durable_and_does_not_swallow_independent_text(wecom_workbench, tmp_path, failure):
    source, patch = wecom_workbench
    case = ImageCase(source, patch, tmp_path)
    if failure == "vision":
        case.vision_model = ""
        case.start()
    event_id, _, payload = case.image()
    if failure == "media":
        descriptor = payload["content"]["media"][0]
        image_file = Path(case.settings.media_dir) / case.settings.scope / (descriptor["reference"][7:] + ".png")
        image_file.unlink()
    text_id, _ = case.submit(BUY_TEXT)
    case.deliver()
    image_response = {"choices": [{"finish_reason": "content_filter" if failure == "filter" else "length", "message": {}}]}
    if failure == "missing_finish":
        image_response["choices"][0].pop("finish_reason")
    if failure == "budget":
        image_responses = [tool_call("list_demands", {})] * case.settings.model_max_calls
    elif failure == "provider":
        image_responses = [IntegrationUnavailable("synthetic provider unavailable with private/path")]
    elif failure in {"vision", "media"}:
        image_responses = []
    else:
        image_responses = [image_response]
    case.run_responses([*image_responses, tool_call("lookup_phone_models", {"query": "iPhone 15 Pro"}),
        tool_call("finish", {"intents": [image_buy(text_id)]})])
    image_batch = case.detail("batch", case.batch(event_id)["id"])
    evidence = image_batch["source_batches"][0]["original_recognition"]["image_evidence"]
    assert image_batch["state"] == "blocked" and evidence["status"] == "needs_review"
    assert len(case.case.store.list("demand")) == 1 and case.batch(text_id)["state"] == "processed"
    assert len(case.state()["issues"]) == 1
    serialized = json.dumps(image_batch, ensure_ascii=False)
    assert "private/path" not in serialized and "base64" not in serialized and str(case.directory) not in serialized
    calls = evidence["calls"]
    if failure in {"filter", "length", "budget"}:
        assert calls and all(call["model"] == "synthetic-image-model" for call in calls)
    if failure == "budget":
        assert len(calls) == case.settings.model_max_calls


def test_image_recovery_and_restart_keep_the_same_original_without_duplicate_business(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    case = ImageCase(source, patch, tmp_path)
    event_id, original, payload = case.image(deliver=False)
    offline = [True]

    def open_source(opener, request, timeout=None):
        if offline[0] and request.full_url.endswith("/api/events"):
            raise OSError("synthetic disconnect")
        return case.loopback(opener, request, timeout)

    patch.setattr("urllib.request.OpenerDirector.open", open_source)
    assert source.deliver_once() is True
    assert source.receipts == []
    offline[0] = False
    case.clock.advance(11)
    case.deliver()
    assert source.rows("middle_platform_source_outbox")[0]["status"] == "accepted"
    event = case.batch(event_id)["events"][0]
    assert event["delivery_mode"] == "recovery" and event["content"] == payload["content"]
    case.recognize_image(event_id, payload, BUY_TEXT, image_buy(event_id))
    assert len(case.case.store.list("demand")) == 1
    before = copy.deepcopy((case.case.store.list("batch"), case.case.store.list("demand"), case.case.store.actions()))
    case.start()
    assert source.submit(original) == (200, b"ok") and source.deliver_once() is False
    case.case.worker()
    assert (case.case.store.list("batch"), case.case.store.list("demand"), case.case.store.actions()) == before
    assert source.rows("middle_platform_outbound") == [] and case.case.messenger.sends == []


@pytest.mark.parametrize("image_side", ["purchase", "seller"])
def test_recognized_image_business_never_grants_native_quote_or_matched_send_permission(wecom_workbench, tmp_path, image_side):
    source, patch = wecom_workbench
    native = MatchedHarness(source, patch, tmp_path)
    with native_http(native) as origin:
        case = MatchedImageCase(source, patch, tmp_path, native, origin)
        case.configure(purchase_wait_minutes=1, work_start="00:00", work_end="24:00")
        if image_side == "seller":
            seller_id, _, payload = case.image(text=LINK_15, image_format="JPEG", sender="fixture-seller")
            case.recognize_image(seller_id, payload, ITEM_15, seller_intent(source_message_ids=[seller_id]))
            assert case.post(seller_id)["seller_status"] == "recognized"
            case.activate(rule="purchase_lookup")
            purchase, _ = case.purchase()
        else:
            case.offer("text-product")
            case.activate(rule="purchase_lookup")
            purchase_id, _, payload = case.image()
            case.recognize_image(purchase_id, payload, BUY_TEXT, image_buy(purchase_id))
            purchase = next(row for row in case.rules()["records"] if row["event_id"] == purchase_id)
            demand, = case.case.store.list("demand")
            assert demand["group_rule_source"] == purchase_id
            assert case.case.service.group_rules.purchase_source(case.batch(purchase_id)["recognition"]["intents"][0], case.batch(purchase_id))["event_id"] == purchase_id
        case.clock.now = purchase["lookup_wait"]["due_at"]
        machine_statuses = []
        get_response = http.client.HTTPConnection.getresponse

        def observe_response(connection):
            response = get_response(connection)
            machine_statuses.append(response.status)
            return response

        patch.setattr(http.client.HTTPConnection, "getresponse", observe_response)
        case.case.worker()
        current = case.record(purchase)
        assert current["state"] == "matched", current
        assert current["first_reply"]["status"] == "unknown", current["first_reply"]
        assert 403 in machine_statuses
        assert native.calls == []
        assert source.rows("middle_platform_outbound") == [] and case.case.messenger.sends == []


def test_full_image_pages_and_readiness_keep_current_history_and_source_failure_distinct(wecom_workbench, tmp_path):
    source, patch = wecom_workbench
    case = ImageCase(source, patch, tmp_path)
    success_id, _, payload = case.image()
    case.recognize_image(success_id, payload, BUY_TEXT, image_buy(success_id))
    seller_id, _, seller_payload = case.image(text=LINK_15, image_format="JPEG")
    case.recognize_image(seller_id, seller_payload, ITEM_15, seller_intent(source_message_ids=[seller_id]))
    review_id, _, review_payload = case.image()
    case.recognize_image(review_id, review_payload, "图片模糊，不能确认机型和数量", image_buy(review_id), statuses=["unreadable"])
    images = case.state()["readiness"]["runtime"]["images"]
    assert images["resolver_loaded"] is True and images["vision_model_configured"] is True
    assert images["accepted_image_batches"] == 3 and images["live"] == "not_verified"
    assert images["current_process_observation"]["status"] == "needs_review"
    case.start()
    after = case.state()["readiness"]["runtime"]["images"]
    assert after["current_process_observation"] is None and after["latest_persisted"] is not None
    assert case.detail("batch", case.batch(review_id)["id"])["source_batches"][0]["original_recognition"]["image_evidence"]["status"] == "needs_review"

    patch.setenv("MIDDLE_PLATFORM_WECOM_MEDIA_DIR", "")
    case.clock.advance(1)
    failed_native_id = "989999"
    failed_raw = callback(failed_native_id, int(case.clock()), text="图片原附言")
    failed_raw["type"] = 11042
    content = image_bytes()
    url = "https://synthetic.invalid/source-failure"
    case.downloads[url] = content, "image/png"
    failed_raw["data"].update(content_type=14, cdn_type=1, cdn={"url": url, "size": len(content)})
    assert source.submit(failed_raw) == (200, b"ok")
    deadline = time.monotonic() + 3
    while failed_native_id in source.scrm.MEDIA_PERSIST_IN_FLIGHT and time.monotonic() < deadline:
        time.sleep(0.01)
    assert source.deliver_once() is False
    assert len(case.case.store.list("batch")) == 3
    patch.setattr(source.scrm.AUTH_CONTROLLER, "enabled", True)
    patch.setattr(source.scrm.AUTH_CONTROLLER, "browser_authorized", lambda cookie: True)
    patch.setattr(source.scrm.AUTH_CONTROLLER, "_user", lambda: {"username": "synthetic-image-operator"})
    patch.setattr(source.scrm.AUTH_CONTROLLER, "device_lease_authorized", lambda: True)
    from tests.test_scrm_trade_inbox import get
    status, page = get(source.scrm, "/dashboard")
    assert status == 200
    for expected in ("data-workbench-media-handoff", "图片交接待核对", "未配置原图物化根", failed_native_id):
        assert expected in page.decode("utf-8")
    assert str(tmp_path) not in page.decode("utf-8") and url not in page.decode("utf-8")
    assert source.scrm.read_message_media_file(failed_native_id)["content"] == content
    if os.environ.get("ORCA_CONNECTIVITY_IMAGES_BROWSER") == "1":
        from tests.test_workbench_images_ui import exercise_images_browser
        exercise_images_browser(case, [case.detail("batch", case.batch(identifier)["id"]) for identifier in (success_id, seller_id)],
            [case.detail("batch", case.batch(review_id)["id"])], source_failure_id=failed_native_id)

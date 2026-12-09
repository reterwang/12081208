"""Verify direct, evidenced typo confirmation with the supplied phone catalog."""
import copy
import json

import pytest

from middle_platform.phone_catalog import PhoneCatalog, normalize_name
from middle_platform.purchase import explicit_brand_in_text
from middle_platform.recognition import ControlledRecognizer


@pytest.fixture(scope="module")
def catalog():
    return PhoneCatalog.from_file()


def record_for(catalog, model):
    return next(record for record in catalog.records if normalize_name(record["model"]) == normalize_name(model))


def response(name, arguments, identifier="step"):
    return {"choices": [{"finish_reason": "tool_calls", "message": {"content": None, "tool_calls": [{
        "id": identifier, "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)},
    }]}}]}


class ScriptedModel:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests = []

    def request(self, method, path, body):
        assert (method, path) == ("POST", "/chat/completions")
        self.requests.append(copy.deepcopy(body))
        return self.responses.pop(0)


def confirmed_purchase(record, query, kind="typo"):
    return {"intents": [{
        "intent": "buy", "brand_source": "explicit" if explicit_brand_in_text(record["brand"], query) else "catalog",
        "model_name": query, "catalog_model_id": record["model_id"],
        "filters": {"brand": record["brand"], "model": record["model"], "capacity": "256G", "condition": "小花"},
        "quantity": 1,
        "model_confirmation": {"source_text": query, "kind": kind,
                               "reason": "已对照原文与全部目录候选核验，纠正原词写法并保留机型代际和版本。"},
    }]}


def unresolved_purchase(query):
    return {"intents": [{"intent": "buy", "brand_source": "unresolved", "model_name": query}]}


def soft_lookup(catalog, query, records):
    result = catalog.lookup(query, limit=20)
    result.update(match_type="fuzzy", candidates=copy.deepcopy(records), total=len(records), truncated=False)
    return result


def execute(catalog, query, responses, lookup_result=None, source_text=None):
    endpoint = ScriptedModel(responses)
    lookup_calls = []

    def lookup(**arguments):
        lookup_calls.append(arguments)
        return copy.deepcopy(lookup_result) if lookup_result is not None else catalog.lookup(**arguments)

    recognizer = ControlledRecognizer(endpoint, "scripted-confirmation-model", mode="purchase", max_calls=len(responses))
    result = recognizer.recognize([{"text": source_text or "找一台" + query + "，256G，小花"}], {"merchant_id": "test-merchant"},
                                  {"lookup_phone_models": lookup})
    return result, endpoint, lookup_calls


def assert_submission_rejected(catalog, query, submission, lookup_result=None, source_text=None):
    fallback = unresolved_purchase(query)
    result, endpoint, lookup_calls = execute(catalog, query, [
        response("lookup_phone_models", {"query": query, "limit": 20}),
        response("finish", submission), response("finish", fallback),
    ], lookup_result, source_text)
    assert result == fallback
    assert len(endpoint.requests) == 3
    assert "error" in json.loads(endpoint.requests[2]["messages"][-1]["content"])
    assert lookup_calls == [{"query": query, "limit": 20, **({"brand": "苹果"} if query == "17p" else {})}]
    return endpoint


@pytest.mark.parametrize("query,model,kind,match_type", [
    ("iPhone17Pr", "iPhone 17 Pro", "typo", "partial"),
    ("iPhone17Por", "iPhone 17 Pro", "typo", "fuzzy"),
    ("ipone17pro", "iPhone 17 Pro", "typo", "fuzzy"),
    ("iPhone17ProMx", "iPhone 17 Pro Max", "typo", "fuzzy"),
    ("iPhone17ProMxa", "iPhone 17 Pro Max", "typo", "fuzzy"),
    ("华围Mate70", "华为 Mate 70", "homophone", "fuzzy"),
    ("荣曜Magic6", "荣耀 Magic 6", "homophone", "fuzzy"),
    ("萍果17Pro", "iPhone 17 Pro", "homophone", "fuzzy"),
    ("爱疯17Pro", "iPhone 17 Pro", "homophone", "fuzzy"),
])
def test_agent_can_submit_standard_model_after_one_soft_lookup(catalog, query, model, kind, match_type):
    candidate = record_for(catalog, model)
    evidence = catalog.lookup(query, limit=20)
    assert evidence["match_type"] == match_type
    assert evidence["truncated"] is False
    assert candidate["model_id"] in {record["model_id"] for record in evidence["candidates"]}
    submission = confirmed_purchase(candidate, query, kind)
    result, endpoint, lookup_calls = execute(catalog, query, [
        response("lookup_phone_models", {"query": query, "limit": 20}), response("finish", submission),
    ])
    assert result == submission
    assert len(endpoint.requests) == 2
    assert lookup_calls == [{"query": query, "limit": 20}]
    received = json.loads(endpoint.requests[1]["messages"][-1]["content"])["result"]
    assert received["query"] == query
    assert received["total"] == len(received["candidates"])


def test_partial_pr_confirmation_does_not_select_the_longer_pro_max(catalog):
    query = "iPhone17Pr"
    evidence = catalog.lookup(query, limit=20)
    assert {record["model"] for record in evidence["candidates"]} == {"iPhone 17 Pro", "iPhone 17 Pro Max"}
    wrong = confirmed_purchase(record_for(catalog, "iPhone 17 Pro Max"), query)
    assert_submission_rejected(catalog, query, wrong)


@pytest.mark.parametrize("query,model", [
    ("vivoX100", "vivo X100 Pro"),
    ("iPhone17Pro", "iPhone 17 Pro Max"),
    ("realme13Pro", "realme 13 Pro+"),
    ("iPhone17Pro+", "iPhone 17 Pro"),
    ("华围Mate70Pro", "华为 Mate 70"),
    ("三星GalaxyA32(4G)", "三星 Galaxy A32 (5G)"),
    ("三星GalaxyA32(5G)", "三星 Galaxy A32 (4G)"),
    ("Note15Pro4G", "红米 Note 15 Pro"),
    ("iPhone16Pr", "iPhone 17 Pro"),
])
def test_confirmation_cannot_add_or_drop_model_versions_or_numbers(catalog, query, model):
    candidate = record_for(catalog, model)
    evidence = soft_lookup(catalog, query, [candidate])
    assert_submission_rejected(catalog, query, confirmed_purchase(candidate, query), evidence)


@pytest.mark.parametrize("change", ["truncated", "missing_candidate", "wrong_total", "missing_total", "missing_truncated"])
def test_confirmation_requires_complete_soft_lookup(catalog, change):
    query = "iPhone17Pr"
    evidence = catalog.lookup(query, limit=20)
    if change == "truncated":
        evidence["truncated"] = True
    elif change == "missing_candidate":
        evidence["candidates"] = evidence["candidates"][:1]
    elif change == "wrong_total":
        evidence["total"] = 1
    else:
        evidence.pop(change.removeprefix("missing_"))
    submission = confirmed_purchase(record_for(catalog, "iPhone 17 Pro"), query)
    assert_submission_rejected(catalog, query, submission, evidence)


@pytest.mark.parametrize("change", ["id", "model", "brand"])
def test_confirmation_cannot_forge_catalog_identity(catalog, change):
    query = "iPhone17Pr"
    submission = confirmed_purchase(record_for(catalog, "iPhone 17 Pro"), query)
    intent = submission["intents"][0]
    if change == "id":
        intent["catalog_model_id"] = "not-returned-model-id"
    else:
        intent["filters"][change] = "iPhone 17 Pro Max" if change == "model" else "华为"
    assert_submission_rejected(catalog, query, submission)


@pytest.mark.parametrize("change", ["missing_confirmation", "missing_model_name", "source", "model_name", "kind", "reason"])
def test_soft_selection_requires_explicit_confirmation_of_original_query(catalog, change):
    query = "iPhone17Pr"
    submission = confirmed_purchase(record_for(catalog, "iPhone 17 Pro"), query)
    intent = submission["intents"][0]
    if change == "missing_confirmation":
        intent.pop("model_confirmation")
    elif change == "missing_model_name":
        intent.pop("model_name")
    elif change == "source":
        intent["model_confirmation"]["source_text"] = "iPhone17Pro"
    elif change == "model_name":
        intent["model_name"] = "iPhone17Pro"
    elif change == "kind":
        intent["model_confirmation"]["kind"] = "guess"
    else:
        intent["model_confirmation"]["reason"] = " "
    assert_submission_rejected(catalog, query, submission)


def test_confirmation_source_allows_format_normalization(catalog):
    query = "iPhone17 Pr"
    submission = confirmed_purchase(record_for(catalog, "iPhone 17 Pro"), query)
    submission["intents"][0]["model_name"] = "iPhone 17 Pr"
    submission["intents"][0]["model_confirmation"]["source_text"] = "ＩＰｈｏｎｅ１７　Ｐｒ"
    result, endpoint, lookup_calls = execute(catalog, query, [
        response("lookup_phone_models", {"query": query, "limit": 20}), response("finish", submission),
    ])
    assert result == submission
    assert len(endpoint.requests) == 2
    assert len(lookup_calls) == 1


def test_soft_lookup_must_be_received_before_confirmation(catalog):
    query = "iPhone17Pr"
    submission = confirmed_purchase(record_for(catalog, "iPhone 17 Pro"), query)
    combined = response("lookup_phone_models", {"query": query, "limit": 20}, "lookup")
    combined["choices"][0]["message"]["tool_calls"].extend(
        response("finish", submission, "finish-before-result")["choices"][0]["message"]["tool_calls"])
    result, endpoint, lookup_calls = execute(catalog, query, [combined, response("finish", submission)])
    assert result == submission
    assert len(endpoint.requests) == 2
    assert len(lookup_calls) == 1
    assert "error" in json.loads(endpoint.requests[1]["messages"][-1]["content"])


def test_corrected_query_is_still_rejected_when_not_in_original_message(catalog):
    query = "iPhone17Pr"
    submission = confirmed_purchase(record_for(catalog, "iPhone 17 Pro"), query)
    result, endpoint, lookup_calls = execute(catalog, query, [
        response("lookup_phone_models", {"query": "iPhone17Pro"}),
        response("lookup_phone_models", {"query": query, "limit": 20}), response("finish", submission),
    ])
    assert result == submission
    assert lookup_calls == [{"query": query, "limit": 20}]
    rejection = json.loads(endpoint.requests[1]["messages"][-1]["content"])
    assert "error" in rejection
    assert "validation_error" not in rejection


@pytest.mark.parametrize("query", ["13Pro", "13Pr"])
def test_confirmation_cannot_resolve_cross_brand_equal_evidence(catalog, query):
    candidates = [record_for(catalog, "iPhone 13 Pro"), record_for(catalog, "小米 13 Pro")]
    evidence = soft_lookup(catalog, query, candidates)
    if query == "13Pro":
        evidence["match_type"] = "alias"
    submission = confirmed_purchase(candidates[0], query)
    assert_submission_rejected(catalog, query, submission, evidence, source_text="求购" + query + "，苹果小米品牌未定")


def test_mixed_attributes_confirmation_uses_actual_catalog_color(catalog):
    query = "iQOO11赛道版"
    candidate = record_for(catalog, "vivo iQOO 11")
    assert "赛道版" in candidate["attributes"]["颜色"]
    evidence = catalog.lookup(query, limit=20)
    assert evidence["match_type"] == "fuzzy"
    submission = confirmed_purchase(candidate, query, "mixed_attributes")
    submission["intents"][0]["filters"]["color"] = "赛道版"
    result, endpoint, lookup_calls = execute(catalog, query, [
        response("lookup_phone_models", {"query": query, "limit": 20}), response("finish", submission),
    ])
    assert result == submission
    assert result["intents"][0]["brand_source"] == "catalog"
    assert result["intents"][0]["filters"]["brand"] == "vivo"
    assert len(endpoint.requests) == 2
    assert len(lookup_calls) == 1


@pytest.mark.parametrize("query", ["iQOO11红色", "iQOO11Pro赛道版"])
def test_mixed_attributes_cannot_strip_invented_color_or_model_suffix(catalog, query):
    candidate = record_for(catalog, "vivo iQOO 11")
    evidence = soft_lookup(catalog, query, [candidate])
    assert_submission_rejected(catalog, query, confirmed_purchase(candidate, query, "mixed_attributes"), evidence)


@pytest.mark.parametrize("query,model,match_type", [
    ("iPhone17Pro", "iPhone 17 Pro", "exact"),
    ("17pm", "iPhone 17 Pro Max", "alias"),
    ("X100Pro", "vivo X100 Pro", "alias"),
])
def test_exact_and_alias_selection_still_work_without_confirmation(catalog, query, model, match_type):
    assert catalog.lookup(query)["match_type"] == match_type
    submission = confirmed_purchase(record_for(catalog, model), query)
    submission["intents"][0].pop("model_confirmation")
    result, endpoint, lookup_calls = execute(catalog, query, [
        response("lookup_phone_models", {"query": query, "limit": 20}), response("finish", submission),
    ])
    assert result == submission
    assert len(endpoint.requests) == 2
    assert len(lookup_calls) == 1


@pytest.mark.parametrize("query,source_text,model,model_name,confirmation_source,kind", [
    ("17Pro", "萍果17Pro，512G有货报", "iPhone 17 Pro", "17Pro", "萍果17Pro", "homophone"),
    ("iQOO11赛道版", "找台iQOO11赛道版，原机", "vivo iQOO 11", "iQOO11", "iQOO11赛道版", "mixed_attributes"),
    ("Note15 Pr", "红米Note15 Pr（4G），256G谁有", "红米 Note 15 Pro（4G）", "红米Note15 Pr（4G）", "Note15 Pr", "typo"),
])
def test_complete_original_evidence_can_confirm_existing_candidates_without_requery(
        catalog, query, source_text, model, model_name, confirmation_source, kind):
    candidate = record_for(catalog, model)
    submission = confirmed_purchase(candidate, query, kind)
    intent = submission["intents"][0]
    intent["model_name"] = model_name
    intent["model_confirmation"]["source_text"] = confirmation_source
    intent["brand_source"] = "explicit" if explicit_brand_in_text(candidate["brand"], source_text) else "catalog"
    intent["filters"] = {"brand": candidate["brand"], "model": candidate["model"]}
    intent.pop("quantity")
    if kind == "mixed_attributes":
        intent.update(quantity=1, requirements={"original": True})
        intent["filters"]["color"] = "赛道版"
    else:
        intent["filters"]["capacity"] = "512G" if kind == "homophone" else "256G"
        intent["version"] = "Pro" if kind == "homophone" else "Pro 4G"
    result, endpoint, lookup_calls = execute(catalog, query, [
        response("lookup_phone_models", {"query": query, "limit": 20}), response("finish", submission),
    ], source_text=source_text)
    assert result == submission
    assert len(endpoint.requests) == 2
    assert lookup_calls == [{"query": query, "limit": 20, **({"brand": "苹果"} if query == "17Pro" else {})}]


@pytest.mark.parametrize("query,source_text,model,with_confirmation", [
    ("红米Note15 Pr", "红米Note15 Pr（5G）谁有，4G不要", "红米 Note 15 Pro", True),
    ("iPhone17Pro", "iPhone17Pro Max谁有", "iPhone 17 Pro", False),
    ("realme13Pro", "realme13Pro+谁有", "realme 13 Pro", False),
    ("红米Note15Pro", "红米Note15Pro（4G）谁有", "红米 Note 15 Pro", False),
    ("vivoX100", "vivoX100s谁有", "vivo X100", False),
    ("iPhone17", "iPhone17Plus谁有", "iPhone 17", False),
    ("17p", "17pm谁有", "iPhone 17 Pro", False),
    ("iPhone17", "iPhone17Pr谁有", "iPhone 17", False),
])
def test_query_cannot_drop_attached_original_version_even_with_unique_exact_evidence(
        catalog, query, source_text, model, with_confirmation):
    candidate = record_for(catalog, model)
    evidence = catalog.lookup(query, limit=20)
    assert candidate["model_id"] in {record["model_id"] for record in evidence["candidates"]}
    if not with_confirmation:
        assert evidence["match_type"] in {"exact", "alias"}
        assert evidence["total"] == 1
    submission = confirmed_purchase(candidate, query)
    if not with_confirmation:
        submission["intents"][0].pop("model_confirmation")
    endpoint = assert_submission_rejected(catalog, query, submission, source_text=source_text)
    rejection = json.loads(endpoint.requests[2]["messages"][-1]["content"])
    assert "版本限定" in rejection["validation_error"]


def test_finish_validation_feedback_allows_repair_without_another_lookup(catalog):
    query = "iPhone17Pr"
    corrected = confirmed_purchase(record_for(catalog, "iPhone 17 Pro"), query)
    invalid = copy.deepcopy(corrected)
    invalid["intents"][0]["catalog_model_id"] = "invented-id"
    result, endpoint, lookup_calls = execute(catalog, query, [
        response("lookup_phone_models", {"query": query, "limit": 20}),
        response("finish", invalid), response("finish", corrected),
    ])
    assert result == corrected
    assert lookup_calls == [{"query": query, "limit": 20}]
    rejection = json.loads(endpoint.requests[2]["messages"][-1]["content"])
    assert "candidate returned to this Agent" in rejection["validation_error"]


def test_detailed_purchase_feedback_does_not_change_trade_mode():
    final = {"intents": [{"intent": "chat"}]}
    endpoint = ScriptedModel([
        response("finish", {"intents": [{"intent": "unsupported"}]}), response("finish", final),
    ])
    recognizer = ControlledRecognizer(endpoint, "scripted-trade-model", mode="trade", max_calls=2)
    assert recognizer.recognize([{"text": "随便聊聊"}], {}) == final
    rejection = json.loads(endpoint.requests[1]["messages"][-1]["content"])
    assert "error" in rejection
    assert "validation_error" not in rejection

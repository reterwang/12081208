import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from middle_platform.config import Settings
from middle_platform.purchase_knowledge_sync import PurchaseKnowledgeSync, _parse_aliases, _reference_record, snapshot_model_hints
from middle_platform.server import start_purchase_knowledge_sync
from middle_platform.trade_knowledge import listing_references, search_trade_knowledge


def _sources(tmp_path):
    path = tmp_path / "sources.json"
    path.write_text(json.dumps({field: field for field in ("base_token", "strategy_table", "strategy_view",
                    "alias_token", "alias_sheet", "defects", "grading", "evidence")}), encoding="utf-8")
    return path


def _record(identifier, *, name="", version="V1.2", status=("已启用",)):
    return {"record_id": identifier, "策略ID": identifier, "策略名称": name or identifier,
            "版本号": version, "状态": list(status), "用户诉求档": [name], "决策动作": ["不推荐"],
            "来源条件": "用户原话命中条件"}


def _fake_runner(calls):
    def run(command, *, cwd, **_kwargs):
        calls.append(command)
        working = Path(cwd)
        if "+record-list" in command:
            table = command[command.index("--table-id") + 1]
            output = working / command[command.index("--output") + 1].removeprefix("./")
            if table == "strategy_table":
                records = [_record("synthetic-battery", name="电100"),
                           _record("synthetic-map", name="草稿", version="V0.1-draft")]
                scope = "view_filtered_records"
            elif table == "defects":
                records = [{"record_id": "term-1", "标准名称": "电池弹窗/非原装", "状态": ["已启用"],
                            "同义词/命中词": "弹电、移植电芯", "否定词/排除上下文": "正品电"}]
                scope = "all_records"
            elif table == "grading":
                records = [{"record_id": "grade-1", "定级规则ID": "synthetic-grade", "规则状态": ["当前有效"],
                            "执行状态": ["已自动执行"], "机况档": ["中"], "命中词": "压盖"}]
                scope = "all_records"
            else:
                records = [{"record_id": "terms-1", "口径ID": "synthetic-rule", "状态": ["当前有效"],
                            "适用范围": "结构化字段与原文冲突", "结构化字段与原文冲突规则": "维修事实保留"}]
                scope = "all_records"
            output.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in records),
                              encoding="utf-8")
            output.with_suffix(".manifest.json").write_text(json.dumps(
                {"records_count": len(records), "has_more": False, "rev": len(records),
                 "query_context": {"record_scope": scope}}, ensure_ascii=False), encoding="utf-8")
            return subprocess.CompletedProcess(command, 0, "{}", "")
        if "+csv-get" in command:
            output = working / command[command.index("--output-path") + 1].removeprefix("./")
            output.write_text(json.dumps({"actual_range": "A1:T4", "revision": 20, "row_count": 4,
                                          "annotated_csv": "[row=1] 属性维度,标准属性值,别名\n"
                                          "[row=2] 属性维度,标准属性值,别名\n"
                                          "[row=3] 机型,iPhone 17 Pro Max,\"[\"\"17PM\"\",\"\"17pm\"\"]\"\n"
                                          "[row=4] 版本,国行,\"[\"\"大陆版\"\"]\"\n"}), encoding="utf-8")
            return subprocess.CompletedProcess(command, 0, json.dumps({"ok": True, "data": {"complete": True}}), "")
        raise AssertionError(command)
    return run


def test_alias_map_preserves_ambiguity_and_exposes_matching_candidates():
    aliases = _parse_aliases("[row=1] 属性维度,标准属性值,别名\n"
                             "[row=3] 机型,iPhone 17 Pro Max,\"[\"\"17PM\"\"]\"\n"
                             "[row=4] 机型,iPhone 17 Pro,\"[\"\"17PM\"\"]\"\n")

    hints = snapshot_model_hints("找17PM白色", {"aliases": aliases})

    assert {hint["standard"] for hint in hints} == {"iPhone 17 Pro", "iPhone 17 Pro Max"}


def test_longer_alias_suppresses_unrelated_shorter_substring_hints():
    snapshot = {"aliases": [{"dimension": "机型", "term": "17 pro", "standard": "iPhone 17 Pro"},
                           {"dimension": "机型", "term": "小米17 promax", "standard": "小米 17 Pro Max"},
                           {"dimension": "机型", "term": "17 promax", "standard": "iPhone 17 Pro Max"}]}

    hints = snapshot_model_hints("小米17 Pro Max 512G", snapshot)

    assert {hint["standard"] for hint in hints} == {"小米 17 Pro Max"}


def test_split_generation_and_suffix_can_suggest_multiple_models_without_inventory_rules():
    snapshot = {"aliases": [{"dimension": "机型", "term": "28S", "standard": "Brand 28 Sport"},
                            {"dimension": "机型", "term": "28U", "standard": "Brand 28 Ultra"},
                            {"dimension": "版本", "term": "欧版", "standard": "欧洲版"}]}
    hints = snapshot_model_hints("收28，欧版\nU128/4600\nS256/2500", snapshot)
    assert {hint["standard"] for hint in hints} == {"Brand 28 Sport", "Brand 28 Ultra", "欧洲版"}


def test_grading_rows_without_hit_words_are_retrievable_without_pricing_or_audit_metadata():
    grading = _reference_record("商品定级规则", {"定级规则ID": "grade", "成色码值": "近新、未开封", "成色档": ["良"],
                                                "命中词": None, "否定/排除词": None, "审核人": "private", "价格系数": 2})
    snapshot = {"schema_version": 1, "reference": {"records": [grading]}, "content_digest": "test"}
    result = search_trade_knowledge({"query": "要未开封的"}, snapshot)
    assert result["knowledge_version"] == "test"
    assert "良" in result["results"][0]["answer"]
    assert "private" not in str(result) and "价格系数" not in str(result)


def test_sync_publishes_current_tables_and_extracts_reference_tables_once(tmp_path):
    calls = []
    sync = PurchaseKnowledgeSync(tmp_path, sources_file=_sources(tmp_path), runner=_fake_runner(calls), cli_path="fake")

    first = sync.sync_once()
    second = sync.sync_once()
    snapshot = json.loads((tmp_path / "purchase-agent-knowledge.json").read_text(encoding="utf-8"))

    assert first["updated"] is True
    assert first["active_strategy_count"] == 1
    assert first["alias_count"] == 4
    assert first["reference_count"] == 3
    assert second["updated"] is True
    assert first["content_digest"] == second["content_digest"]
    assert len(calls) == 7
    assert all("user" in call and ("+record-list" in call or "+csv-get" in call) for call in calls)
    assert snapshot["active_strategies"][0]["策略ID"] == "synthetic-battery"
    assert snapshot["reference"]["records"][0]["source"] == "瑕疵字典"


def test_partial_refresh_does_not_publish_mixed_tables(tmp_path):
    run = _fake_runner([])
    sync = PurchaseKnowledgeSync(tmp_path, sources_file=_sources(tmp_path), runner=run, cli_path="fake")
    assert sync.sync_once()["updated"]
    original = sync.snapshot_path.read_bytes()

    def incomplete(command, **kwargs):
        result = run(command, **kwargs)
        if "+csv-get" in command:
            result.stdout = json.dumps({"ok": True, "data": {"complete": False}})
        return result

    sync.runner = incomplete
    assert not sync.sync_once()["updated"]
    assert sync.snapshot_path.read_bytes() == original


def test_sync_failure_keeps_the_last_good_snapshot(tmp_path):
    path = tmp_path / "purchase-agent-knowledge.json"
    original = json.dumps({"schema_version": 1, "active_strategies": [{"策略ID": "saved"}],
                           "aliases": [], "reference": {"records": []}})
    path.write_text(original, encoding="utf-8")
    sync = PurchaseKnowledgeSync(tmp_path, sources_file=_sources(tmp_path), cli_path="fake",
                                 runner=lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError()))

    result = sync.sync_once()

    assert result["updated"] is False
    assert result["status"] == "last_good_snapshot_retained"
    assert path.read_text(encoding="utf-8") == original


def test_agent_knowledge_search_includes_strategy_and_one_time_references():
    snapshot = {"schema_version": 1,
                "active_strategies": [_record("synthetic-battery", name="电100")],
                "reference": {"records": [{"source": "瑕疵字典", "kind": "term", "key": "电池弹窗/非原装",
                                              "aliases": "移植电芯", "negative": "正品电", "answer": "维修事实"}]}}

    result = search_trade_knowledge({"query": "电100移植电芯", "limit": 8}, snapshot)

    assert {record["source"] for record in result["results"]} == {"AI求购推荐决策策略", "瑕疵字典"}
    assert any("synthetic-battery" in record["answer"] for record in result["results"])


def test_page_glossary_keeps_negative_context_and_contains_no_item_decisions():
    words = [_reference_record("商品定级规则", {"定级规则ID": "grade", "命中词": "换屏、组装屏",
                                             "否定/排除词": "未换屏", "机况档": "中"}),
             _reference_record("瑕疵字典", {"标准名称": "进水", "同义词/命中词": "泡水", "风险等级": "高"})]
    assert listing_references("未换屏，正常使用", words) == [{"词": "换屏", "排除语境": "未换屏", "参考": "机况档：中"}]
    assert listing_references("未激活", words) == []


def test_late_workbench_agent_starts_one_sync_only_when_background_enabled(tmp_path):
    service = SimpleNamespace(settings=Settings(data_dir=str(tmp_path), purchase_agent_enabled=True))
    application = SimpleNamespace(extensions={"trade_service": service})
    with patch("middle_platform.server.PurchaseKnowledgeSync") as sync:
        start_purchase_knowledge_sync(application)
        service.purchase_agent = object()
        service.settings = Settings(purchase_agent_enabled=True, background_enabled=False)
        start_purchase_knowledge_sync(application)
        service.settings = Settings(purchase_agent_enabled=True, purchase_knowledge_sync_enabled=False)
        start_purchase_knowledge_sync(application)
        sync.assert_not_called()
        service.settings = Settings.from_env({"TRADE_PURCHASE_AGENT_ENABLED": "true",
                                             "TRADE_PURCHASE_KNOWLEDGE_SYNC_INTERVAL_SECONDS": "120"})
        start_purchase_knowledge_sync(application)
        start_purchase_knowledge_sync(application)
        assert sync.call_args.kwargs["interval_seconds"] == 120
        sync.return_value.start.assert_called_once()

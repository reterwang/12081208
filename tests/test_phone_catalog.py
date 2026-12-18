"""Verify catalog lookup identity, ambiguity, provenance and bounded results."""
import hashlib
import json
import re
import zipfile
from pathlib import Path

import pytest

from middle_platform.phone_catalog import DEFAULT_CATALOG_PATH, MAX_RESULT_BYTES, PhoneCatalog
from deploy import build_phone_catalog


def make_record(brand, model, model_id, attributes=None):
    return {"brand_id": "brand-" + brand, "brand": brand, "series_id": "series-1", "series": "系列",
            "model_id": str(model_id), "model": model, "attributes": attributes or {}, "source_rows": [2, 3]}


@pytest.fixture
def catalog(tmp_path):
    records = [
        make_record("苹果", "iPhone 17 Pro Max", 1, {"容量": ["256G", "512G"], "小型号": ["A2639"]}),
        make_record("苹果", "iPhone 13 Pro", 2),
        make_record("小米", "小米 13 Pro", 3),
        make_record("realme", "realme 13 Pro", 4),
        make_record("vivo", "vivo X100 Pro", 5, {"容量": ["16G+512G"], "颜色": ["落日橙"]}),
        make_record("华为", "华为 Mate 60 Pro", 6, {"容量": ["12G+512G"], "购买渠道": ["国行"]}),
        make_record("realme", "realme GT Neo3 (80W)", 7),
        make_record("realme", "realme GT Neo3 (150W)", 8),
        make_record("vivo", "vivo X100s Pro", 9),
        make_record("索爱", "索爱 X100S Pro", 10),
    ]
    path = tmp_path / "catalog.json"
    path.write_text(json.dumps({"source": {"sheet": "0"}, "records": records}, ensure_ascii=False), encoding="utf-8")
    return PhoneCatalog.from_file(path)


def test_brand_omission_is_catalog_lookup_and_keeps_source_attributes(catalog):
    result = catalog.lookup("X100 Pro")
    assert result["match_type"] == "alias"
    assert result["total"] == 1
    candidate = result["candidates"][0]
    assert candidate["brand"] == "vivo"
    assert candidate["attributes"] == {"容量": ["16G+512G"], "颜色": ["落日橙"]}
    assert candidate["source_rows"] == [2, 3]
    assert isinstance(candidate["brand_id"], str)
    assert isinstance(candidate["model_id"], str)
    assert result["scope"] == "provided_catalog"
    assert result["catalog_sha256"] == catalog.sha256


@pytest.mark.parametrize("query", ["mate60pro", "Ｍａｔｅ６０Ｐｒｏ", "Mate 60 Pro", "华为mate60pro"])
def test_format_normalization_preserves_model_identity(catalog, query):
    result = catalog.lookup(query)
    assert result["total"] == 1
    assert result["candidates"][0]["model"] == "华为 Mate 60 Pro"


def test_apple_alias_requires_a_corresponding_catalog_model(catalog):
    assert catalog.lookup("17pm")["candidates"][0]["model"] == "iPhone 17 Pro Max"
    assert catalog.lookup("苹果17pm")["candidates"][0]["brand"] == "苹果"
    assert catalog.lookup("18pm")["match_type"] == "none"
    assert catalog.lookup("18pm")["candidates"] == []


def test_cross_brand_short_names_return_all_candidates(catalog):
    result = catalog.lookup("13 Pro")
    assert result["match_type"] == "alias"
    assert result["total"] == 3
    assert {record["brand"] for record in result["candidates"]} == {"苹果", "小米", "realme"}
    assert result["truncated"] is False
    result = catalog.lookup("X100s Pro")
    assert {record["brand"] for record in result["candidates"]} == {"vivo", "索爱"}


def test_exact_name_collision_does_not_hide_other_brand_alias():
    records = [make_record("品牌甲", "X100 Pro", 1), make_record("品牌乙", "品牌乙 X100 Pro", 2)]
    catalog = PhoneCatalog({"records": records}, "sha256")
    result = catalog.lookup("X100 Pro")
    assert result["match_type"] == "exact"
    assert result["total"] == 2
    assert {record["brand"] for record in result["candidates"]} == {"品牌甲", "品牌乙"}
    assert result["truncated"] is False


def test_iqoo_filter_uses_the_supplied_catalog_brand_hierarchy():
    records = [make_record("vivo", "vivo iQOO Neo 10 Pro", 1),
               make_record("vivo", "vivo X100 Pro", 2),
               make_record("realme", "realme Neo 10 Pro", 3)]
    catalog = PhoneCatalog({"records": records}, "sha256")
    result = catalog.lookup("iQOO Neo 10 Pro", brand="iQOO")
    assert result["match_type"] == "alias" and result["total"] == 1
    assert result["candidates"][0]["brand"] == "vivo"
    assert catalog.lookup("X100 Pro", brand="iQOO")["total"] == 0
    assert catalog.lookup("Neo 10 Pro", brand="iQOO")["candidates"][0]["model_id"] == "1"


def test_brand_filter_never_falls_back_to_another_brand(catalog):
    assert catalog.lookup("13 Pro", brand="小米")["candidates"][0]["brand"] == "小米"
    assert catalog.lookup("13 Pro", brand="brand-小米")["total"] == 1
    assert catalog.lookup("X100 Pro", brand="苹果")["total"] == 0
    assert catalog.lookup("X100 Pro", brand="not-a-brand")["total"] == 0
    assert catalog.lookup("13p", brand="iPhone")["candidates"][0]["brand"] == "苹果"
    assert catalog.lookup("13p", brand="Apple")["candidates"][0]["brand"] == "苹果"


def test_version_omission_preserves_multiple_actual_versions(catalog):
    result = catalog.lookup("GT Neo3")
    assert result["match_type"] == "partial"
    assert {record["model"] for record in result["candidates"]} == {
        "realme GT Neo3 (80W)", "realme GT Neo3 (150W)",
    }
    result = catalog.lookup("GT Neo3 150W")
    assert result["match_type"] == "alias"
    assert result["candidates"][0]["model"] == "realme GT Neo3 (150W)"


def test_small_model_code_is_an_alias_without_using_capacity_as_identity(catalog):
    assert catalog.lookup("A2639")["candidates"][0]["model"] == "iPhone 17 Pro Max"
    assert catalog.lookup("16G+512G")["total"] == 0


def test_fuzzy_typo_is_explicitly_marked_and_does_not_change_generation(catalog):
    result = catalog.lookup("X100 Pr")
    assert result["match_type"] in {"partial", "fuzzy"}
    result = catalog.lookup("X100 Por")
    assert result["match_type"] == "fuzzy"
    assert result["candidates"][0]["model"] == "vivo X100 Pro"
    assert catalog.lookup("X999 Por")["total"] == 0


def test_candidate_limit_and_json_byte_limit_preserve_valid_json(catalog):
    result = catalog.lookup("13 Pro", limit=1)
    assert result["total"] == 3
    assert len(result["candidates"]) == 1
    assert result["truncated"] is True
    records = [make_record("品牌", f"品牌 X100 {index}", index,
                           {"购买渠道": ["字" * 2000]}) for index in range(30)]
    large_catalog = PhoneCatalog({"records": records}, "sha256")
    result = large_catalog.lookup("X100", limit=1000)
    assert result["total"] == 30
    assert len(result["candidates"]) <= 20
    assert result["truncated"] is True
    serialized = json.dumps(result, ensure_ascii=False)
    assert len(serialized.encode("utf-8")) <= MAX_RESULT_BYTES
    assert json.loads(serialized)["candidates"] == result["candidates"]


def test_lookup_returns_independent_records(catalog):
    result = catalog.lookup("X100 Pro")
    result["candidates"][0]["attributes"]["容量"].append("invented")
    assert catalog.lookup("X100 Pro")["candidates"][0]["attributes"]["容量"] == ["16G+512G"]


def test_empty_and_invalid_input_is_bounded(catalog):
    assert catalog.lookup("")["total"] == 0
    assert catalog.lookup("  ")["total"] == 0
    with pytest.raises(ValueError):
        catalog.lookup("机型" * 201)
    with pytest.raises(ValueError):
        catalog.lookup("X100", limit="all")


def test_bundled_catalog_is_identifiably_synthetic_and_covers_sample_inventory():
    catalog = PhoneCatalog.from_file()
    assert catalog.source == {"kind": "synthetic", "purpose": "Local development and offline tests only"}
    assert len({record["model_id"] for record in catalog.records}) == len(catalog.records)
    assert all("source_rows" not in record and all(record[field].startswith("demo-")
               for field in ("brand_id", "series_id", "model_id")) for record in catalog.records)
    assert catalog.sha256 == hashlib.sha256(Path(DEFAULT_CATALOG_PATH).read_bytes()).hexdigest()
    assert {record["brand"] for record in catalog.lookup("13 Pro")["candidates"]} == {"苹果", "小米", "realme"}
    assert catalog.lookup("X100 Pro")["candidates"][0]["brand"] == "vivo"
    assert catalog.lookup("mate60pro")["candidates"][0]["brand"] == "华为"
    assert catalog.lookup("17pm")["candidates"][0]["model"] == "iPhone 17 Pro Max"
    assert catalog.lookup("iPhone 15 Pro")["total"] == 1
    for model in ("华为 Mate X6", "华为 Mate X6 典藏版"):
        match = catalog.lookup(model)
        assert match["match_type"] == "exact" and match["total"] == 1
        assert match["candidates"][0]["model"] == model


def test_import_dry_run_keeps_existing_files_and_cli_overrides_defaults(tmp_path, monkeypatch):
    output_path = tmp_path / "catalog.json"
    summary_path = tmp_path / "summary.json"
    output_path.write_text("existing catalog", encoding="utf-8")
    summary_path.write_text("existing summary", encoding="utf-8")
    calls = []

    def fake_import(input_path, sheet_name):
        calls.append((input_path, sheet_name))
        return {"records": []}, {"model_count": 0, "brand_count": 0, "source": {"row_count": 0}}

    monkeypatch.setattr(build_phone_catalog, "import_catalog", fake_import)
    arguments = ["--input-file", str(tmp_path / "source.xlsx"), "--sheet", "phones",
                 "--output-file", str(output_path), "--summary-file", str(summary_path)]
    with pytest.raises(FileExistsError):
        build_phone_catalog.main(arguments)
    assert calls == []
    assert build_phone_catalog.main(arguments + ["--dry-run"]) == 0
    assert calls == [(tmp_path / "source.xlsx", "phones")]
    assert output_path.read_text(encoding="utf-8") == "existing catalog"
    assert summary_path.read_text(encoding="utf-8") == "existing summary"


def test_tablet_export_keeps_all_rows_despite_incorrect_worksheet_dimensions(tmp_path):
    import openpyxl

    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "0"
    sheet.append(build_phone_catalog.REQUIRED_HEADERS)
    for size in ("128G", "256G"):
        sheet.append(["brand", "苹果", "series", "iPad", "device", "iPad 11", "容量", size])
    book.save(tmp_path / "source.xlsx")
    destination = tmp_path / "export.xlsx"
    with zipfile.ZipFile(tmp_path / "source.xlsx") as source, zipfile.ZipFile(destination, "w") as result:
        for name in source.namelist():
            content = source.read(name)
            if name == "xl/worksheets/sheet1.xml":
                content = re.sub(rb'<dimension ref="[^"]+"', b'<dimension ref="A1"', content)
            result.writestr(name, content)
    payload, summary = build_phone_catalog.import_catalog(destination, "0")
    assert summary["model_count"] == 1 and summary["source"]["row_count"] == 2
    assert payload["records"][0]["attributes"]["容量"] == ["128G", "256G"]


def test_category_ids_are_preserved_and_same_model_id_is_scoped_by_category(tmp_path):
    import openpyxl

    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "0"
    sheet.append(["一级类目ID", *build_phone_catalog.REQUIRED_HEADERS])
    sheet.append([101, "brand", "苹果", "series", "iPhone", "device", "iPhone", "容量", "256G"])
    sheet.append([119, "brand", "苹果", "series", "iPad", "device", "iPad", "容量", "256G"])
    source = tmp_path / "categorized.xlsx"
    book.save(source)

    payload, summary = build_phone_catalog.import_catalog(source, "0")

    assert summary["model_count"] == 2
    assert {record["category"] for record in payload["records"]} == {"phone", "tablet"}
    assert {record["category_id"] for record in payload["records"]} == {"101", "119"}


@pytest.mark.parametrize("category_id", [100, "unknown"])
def test_unknown_category_id_is_rejected(tmp_path, category_id):
    import openpyxl

    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "0"
    sheet.append(["一级类目ID", *build_phone_catalog.REQUIRED_HEADERS])
    sheet.append([category_id, "brand", "品牌", "series", "系列", "model", "型号", "", ""])
    source = tmp_path / "unknown-category.xlsx"
    book.save(source)

    with pytest.raises(ValueError, match="unknown category id"):
        build_phone_catalog.import_catalog(source, "0")


def test_same_model_with_conflicting_category_is_rejected(tmp_path):
    import openpyxl

    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "0"
    sheet.append(["一级类目ID", *build_phone_catalog.REQUIRED_HEADERS])
    for category_id in (101, 119):
        sheet.append([category_id, "brand", "品牌", "series", "系列", "model", "型号", "", ""])
    source = tmp_path / "conflicting-category.xlsx"
    book.save(source)

    with pytest.raises(ValueError, match="conflicting category"):
        build_phone_catalog.import_catalog(source, "0")


def test_tablet_catalog_loader_requires_explicit_tablet_category(tmp_path):
    from middle_platform.phone_catalog import PhoneCatalog

    base = tmp_path / "phone.json"
    tablet = tmp_path / "tablet.json"
    base.write_text(json.dumps({"records": []}), encoding="utf-8")
    tablet.write_text(json.dumps({"records": [{
        "brand_id": "1", "brand": "小米", "series_id": "s", "series": "平板",
        "model_id": "2", "model": "小米 平板6", "attributes": {},
    }]}), encoding="utf-8")

    with pytest.raises(ValueError, match="only tablet records"):
        PhoneCatalog.from_file(base, tablet_path=tablet)


def test_tablet_catalog_does_not_treat_unknown_network_as_a_match():
    from middle_platform.phone_catalog import PhoneCatalog

    catalog = PhoneCatalog({"records": [
        {"category": "tablet", "category_id": "119", "brand_id": "mi", "brand": "小米",
         "series_id": "pad", "series": "平板", "model_id": "unknown", "model": "小米 平板6",
         "attributes": {}},
        {"category": "tablet", "category_id": "119", "brand_id": "mi", "brand": "小米",
         "series_id": "pad", "series": "平板", "model_id": "wifi", "model": "小米 平板6 Wi-Fi",
         "attributes": {}},
    ]}, "offline")

    result = catalog.lookup("找小米平板6 Wi-Fi", category="tablet")

    assert result["total"] == 1
    assert result["candidates"][0]["model_id"] == "wifi"


def test_import_refuses_source_workbook_or_colliding_output_paths(tmp_path):
    source_path = tmp_path / "source.xlsx"
    shared_output_path = tmp_path / "catalog.json"
    source_path.write_bytes(b"source")
    with pytest.raises(ValueError, match="source workbook"):
        build_phone_catalog.main(["--input-file", str(source_path), "--output-file", str(source_path)])
    with pytest.raises(ValueError, match="must be different"):
        build_phone_catalog.main(["--input-file", str(source_path), "--output-file", str(shared_output_path),
                                  "--summary-file", str(shared_output_path)])
    assert source_path.read_bytes() == b"source"
    assert not shared_output_path.exists()

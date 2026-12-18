"""Import an authorized local phone-brand workbook into a read-only JSON catalog."""
from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path


USER_CONFIG = {
    "input_file": None,
    "sheet": "0",
    "output_file": "runtime/catalog/phone_catalog.json",
    "summary_file": "runtime/catalog/catalog_summary.json",
    "dry_run": False,
    "force": False,
}

WORKSPACE = Path(__file__).resolve().parents[1]
BUNDLED_CATALOG = WORKSPACE / "middle_platform/data/phone_catalog.json"

REQUIRED_HEADERS = (
    "品牌ID", "品牌名称", "系列ID", "系列名称", "型号ID", "型号名称", "属性名称", "属性值名称",
)
CATEGORY_HEADER = "一级类目ID"
CATEGORY_NAMES = {"101": "phone", "119": "tablet"}


def _text(value) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def resolve_path(value: str) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else WORKSPACE / path


def import_catalog(input_path: Path, sheet_name: str) -> tuple[dict, dict]:
    import openpyxl

    source_hash = hashlib.sha256(input_path.read_bytes()).hexdigest()
    workbook = openpyxl.load_workbook(input_path, read_only=True, data_only=True)
    try:
        if sheet_name not in workbook.sheetnames:
            raise ValueError(f"sheet {sheet_name!r} is not present")
        worksheet = workbook[sheet_name]
        worksheet.reset_dimensions()
        rows = worksheet.iter_rows(values_only=True)
        headers = [_text(value) for value in next(rows, ())]
        missing = set(REQUIRED_HEADERS) - set(headers)
        if missing:
            raise ValueError(f"missing workbook columns: {sorted(missing)}")
        positions = {name: headers.index(name) for name in REQUIRED_HEADERS}
        category_position = headers.index(CATEGORY_HEADER) if CATEGORY_HEADER in headers else None
        records_by_id = {}
        model_categories = {}
        attribute_rows = Counter()
        row_count = 0
        blank_attribute_rows = 0
        for row_number, row in enumerate(rows, start=2):
            if not any(value is not None and str(value).strip() for value in row):
                continue
            values = {name: _text(row[position]) if position < len(row) else ""
                      for name, position in positions.items()}
            category_id = _text(row[category_position]) if category_position is not None and category_position < len(row) else ""
            category = CATEGORY_NAMES.get(category_id) if category_id else ""
            if category_id and not category:
                raise ValueError(f"unknown category id {category_id!r} at source row {row_number}")
            model_identity_key = (values["品牌ID"], values["型号ID"], values["型号名称"])
            previous_category = model_categories.setdefault(model_identity_key, category)
            if previous_category != category:
                raise ValueError(f"conflicting category for model at source row {row_number}")
            if not all(values[name] for name in ("品牌ID", "品牌名称", "型号ID", "型号名称")):
                raise ValueError(f"missing phone identity at source row {row_number}")
            row_count += 1
            key = (category, values["品牌ID"], values["型号ID"])
            identity = {
                "brand_id": values["品牌ID"], "brand": values["品牌名称"],
                "series_id": values["系列ID"], "series": values["系列名称"],
                "model_id": values["型号ID"], "model": values["型号名称"],
            }
            if category_id:
                identity = {"category": category, "category_id": category_id, **identity}
            record = records_by_id.setdefault(key, {**identity, "attributes": {}, "source_rows": []})
            if any(record[field] != value for field, value in identity.items()):
                raise ValueError(f"conflicting phone identity at source row {row_number}")
            record["source_rows"].append(row_number)
            attribute = values["属性名称"]
            attribute_value = values["属性值名称"]
            if attribute:
                attribute_rows[attribute] += 1
                options = record["attributes"].setdefault(attribute, [])
                if attribute_value and attribute_value not in options:
                    options.append(attribute_value)
            else:
                blank_attribute_rows += 1
                if attribute_value:
                    raise ValueError(f"attribute value without attribute name at row {row_number}")
        records = list(records_by_id.values())
        source = {"file_name": input_path.name, "sha256": source_hash,
                  "sheet": sheet_name, "row_count": row_count}
        payload = {"schema_version": 1, "source": source, "records": records}
        brands = Counter(record["brand"] for record in records)
        category_models = Counter(record.get("category", "phone") for record in records)
        attribute_models = Counter(attribute for record in records for attribute in record["attributes"])
        examples = {}
        for record in records:
            if record["brand"] in {"苹果", "小米", "红米", "华为", "荣耀", "OPPO", "vivo", "三星", "一加", "realme"}:
                examples.setdefault(record["brand"], [])
                if len(examples[record["brand"]]) < 5:
                    examples[record["brand"]].append({
                        "model_id": record["model_id"], "model": record["model"],
                        "capacity_examples": record["attributes"].get("容量", [])[:5],
                    })
        summary = {
            "source": source, "model_count": len(records), "brand_count": len(brands),
            "brand_model_counts": dict(brands), "attribute_row_counts": dict(attribute_rows),
            "attribute_model_counts": dict(attribute_models), "blank_attribute_rows": blank_attribute_rows,
            "category_model_counts": dict(category_models),
            "examples": examples,
            "limitations": [
                "Coverage and uniqueness apply only to this supplied catalog.",
                "Attribute options are separate lists and do not prove every cross-product configuration exists.",
                "Source brand identities are preserved; sub-brands are not merged.",
                "No inventory availability, current pricing, or merchant condition is provided by this catalog.",
            ],
        }
        return payload, summary
    finally:
        workbook.close()


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-file", default=USER_CONFIG["input_file"], required=not USER_CONFIG["input_file"])
    parser.add_argument("--sheet", default=USER_CONFIG["sheet"])
    parser.add_argument("--output-file", default=USER_CONFIG["output_file"])
    parser.add_argument("--summary-file", default=USER_CONFIG["summary_file"])
    parser.add_argument("--dry-run", action=argparse.BooleanOptionalAction, default=USER_CONFIG["dry_run"])
    parser.add_argument("--force", action=argparse.BooleanOptionalAction, default=USER_CONFIG["force"])
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    input_path = resolve_path(args.input_file)
    output_path = resolve_path(args.output_file)
    summary_path = resolve_path(args.summary_file)
    destinations = {output_path.resolve(), summary_path.resolve()}
    if len(destinations) != 2:
        raise ValueError("catalog output and summary paths must be different")
    if input_path.resolve() in destinations:
        raise ValueError("output paths must not replace the source workbook")
    if BUNDLED_CATALOG.resolve() in destinations:
        raise ValueError("output paths must not replace the bundled synthetic catalog")
    if not args.dry_run and not args.force:
        for output in (output_path, summary_path):
            if output.exists():
                raise FileExistsError(f"output exists: {output}; use --force to replace")
    payload, summary = import_catalog(input_path, args.sheet)
    catalog_text = json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"
    summary["catalog_sha256"] = hashlib.sha256(catalog_text.encode("utf-8")).hexdigest()
    summary["catalog_file"] = str(output_path)
    if not args.dry_run:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(catalog_text, encoding="utf-8", newline="")
        summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="")
    print(json.dumps({"model_count": summary["model_count"], "brand_count": summary["brand_count"],
                      "category_model_counts": summary.get("category_model_counts", {}),
                      "source_rows": summary["source"]["row_count"], "dry_run": args.dry_run,
                      "catalog_file": str(output_path), "catalog_sha256": summary["catalog_sha256"]}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

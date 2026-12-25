"""Local, versioned snapshots of the purchase strategy and model aliases."""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from .phone_catalog import normalize_name


SOURCES_PATH = Path.home() / ".config" / "trade-workbench" / "purchase-knowledge-sources.json"
USER_CONFIG = {"data_dir": SOURCES_PATH.parent, "sources_file": SOURCES_PATH, "cli_path": "", "interval_seconds": 600}
REFERENCE_TABLES = {"defects": "瑕疵字典", "grading": "商品定级规则", "evidence": "取数与命中口径"}
REFERENCE_VERSION = 2
BEIJING = timezone(timedelta(hours=8))
SNAPSHOT_NAME = "purchase-agent-knowledge.json"
LOGGER = logging.getLogger(__name__)


def _json_lines(path: Path, manifest_path: Path) -> list[dict[str, Any]]:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    if manifest.get("has_more") is not False or not manifest.get("records_count"):
        raise ValueError("incomplete Feishu table snapshot")
    records = [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    if len(records) != manifest["records_count"]:
        raise ValueError("Feishu table row count does not match its manifest")
    if not all(isinstance(record, dict) and record.get("record_id") for record in records):
        raise ValueError("Feishu table contains an invalid record")
    return records


def _enabled(row: dict[str, Any], today: str) -> bool:
    status = row.get("状态")
    version = row.get("版本号")
    if not isinstance(status, list) or "已启用" not in status or not isinstance(version, str):
        return False
    if "draft" in version.casefold() or "待" in version:
        return False
    active_from = row.get("生效日期")
    active_until = row.get("截止日期")
    if active_from and active_from[:10] > today:
        return False
    return not active_until or active_until[:10] >= today


def _strategy_view(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    today = datetime.now(BEIJING).date().isoformat()
    if not all(isinstance(record.get("策略ID"), str) and isinstance(record.get("状态"), list)
               and isinstance(record.get("版本号"), str) for record in records):
        raise ValueError("Feishu strategy table is missing required fields")
    return [record for record in records if _enabled(record, today)]


def _parse_aliases(csv_text: str) -> list[dict[str, Any]]:
    aliases: dict[tuple[str, str, str], dict[str, Any]] = {}
    for line in csv_text.splitlines():
        match = re.match(r"^\[row=(\d+)\] (.*)$", line)
        if not match:
            continue
        row_number = int(match.group(1))
        columns = next(csv.reader([match.group(2)]))
        if row_number < 3 or len(columns) < 3:
            continue
        dimension, standard, raw_aliases = (value.strip() for value in columns[:3])
        if not dimension or not standard:
            continue
        if raw_aliases:
            parsed = json.loads(raw_aliases)
            if not isinstance(parsed, list) or any(not isinstance(value, str) for value in parsed):
                raise ValueError("invalid alias list in the Feishu model map")
        else:
            parsed = []
        for term in [standard, *parsed]:
            normalized = normalize_name(term)
            key = (dimension, normalized, normalize_name(standard))
            if normalized:
                aliases.setdefault(key, {"dimension": dimension, "term": term.strip(),
                                         "standard": standard, "row": row_number})
    if not aliases:
        raise ValueError("Feishu model map contains no usable aliases")
    return list(aliases.values())


def _reference_record(source: str, row: dict[str, Any]) -> dict[str, Any]:
    def terms(*fields):
        values = []
        for field in fields:
            value = row.get(field)
            if value:
                values.extend(value if isinstance(value, list) else [value])
        return "、".join(str(value) for value in values)

    if source == "瑕疵字典":
        kind, key = "term", terms("标准名称")
        aliases, negative = terms("同义词/命中词"), terms("否定词/排除上下文")
        fields = ("瑕疵分类", "风险等级", "默认风险展示名")
    elif source == "商品定级规则":
        kind, key = "grading", terms("定级规则ID")
        aliases = terms("定级类型", "成色码值", "命中词", "系列", "电池区间")
        negative = terms("否定/排除词")
        fields = ("定级类型", "系列", "成色码值", "成色档", "机况档", "综合等级", "电池区间")
    else:
        kind, key = "rule", terms("口径ID")
        aliases, negative = terms("适用范围", "事实标准含义"), terms("否定词作用窗口")
        fields = ("适用范围", "事实标准含义", "同义词处理", "否定词作用窗口", "文本标准化", "结构化字段与原文冲突规则", "缺失值处理")
    answer = "；".join(f"{field}：{terms(field)}" for field in fields if row.get(field))
    return {"source": source, "kind": kind, "key": key, "aliases": aliases, "negative": negative, "answer": answer}


def _active_reference(source: str, row: dict[str, Any]) -> bool:
    if source == "瑕疵字典":
        return ("已启用" in (row.get("状态") or []) and "颜色" not in (row.get("瑕疵分类") or [])
                and "溢价" not in (row.get("标准名称") or ""))
    if source == "商品定级规则":
        return (isinstance(row.get("规则状态"), list) and "当前有效" in row["规则状态"]
                and isinstance(row.get("执行状态"), list) and "已自动执行" in row["执行状态"])
    scope = str(row.get("适用范围") or "")
    return ("当前有效" in (row.get("状态") or []) and
            (scope.startswith("统一商品事实层") or scope in {"电池健康度取数", "匹配用文本构造", "否定词排除",
                                                         "结构化字段与原文冲突", "缺失值总则"}))


def _parse_alias_payload(payload: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    if payload.get("complete") is not True:
        raise ValueError("Feishu model map snapshot is incomplete")
    data = payload.get("data")
    if not isinstance(data, dict) or not isinstance(data.get("annotated_csv"), str):
        raise ValueError("Feishu model map payload is invalid")
    return _parse_aliases(data["annotated_csv"]), {
        "revision": data.get("revision"), "actual_range": data.get("actual_range"),
        "row_count": data.get("row_count"),
    }


class PurchaseKnowledgeSync:
    def __init__(self, data_dir: str | Path, *, cli_path: str = "", interval_seconds: int = USER_CONFIG["interval_seconds"],
                 sources_file: str | Path = SOURCES_PATH, stop_event=None,
                 runner: Callable[..., subprocess.CompletedProcess] = subprocess.run):
        if not isinstance(interval_seconds, int) or interval_seconds < 60:
            raise ValueError("purchase knowledge sync interval must be at least 60 seconds")
        self.data_dir = Path(data_dir)
        self.snapshot_path = self.data_dir / SNAPSHOT_NAME
        self.cli_path = cli_path
        self.sources_file = Path(sources_file)
        self.interval_seconds = interval_seconds
        self.runner = runner
        self._lock = threading.Lock()
        self._stop = stop_event or threading.Event()
        self._thread: threading.Thread | None = None
        self.last_error = ""

    def _command(self, args: list[str], working_dir: Path) -> str:
        cli = self.cli_path or shutil.which("lark-cli.ps1") or shutil.which("lark-cli")
        if not cli:
            application_data = os.environ.get("APPDATA")
            candidate = Path(application_data) / "npm" / "lark-cli.ps1" if application_data else None
            if candidate and candidate.is_file():
                cli = str(candidate)
        if not cli:
            raise FileNotFoundError("lark-cli is unavailable; configure TRADE_PURCHASE_KNOWLEDGE_CLI")
        if Path(cli).suffix.casefold() == ".cmd":
            powershell_script = Path(cli).with_suffix(".ps1")
            if powershell_script.is_file():
                cli = str(powershell_script)
        if Path(cli).suffix.casefold() == ".ps1":
            shell = shutil.which("pwsh") or shutil.which("powershell")
            if not shell:
                raise FileNotFoundError("PowerShell is unavailable for the Feishu CLI")
            command = [shell, "-NoProfile", "-NonInteractive", "-File", cli, *args]
        else:
            command = [cli, *args]
        environment = os.environ.copy()
        environment["LARKSUITE_CLI_NO_UPDATE_NOTIFIER"] = "1"
        environment["LARKSUITE_CLI_NO_SKILLS_NOTIFIER"] = "1"
        result = self.runner(command, cwd=working_dir, env=environment, capture_output=True,
                             text=True, encoding="utf-8", timeout=90, check=False,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if result.returncode:
            raise RuntimeError("Feishu snapshot read failed")
        return result.stdout

    def _stage_current_tables(self, staging: Path, sources: dict) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
        strategy_path = staging / "strategy.ndjson"
        command = ["base", "+record-list", "--as", "user", "--base-token", sources["base_token"],
                   "--table-id", sources["strategy_table"], "--view-id", sources["strategy_view"],
                   "--format", "ndjson", "--output", "./strategy.ndjson"]
        self._command(command, staging)
        strategy = _json_lines(strategy_path, staging / "strategy.manifest.json")
        aliases_path = staging / "aliases.json"
        receipt = self._command(["sheets", "+csv-get", "--as", "user", "--spreadsheet-token", sources["alias_token"],
                                 "--sheet-id", sources["alias_sheet"], "--output-path", "./aliases.json"], staging)
        acknowledgement = json.loads(receipt)
        if acknowledgement.get("ok") is not True or acknowledgement.get("data", {}).get("complete") is not True:
            raise ValueError("Feishu model map snapshot is incomplete")
        aliases, alias_meta = _parse_alias_payload({"complete": True,
                                                    "data": json.loads(aliases_path.read_text(encoding="utf-8-sig"))})
        return strategy, aliases, {"strategy": {"record_count": len(strategy),
                                                  "view_id": sources["strategy_view"],
                                                  "digest": hashlib.sha256(strategy_path.read_bytes()).hexdigest()},
                                   "model_aliases": {**alias_meta, "record_count": len(aliases)}}

    def _stage_reference(self, staging: Path, sources: dict) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        collected = []
        manifest = {}
        for source, label in REFERENCE_TABLES.items():
            output = staging / f"{source}.ndjson"
            self._command(["base", "+record-list", "--as", "user", "--base-token", sources["base_token"],
                           "--table-id", sources[source], "--format", "ndjson", "--output", f"./{source}.ndjson"], staging)
            rows = _json_lines(output, staging / f"{source}.manifest.json")
            selected = [row for row in rows if _active_reference(label, row)]
            if not selected:
                raise ValueError("Feishu reference table contains no usable entries")
            collected.extend(_reference_record(label, row) for row in selected)
            manifest[source] = {"record_count": len(rows), "selected_count": len(selected),
                                "digest": hashlib.sha256(output.read_bytes()).hexdigest()}
        return collected, manifest

    def sync_once(self) -> dict[str, Any]:
        if not self._lock.acquire(blocking=False):
            return {"updated": False, "status": "already_running"}
        try:
            sources = json.loads(self.sources_file.read_text(encoding="utf-8-sig"))
            fields = ("base_token", "strategy_table", "strategy_view", "alias_token", "alias_sheet", *REFERENCE_TABLES)
            if not isinstance(sources, dict) or not all(isinstance(sources.get(key), str) and
                    re.fullmatch(r"[a-zA-Z0-9_-]+", sources[key]) for key in fields):
                raise ValueError("invalid purchase knowledge sources")
            self.data_dir.mkdir(parents=True, exist_ok=True)
            previous = None
            local_path = self.snapshot_path if self.snapshot_path.is_file() else self.sources_file.parent / SNAPSHOT_NAME
            if local_path.is_file():
                try:
                    previous = json.loads(local_path.read_text(encoding="utf-8"))
                except ValueError:
                    previous = None
            with tempfile.TemporaryDirectory(prefix="purchase-knowledge-", dir=self.data_dir) as temporary:
                staging = Path(temporary)
                strategy, aliases, tables = self._stage_current_tables(staging, sources)
                active = _strategy_view(strategy)
                reference = previous.get("reference") if isinstance(previous, dict) else None
                if (not isinstance(reference, dict) or reference.get("version") != REFERENCE_VERSION
                        or not reference.get("records")):
                    records, reference_sources = self._stage_reference(staging, sources)
                    reference = {"version": REFERENCE_VERSION, "extracted_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                 "sources": reference_sources, "records": records}
                snapshot = {"schema_version": 1, "synced_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                            "tables": tables, "strategies": strategy, "active_strategies": active,
                            "aliases": aliases, "reference": reference}
                snapshot["content_digest"] = hashlib.sha256(json.dumps(
                    {"active_strategies": snapshot["active_strategies"], "aliases": aliases,
                     "reference": reference["records"]}, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
                temporary_snapshot = staging / "next.json"
                temporary_snapshot.write_text(json.dumps(snapshot, ensure_ascii=False, separators=(",", ":")),
                                              encoding="utf-8")
                with temporary_snapshot.open("rb+") as file_handle:
                    os.fsync(file_handle.fileno())
                os.replace(temporary_snapshot, self.snapshot_path)
            self.last_error = ""
            return {"updated": True, "strategy_count": len(strategy),
                    "active_strategy_count": len(snapshot["active_strategies"]), "alias_count": len(aliases),
                    "reference_count": len(reference["records"]), "content_digest": snapshot["content_digest"]}
        except (OSError, RuntimeError, subprocess.SubprocessError, TypeError, ValueError, AttributeError, csv.Error) as error:
            self.last_error = type(error).__name__
            LOGGER.warning("purchase knowledge sync failed; retaining the last good snapshot (%s)", self.last_error)
            return {"updated": False, "status": "last_good_snapshot_retained", "error": self.last_error}
        finally:
            self._lock.release()

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return

        def refresh():
            while not self._stop.is_set():
                self.sync_once()
                if self._stop.wait(self.interval_seconds):
                    return

        self._thread = threading.Thread(target=refresh, name="purchase-knowledge-sync", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()


def snapshot_model_hints(text: str, snapshot: dict[str, Any] | None, *, limit: int = 16) -> list[dict[str, str]]:
    if not isinstance(text, str) or not snapshot or not isinstance(snapshot.get("aliases"), list):
        return []
    normalized_text = normalize_name(text)
    if not normalized_text:
        return []
    fragments = set(re.findall(r"[a-z]+|\d+", normalize_name(text)))
    candidates = []
    for record in snapshot["aliases"]:
        term = record.get("term", "")
        normalized_term = normalize_name(term)
        dimension = record.get("dimension", "")
        if dimension not in {"机型", "版本"} or len(normalized_term) < 2:
            continue
        candidate = {"type": dimension, "heard": term, "standard": record.get("standard", "")}
        if normalized_term in normalized_text and not normalized_term.isdecimal():
            candidates.append((len(normalized_term), normalized_text.index(normalized_term), candidate))
        elif dimension == "机型" and re.fullmatch(r"\d+[a-z]+", normalized_term):
            parts = re.findall(r"[a-z]+|\d+", normalized_term)
            if all(part in fragments for part in parts):
                candidates.append((0, normalized_text.index(parts[0]), {**candidate, "match": "分散片段，待核实"}))
    candidates.sort(key=lambda item: (-item[0], item[1], item[2]["standard"], item[2]["heard"]))
    result = []
    seen = set()
    for score, start, candidate in candidates:
        if any(other_score > score and other_candidate["type"] == candidate["type"] and other_start <= start
               and other_start + other_score >= start + score
               for other_score, other_start, other_candidate in candidates):
            continue
        key = (candidate["type"], normalize_name(candidate["heard"]), candidate["standard"])
        if key in seen:
            continue
        seen.add(key)
        result.append(candidate)
        if len(result) == limit:
            break
    return result


def main():
    parser = argparse.ArgumentParser(description="Read the configured Feishu sources into a local snapshot once.")
    parser.add_argument("--data-dir", type=Path, default=USER_CONFIG["data_dir"])
    parser.add_argument("--sources-file", type=Path, default=USER_CONFIG["sources_file"])
    parser.add_argument("--cli-path", default=USER_CONFIG["cli_path"])
    options = parser.parse_args()
    result = PurchaseKnowledgeSync(options.data_dir, cli_path=options.cli_path, sources_file=options.sources_file).sync_once()
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["updated"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

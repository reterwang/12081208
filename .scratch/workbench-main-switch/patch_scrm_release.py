"""Apply only the reviewed local test-quote delta to an existing SCRM release."""

from __future__ import annotations

import argparse
import ast
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile


USER_CONFIG = {
    "source_file": str(Path(__file__).resolve().parents[2] / "integrations" / "scrm106" / "wecom_customer_service_demo.py"),
    "target_file": "",
    "expected_sha256": "",
    "backup_dir": "",
    "apply": False,
}
NEW_FUNCTIONS = ("trade_inbox_local_test_quote", "validate_trade_inbox_local_options", "trade_inbox_local_quote_authorized")
REPLACED_FUNCTIONS = ("validate_trade_inbox_local_instance", "wecom_test_quote_executor")
IMPORT_BEFORE = '''from scrm_wecom_test_quote import (ENABLED as WECOM_TEST_QUOTE_ENABLED, PATH as WECOM_TEST_QUOTE_PATH,
                                   WeComQuoteSession, WeComTestQuoteExecutor, vendor_command as wecom_test_quote_command)
'''
IMPORT_AFTER = '''from scrm_wecom_test_quote import (ENABLED as WECOM_TEST_QUOTE_ENABLED, GROUP as WECOM_TEST_QUOTE_GROUP,
                                   KEY_FILE as WECOM_TEST_QUOTE_KEY_FILE, PATH as WECOM_TEST_QUOTE_PATH,
                                   INSPECT_PATH as WECOM_TEST_QUOTE_INSPECT_PATH,
                                   VENDOR_ENDPOINT as WECOM_TEST_QUOTE_ENDPOINT,
                                   WeComQuoteSession, WeComTestQuoteExecutor, vendor_command as wecom_test_quote_command)
'''
POST_BEFORE = '''        if trade_inbox_local_read_only() and (
            self.path != "/wecom" or not self.trade_inbox_local_origin() or self.headers.get_all("Origin")
            or self.headers.get_all("Referer") or any(name.lower().startswith("sec-fetch-") for name in self.headers)
        ):
            self.write_json({"error": "local_inbox_read_only"}, status=403)
            return
'''
POST_AFTER = '''        local_quote = trade_inbox_local_test_quote() and self.path in {WECOM_TEST_QUOTE_PATH, WECOM_TEST_QUOTE_INSPECT_PATH}
        if trade_inbox_local_read_only() and (
            (self.path != "/wecom" and not local_quote) or not self.trade_inbox_local_origin() or self.headers.get_all("Origin")
            or self.headers.get_all("Referer") or any(name.lower().startswith("sec-fetch-") for name in self.headers)
        ):
            self.write_json({"error": "local_inbox_read_only"}, status=403)
            return

        if local_quote and (len(self.headers.get_all("Authorization", [])) != 1
                            or len(self.headers.get_all("Content-Length", [])) != 1
                            or self.headers.get_all("Transfer-Encoding")):
            self.write_json({"error": "invalid_wecom_test_quote_headers"}, status=403)
            return
'''
ROUTES_BEFORE = '''            if path not in {"/wecom", "/v1/channel/send", "/v1/channel/inspect", WECOM_TEST_QUOTE_PATH,
'''
ROUTES_AFTER = '''            if path not in {"/wecom", "/v1/channel/send", "/v1/channel/inspect", WECOM_TEST_QUOTE_PATH, WECOM_TEST_QUOTE_INSPECT_PATH,
'''
QUOTE_GATE_BEFORE = '''        if path == WECOM_TEST_QUOTE_PATH:
'''
QUOTE_GATE_AFTER = '''        if path in {WECOM_TEST_QUOTE_PATH, WECOM_TEST_QUOTE_INSPECT_PATH}:
'''
DISPATCH_BEFORE = '''                self.write_json(executor.send(payload, authorization))
'''
DISPATCH_AFTER = '''                self.write_json(executor.inspect(payload, authorization) if path == WECOM_TEST_QUOTE_INSPECT_PATH
                                else executor.send(payload, authorization))
'''
OPTIONS_BEFORE = '''    if os.environ.get("SCRM_TRADE_INBOX_LOCAL_READ_ONLY") not in (None, "0", "1"):
        raise SystemExit("本机只读收件箱启动参数无效")
'''
OPTIONS_AFTER = '''    try:
        validate_trade_inbox_local_options()
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
'''
EXACT_CHANGES = ((IMPORT_BEFORE, IMPORT_AFTER), (POST_BEFORE, POST_AFTER), (ROUTES_BEFORE, ROUTES_AFTER),
                 (QUOTE_GATE_BEFORE, QUOTE_GATE_AFTER), (DISPATCH_BEFORE, DISPATCH_AFTER),
                 (OPTIONS_BEFORE, OPTIONS_AFTER))


def digest(content):
    return hashlib.sha256(content).hexdigest()


def normalized(content):
    return content.decode("utf-8").replace("\r\n", "\n")


def function_ranges(text):
    tree = ast.parse(text)
    lines = text.splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    result = {}
    for statement in tree.body:
        if isinstance(statement, ast.FunctionDef):
            if statement.name in result or statement.decorator_list:
                raise ValueError("duplicate or decorated module function is outside the reviewed release")
            result[statement.name] = (offsets[statement.lineno - 1], offsets[statement.end_lineno])
    return result


def reconstruct(source, target):
    source_ranges, target_ranges = function_ranges(source), function_ranges(target)
    if any(name in target_ranges for name in NEW_FUNCTIONS):
        raise ValueError("the release already contains a new quote function")
    required = (*NEW_FUNCTIONS, *REPLACED_FUNCTIONS, "trade_inbox_local_db", "trade_inbox_connected_client")
    if any(name not in source_ranges for name in required) or any(name not in target_ranges for name in required[3:]):
        raise ValueError("reviewed source or release function anchors are missing")
    edits = []
    for name in REPLACED_FUNCTIONS:
        start, end = source_ranges[name]
        edits.append((*target_ranges[name], source[start:end]))
    for names, anchor in ((NEW_FUNCTIONS[:2], "trade_inbox_local_db"),
                          (NEW_FUNCTIONS[2:], "trade_inbox_connected_client")):
        block = "".join(source[slice(*source_ranges[name])] + "\n\n" for name in names)
        if source[source_ranges[names[0]][0]:source_ranges[anchor][0]] != block:
            raise ValueError("new functions have unreviewed intervening source changes")
        location = target_ranges[anchor][0]
        edits.append((location, location, block))
    result = target
    for start, end, replacement in sorted(edits, reverse=True):
        result = result[:start] + replacement + result[end:]
    for before, after in EXACT_CHANGES:
        if result.count(before) != 1 or source.count(after) != 1:
            raise ValueError("a reviewed exact quote import, POST gate or startup fragment changed")
        result = result.replace(before, after, 1)
    if result != source:
        raise ValueError("unreviewed changes remain outside the six functions and approved exact fragments")
    ast.parse(result)
    return result.encode("utf-8")


def patch_release(source_file, target_file, expected_sha256, backup_dir="", *, apply=False):
    paths = tuple(Path(value) for value in (source_file, target_file))
    if any(not path.is_absolute() or not path.is_file() or path.is_symlink() for path in paths):
        raise ValueError("source and target must be absolute existing regular files without symlinks")
    source, target = (path.resolve(strict=True) for path in paths)
    if source.samefile(target):
        raise ValueError("source and release must be separate files")
    if not isinstance(expected_sha256, str) or not re.fullmatch("[0-9a-fA-F]{64}", expected_sha256):
        raise ValueError("a complete expected target SHA256 is required")
    original = target.read_bytes()
    if digest(original) != expected_sha256.lower():
        raise ValueError("target SHA256 differs from the reviewed release; no writes performed")
    source_bytes = source.read_bytes()
    updated = reconstruct(normalized(source_bytes), normalized(original))
    output = None
    if backup_dir:
        output = Path(backup_dir)
        if not output.is_absolute() or output.is_symlink() or output.exists() and not output.is_dir():
            raise ValueError("backup_dir must be an absolute directory without a symlink")
        output = output.resolve()
    if apply and output is None:
        raise ValueError("apply requires an explicitly specified absolute backup_dir")
    report = {"mode": "apply" if apply else "dry-run", "before_sha256": digest(original),
              "source_sha256": digest(source_bytes), "after_sha256": digest(updated),
              "before_bytes": len(original), "after_bytes": len(updated), "new_functions": len(NEW_FUNCTIONS),
              "replaced_functions": len(REPLACED_FUNCTIONS), "exact_fragments": len(EXACT_CHANGES),
              "audited_changed_functions": 6, "backup_file": None}
    if not apply:
        return report
    if source.read_bytes() != source_bytes or target.read_bytes() != original:
        raise ValueError("source or release changed after preflight")
    output.mkdir(parents=True, mode=0o700, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    backup = output / (target.name + "." + stamp + "." + digest(original)[:12] + ".bak")
    with backup.open("xb") as stream:
        stream.write(original)
        stream.flush()
        os.fsync(stream.fileno())
    if backup.read_bytes() != original:
        raise ValueError("release backup verification failed")
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, prefix=".quote-delta-", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(updated)
            stream.flush()
            os.fsync(stream.fileno())
        if source.read_bytes() != source_bytes or target.read_bytes() != original:
            raise ValueError("source or release changed before replacement")
        os.replace(temporary, target)
        if target.read_bytes() != updated:
            raise ValueError("updated release verification failed; retain the backup for reconciliation")
    finally:
        if temporary is not None and temporary.exists() and temporary.resolve().parent == target.parent:
            temporary.unlink()
    report["backup_file"] = str(backup)
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source_file", "target_file", "expected_sha256", "backup_dir"):
        parser.add_argument("--" + name.replace("_", "-"), default=USER_CONFIG[name])
    parser.add_argument("--apply", action="store_true", default=USER_CONFIG["apply"])
    options = parser.parse_args(argv)
    try:
        report = patch_release(options.source_file, options.target_file, options.expected_sha256,
                               options.backup_dir, apply=options.apply)
    except (OSError, ValueError, SyntaxError) as error:
        parser.error(str(error))
    print(json.dumps(report, ensure_ascii=True, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""Safe image evidence rendering and opt-in connected Orca acceptance."""

import copy
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import socket
import subprocess
from threading import Thread

import pytest
from werkzeug.serving import make_server

from tests.test_workbench_connectivity_seller_intake import PASSWORD
from tests.test_workbench_notifications_ui import snapshot, ui_script


REFERENCE = "sha256:" + "a" * 64
IMAGE_TEXT = '求购 iPhone 15 Pro 256G 数量2台 <script>untrusted()</script>'
EVIDENCE = {"status": "recognized", "reasons": [], "images": [
    {"event_id": "event-images", "message_id": "native-images", "image_index": index,
     "image_count": 2, "reference": REFERENCE, "mime_type": "image/png", "status": "readable",
     "text": IMAGE_TEXT if index == 0 else "第二张补充图片，不新增商品条件",
     "model": "synthetic-image-model", "extraction_call_index": 1}
    for index in range(2)], "calls": [
        {"model": "synthetic-image-model", "call_index": 1, "finish_reason": "tool_calls",
         "usage": {"prompt_tokens": 20, "completion_tokens": 10, "total_tokens": 30}},
        {"model": "synthetic-image-model", "call_index": 2, "finish_reason": "stop"}]}


def image_batch(evidence=None, *, text=""):
    evidence = copy.deepcopy(EVIDENCE if evidence is None else evidence)
    return {"id": "batch-images", "state": "processed" if evidence["status"] == "recognized" else "blocked",
            "group_id": "R:images", "updated_at": 1796428800, "filters": {}, "source_batches": [
                {"batch_id": "batch-images", "original_recognition": {"image_evidence": evidence},
                 "effective_recognition": {"intents": []}, "events": [
                     {"event_id": "event-images", "message_id": "native-images", "sender_id": "buyer-images",
                      "group_id": "R:images", "occurred_at": 1796428800,
                      "content": {"text": text, "media": [{"type": "image", "reference": REFERENCE,
                                                           "mime_type": "image/png"} for _ in range(2)]}}]}]}


BATCH_READER = r"""
responder = async path => path === '/api/matters/batch/batch-images'
  ? {ok: true, json: async () => initial.batches[0]} : null;
"""


def test_image_batch_preserves_each_source_and_separates_extraction_from_original_text():
    batch = image_batch()
    ui_script(snapshot(batches=[batch]), BATCH_READER + r"""
await click('matter', {kind: 'batch', id: 'batch-images'});
for (const value of ['逐图识别依据', '提取依据已核对', '图片 1 / 2', '图片 2 / 2', 'event-images',
 'native-images', 'image/png', 'sha256:' + 'a'.repeat(64), '原消息没有人工文字', '图片提取：求购',
 '第二张补充图片', 'synthetic-image-model', '第 1 次调用提取', '调用 2', '结束 stop',
 '令牌 20 / 10 / 30', '提取不代表平台库存、商品链接或外发资格已核实', '当前有效处理']) {
 assert.ok(drawer.innerHTML.includes(value), value);
}
assert.equal((drawer.innerHTML.match(/data-image-source/g) || []).length, 2);
assert.match(drawer.innerHTML, /&lt;script&gt;untrusted\(\)&lt;\/script&gt;/);
assert.doesNotMatch(drawer.innerHTML, /<script>|<img|data:image\//);
await click('trace');
assert.match(drawer.innerHTML, /逐图识别依据/);
assert.ok(journal.every(([, method]) => method === 'GET'));
""")


def test_image_issue_keeps_review_reasons_and_partial_material_visible_without_execution():
    evidence = copy.deepcopy(EVIDENCE)
    evidence.update(status="needs_review", reasons=["image_unreadable_or_conflicting", "unknown-private-reason"])
    evidence["images"][1].update(status="conflict", text="规格与第一张存在冲突")
    batch = image_batch(evidence, text='人工原话：请核对 <b>型号</b>')
    issue = {"id": "issue-images", "kind": "batch", "subject_id": "batch-images", "state": "open",
             "_version": 1, "reason": "image_evidence_needs_review"}
    ui_script(snapshot(batches=[batch], issues=[issue]), BATCH_READER + r"""
const batchReader = responder;
responder = async path => path === '/api/matters/issue/issue-images'
  ? {ok: true, json: async () => initial.issues[0]} : batchReader(path);
assert.match(page.innerHTML, /核对图片识别依据/);
await click('matter', {kind: 'issue', id: 'issue-images'});
for (const value of ['图片待核对', '图片不可辨认或图文存在冲突', '图片依据待核对', '存在冲突',
 '规格与第一张存在冲突', '人工原话：请核对 &lt;b&gt;型号&lt;/b&gt;', '图片提取：求购']) {
 assert.ok(drawer.innerHTML.includes(value), value);
}
assert.doesNotMatch(drawer.innerHTML, /提取依据已核对|unknown-private-reason|<b>型号/);
assert.ok(journal.every(([, method]) => method === 'GET'));
""", initial_hash="#pending")


def test_image_source_displays_only_supported_fingerprints_and_safe_ordinals():
    evidence = copy.deepcopy(EVIDENCE)
    evidence["images"][0].update(image_index='<img src=x onerror="unexpected()">', image_count="<script>bad()</script>",
                                  reference="data:image/png;base64,PRIVATE_IMAGE_BYTES", mime_type="C:\\private\\media.png")
    evidence["images"][1].update(reference="C:\\private\\source.png", mime_type="image/svg+xml")
    evidence["private_path"] = "C:\\private\\model-return.json"
    evidence["raw_response"] = {"content": "PRIVATE_MODEL_REPLY"}
    batch = image_batch(evidence)
    batch["source_batches"][0]["events"][0]["content"]["media"][0].update(
        reference="data:image/png;base64,PRIVATE_IMAGE_BYTES", mime_type="C:\\private\\media.png")
    ui_script(snapshot(batches=[batch]), BATCH_READER + r"""
await click('matter', {kind: 'batch', id: 'batch-images'});
assert.match(drawer.innerHTML, /指纹待核/);
assert.match(drawer.innerHTML, /格式待核/);
assert.doesNotMatch(drawer.innerHTML, /<img|<script>|PRIVATE_IMAGE_BYTES|PRIVATE_MODEL_REPLY|private\\|image\/svg/);
await click('trace');
assert.doesNotMatch(drawer.innerHTML, /<img|<script>|PRIVATE_IMAGE_BYTES|PRIVATE_MODEL_REPLY|private\\|image\/svg/);
assert.ok(journal.every(([, method]) => method === 'GET'));
""")


def test_text_only_batch_keeps_its_existing_recognition_without_an_image_claim():
    batch = image_batch()
    source = batch["source_batches"][0]
    source["original_recognition"] = {"intents": [{"intent": "unknown", "reason": "仅有文字"}]}
    source["events"][0]["content"] = {"text": "人工文字原文"}
    ui_script(snapshot(batches=[batch]), BATCH_READER + r"""
await click('record-detail', {kind: 'batch', id: 'batch-images'});
assert.match(drawer.innerHTML, /人工文字原文/);
assert.match(drawer.innerHTML, /仅有文字/);
assert.doesNotMatch(drawer.innerHTML, /data-image-evidence|原图 1|提取依据已核对/);
assert.ok(journal.every(([, method]) => method === 'GET'));
""")


@pytest.mark.parametrize("observation,historical,configured,expected,absent", [
    (None, None, False, ["媒体根未配置", "图片读取组件缺项", "视觉模型未显式配置", "视觉适配器缺项",
                        "尚无读取及视觉执行记录"], ["取得完整逐图提取"]),
    (None, None, True, ["视觉模型已显式配置", "视觉适配器已载入，能力待验收", "尚无读取及视觉执行记录"],
     ["取得完整逐图提取"]),
    (EVIDENCE, None, True, ["取得完整逐图提取", "synthetic-image-model", "调用 1", "结束 tool_calls"], []),
    (None, {"batch_id": "historical-image-batch", "status": "needs_review", "recorded_at": 1796428800,
            "reasons": ["image_vision_not_configured"], "calls": EVIDENCE["calls"]}, True,
     ["尚无读取及视觉执行记录", "historical-image-batch", "历史记录不证明当前进程能力", "图片依据待核对",
      "未显式配置视觉模型", "synthetic-image-model"], ["本进程图片观测：取得完整逐图提取"]),
])
def test_settings_distinguish_configuration_current_observation_and_persisted_history(
        observation, historical, configured, expected, absent):
    images = {"media_root_configured": configured, "resolver_loaded": configured,
              "vision_model_configured": configured, "vision_adapter_loaded": configured,
              "accepted_image_batches": 2, "live": "not_verified", "current_process_observation": observation,
              "latest_persisted": historical, "private_path": "C:\\private\\vision-key"}
    checks = "\n".join(f"assert.ok(page.innerHTML.includes({json.dumps(value, ensure_ascii=False)}));"
                       for value in expected)
    checks += "\n" + "\n".join(f"assert.ok(!page.innerHTML.includes({json.dumps(value, ensure_ascii=False)}));"
                                  for value in absent)
    ui_script(snapshot(readiness={"vision_model": "configured-name-only", "runtime": {"mode": "full",
        "source": "synthetic", "images": images}}), checks + r"""
assert.match(page.innerHTML, /视觉名称和文本兼容回退不证明视觉能力/);
assert.match(page.innerHTML, /正式原图来源、视觉提供方及数据外发权限尚未独立验收/);
assert.doesNotMatch(page.innerHTML, /private\\vision-key|视觉已就绪|真实识图已验收/);
assert.ok(journal.every(([, method]) => method === 'GET'));
""", initial_hash="#settings")


def exercise_images_browser(case, success_batches, review_batches, *, source_failure_id=None):
    assert os.environ.get("ORCA_CONNECTIVITY_IMAGES_BROWSER") == "1"
    coordinator = Path(__file__).resolve().parents[2] / "workbench-connectivity-sol"
    worktree = os.environ.get("ORCA_BROWSER_WORKTREE", f"path:{coordinator}")
    assert worktree.startswith("path:") and Path(worktree[5:]).resolve() == coordinator.resolve()
    assert success_batches and review_batches
    journal, requests = [], []
    before_actions = copy.deepcopy(case.case.store.actions())

    def application(environ, start_response):
        requests.append((environ["REQUEST_METHOD"], environ["PATH_INFO"]))
        return case.frontend_app(environ, start_response)

    def local_bind_address(host, port, family, socket_type, protocol, flags=0):
        assert (host, port, family, socket_type, protocol, flags) == (
            "127.0.0.1", 0, socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, 0)
        return [(family, socket_type, protocol, "", (host, port))]

    with case.patch.context() as bind_patch:
        bind_patch.setattr(socket, "getaddrinfo", local_bind_address)
        server = make_server("127.0.0.1", 0, application, threaded=True)
    assert server.server_port not in {19483, 19484, 18082, 18079}
    thread = Thread(target=lambda: server.serve_forever(poll_interval=0.02), daemon=True)
    thread.start()
    page = None
    environment = {key: value for key, value in os.environ.items() if key not in {"ORCA_ENVIRONMENT", "ORCA_PAIRING_CODE"}}

    def browser(*arguments, stdin=None):
        command = ["orca", *arguments, "--environment", "local", "--worktree", worktree, "--json"]
        if page:
            command.extend(["--page", page])
        result = subprocess.run(command, input=stdin, encoding="utf-8", capture_output=True, timeout=30,
            env=environment, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        response = json.loads(result.stdout)
        journal.append({"command": arguments[0], "ok": response.get("ok")})
        assert result.returncode == 0 and response["ok"], (arguments[0], result.stdout, result.stderr)
        return response["result"]

    def contains(selector, values, *, image_count=None):
        expression = "(() => {const root = document.querySelector(" + json.dumps(selector) + "); if (!root) throw new Error('image evidence root missing'); const text = root.innerText; for (const value of " + json.dumps(values, ensure_ascii=False) + ") if (!text.includes(value)) throw new Error('missing image evidence: ' + value);"
        if image_count is not None:
            expression += f"if (root.querySelectorAll('[data-image-source]').length !== {image_count}) throw new Error('image source count changed');"
        expression += "if (/data:image\\/|base64,|C:\\\\Users\\\\/.test(text)) throw new Error('private image data exposed'); return {length: text.length};})()"
        return browser("eval", "--expression", expression)

    def check_batch(batch, expected_status):
        sources = batch["source_batches"]
        evidence = [source["original_recognition"]["image_evidence"] for source in sources
                    if source.get("original_recognition", {}).get("image_evidence")]
        assert evidence and all(item["status"] == expected_status for item in evidence)
        expected = ["逐图识别依据", "图片待核对" if expected_status == "needs_review" else "提取依据已核对"]
        for item in evidence:
            for image in item["images"]:
                expected.extend([image["event_id"], image["message_id"], image["reference"], image["mime_type"],
                                 f'图片 {image["image_index"] + 1} / {image["image_count"]}'])
                if image.get("text"):
                    expected.append(image["text"])
            expected.extend(call["model"] for call in item["calls"])
        browser("click", "--element", f'[data-action="record-detail"][data-kind="batch"][data-id="{batch["id"]}"]')
        browser("wait", "--selector", "#drawer-root [data-image-evidence]")
        contains("#drawer-root", expected, image_count=sum(len(item["images"]) for item in evidence))
        contains("#drawer-root", ["逐图识别依据", "为什么得到这个结果"])
        browser("click", "--element", '#drawer-root [data-action="close-drawer"]')

    try:
        page = browser("tab", "create", "--url", f"http://127.0.0.1:{server.server_port}/#records")["browserPageId"]
        browser("snapshot", "--interactive")
        browser("wait", "--selector", '#login-form input[name="username"]')
        browser("fill", "--element", '#login-form input[name="username"]', "--value", "admin")
        browser("fill", "--element", '#login-form input[name="password"]', "--value-stdin", stdin=PASSWORD)
        browser("click", "--element", '#login-form button[type="submit"]')
        browser("wait", "--selector", '[data-page="records"] [data-action="record-detail"]')
        browser("click", "--element", '[data-action="record-tab"][data-tab="batch"]')
        for batch in success_batches:
            check_batch(batch, "recognized")
        for batch in review_batches:
            check_batch(batch, "needs_review")
        current = case.state()
        issue = next((item for item in current["issues"] if item.get("kind") == "batch"
                      and item.get("subject_id") in {batch["id"] for batch in review_batches}), None)
        assert issue is not None, "normal image review needs a visible issue"
        browser("click", "--element", '[data-action="navigate"][data-page="pending"]')
        browser("wait", "--selector", f'[data-action="matter"][data-kind="issue"][data-id="{issue["id"]}"]')
        browser("click", "--element", f'[data-action="matter"][data-kind="issue"][data-id="{issue["id"]}"]')
        browser("wait", "--selector", "#drawer-root [data-image-evidence]")
        contains("#drawer-root", ["逐图识别依据", "图片待核对"])
        browser("click", "--element", '#drawer-root [data-action="close-drawer"]')
        demand = next((item for item in current["demands"] if any(
            source.get("original_recognition", {}).get("image_evidence")
            for source in case.detail("demand", item["id"])["source_batches"])), None)
        assert demand is not None, "normal image purchase needs a demand"
        browser("click", "--element", '[data-action="navigate"][data-page="business"]')
        browser("wait", "--selector", f'[data-action="matter"][data-kind="demand"][data-id="{demand["id"]}"]')
        browser("click", "--element", f'[data-action="matter"][data-kind="demand"][data-id="{demand["id"]}"]')
        browser("wait", "--selector", "#drawer-root [data-image-evidence]")
        contains("#drawer-root", ["当前生效条件", "逐图识别依据", "提取依据已核对"])
        browser("click", "--element", '#drawer-root [data-action="close-drawer"]')
        browser("click", "--element", '[data-action="navigate"][data-page="settings"]')
        browser("wait", "--selector", "[data-image-readiness]")
        contains("[data-image-readiness]", ["图片业务接入", "本进程图片观测", "正式原图来源、视觉提供方及数据外发权限尚未独立验收"])
        if source_failure_id is not None:
            source_requests = []

            class SourceHandler(case.source.scrm.CallbackHandler):
                def do_GET(self):
                    source_requests.append(("GET", self.path))
                    super().do_GET()

                def do_POST(self):
                    source_requests.append(("POST", self.path))
                    super().do_POST()

            with case.patch.context() as source_patch:
                auth = case.source.scrm.AUTH_CONTROLLER
                source_patch.setattr(auth, "enabled", True)
                source_patch.setattr(auth, "browser_authorized", lambda _cookie: True)
                source_patch.setattr(auth, "_user", lambda: {"username": "synthetic-image-operator"})
                source_patch.setattr(auth, "device_lease_authorized", lambda: True)
                source_server = ThreadingHTTPServer(("127.0.0.1", 0), SourceHandler)
                assert source_server.server_port not in {19483, 19484, 18082, 18079}
                source_thread = Thread(target=lambda: source_server.serve_forever(poll_interval=0.02), daemon=True)
                source_thread.start()
                try:
                    browser("tab", "close")
                    page = None
                    page = browser("tab", "create", "--url",
                        f"http://127.0.0.1:{source_server.server_port}/dashboard")["browserPageId"]
                    browser("wait", "--selector", "[data-workbench-media-handoff]")
                    contains("[data-workbench-media-handoff]", [str(source_failure_id), "图片交接待核对", "未配置原图物化根"])
                    assert all(method == "GET" for method, _path in source_requests)
                    journal.append({"checks": ["source-image-handoff-failure"], "requests": source_requests})
                finally:
                    source_server.shutdown()
                    source_server.server_close()
                    source_thread.join(timeout=3)
        assert all(method == "GET" or (method, path) == ("POST", "/api/session") for method, path in requests)
        assert case.case.store.actions() == before_actions
        journal.append({"checks": ["normal-batch-image-evidence", "per-image-source-order", "read-only-trace",
                                   "normal-review-issue", "normal-purchase-demand", "runtime-image-boundaries"],
                        "requests": requests})
    finally:
        try:
            if page:
                browser("tab", "close")
        finally:
            server.shutdown()
            server.server_close()
            thread.join(timeout=3)
            target = Path(os.environ.get("ORCA_IMAGES_EVIDENCE_DIR", case.directory / "browser-evidence"))
            target.mkdir(parents=True, exist_ok=True)
            (target / "images-browser.json").write_text(json.dumps(journal, ensure_ascii=False, indent=2), encoding="utf-8")

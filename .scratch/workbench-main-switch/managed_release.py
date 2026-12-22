"""Plan or apply a paired release to one existing managed Windows workbench."""

from __future__ import annotations

import argparse
from contextlib import closing, contextmanager, nullcontext
from datetime import datetime, timezone
import hashlib
import http.cookiejar
import io
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

from configure_local_reply import DORIS_RUNTIME_SOURCES
from start_workbench import child_environment, port_open
from state_backup import file_digest, quick_check, read_json, readonly
from wecom_members import WeComMembers, native_scrm_options


USER_CONFIG = {"manifest": "", "timeout": 60, "apply": False, "scrm_source": "", "callback_port": 18079}
ROOT = Path(__file__).resolve().parents[2]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
from release_authorization import Authorization


NATIVE = "MIDDLE_PLATFORM_WECOM_NATIVE_ONBOARDING"
ADAPTERS = {path.name: path.relative_to(ROOT) for path in DORIS_RUNTIME_SOURCES}
PORTS = {"frontend": (19483, "local_admin_ui.py"), "backend": (19484, "excel_reply_backend.py")}
PUBLIC_ONLY = {"quality_ai_token_configured", "dashboard_config_password_configured", "high_intent_secret_status",
               "handoff_card_verification_token_configured", "knowledge_review_scope_token", "channel_capabilities"}
HIDDEN = {"quality_ai_token", "dashboard_config_password"}


class ReleaseBlocked(RuntimeError):
    pass


class ListenerChanged(ReleaseBlocked):
    pass


def require(ok, message):
    if not ok:
        raise ReleaseBlocked(message)


def absolute(value):
    path = Path(value)
    require(path.is_absolute(), "expected an absolute private deployment path")
    return path.resolve(strict=True)


def git(repository, *args):
    try:
        return subprocess.run(["git", "-C", str(repository), *args], capture_output=True, check=True, timeout=60,
                              env={**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0"}).stdout
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
        component = "workbench" if repository == ROOT else "SCRM"
        raise ReleaseBlocked(f"{component} git {args[0]} failed: {type(error).__name__}") from error


def actions(manifest, current, scrm_commit, native):
    require(type(manifest["version"]) is int and manifest["version"] == 1 and
            all(re.fullmatch("[0-9a-f]{40}", manifest[key]) for key in ("workbench_commit", "scrm_commit")),
            "invalid paired release manifest")
    require(scrm_commit == manifest["scrm_commit"], "publish the pinned standalone SCRM release first")
    enabled = current.get("native_group_onboarding", False)
    require(type(enabled) is bool and type(native) is bool, "invalid native settings")
    require(not native or enabled, "SCRM is already native but workbench is not; reconcile manually")
    require(current.get("native_scrm") == (manifest["native_scrm"] if enabled else None), "operating binding changed")
    return {"workbench": "replace" if current["source_commit"] != manifest["workbench_commit"] else
            "skip" if enabled else "configure", "scrm_code": "skip", "scrm_config": "skip" if native else "enable"}


class LocalOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def request(port, path, timeout, *, payload=None, client=None):
    url = f"http://127.0.0.1:{port}{path}"
    opener = client or urllib.request.build_opener(urllib.request.ProxyHandler({}), LocalOnly())
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    query = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    with opener.open(query, timeout=timeout) as response:
        require(response.status == 200 and response.geturl() == url, "unexpected local service response")
        return response.read() if path == "/ui" else json.load(response)


def listeners(port):
    try:
        import psutil
    except ImportError:
        raise ReleaseBlocked("the release interpreter requires psutil") from None
    return [row for row in psutil.net_connections("tcp") if row.status == "LISTEN" and row.laddr.port == port]


def listener(port):
    rows = listeners(port)
    require(len(rows) == 1 and rows[0].laddr.ip == "127.0.0.1", f"unverified listener on {port}")
    import psutil
    return psutil.Process(rows[0].pid)


def wait_port_release(port, owner_pid, timeout):
    deadline = time.monotonic() + timeout
    while True:
        rows = listeners(port)
        if rows and (len(rows) != 1 or rows[0].pid != owner_pid or rows[0].laddr.ip != "127.0.0.1"):
            raise ListenerChanged(f"listener owner changed on {port}; reconcile before resuming")
        if not rows and not port_open(port):
            return
        require(time.monotonic() < deadline, f"prior listener still occupied on {port}")
        time.sleep(0.1)


def owners(runtime, config):
    receipt = read_json(runtime / "running.json")
    require(all(receipt[key] == config[key] for key in ("source_directory", "source_commit")) and
            absolute(receipt["configuration_file"]) == runtime / "deployment.json", "workbench receipt drift")
    result = {}
    for name, (port, filename) in PORTS.items():
        child = listener(port)
        parent = child.parent()
        require(parent and parent.pid == receipt["processes"][name] and
                absolute(parent.exe()) == absolute(config["python_executable"]) and
                absolute(child.cwd()) == absolute(config["source_directory"]) and
                all(str(runtime / filename) in process.cmdline() and str(runtime / "deployment.json") in process.cmdline()
                    for process in (parent, child)), f"unverified {name} process")
        result[name] = child, parent
    return result


def stop(verified):
    for name, (child, parent) in verified.items():
        child.terminate()
        child.wait(timeout=10)
        parent.wait(timeout=10)
        wait_port_release(PORTS[name][0], child.pid, 10)


def atomic(path, content):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temporary:
        temporary.write(content)
    os.replace(temporary.name, path)


def snapshot(source, destination):
    require(not destination.exists(), "backup destination already exists")
    with readonly(source) as original, closing(sqlite3.connect(destination)) as copy:
        original.backup(copy)
        quick_check(copy)


def check_idle(database, scrm_database, counts):
    with readonly(database) as work, readonly(scrm_database) as scrm:
        require(not work.execute("SELECT 1 FROM trade_actions WHERE state='executing' LIMIT 1").fetchone() and
                not work.execute("SELECT 1 FROM trade_entities WHERE updated_at>unixepoch()-20 AND kind IN "
                                 "('wecom_group_native_outbound','sale_announcement_action','wecom_group_alliance_reply') "
                                 "LIMIT 1").fetchone(), "workbench busy; retry in an idle window")
        require(not any(counts.get(key) for key in ("pending", "sending")) and not scrm.execute(
            "SELECT 1 FROM middle_platform_source_outbox WHERE status IN ('pending','sending') LIMIT 1").fetchone(),
            "handoffs still in flight; do not replay them")


def wait_idle(database, scrm, timeout):
    deadline = time.monotonic() + timeout
    while True:
        counts = scrm.counts()
        require(counts.get("manual_required", 0) == scrm.manual, "new manual handoff; reconcile before switching")
        try:
            check_idle(database, scrm.database, counts)
            return
        except ReleaseBlocked:
            if time.monotonic() >= deadline:
                raise
            time.sleep(1)


def settings(public):
    require(not any(key in public for key in HIDDEN | {"MIDDLE_PLATFORM_API_KEY", "MIDDLE_PLATFORM_EXECUTOR_KEY"})
            and not any(key.startswith("_") for key in public), "unexpected private SCRM fields")
    return {key: value for key, value in public.items() if key not in PUBLIC_ONLY}


class Scrm:
    def __init__(self, manifest, options, timeout):
        self.timeout = timeout
        self.port = manifest["native_scrm"]["listen_port"]
        self.root = absolute(manifest["scrm_repository"])
        self.receipt = read_json(absolute(manifest["scrm_receipt"]))
        self.directory = absolute(options["runtime_state_file"]).parent.parent
        self.binding = options["route"]
        self.config = self.directory / "customer_service_config.json"
        self.database = absolute(self.directory / "customer_service.db")
        self.verify_owner()
        public = self.api("/api/config")
        self.original = settings(public)
        self.disk = read_json(self.config)
        self.native = self.original[NATIVE]
        require(self.disk.get(NATIVE, False) is self.native and self.original["messaging_channel"] == "wecom" and
                self.original["MIDDLE_PLATFORM_WECOM_INGRESS_ENABLED"] is True and
                self.original["MIDDLE_PLATFORM_WECOM_INGRESS_MODE"] == "continuous" and
                self.original["MIDDLE_PLATFORM_SCOPE"] == options["route"]["scope"] and
                self.original["MIDDLE_PLATFORM_URL"].rstrip("/") == "http://127.0.0.1:19484" and
                self.original["binding_id"] == options["route"]["binding_id"] and
                str(self.original["client_id"]) == str(options["client_id"]), "SCRM ingress or binding mismatch")
        require(self.native or public.get("dashboard_config_password_configured") is False,
                "protected SCRM configuration requires a separate administrator change")
        self.sync_client = self.disk.get("client_id") != self.original["client_id"]
        require({key: value for key, value in self.disk.items() if key not in HIDDEN | {NATIVE, "client_id"}} ==
                {key: value for key, value in self.original.items() if key not in {NATIVE, "client_id"}},
                "SCRM disk and runtime settings differ")
        self.manual = self.counts().get("manual_required", 0)

    def verify_owner(self):
        process = listener(self.port)
        require(self.receipt["port"] == self.port and self.receipt["pid"] == process.pid and
                self.receipt["started_at"] == process.create_time() and absolute(process.cwd()) == self.directory and
                str(self.root / "scrm106" / "wecom_customer_service_demo.py") in process.cmdline() and
                int((self.directory / "state" / "scrm.pid").read_text()) == process.pid, "SCRM receipt or owner changed")
        require(git(self.root, "rev-parse", "HEAD").decode().strip() == self.receipt["commit"] and
                not git(self.root, "status", "--porcelain", "--untracked-files=no"), "SCRM checkout differs from receipt")
        if "callback_pid" in self.receipt:
            verify_dependencies(self, process)

    def api(self, path, payload=None):
        return request(self.port, path, self.timeout, payload=payload)

    def counts(self):
        status = self.api("/api/middle-platform/status")
        require(status["enabled"] and status["api_key_configured"] and not status["executor_enabled"],
                "unexpected SCRM handoff settings")
        return status["counts"]

    def verify(self, enabled, *, check_handoff=True):
        self.verify_owner()
        if enabled and check_handoff and getattr(self, "receipt", {}).get("verify_handoff") is True:
            require(self.api("/api/middle-platform/status?probe=handoff").get("native_handoff_ready") is True,
                    "native handoff authentication or runtime unavailable")
        public = self.api("/api/config")
        require(type(enabled) is bool and settings(public) == {**self.original, NATIVE: enabled}, "SCRM live settings changed")
        disk = read_json(self.config)
        normalized = {**self.disk, NATIVE: enabled, "client_id": self.original["client_id"]}
        require(disk == normalized or enabled == self.native and disk == self.disk, "SCRM disk settings changed")
        return public

    def configure(self, enabled):
        current = self.api("/api/config")[NATIVE]
        public = self.verify(current)
        if current is enabled:
            return
        require(public.get("dashboard_config_password_configured") is False, "SCRM requires administrator input")
        self.api("/api/config", {**self.original, NATIVE: enabled})
        self.verify(enabled)


def shared_callback(scrm):
    port = USER_CONFIG["callback_port"]
    require(listener(port).pid == scrm.receipt["callback_pid"], "shared callback owner changed")
    return f"http://127.0.0.1:{port}/wecom"


def verify_dependencies(scrm, process):
    environment = process.environ()
    require(environment.get("CALLBACK_URL") == shared_callback(scrm) and (scrm.directory / "shared-v0.json").is_file(),
            "SCRM is not using the managed shared callback")
    expected = {"SCRM_MANAGED_INSTANCE": "1", "SCRM_BINDING_ID": scrm.binding["binding_id"],
                "SCRM_WELING_USER_ID": scrm.binding["account_id"], "SCRM_LISTEN_PORT": str(scrm.port)}
    require(all(environment.get(key) == value for key, value in expected.items()), "unmanaged SCRM process or wrong binding")
    accounts = scrm.directory.parents[3]
    paths = {"SCRM_BASE_DIR": scrm.directory, "SCRM_DB_PATH": scrm.database,
             "SCRM_CLIENT_STATE_FILE": scrm.directory / "state" / "runtime-client.json",
             "SCRM_ENV_FILE": accounts / "local-test.env"}
    require(all(absolute(environment.get(key, "")) == absolute(path) for key, path in paths.items()),
            "SCRM managed runtime paths changed")
    require(absolute(accounts / "multi-account" / "registry.db").is_file(), "SCRM registry missing")
    return accounts


def verify_scrm_target(scrm, target, commit):
    require(scrm.port == 18083 and scrm.native and "callback_pid" in scrm.receipt,
            "paired replacement requires the managed native 18083 instance")
    require(target != scrm.root and (target / "scrm106" / "wecom_customer_service_demo.py").is_file(),
            "a separate verified SCRM source checkout is required")
    require(git(scrm.root, "remote", "get-url", "origin") == git(target, "remote", "get-url", "origin")
            and git(target, "rev-parse", "HEAD").decode().strip() == commit
            and not git(target, "status", "--porcelain")
            and git(target, "ls-remote", "--exit-code", "origin", "refs/heads/main").decode().split()
            == [commit, "refs/heads/main"], "paired SCRM source must match verified remote main")
    for name in ("scrm_account_manager.py", "scrm_instance_runtime.py", "scrm_multi_tenant_runtime.py"):
        require(file_digest(target / "scrm106" / name) == file_digest(scrm.root / "scrm106" / name),
                "account manager changed; use a separately reviewed manager upgrade")
    for name in ("wecom_customer_service_demo.py", "scrm_middle_platform.py"):
        path = target / "scrm106" / name
        compile(path.read_bytes(), str(path), "exec")


@contextmanager
def scrm_environment(accounts):
    settings = {"SCRM_EXISTING_ACCOUNT_DIR": str(accounts), "SCRM_ENV_FILE": str(accounts / "local-test.env")}
    before = {key: os.environ.get(key) for key in settings}
    try:
        os.environ.update(settings)
        yield
    finally:
        for key, value in before.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


@contextmanager
def paired_scrm(previous, target, manifest, options, directory, database):
    previous.verify(True)
    verify_scrm_target(previous, target, manifest["scrm_commit"])
    process = listener(previous.port)
    accounts = verify_dependencies(previous, process)
    require(absolute(process.exe()) == absolute(sys.executable), "use the existing SCRM interpreter")
    sys.path.insert(0, str(target / "scrm106"))
    try:
        with scrm_environment(accounts):
            import scrm_account_manager as account_manager
    finally:
        sys.path.pop(0)

    account_manager.USER_CONFIG.update(shared_weling_endpoint=options["endpoint"], default_scrm_port=18082,
                                       scrm_listen_host="127.0.0.1")
    binding = previous.binding["binding_id"]
    manager = account_manager.AccountManager(target / "scrm106", accounts)
    account = manager._operable_account(binding)
    expected = {"channel": "wecom", "listen_host": "127.0.0.1", "listen_port": previous.port,
                "weling_user_id": previous.binding["account_id"], "endpoint": options["endpoint"],
                "instance_id": options["native_instance"]["instance_id"], "principal_id": account["principal_id"]}

    def check_account(current):
        require(all(current[key] == value for key, value in expected.items())
                and absolute(current["base_dir"]) == previous.directory
                and int(current["client_id"]) == int(options["client_id"]), "account manager target changed")

    check_account(account)
    ready = manager.check_weling_ready(binding)
    require(ready.get("ready") and int(ready["client_id"]) == int(options["client_id"]), "SCRM live client changed")
    snapshot(previous.database, directory / "scrm-before.db")
    snapshot(accounts / "multi-account" / "registry.db", directory / "registry-before.db")
    shutil.copyfile(previous.config, directory / "scrm-before.json")

    def stop_instance(current):
        wait_idle(database, current, previous.timeout)
        current.verify(True, check_handoff=current is previous)
        check_idle(database, current.database, current.counts())
        shared_callback(previous)
        check_account(manager._operable_account(binding))
        result = manager.runtime.stop(account["principal_id"], binding, expected_executable=sys.executable)
        require(result.get("alive") is False, "SCRM stop incomplete; reconcile managed account before resuming")

    def launch(root, commit, prefix):
        manager.install_dir = root / "scrm106"
        check_account(manager._operable_account(binding))
        command = manager._scrm_command()
        require(command == [sys.executable, str(manager.install_dir / "wecom_customer_service_demo.py")],
                "unexpected SCRM child command")
        with scrm_environment(accounts):
            started = manager.runtime.start(account["principal_id"], binding, command, callback_url=shared_callback(previous))
        child = listener(previous.port)
        require(started.get("healthy") and child.pid == started["pid"], "account manager did not start the intended SCRM")
        receipt = directory / (prefix + "-scrm.json")
        atomic(receipt, json.dumps({"commit": commit, "pid": child.pid, "started_at": child.create_time(),
                                   "verify_handoff": prefix == "target" or previous.receipt.get("verify_handoff", False),
                                   "port": previous.port, "callback_pid": previous.receipt["callback_pid"]}).encode())
        paired = {**manifest, "scrm_repository": str(root), "scrm_receipt": str(receipt), "scrm_commit": commit}
        live = Scrm(paired, options, previous.timeout)
        require(live.original == previous.original and live.disk == previous.disk and live.manual == previous.manual,
                "SCRM configuration or handoff backlog changed during startup")
        return live, paired

    old = read_json(absolute(manifest["runtime"]) / "deployment.json")
    stop_instance(previous)
    current = None
    try:
        wait_port_release(previous.port, previous.receipt["pid"], previous.timeout)
        current, paired = launch(target, manifest["scrm_commit"], "target")
        current.verify(True)
        atomic(directory / "manifest.json", json.dumps(paired).encode())
        yield current
    except ListenerChanged:
        raise
    except BaseException:
        require(read_json(absolute(manifest["runtime"]) / "deployment.json") == old,
                "workbench rollback incomplete; reconcile both owners before changing SCRM")
        if current is not None:
            stop_instance(current)
            wait_port_release(previous.port, current.receipt["pid"], previous.timeout)
        require(not listeners(previous.port) and not port_open(previous.port), "SCRM listener changed; reconcile before rollback")
        require(git(previous.root, "rev-parse", "HEAD").decode().strip() == previous.receipt["commit"]
                and not git(previous.root, "status", "--porcelain", "--untracked-files=no"), "prior SCRM source changed")
        restored, prior = launch(previous.root, previous.receipt["commit"], "restored")
        atomic(directory / "restored-manifest.json", json.dumps({**prior, "workbench_commit": old["source_commit"]}).encode())
        restored.verify(True)
        raise


def stage_release(directory, current, manifest):
    commit = manifest["workbench_commit"]
    source = directory / ("source-" + commit[:12])
    archive = git(ROOT, "archive", "--format=zip", commit)
    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
        require(bundle.comment == commit.encode("ascii"), "workbench archive revision mismatch")
        for relative in (ADAPTERS["wecom_members.py"], Path("middle_platform/wecom_group_whitelist.py"),
                         Path("middle_platform/store.py")):
            require(bundle.read(relative.as_posix()).replace(b"\r\n", b"\n") ==
                    (ROOT / relative).read_bytes().replace(b"\r\n", b"\n"), "target needs matching release adapters")
        bundle.extractall(source)
    source.with_suffix(".zip").write_bytes(archive)
    stage = directory / "stage"
    stage.mkdir()
    for name, relative in ADAPTERS.items():
        shutil.copyfile(source / relative, stage / name)
    candidate = {**current, "source_commit": commit, "source_directory": str(source),
                 "snapshot_archive_sha256": hashlib.sha256(archive).hexdigest(),
                 "native_group_onboarding": True, "native_scrm": manifest["native_scrm"]}
    (stage / "deployment.json").write_text(json.dumps(candidate, ensure_ascii=False, indent=2), encoding="utf-8")
    return stage, candidate


def run(runtime, config, timeout, *, start=False):
    source = absolute(config["source_directory"])
    environment = child_environment(source, config)
    entries = ["start_workbench.py"] if start else ["start_workbench.py", "excel_reply_backend.py", "local_admin_ui.py"]
    for entry in entries:
        args = [config["python_executable"], "-B", "-X", "utf8", str(runtime / entry), "--config", str(runtime / "deployment.json")]
        if start:
            args.extend(["--start", "--startup-timeout", str(timeout)])
        elif entry != "start_workbench.py":
            args.append("--check")
        result = subprocess.run(args, cwd=source, env=environment, stdin=subprocess.DEVNULL,
                                capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                                timeout=None if start else timeout)
        require(not result.returncode, f"{entry} failed; inspect the private runtime logs")


def health(timeout, *, native=None):
    ui = request(19483, "/healthz", timeout)
    backend = request(19484, "/healthz", timeout)
    require(ui.get("status") == "ok" and ui.get("mode") == "connected" and backend.get("status") == "ok" and
            backend.get("component") == "trade-middle-platform", "connected workbench unavailable")
    if native is not None:
        client = urllib.request.build_opener(urllib.request.ProxyHandler({}), LocalOnly(),
                                             urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        require(len(request(19483, "/ui", timeout, client=client)) > 500, "workbench UI unavailable")
        view = request(19483, "/api/workbench/wecom-group-whitelist", timeout, client=client)
        require(view["available"] and view["mode"] == "production" and view.get("native", False) is native,
                "workbench group directory unavailable")


@contextmanager
def release_directory(root, apply):
    if not apply:
        with tempfile.TemporaryDirectory(dir=root, prefix="check-") as path:
            yield Path(path)
        return
    lock = root / "managed-release.lock"
    try:
        handle = lock.open("x", encoding="utf-8")
    except FileExistsError:
        raise ReleaseBlocked("another release or unfinished recovery needs attention") from None
    try:
        with handle:
            handle.write(str(os.getpid()))
        stamp = datetime.now(timezone.utc).strftime("%m%dT%H%M%S%f")
        for name in (f"r-{stamp}", f"r-{os.getpid()}"):
            directory = root / "releases" / name
            try:
                directory.mkdir(mode=0o700, parents=True, exist_ok=False)
                break
            except FileExistsError:
                continue
        else:
            raise ReleaseBlocked("release directory collision; inspect prior release records")
        yield directory
    finally:
        lock.unlink()


def check_installed(runtime, config):
    require(read_json(runtime / "deployment.json") == config, "deployment settings changed")
    require(file_digest(config["original_settings_file"]) == config["original_settings_sha256"],
            "original workbench settings changed")
    source = absolute(config["source_directory"])
    archive = source.with_suffix(".zip")
    require(file_digest(archive) == config["snapshot_archive_sha256"], "installed archive changed")
    with zipfile.ZipFile(archive) as bundle:
        require(bundle.comment == config["source_commit"].encode("ascii"), "installed commit mismatch")
        for name, relative in ADAPTERS.items():
            require((runtime / name).read_bytes() == bundle.read(relative.as_posix()), "custom runtime adapter: " + name)
        for entry in bundle.infolist():
            if not entry.is_dir():
                require((source / entry.filename).read_bytes() == bundle.read(entry), "installed source changed")


def check_rosters(reader, active):
    for row in active:
        roster = reader.read(row["route"], force_refresh=True)
        require(all(roster[field] == row[field] for field in ("route", "binding_revision", "identity_revision")),
                "native roster identity mismatch")


def verify_main(commit):
    remote = git(ROOT, "ls-remote", "--exit-code", "origin", "refs/heads/main").decode().split()
    require(remote == [commit, "refs/heads/main"] and git(ROOT, "rev-parse", "HEAD").decode().strip() == commit
            and not git(ROOT, "status", "--porcelain"), "apply requires a clean checkout of the verified remote main")


def install(directory, runtime):
    for name in (*ADAPTERS, "deployment.json"):
        atomic(runtime / name, (directory / name).read_bytes())


def check_records(database, backup):
    with readonly(database) as connection:
        connection.execute("ATTACH DATABASE ? AS prior", (backup.as_uri() + "?mode=ro",))
        for table, key in (("trade_entities", "kind,id"), ("trade_events", "event_key"), ("trade_evidence", "event_key")):
            missing = connection.execute(f"SELECT scope,{key} FROM prior.{table} EXCEPT "
                                         f"SELECT scope,{key} FROM main.{table} LIMIT 1").fetchone()
            require(not missing, "original workbench records missing: " + table)


def verify_directory(options, before, already_native):
    reader = WeComMembers(options)
    catalog = reader.group_directory()
    target, active = before.rehearse(options["route"], catalog, already_native=already_native)
    check_rosters(reader, active)
    return target, len(catalog), len(active)


def switch(runtime, old, stage, candidate, scrm, paths, scope, before, target, timeout, change_workbench):
    backup = stage.parent / "before"
    backup.mkdir(mode=0o700)
    database = paths[0]
    verified = owners(runtime, old)
    check_installed(runtime, old)
    check_installed(stage, candidate)
    health(timeout, native=old.get("native_group_onboarding", False))
    scrm.verify(scrm.native)
    for name in (*ADAPTERS, "deployment.json", "running.json"):
        shutil.copyfile(runtime / name, backup / name)
    shutil.copyfile(old["group_routes_file"], backup / "routes.json")
    shutil.copyfile(scrm.config, backup / scrm.config.name)
    snapshot(scrm.database, backup / scrm.database.name)
    require(read_json(backup / "deployment.json") == old and read_json(backup / scrm.config.name) == scrm.disk,
            "deployment configuration changed during backup")
    wait_idle(database, scrm, timeout)
    scrm.verify(scrm.native)
    options = native_scrm_options(old["members_options"], candidate["native_scrm"], old["backend_port"])
    require(verify_directory(options, before, old.get("native_group_onboarding", False))[0] == target,
            "directory or native identity changed before cutover")
    require(owners(runtime, old) == verified and Authorization.read(database, scope) == before,
            "workbench changed before cutover")
    check_idle(database, scrm.database, scrm.counts())
    started = False
    switched = False
    attempted_save = False
    try:
        if change_workbench:
            try:
                stop(verified)
            except Exception as error:
                raise ReleaseBlocked("workbench stop incomplete; reconcile verified owners before resuming") from error
            switched = True
        for path in paths:
            snapshot(path, backup / path.name)
        require(Authorization.read(backup / database.name, scope) == before and
                file_digest(old["group_routes_file"]) == file_digest(backup / "routes.json") and
                all(file_digest(runtime / name) == file_digest(backup / name) for name in (*ADAPTERS, "deployment.json")),
                "deployment changed during cutover")
        if change_workbench:
            install(stage, runtime)
            run(runtime, candidate, timeout, start=True)
            started = True
            owners(runtime, candidate)
            health(timeout, native=True)
        require(Authorization.read(database, scope) == target, "unexpected authorization migration")
        if not scrm.native:
            wait_idle(database, scrm, timeout)
            scrm.verify(False)
            check_idle(database, scrm.database, scrm.counts())
            attempted_save = True
            scrm.configure(True)
        if not change_workbench or attempted_save:
            health(timeout, native=True)
        scrm.verify(True)
        require(scrm.counts().get("manual_required", 0) == scrm.manual, "new manual handoff detected")
        require(Authorization.read(database, scope) == target, "group settings changed during acceptance")
        check_records(database, backup / database.name)
    except BaseException:
        if not switched and not attempted_save:
            raise
        if switched and started:
            require(Authorization.read(database, scope) in (before, target),
                    "whitelist changed during acceptance; leave running and reconcile before rollback")
        if attempted_save or started:
            check_idle(database, scrm.database, scrm.counts())
        if attempted_save:
            scrm.configure(False)
        if switched:
            if started:
                stop(owners(runtime, candidate))
            require(not any(port_open(port) for port, _ in PORTS.values()), "unknown process during rollback")
            require(file_digest(old["group_routes_file"]) == file_digest(backup / "routes.json"),
                    "static catalog changed; manual reconciliation required")
            before.restore(database, scope, target)
            install(backup, runtime)
            run(runtime, old, timeout, start=True)
            owners(runtime, old)
            health(timeout, native=old.get("native_group_onboarding", False))
            require(Authorization.read(database, scope).body == before.body, "prior authorization not restored")
        scrm.verify(scrm.native)
        print("Prior settings verified; no database file was overwritten.", flush=True)
        raise


def release(manifest, timeout, *, apply, scrm_source=""):
    require(5 <= timeout <= 300, "timeout must be between 5 and 300 seconds")
    require(set(manifest) == {"version", "runtime", "workbench_commit", "scrm_commit", "scrm_repository",
                              "scrm_receipt", "native_scrm"}, "unexpected or missing release manifest fields")
    runtime = absolute(manifest["runtime"])
    current = read_json(runtime / "deployment.json")
    require(current["backend_port"] == 19484 and current["ui_port"] == 19483 and
            current["local_reply"]["enabled"] is True and current["doris"]["enabled"] is True,
            "this tool is for the existing connected Doris workbench only")
    environment = read_json(absolute(current["original_settings_file"]))["environment"]
    scope, state = environment["TRADE_SCOPE"], absolute(environment["TRADE_DATA_DIR"])
    paths = [absolute(state / "trade.sqlite3"), absolute(state / "workbench-management.sqlite3"),
             absolute(current["alliance_onsale"]["db_file"])]
    require(all(path.is_file() and path.stat().st_size for path in paths), "existing database unavailable")
    options = native_scrm_options(current["members_options"], manifest["native_scrm"], current["backend_port"])
    require(options["route"]["scope"] == scope, "scope mismatch")
    scrm = Scrm(manifest, options, timeout)
    target_source = absolute(scrm_source) if scrm_source else None
    if target_source:
        verify_scrm_target(scrm, target_source, manifest["scrm_commit"])
    plan = actions(manifest, current, manifest["scrm_commit"] if target_source else scrm.receipt["commit"], scrm.native)
    if target_source:
        plan["scrm_code"] = "replace"
    change_workbench = plan["workbench"] != "skip"
    needs_change = change_workbench or not scrm.native or target_source is not None
    owners(runtime, current)
    check_installed(runtime, current)
    health(timeout)
    before = Authorization.read(paths[0], scope)
    target, catalog_count, active_count = verify_directory(options, before, current.get("native_group_onboarding", False))
    report = {**plan, "workbench_commit": manifest["workbench_commit"], "scrm_commit": manifest["scrm_commit"],
              "catalog": catalog_count, "authorized": active_count, "client_metadata_sync": scrm.sync_client and not scrm.native,
              "matches_tracking_main": git(ROOT, "rev-parse", "origin/main").decode().strip() == manifest["workbench_commit"]}
    if not needs_change:
        scrm.verify(True)
        require(before == target, "already-native authorization is inconsistent")
        print(json.dumps({**report, "status": "already_current"}))
        return
    if apply:
        verify_main(manifest["workbench_commit"])
    with release_directory(runtime.parent, apply) as directory:
        stage, candidate = stage_release(directory, current, manifest)
        run(stage, candidate, timeout)
        if not apply:
            try:
                check_idle(paths[0], scrm.database, scrm.counts())
                idle = True
            except ReleaseBlocked:
                idle = False
            print(json.dumps({**report, "status": "preflight_only", "idle": idle}))
            return
        if not target_source:
            atomic(directory / "manifest.json", json.dumps(manifest).encode())
        print(json.dumps({**report, "status": "prepared", "release": directory.name}), flush=True)
        pairing = (paired_scrm(scrm, target_source, manifest, options, directory, paths[0])
                   if target_source else nullcontext(scrm))
        with pairing as live:
            switch(runtime, current, stage, candidate, live, paths, scope, before, target, timeout, change_workbench)
        atomic(directory / "receipt.json", json.dumps({**report, "status": "verified"}).encode())
        print(json.dumps({**report, "status": "verified"}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", default=USER_CONFIG["manifest"], help="absolute private JSON path or - for stdin")
    parser.add_argument("--scrm-source", default=USER_CONFIG["scrm_source"], help="verified replacement SCRM main checkout")
    parser.add_argument("--timeout", type=int, default=USER_CONFIG["timeout"])
    parser.add_argument("--apply", action="store_true", default=USER_CONFIG["apply"])
    options = parser.parse_args()
    try:
        manifest = json.load(sys.stdin) if options.manifest == "-" else read_json(absolute(options.manifest))
        release(manifest, options.timeout, apply=options.apply, scrm_source=options.scrm_source)
    except ReleaseBlocked as error:
        parser.exit(1, str(error) + "\n")
    except Exception as error:
        parser.exit(1, f"release failed: {type(error).__name__}; check local deployment inputs and health\n")


if __name__ == "__main__":
    main()

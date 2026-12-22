from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path


USER_CONFIG = {
    "config_file": str(Path(__file__).with_name("deployment.json")),
    "startup_timeout": 20,
    "dry_run": True,
}


def read_config(filename):
    path = Path(filename).resolve(strict=True)
    config = json.loads(path.read_text(encoding="utf-8-sig"))
    source = Path(config["source_directory"]).resolve(strict=True)
    python = Path(config["python_executable"]).resolve(strict=True)
    if not (source / "middle_platform" / "workbench.py").is_file():
        raise ValueError("main source snapshot is unavailable")
    if config["backend_port"] != 19484 or config["ui_port"] != 19483:
        raise ValueError("the existing workbench ports must be retained")
    frontend = config["frontend"]
    if not Path(frontend["data_dir"]).is_dir():
        raise ValueError("the existing frontend directory is unavailable")
    for name in ("admin_password_file", "operator_password_file", "remote_password_file", "remember_login_key_file"):
        if not Path(frontend[name]).is_file():
            raise ValueError("an existing workbench credential reference is unavailable")
    return path, config, source, python


def port_open(port):
    with socket.socket() as probe:
        probe.settimeout(0.3)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def health(port, component):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    url = f"http://127.0.0.1:{port}/healthz"
    with opener.open(url, timeout=2) as response:
        if response.geturl() != url or response.status != 200:
            raise ValueError("workbench health response is invalid")
        data = json.loads(response.read(8192))
    return data.get("status") == "ok" and data.get("component") == component


def commands(path, config, python):
    local_enabled = config.get("local_reply", {}).get("enabled") is True
    entry = "local_reply_backend.py" if local_enabled else "main_backend.py"
    doris = config.get("doris")
    if local_enabled and isinstance(doris, dict) and doris.get("enabled") is True:
        entry = "excel_reply_backend.py"
        required = [entry, "excel_inventory.py", "local_reply_backend.py", "main_backend.py",
                    "sample_inventory.py", "wecom_members.py", "local_admin_ui.py"]
        if config.get("local_patrol"):
            required.append("local_posting_remediation.py")
        missing = [name for name in required if not path.with_name(name).is_file()]
        if missing:
            raise ValueError("missing Doris runtime scripts: " + ", ".join(missing))
    backend = [str(python), "-u", "-B", "-X", "utf8", str(path.with_name(entry)), "--config", str(path)]
    ui = [str(python), "-u", "-B", "-X", "utf8", str(path.with_name("local_admin_ui.py")), "--config", str(path)]
    return backend, ui


def child_environment(source, config=None):
    environment = {name: value for name, value in os.environ.items()
                   if not name.upper().startswith(("TRADE_", "WORKBENCH_", "AUTOLOOP_", "FLASK_"))
                   and name.upper() not in {"PYTHONPATH", "PYTHONHOME"}}
    environment.update(PYTHONPATH=str(source), PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1",
                       FLASK_SKIP_DOTENV="1", NO_PROXY="127.0.0.1,localhost")
    if config is not None:
        original = json.loads(Path(config["original_settings_file"]).read_text(encoding="utf-8-sig"))
        directory = Path(original["environment"]["TRADE_DATA_DIR"])
        if not directory.is_absolute() or not all((directory / name).is_file() for name in
                                                  ("trade.sqlite3", "workbench-management.sqlite3")):
            raise ValueError("the absolute original workbench data directory is required")
        environment["TRADE_DATA_DIR"] = str(directory)
    return environment


def start(filename, timeout):
    path, config, source, python = read_config(filename)
    backend, ui = commands(path, config, python)
    if any(port_open(port) for port in (config["backend_port"], config["ui_port"])):
        raise ValueError("a workbench port is already occupied; no existing process was changed")
    environment = child_environment(source, config)
    checked = subprocess.run([*backend, "--check"], cwd=source, env=environment, stdin=subprocess.DEVNULL,
                             creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0, check=False)
    if checked.returncode:
        raise ValueError("the main backend did not pass preflight")
    checked = subprocess.run([*ui, "--check"], cwd=source, env=environment, stdin=subprocess.DEVNULL,
                             creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0, check=False)
    if checked.returncode:
        raise ValueError("the local administrator UI did not pass preflight")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    children = []
    try:
        for name, command, port, component in (
                ("backend", backend, config["backend_port"], "trade-middle-platform"),
                ("frontend", ui, config["ui_port"], "local-simulation-workbench")):
            output = path.with_name(f"{name}-{stamp}.log")
            with output.open("ab") as log:
                child = subprocess.Popen(command, cwd=source, env=environment, stdin=subprocess.DEVNULL,
                                         stdout=log, stderr=log,
                                         creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
            children.append((name, child))
            end = time.monotonic() + timeout
            ready = False
            while child.poll() is None and time.monotonic() < end:
                try:
                    ready = health(port, component)
                except (OSError, ValueError):
                    pass
                if ready:
                    break
                time.sleep(0.15)
            if not ready:
                raise RuntimeError(f"{name} startup failed; inspect its local log")
        receipt = {"source_commit": config["source_commit"], "source_directory": str(source),
                   "started_at": datetime.now().astimezone().isoformat(),
                   "configuration_file": str(path), "backend_url": f"http://127.0.0.1:{config['backend_port']}",
                   "frontend_url": f"http://127.0.0.1:{config['ui_port']}",
                   "processes": {name: child.pid for name, child in children}}
        path.with_name("running.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(receipt, ensure_ascii=False))
    except BaseException:
        for name, child in reversed(children):
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=5)
        raise


def main():
    parser = argparse.ArgumentParser(description="Start the existing local workbench from the verified main snapshot")
    parser.add_argument("--config", default=USER_CONFIG["config_file"])
    parser.add_argument("--startup-timeout", type=float, default=USER_CONFIG["startup_timeout"])
    parser.add_argument("--start", action="store_true", default=not USER_CONFIG["dry_run"])
    options = parser.parse_args()
    try:
        if options.start:
            start(options.config, options.startup_timeout)
        else:
            path, config, source, python = read_config(options.config)
            commands(path, config, python)
            print(json.dumps({"status": "planned", "source_commit": config["source_commit"],
                              "backend_port": config["backend_port"], "ui_port": config["ui_port"]}))
    except (OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()

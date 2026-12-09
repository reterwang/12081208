from __future__ import annotations

import argparse
import json
import os
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.error
import urllib.request
from contextlib import closing
from pathlib import Path


USER_CONFIG = {
    "data_root": "",
    "release_dir": "",
    "deployment_file": "",
    "reply_deployment_file": "",
    "legacy_entry": "",
    "python_executable": Path(sys.executable),
    "listen_port": 18082,
    "router_port": 18079,
    "provider_url": "http://127.0.0.1:8060/api/client/ExecCommand",
    "backend_port": 19484,
    "ui_port": 19483,
    "startup_timeout": 12,
}


def read_object(path):
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError("运行配置不是 JSON 对象")
    return data


def listening(port):
    with socket.socket() as probe:
        probe.settimeout(0.3)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def read_page(url):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url, timeout=2) as response:
        if response.geturl() != url or response.status != 200:
            raise ValueError("收件箱入口响应与预期不符")
        return response.read(65536)


class LocalMainInbox:
    def __init__(self, options):
        options = {**USER_CONFIG, **options}
        self.options = options
        if any(not Path(options[name]).is_absolute()
               for name in ("data_root", "release_dir", "deployment_file", "python_executable")):
            raise ValueError("Explicit absolute instance, release, deployment and Python paths are required")
        if (any(type(options[name]) is not int or not 1 <= options[name] <= 65535
                for name in ("listen_port", "router_port", "backend_port", "ui_port"))
                or options["startup_timeout"] <= 0):
            raise ValueError("Invalid local runtime ports or startup timeout")
        if options["reply_deployment_file"] and not Path(options["reply_deployment_file"]).is_absolute():
            raise ValueError("The optional local reply deployment path must be absolute")
        self.port = options["listen_port"]
        self.root = Path(options["data_root"]).resolve(strict=True)
        deployment = read_object(options["deployment_file"])
        environment = deployment["environment"]
        route = read_object(deployment["authorized_route_params_file"])
        self.binding = route["Q13_WECOM_BINDING_ID"]
        account = route["Q13_WECOM_ACCOUNT_ID"]
        group = route["Q13_WECOM_GROUP_ID"]
        start = int(route["Q13_WECOM_START_AT"])
        scope = environment["TRADE_SCOPE"]
        if (deployment["backend_port"] != options["backend_port"] or start <= 0 or not group.startswith("R:")
                or environment.get("TRADE_SEND_ENABLED") != "false"
                or environment.get("TRADE_POSTING_REMINDERS_ENABLED") != "false"):
            raise ValueError("原工作台接收或外发配置与试点不符")
        registry = self.root / "multi-account" / "registry.db"
        with closing(sqlite3.connect(registry.as_uri() + "?mode=ro", uri=True, timeout=3)) as connection:
            connection.row_factory = sqlite3.Row
            registered = connection.execute(
                "SELECT s.instance_id,s.tenant_id,s.base_dir,s.db_path,s.listen_host,s.listen_port,"
                "b.weling_id,b.client_id,w.endpoint FROM bindings b JOIN scrm_instances s ON s.instance_id=b.instance_id "
                "JOIN weling_instances w ON w.weling_id=b.weling_id WHERE b.binding_id=? AND b.state='active'",
                (self.binding,),
            ).fetchone()
        if (not registered or registered["listen_host"] != "127.0.0.1" or registered["listen_port"] != self.port
                or registered["endpoint"] != options["provider_url"]):
            raise ValueError("原账号登记或端口不符")
        self.instance = registered["instance_id"]
        self.provider = registered["weling_id"]
        self.client_id = int(registered["client_id"])
        self.base = Path(registered["base_dir"]).resolve(strict=True)
        self.database = Path(registered["db_path"]).resolve(strict=True)
        callback = f'http://127.0.0.1:{options["router_port"]}/wecom'
        if (not self.base.is_relative_to(self.root / "multi-account" / "instances")
                or self.database != self.base / "customer_service.db" or self.client_id <= 0):
            raise ValueError("原实例数据库与登记不符")
        state_file = self.base / "state" / "runtime-client.json"
        self.pid_file = state_file.with_name("scrm.pid")
        manifest = read_object(self.base / "instance-manifest.json")
        marker = read_object(self.base / "shared-v0.json")
        state = read_object(state_file)
        saved = read_object(self.base / "customer_service_config.json")
        if (manifest.get("instance_id") != self.instance or manifest.get("tenant_id") != registered["tenant_id"]
                or Path(manifest["base_dir"]).resolve() != self.base or Path(manifest["db_path"]).resolve() != self.database
                or manifest.get("callback_url") != callback or manifest.get("wecom_api") != options["provider_url"]
                or manifest.get("listen_host") != "127.0.0.1" or manifest.get("listen_port") != self.port
                or manifest.get("binding_id") != self.binding or state.get("binding_id") != self.binding
                or marker.get("messaging_channel", "wecom") != "wecom" or saved.get("messaging_channel") != "wecom"
                or marker.get("endpoint") != options["provider_url"] or state.get("weling_user_id") != account
                or marker.get("weling_user_id") != account or int(state.get("client_id") or 0) != self.client_id
                or saved.get("auth_enabled") is not False or saved.get("MIDDLE_PLATFORM_EXECUTOR_ENABLED") is not False
                or saved.get("MIDDLE_PLATFORM_SCOPE") != scope or saved.get("MIDDLE_PLATFORM_WECOM_GROUP") != group
                or int(saved.get("MIDDLE_PLATFORM_WECOM_START_AT") or 0) != start):
            raise ValueError("原企业微信绑定、入站起点、配置或回调有变化；没有启动")
        self.environment = {name: value for name, value in os.environ.items()
                            if not name.upper().startswith(("SCRM_", "WECOM", "WELING", "MIDDLE_PLATFORM_", "TRADE_"))
                            and name.upper() not in {"CALLBACK_URL", "DB_PATH", "PYTHONPATH", "PYTHONHOME"}}
        self.environment.update(
            SCRM_BASE_DIR=str(self.base), SCRM_DB_PATH=str(self.database), SCRM_MANAGED_INSTANCE="1",
            SCRM_LISTEN_HOST="127.0.0.1", SCRM_LISTEN_PORT=str(self.port), SCRM_MESSAGING_CHANNEL="wecom",
            SCRM_BINDING_ID=self.binding, SCRM_CLIENT_ID=str(self.client_id), SCRM_WELING_USER_ID=account,
            SCRM_CLIENT_STATE_FILE=str(state_file), SCRM_TENANT_ID=manifest["tenant_id"], SCRM_ACCOUNT_ID=manifest["account_id"],
            SCRM_FEISHU_NAME=manifest.get("feishu_name", ""), SCRM_FEISHU_OPEN_ID=manifest.get("feishu_open_id", ""),
            SCRM_CONTACT_GUARD_DB=str(registry.parent / "contact-guard.sqlite"),
            SCRM_CUSTOMER_OWNERSHIP_DB=str(registry.parent / "customer-ownership.sqlite"),
            SCRM_ENV_FILE=str(self.root / "local-test.env"), CALLBACK_URL=callback, WECOM_API=options["provider_url"],
            MIDDLE_PLATFORM_URL=f'http://127.0.0.1:{options["backend_port"]}',
            MIDDLE_PLATFORM_WORKBENCH_URL=f'http://127.0.0.1:{options["ui_port"]}', MIDDLE_PLATFORM_SCOPE=scope,
            MIDDLE_PLATFORM_WECOM_GROUP=group, MIDDLE_PLATFORM_WECOM_START_AT=str(start),
            MIDDLE_PLATFORM_WECOM_INGRESS_ENABLED="true", MIDDLE_PLATFORM_WECOM_INGRESS_MODE="continuous",
            MIDDLE_PLATFORM_WECOM_SENDER="", MIDDLE_PLATFORM_WECOM_SAMPLE_TEXT="", MIDDLE_PLATFORM_ENABLED="false",
            MIDDLE_PLATFORM_PRIVATE_ENABLED="false", MIDDLE_PLATFORM_EXECUTOR_ENABLED="false",
            MIDDLE_PLATFORM_WECOM_POSTING_REMINDERS_ENABLED="false", MIDDLE_PLATFORM_WECOM_TEST_QUOTE_ENABLED="false",
            MIDDLE_PLATFORM_WECOM_POSTING_EVIDENCE_ENABLED=(
                "true" if saved.get("MIDDLE_PLATFORM_WECOM_POSTING_EVIDENCE_ENABLED") is True else "false"),
        )
        self.legacy_posting_evidence = self.environment["MIDDLE_PLATFORM_WECOM_POSTING_EVIDENCE_ENABLED"]
        reply_file = Path(options["reply_deployment_file"]) if options["reply_deployment_file"] else None
        if reply_file is not None:
            current = read_object(reply_file)
            reply = current.get("local_reply", {})
            if reply.get("enabled") is True:
                key = Path(reply["quote_key_file"])
                if (Path(current["original_settings_file"]).resolve() != Path(options["deployment_file"]).resolve()
                        or current["backend_port"] != options["backend_port"]
                        or current["ui_port"] != options["ui_port"]
                        or reply["quote_url"] != f"http://127.0.0.1:{self.port}"
                        or not key.is_absolute() or not key.is_file()):
                    raise ValueError("本机测试回复配置与原实例不符")
                self.environment.update(SCRM_TRADE_INBOX_LOCAL_TEST_QUOTE="1",
                    MIDDLE_PLATFORM_WECOM_POSTING_EVIDENCE_ENABLED="true",
                    MIDDLE_PLATFORM_WECOM_TEST_QUOTE_ENABLED="true",
                    MIDDLE_PLATFORM_WECOM_TEST_QUOTE_GROUP=group,
                    MIDDLE_PLATFORM_WECOM_TEST_QUOTE_KEY_FILE=str(key.resolve(strict=True)))
                patrol = current.get("local_patrol")
                if patrol is not None:
                    authorized = {"scope": scope, "account_id": account, "binding_id": self.binding, "group_id": group}
                    if (not isinstance(patrol, dict) or set(patrol) != {"enabled", "reminders_enabled", "route"}
                            or patrol["enabled"] is not True or type(patrol["reminders_enabled"]) is not bool
                            or patrol["route"] != authorized):
                        raise ValueError("本机商品整改配置与原测试群不符")
                    self.environment["MIDDLE_PLATFORM_WECOM_TEST_CORRECTION_ENABLED"] = str(patrol["reminders_enabled"]).lower()
        self.source_key_file = Path(environment["TRADE_API_KEY_FILE"]).resolve(strict=True)
        self.entry = Path(options["release_dir"]) / "scrm106" / "wecom_customer_service_demo.py"
        self.url = f"http://127.0.0.1:{self.port}/"

    def command(self, legacy):
        entry = Path(self.options["legacy_entry"]) if legacy else self.entry
        if not entry.is_absolute():
            raise ValueError("An explicit absolute legacy entry is required for rollback")
        return [str(Path(self.options["python_executable"]).resolve(strict=True)), "-B", "-u", str(entry.resolve(strict=True))]

    def child_environment(self, legacy):
        environment = dict(self.environment)
        if legacy:
            environment.pop("SCRM_TRADE_INBOX_LOCAL_TEST_QUOTE", None)
            environment.pop("MIDDLE_PLATFORM_WECOM_TEST_CORRECTION_ENABLED", None)
            environment["MIDDLE_PLATFORM_WECOM_TEST_QUOTE_ENABLED"] = "false"
            environment["MIDDLE_PLATFORM_WECOM_POSTING_EVIDENCE_ENABLED"] = self.legacy_posting_evidence
        credential = self.source_key_file.read_text(encoding="utf-8-sig").strip()
        if len(credential) < 32 or any(ord(character) < 33 for character in credential):
            raise ValueError("原工作台来源凭据未配置")
        environment["MIDDLE_PLATFORM_API_KEY"] = credential
        if not legacy:
            environment.update(SCRM_TRADE_INBOX_ENABLED="1", SCRM_TRADE_INBOX_LOCAL_READ_ONLY="1")
        return environment

    def check(self):
        result = subprocess.run([*self.command(False), "--check-local-trade-inbox"], cwd=self.base,
                                env=self.child_environment(False), stdin=subprocess.DEVNULL,
                                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                                timeout=self.options["startup_timeout"],
                                check=False)
        if result.returncode:
            raise RuntimeError("新版收件箱没有通过原实例预检")

    def assert_inbox(self):
        if b'data-local-read-only="true"' not in read_page(self.url):
            raise RuntimeError("已有进程未提供新版只读收件箱")

    def start(self, *, legacy=False):
        if not listening(self.options["router_port"]) or not listening(self.options["backend_port"]):
            raise RuntimeError("原回调或工作台未监听；未启动接收器")
        if listening(self.port):
            raise RuntimeError("原接收端口已有进程；没有替换")
        if not legacy:
            self.check()
        command, environment = self.command(legacy), self.child_environment(legacy)
        output = Path(self.options["release_dir"]) / ("legacy-receiver.log" if legacy else "receiver.log")
        with output.open("ab") as log:
            child = subprocess.Popen(command, cwd=self.base, env=environment, stdin=subprocess.DEVNULL,
                                     stdout=log, stderr=log,
                                     creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        try:
            end = time.monotonic() + self.options["startup_timeout"]
            while child.poll() is None and time.monotonic() < end:
                try:
                    if legacy:
                        status = json.loads(read_page(self.url + "api/middle-platform/status"))
                        if not status.get("enabled") or status.get("executor_enabled") is not False:
                            raise RuntimeError("原接收器未恢复旧交接状态")
                    else:
                        self.assert_inbox()
                except (urllib.error.URLError, TimeoutError):
                    time.sleep(0.12)
                    continue
                staged = self.pid_file.with_name(f"scrm.{child.pid}.pid.tmp")
                staged.write_text(str(child.pid), encoding="ascii")
                os.replace(staged, self.pid_file)
                return {"healthy": True, "pid": child.pid, "scrm_url": self.url}
            raise RuntimeError("接收器没有绑定原端口并通过启动检查")
        except BaseException:
            if child.poll() is None:
                child.terminate()
                child.wait(timeout=5)
            raise


def main():
    parser = argparse.ArgumentParser()
    for name in ("data_root", "release_dir", "deployment_file", "reply_deployment_file", "legacy_entry", "python_executable"):
        parser.add_argument("--" + name.replace("_", "-"), default=USER_CONFIG[name])
    for name in ("listen_port", "router_port", "backend_port", "ui_port"):
        parser.add_argument("--" + name.replace("_", "-"), type=int, default=USER_CONFIG[name])
    parser.add_argument("--provider-url", default=USER_CONFIG["provider_url"])
    parser.add_argument("--startup-timeout", type=float, default=USER_CONFIG["startup_timeout"])
    parser.add_argument("action", choices=("check", "start", "rollback"))
    args = parser.parse_args()
    try:
        plan = LocalMainInbox({**USER_CONFIG, **vars(args)})
        if args.action == "check":
            plan.check()
            print("Original binding, receive-only scope, callback, and database verified.")
        else:
            print(json.dumps(plan.start(legacy=args.action == "rollback")))
    except (KeyError, ValueError, OSError, RuntimeError, sqlite3.Error, subprocess.SubprocessError) as exc:
        parser.exit(1, f"{type(exc).__name__}: {exc}\n")


if __name__ == "__main__":
    main()

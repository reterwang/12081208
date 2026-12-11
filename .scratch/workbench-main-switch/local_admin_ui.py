"""Serve the main workbench with an explicitly enabled local administrator entry."""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import secrets
from pathlib import Path
from urllib.parse import urlsplit

from flask import request, session

from middle_platform import workbench


USER_CONFIG = {
    "config_file": str(Path(__file__).with_name("deployment.json")),
    "host": "127.0.0.1",
    "port": None,
    "check": False,
    "local_admin_auto_login_enabled": False,
}


def _absolute(value, *, directory=False):
    if not isinstance(value, str) or not Path(value).is_absolute():
        raise ValueError("UI deployment paths must be absolute")
    resolved = Path(value).resolve(strict=True)
    if not (resolved.is_dir() if directory else resolved.is_file()):
        raise ValueError("UI deployment path has the wrong type")
    return resolved


def _port(value):
    if type(value) is not int or not 1 <= value <= 65535:
        raise ValueError("a valid loopback port is required")
    return value


def _loopback(address):
    try:
        parsed = ipaddress.ip_address(address)
        if isinstance(parsed, ipaddress.IPv6Address) and parsed.ipv4_mapped:
            parsed = parsed.ipv4_mapped
        return parsed.is_loopback
    except ValueError:
        return False


def validate_config(config_file=None, *, port=None):
    """Validate local input paths without reading credentials or constructing a runtime."""
    filename = _absolute(str(config_file or os.environ.get("WORKBENCH_MAIN_CONFIG", USER_CONFIG["config_file"])))
    with filename.open(encoding="utf-8-sig") as source:
        deployment = json.load(source)
    if not isinstance(deployment, dict) or not isinstance(deployment.get("frontend"), dict):
        raise ValueError("frontend deployment settings are required")
    directory = _absolute(deployment["source_directory"], directory=True)
    if Path(workbench.__file__).resolve() != directory / "middle_platform" / "workbench.py":
        raise ValueError("imported workbench must come from the configured main snapshot")
    frontend = dict(deployment["frontend"])
    frontend["data_dir"] = str(_absolute(frontend["data_dir"], directory=True))
    for field in ("admin_password_file", "operator_password_file", "remote_password_file", "remember_login_key_file"):
        frontend[field] = str(_absolute(frontend[field]))
    for field in ("admin_username", "operator_username", "remote_username"):
        name = frontend.get(field)
        if (not isinstance(name, str) or not name.strip() or name != name.strip() or len(name) > 100
                or not name.isprintable()):
            raise ValueError("frontend usernames must be explicitly configured")
    if frontend["admin_username"] == frontend["operator_username"]:
        raise ValueError("administrator and operator must remain separate accounts")
    enabled = frontend.get("local_admin_auto_login_enabled", USER_CONFIG["local_admin_auto_login_enabled"])
    if type(enabled) is not bool:
        raise ValueError("local administrator auto login requires an explicit boolean")
    return {"frontend": frontend, "port": _port(deployment["ui_port"] if port is None else port),
            "remote_url": "http://127.0.0.1:" + str(_port(deployment["backend_port"])), "enabled": enabled}


def create_app(config_file=None, *, port=None, runtime=None):
    config = validate_config(config_file, port=port)
    frontend = config["frontend"]
    users = workbench.configured_users(frontend["admin_username"], frontend["admin_password_file"],
        frontend["operator_username"], frontend["operator_password_file"])
    application = workbench.create_app(frontend["data_dir"], users=users, mode="connected",
        remote_url=config["remote_url"], remote_username=frontend["remote_username"],
        remote_password_file=frontend["remote_password_file"], remember_login_key_file=frontend["remember_login_key_file"],
        runtime=runtime)
    allowed_hosts = {"127.0.0.1:" + str(config["port"]), "localhost:" + str(config["port"]),
                     "[::1]:" + str(config["port"])}
    application.extensions["local_admin_auto_login"] = {
        "enabled": config["enabled"], "admin_username": frontend["admin_username"], "loopback_only": True,
    }

    @application.before_request
    def local_administrator_entry():
        if not _loopback(request.remote_addr) or request.host.lower() not in allowed_hosts:
            raise PermissionError("local administrator entry requires the configured loopback host and port")
        origin = request.host_url.rstrip("/")
        if request.headers.get("Origin") not in (None, origin):
            raise PermissionError("local administrator entry requires the same origin")
        if request.headers.get("Sec-Fetch-Site", "none") not in {"none", "same-origin"}:
            raise PermissionError("cross-site workbench access is not allowed")
        referer = request.headers.get("Referer")
        if referer:
            try:
                parsed = urlsplit(referer)
                same_origin = parsed.scheme + "://" + parsed.netloc == origin
            except ValueError:
                same_origin = False
            if not same_origin:
                raise PermissionError("local administrator entry requires a same-origin referring page")
        if (config["enabled"] and request.method == "GET" and request.path in {"/", "/ui"}
                and not session.get("operator")
                and request.headers.get("Sec-Fetch-Mode", "navigate") == "navigate"
                and request.headers.get("Sec-Fetch-Dest", "document") == "document"):
            session.clear()
            session.update(operator=frontend["admin_username"], csrf=secrets.token_urlsafe(32))
            session.permanent = True

    @application.after_request
    def label_local_sample_inventory(response):
        if (request.path == "/workbench-assets/admin.js" and response.status_code == 200
                and Path(config_file or USER_CONFIG["config_file"]).is_file()):
            deployment = json.loads(Path(config_file or USER_CONFIG["config_file"]).read_text(encoding="utf-8-sig"))
            if deployment.get("local_reply", {}).get("enabled") is True:
                source = (Path(workbench.__file__).resolve().parent / "web" / "workbench" / "admin.js").read_text(encoding="utf-8")
                source = source.replace("CSV 演练", "样本货盘演练").replace(
                    'entry?.inventory_source === "group-test-csv"',
                    '["group-test-csv", "sample-miniapp-json"].includes(entry?.inventory_source)')
                source = source.replace("本群 CSV 样本库存", "本机模拟小程序样本库存")
                source = source.replace(
                    "测试群与正式群收件、外发能力一致，区别只在用途。外发默认关闭，逐群开启后仍须遵守独立的规则和发送开关。保存不启用规则、不回放历史、不发送消息。",
                    "测试模式已启用本机样本求购原生引用回复；其他外发保持关闭。保存分组不启用规则、不回放历史、不发送消息。")
                response.direct_passthrough = False
                response.set_data(source)
                response.headers.pop("ETag", None)
                response.headers["Cache-Control"] = "no-store"
        return response

    return application


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=os.environ.get("WORKBENCH_MAIN_CONFIG", USER_CONFIG["config_file"]))
    parser.add_argument("--host", default=USER_CONFIG["host"])
    parser.add_argument("--port", type=int, default=USER_CONFIG["port"])
    parser.add_argument("--check", action="store_true", default=USER_CONFIG["check"])
    arguments = parser.parse_args(argv)
    try:
        if arguments.host != "localhost" and not _loopback(arguments.host):
            raise ValueError("the UI must listen on loopback")
        config = validate_config(arguments.config, port=arguments.port)
        if arguments.check:
            print("Local administrator UI settings validated; no runtime or service was started.")
            return
        application = create_app(arguments.config, port=config["port"])
    except (ValueError, OSError, KeyError, TypeError) as error:
        parser.error(str(error))
    application.run(host=arguments.host, port=config["port"], debug=False, use_reloader=False)


if __name__ == "__main__":
    main()

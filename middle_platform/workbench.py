"""Loopback workbench entry point with connected and explicit simulation modes."""
from __future__ import annotations

import argparse
import ipaddress
import os

from .config import read_secret


USER_CONFIG = {
    "mode": "connected",
    "host": "127.0.0.1",
    "port": 19480,
    "data_dir": "./runtime/workbench",
    "admin_username": "admin",
    "admin_password_file": "./runtime/secrets/workbench-admin.key",
    "operator_username": "operator",
    "operator_password_file": "./runtime/secrets/workbench-operator.key",
    "initial_scenario": "overview",
    "remote_url": "http://127.0.0.1:19460",
    "remote_username": "e2e-operator",
    "remote_password_file": "",
    "remote_timeout": 20,
}


def configured_users(admin_username, admin_password_file, operator_username, operator_password_file):
    admin_password = read_secret(admin_password_file)
    operator_password = read_secret(operator_password_file)
    if admin_username == operator_username or not admin_password or not operator_password or admin_password == operator_password:
        raise ValueError("工作台管理员和操作员需要各自独立的用户名及密码文件")
    return {admin_username: {"password": admin_password, "role": "admin"},
            operator_username: {"password": operator_password, "role": "operator"}}


def create_app(data_dir=None, *, users=None, initial_scenario=None, mode="simulation", remote_url=None,
               remote_username=None, remote_password_file=None, remote_timeout=None, runtime=None):
    from .workbench_api import create_app as application_factory

    accounts = users if users is not None else configured_users(
        USER_CONFIG["admin_username"], os.environ.get("WORKBENCH_ADMIN_PASSWORD_FILE", USER_CONFIG["admin_password_file"]),
        USER_CONFIG["operator_username"], os.environ.get("WORKBENCH_OPERATOR_PASSWORD_FILE", USER_CONFIG["operator_password_file"]))
    return application_factory(
        data_dir=data_dir or USER_CONFIG["data_dir"],
        users=accounts,
        initial_scenario=initial_scenario or USER_CONFIG["initial_scenario"],
        mode=mode,
        remote_url=USER_CONFIG["remote_url"] if remote_url is None else remote_url,
        remote_username=USER_CONFIG["remote_username"] if remote_username is None else remote_username,
        remote_password_file=USER_CONFIG["remote_password_file"] if remote_password_file is None else remote_password_file,
        remote_timeout=USER_CONFIG["remote_timeout"] if remote_timeout is None else remote_timeout,
        runtime=runtime,
    )


def main():
    parser = argparse.ArgumentParser(description="商户运营AI工作台：连接现有中台或显式选择本地演练")
    parser.add_argument("--mode", choices=("simulation", "connected"), default=USER_CONFIG["mode"])
    for name in ("host", "data_dir", "admin_username", "admin_password_file", "operator_username", "operator_password_file", "initial_scenario",
                 "remote_url", "remote_username", "remote_password_file"):
        parser.add_argument("--" + name.replace("_", "-"), default=os.environ.get("WORKBENCH_" + name.upper(), USER_CONFIG[name]))
    parser.add_argument("--port", type=int, default=USER_CONFIG["port"])
    parser.add_argument("--remote-timeout", type=float, default=USER_CONFIG["remote_timeout"])
    arguments = parser.parse_args()
    try:
        loopback = arguments.host == "localhost" or ipaddress.ip_address(arguments.host).is_loopback
    except ValueError:
        loopback = False
    if not loopback or not 1 <= arguments.port <= 65535:
        parser.error("工作台仅允许回环地址和有效端口")
    try:
        users = configured_users(arguments.admin_username, arguments.admin_password_file,
                                 arguments.operator_username, arguments.operator_password_file)
        application = create_app(arguments.data_dir, users=users, initial_scenario=arguments.initial_scenario,
                                 mode=arguments.mode, remote_url=arguments.remote_url,
                                 remote_username=arguments.remote_username, remote_password_file=arguments.remote_password_file,
                                 remote_timeout=arguments.remote_timeout)
    except ValueError as error:
        parser.error(str(error))
    application.run(host=arguments.host, port=arguments.port, debug=False, use_reloader=False)


if __name__ == "__main__":
    main()

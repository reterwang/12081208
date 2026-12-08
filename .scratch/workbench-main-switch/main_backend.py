"""Run the current main APIs over the preserved, single-group local deployment."""

from __future__ import annotations

import argparse
import hashlib
import ipaddress
import json
import math
import os
import re
import sqlite3
import time
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from flask import request

from middle_platform import server
from middle_platform.config import Settings
from middle_platform.inbound import SCRM_HANDOFF_PROBE
from middle_platform.wecom_group_whitelist import (
    ROUTE_FIELDS, WeComGroupWhitelist, wecom_group_route_file_reader,
)
from middle_platform.workbench_runtime import DEFAULT_POLICIES


USER_CONFIG = {
    "config_file": str(Path(__file__).with_name("deployment.json")),
    "host": "127.0.0.1",
    "port": 19484,
    "check": False,
    "hold_reason": "Business identity configuration is pending; historical and new processing remain on hold.",
}
BLOCKED_ACTIONS = frozenset({"message", "backend", "refresh", "orchestrator", "batch_work"})
TABLES = ("trade_entities", "trade_events", "trade_actions", "trade_evidence")


def _json(filename):
    with Path(filename).open(encoding="utf-8-sig") as source:
        value = json.load(source)
    if not isinstance(value, dict):
        raise ValueError("deployment settings must be a JSON object")
    return value


def _absolute(value, *, directory=False):
    if not isinstance(value, str) or not Path(value).is_absolute():
        raise ValueError("deployment paths must be absolute")
    resolved = Path(value).resolve(strict=True)
    if not (resolved.is_dir() if directory else resolved.is_file()):
        raise ValueError("deployment path has the wrong type")
    return resolved


def _database(path, scope):
    filename = _absolute(str(path))
    with closing(sqlite3.connect(filename.as_uri() + "?mode=ro", uri=True)) as connection:
        connection.execute("PRAGMA query_only=ON")
        scopes = set()
        for table in TABLES:
            scopes.update(row[0] for row in connection.execute("SELECT DISTINCT scope FROM " + table))
        if scopes != {scope}:
            raise ValueError("existing database scope does not match the deployment")
        row = connection.execute(
            "SELECT body FROM trade_entities WHERE scope=? AND kind='policy' AND id='current'", (scope,)
        ).fetchone()
    return json.loads(row[0]) if row else None


def _route_reader(filename, route):
    read = wecom_group_route_file_reader(str(filename))

    def limited():
        catalog = read()
        if (not isinstance(catalog, list) or len(catalog) != 1 or not isinstance(catalog[0], dict)
                or catalog[0].get("route") != route):
            raise ValueError("only the original authorized route may appear in the catalog")
        return catalog

    return limited


def validate_config(config_file=None):
    """Read configuration and database metadata without constructing an app or reading secrets."""
    filename = _absolute(str(config_file or os.environ.get("WORKBENCH_MAIN_CONFIG", USER_CONFIG["config_file"])))
    deployment = _json(filename)
    required = {"original_settings_file", "source_directory", "source_commit", "group_routes_file", "members_options"}
    optional = {"hold_reason", "python_executable", "backend_port", "ui_port", "frontend",
                "original_settings_sha256", "snapshot_archive_sha256", "local_reply", "local_patrol"}
    if not required <= deployment.keys() or set(deployment) - required - optional:
        raise ValueError("invalid main deployment settings")
    source = _absolute(deployment["source_directory"], directory=True)
    if Path(server.__file__).resolve() != source / "middle_platform" / "server.py":
        raise ValueError("imported server does not come from the fixed main source snapshot")
    if not isinstance(deployment["source_commit"], str) or not re.fullmatch(r"[0-9a-f]{40}", deployment["source_commit"]):
        raise ValueError("a full source commit is required")
    original_file = _absolute(deployment["original_settings_file"])
    if "original_settings_sha256" in deployment and hashlib.sha256(original_file.read_bytes()).hexdigest() != deployment["original_settings_sha256"]:
        raise ValueError("original deployment settings changed after review")
    original = _json(original_file)
    params = _json(_absolute(original["authorized_route_params_file"]))
    environment = original["environment"]
    if not isinstance(environment, dict):
        raise ValueError("original environment must be an object")
    settings = Settings.from_env(environment)
    if any(getattr(settings, field) for field in (
        "send_enabled", "reply_planning_enabled", "sandbox_enabled", "feishu_enabled",
        "posting_compliance_enabled", "posting_reminders_enabled", "wecom_test_quote_enabled",
    )) or settings.group_test_inventory_file:
        raise ValueError("automatic rules, CSV integration and all external sends must remain disabled")
    route = {"scope": settings.scope, **{field: params["Q13_WECOM_" + field.upper()]
              for field in ROUTE_FIELDS if field != "scope"}}
    patrol = deployment.get("local_patrol")
    if "local_patrol" in deployment and (
            not isinstance(patrol, dict) or set(patrol) != {"enabled", "reminders_enabled", "route"}
            or patrol["enabled"] is not True or type(patrol["reminders_enabled"]) is not bool
            or patrol["route"] != route):
        raise ValueError("local patrol requires explicit switches and the original authorized route")
    start_at = params["Q13_WECOM_START_AT"]
    if (type(start_at) not in (int, float) or not math.isfinite(start_at)
            or not 0 < start_at <= time.time()):
        raise ValueError("the original Q13 activation timestamp is required")
    routes_file = _absolute(deployment["group_routes_file"])
    reader = _route_reader(routes_file, route)
    catalog = reader()
    probe = object.__new__(WeComGroupWhitelist)
    probe.mode, probe.reader = "test", reader
    probe.store = type("Scope", (), {"scope": settings.scope})()
    entries = probe._catalog()
    if entries is None or len(entries) != 1 or catalog[0]["route"] != route:
        raise ValueError("only the original authorized route may appear in the catalog")
    options = deployment["members_options"]
    if not isinstance(options, dict) or options.get("route") != route:
        raise ValueError("member source must match the original route")
    directory = _absolute(settings.data_dir, directory=True)
    _database(directory / "trade.sqlite3", settings.scope)
    policy = _database(directory / "workbench-management.sqlite3", settings.scope + ":workbench")
    defaults = {"automation_enabled": True, **{field: getattr(settings, field)
                for field in DEFAULT_POLICIES if field != "automation_enabled"}}
    if policy is None or not policy.get("history") and policy.get("values") != defaults:
        raise ValueError("main initialization would replace the existing policy")
    hold_reason = deployment.get("hold_reason", USER_CONFIG["hold_reason"])
    if not isinstance(hold_reason, str) or not hold_reason.strip() or len(hold_reason) > 2000:
        raise ValueError("a concise processing hold reason is required")
    settings = replace(settings, wecom_group_mode="test", wecom_group_routes_file=str(routes_file),
        posting_account_id=route["account_id"], posting_binding_id=route["binding_id"], posting_group_id=route["group_id"])
    return {"settings": settings, "route": route, "start_at": start_at, "members_options": options,
            "hold_reason": hold_reason, "source_commit": deployment["source_commit"], "local_patrol": patrol}


def create_app(config_file=None, *, members_reader=None):
    config = validate_config(config_file)
    settings, route = config["settings"], config["route"]
    if members_reader is None:
        from wecom_members import WeComMembers

        members_reader = WeComMembers(config["members_options"])
    application = server.create_app(replace(settings, background_enabled=False))
    service = application.extensions["trade_service"]
    manager = application.extensions["workbench_bridge"]
    service.group_whitelist.reader = _route_reader(settings.wecom_group_routes_file, route)
    service.posting.roster.reader = members_reader
    service.run = lambda _context: {"outcome": "nothing", "summary": config["hold_reason"]}
    previous_guard = service.store.action_guard
    service.store.action_guard = lambda action: action["kind"] not in BLOCKED_ACTIONS and previous_guard(action)
    service.settings = replace(service.settings, background_enabled=settings.background_enabled)
    manager.settings = replace(manager.settings, background_enabled=settings.background_enabled)
    application.extensions.update(settings=settings, local_processing_hold={
        "active": True, "reason": config["hold_reason"], "source_commit": config["source_commit"],
        "background_threads_started": False,
    })
    snapshot = service.group_whitelist.snapshot()
    if snapshot["version"] == 0:
        service.group_whitelist.save({"expected_version": snapshot["version"],
            "route_revision": snapshot["route_revision"], "selections": [{"route": route, "category": "test"}]},
            "authorized-local-main-switch")

    @application.before_request
    def restrict_ingress():
        if request.path != "/api/events" or request.method != "POST":
            return None
        event = request.get_json(silent=True)
        if isinstance(event, dict) and event.get("type") == SCRM_HANDOFF_PROBE:
            return None
        if (not isinstance(event, dict) or any(event.get(field) != value for field, value in route.items())
                or event.get("type") != "wechat.message" or event.get("direction") != "in"
                or event.get("conversation_id") != route["group_id"]
                or type(event.get("occurred_at")) not in (int, float)
                or not config["start_at"] < event["occurred_at"] <= time.time() + 5):
            raise PermissionError("inbound event is outside the original authorized route or activation period")
        return None

    return application


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=os.environ.get("WORKBENCH_MAIN_CONFIG", USER_CONFIG["config_file"]))
    parser.add_argument("--host", default=USER_CONFIG["host"])
    parser.add_argument("--port", type=int, default=USER_CONFIG["port"])
    parser.add_argument("--check", action="store_true", default=USER_CONFIG["check"])
    arguments = parser.parse_args(argv)
    try:
        if arguments.host != "localhost" and not ipaddress.ip_address(arguments.host).is_loopback:
            raise ValueError("the backend must listen on loopback")
        if not 1 <= arguments.port <= 65535:
            raise ValueError("invalid backend port")
        if arguments.check:
            validate_config(arguments.config)
            print("Main backend configuration validated; no application or worker was started.")
            return
        application = create_app(arguments.config)
    except (ValueError, OSError, KeyError, TypeError, sqlite3.Error) as error:
        parser.error(str(error))
    application.run(host=arguments.host, port=arguments.port, debug=False, use_reloader=False)


if __name__ == "__main__":
    main()

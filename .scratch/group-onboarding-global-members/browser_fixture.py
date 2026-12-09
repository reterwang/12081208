"""Run a connected workbench on two ephemeral loopback ports with synthetic native proof."""

import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from threading import Thread
import time

from werkzeug.serving import make_server

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from middle_platform.config import Settings
from middle_platform.contracts import MissingTradeBackend
from middle_platform.server import create_app
from middle_platform.workbench import create_app as workbench_app


USER_CONFIG = {"backend_port": 0, "workbench_port": 0}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name, value in USER_CONFIG.items():
        parser.add_argument("--" + name.replace("_", "-"), type=int, default=value)
    arguments = parser.parse_args()
    with TemporaryDirectory(prefix="synthetic-native-browser-") as directory:
        root = Path(directory)
        keys = {role: root / (role + ".key") for role in ("api", "internal", "operator")}
        for role, path in keys.items():
            path.write_text("synthetic-browser-" + role * 20, encoding="utf-8")
        settings = Settings(scope="synthetic-browser", data_dir=str(root / "trade"), wecom_group_mode="test",
            api_key_file=str(keys["api"]), internal_key_file=str(keys["internal"]), operator_key_file=str(keys["operator"]))
        routes = [{"route": {"scope": settings.scope, "account_id": "synthetic-account", "binding_id": "synthetic-binding",
                             "group_id": "R:synthetic-" + group}, "name": name, "binding_revision": "synthetic-version",
                   "member_count": count} for group, name, count in (("apples", "Synthetic Apples", 1),
                    ("berries", "Synthetic Berries", None), ("citrus", "Synthetic Citrus", 1))]
        fail = root / "directory-unavailable"
        client = root / "client-revision"
        identity = root / "identity-revision"

        def revisions():
            return {"binding_revision": "synthetic-client-v2" if client.exists() else "synthetic-version",
                    "identity_revision": "synthetic-provider-v2" if identity.exists() else "synthetic-provider"}

        def catalog():
            if fail.exists():
                raise OSError("synthetic directory fault")
            return [{**row, **revisions()} for row in routes]

        def roster(route):
            return {"route": route, **revisions(), "members": [{"member_id": "synthetic-staff",
                "nickname": "Synthetic Staff", "membership_id": route["group_id"] + ":join", "current": True,
                "verified": True, "joined_at": int(time.time()) - 1000}]}

        class FixtureCapabilities(MissingTradeBackend):
            def business_identity_capability(self, route):
                if route == routes[0]["route"]:
                    return "sample"
                if route == routes[1]["route"]:
                    return "requires_member_approval"
                return "pending"

        application = create_app(settings, group_route_reader=catalog, posting_roster_reader=roster, native_groups=True)
        application.extensions["trade_service"].backend = FixtureCapabilities()
        backend = make_server("127.0.0.1", arguments.backend_port, application, threaded=True)
        thread = Thread(target=backend.serve_forever, daemon=True)
        thread.start()
        workbench = make_server("127.0.0.1", arguments.workbench_port, workbench_app(str(root / "workbench"), mode="connected",
            remote_url=f"http://127.0.0.1:{backend.server_port}", remote_username=settings.operator_id,
            remote_password_file=str(keys["operator"]),
            users={"admin": {"password": "synthetic-browser-admin", "role": "admin"},
                   "staff": {"password": "synthetic-browser-staff", "role": "operator"}}), threaded=True)
        print(json.dumps({"workbench": f"http://127.0.0.1:{workbench.server_port}", "fault_file": str(fail),
                          "client_file": str(client), "identity_file": str(identity)}), flush=True)
        try:
            workbench.serve_forever()
        finally:
            backend.shutdown()
            workbench.server_close()
            backend.server_close()


if __name__ == "__main__":
    main()

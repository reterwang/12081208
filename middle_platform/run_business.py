"""Run the single-process business backend on loopback for a connected workbench."""

import argparse
from dataclasses import replace
from pathlib import Path

from werkzeug.serving import make_server

from .config import Settings
from .server import create_app
from .wecom_members import build_wecom_members_reader


USER_CONFIG = {
    "port": 19584,
    "data_dir": "",
    "version": "",
    "poll_seconds": None,
    "wecom_members_config_file": "",
}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=USER_CONFIG["port"])
    parser.add_argument("--data-dir", default=USER_CONFIG["data_dir"])
    parser.add_argument("--version", default=USER_CONFIG["version"])
    parser.add_argument("--poll-seconds", type=float, default=USER_CONFIG["poll_seconds"])
    parser.add_argument("--wecom-members-config-file", default=USER_CONFIG["wecom_members_config_file"],
                        help="absolute path to an explicit native roster route list")
    arguments = parser.parse_args(argv)
    try:
        settings = Settings.from_env()
        settings = replace(settings, runtime_mode="full", data_dir=arguments.data_dir or settings.data_dir,
                           runtime_version=arguments.version or settings.runtime_version,
                           runtime_poll_seconds=(settings.runtime_poll_seconds if arguments.poll_seconds is None
                                                 else arguments.poll_seconds))
        if not Path(settings.data_dir).is_absolute() or not 1 <= arguments.port <= 65535:
            raise ValueError("an explicit absolute data directory and valid loopback port are required")
        roster_reader = build_wecom_members_reader(arguments.wecom_members_config_file, settings.scope)
        with make_server("127.0.0.1", arguments.port, None, threaded=True) as server:
            server.app = application = (create_app(settings, trade_adapters={"posting_roster_reader": roster_reader})
                                        if roster_reader is not None else create_app(settings))
            try:
                server.serve_forever()
            finally:
                for key in ("business_poll_stop", "notification_stop", "outbox_stop"):
                    if key in application.extensions:
                        application.extensions[key].set()
                for key in ("business_poll_thread", "notifications_thread", "orchestrator_outbox_thread"):
                    if key in application.extensions:
                        application.extensions[key].join(timeout=2)
    except (ValueError, OSError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()

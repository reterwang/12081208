"""Create independent, non-overwriting passwords for a local workbench."""
from __future__ import annotations

import argparse
import os
import secrets
from pathlib import Path


USER_CONFIG = {"directory": "./runtime/secrets"}
PASSWORD_FILES = ("workbench-admin.key", "workbench-operator.key")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", type=Path, default=USER_CONFIG["directory"])
    arguments = parser.parse_args(argv)
    directory = arguments.directory
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    for filename in PASSWORD_FILES:
        path = directory / filename
        try:
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            if not path.is_file() or path.is_symlink():
                parser.error(f"not a regular password file: {path}")
            continue
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            output.write(secrets.token_urlsafe(32))
    print(f"Local password files are ready in {directory}; existing files were not overwritten.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

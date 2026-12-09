from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys


USER_CONFIG = {
    "paths_file": "",
    "source_directory": str(Path(__file__).resolve().parents[2]),
    "runtime_directory": str(Path(__file__).resolve().parent.parent / "workbench-main-switch"),
    "test_file": str(Path(__file__).with_name("test_excel_connection.py")),
    "junit_file": str(Path(__file__).parent / "verification/connection.xml"),
    "test_filter": "",
}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run only isolated Excel connection acceptance")
    parser.add_argument("--paths-file", default=USER_CONFIG["paths_file"])
    parser.add_argument("--source-directory", default=USER_CONFIG["source_directory"])
    parser.add_argument("--runtime-directory", default=USER_CONFIG["runtime_directory"])
    parser.add_argument("--test-filter", default=USER_CONFIG["test_filter"])
    parser.add_argument("--test-file", default=USER_CONFIG["test_file"])
    parser.add_argument("--junit-file", default=USER_CONFIG["junit_file"])
    options = parser.parse_args(argv)
    helper = Path(__file__).resolve().parent
    paths = json.loads(Path(options.paths_file).read_text(encoding="utf-8")) if options.paths_file else {}
    runtime = Path(paths.get("runtime", options.runtime_directory)).resolve(strict=True)
    source = Path(paths.get("source", options.source_directory)).resolve(strict=True)
    environment = dict(os.environ)
    environment.update(PYTHONPATH=os.pathsep.join((str(helper), str(runtime), str(helper.parent / "workbench-main-switch"), str(source))),
        PYTHONDONTWRITEBYTECODE="1", PYTHONUTF8="1", FLASK_SKIP_DOTENV="1")
    command = [sys.executable, "-B", "-X", "utf8", "-m", "pytest", "-q", "--import-mode=importlib",
        options.test_file, "--junitxml=" + options.junit_file]
    if options.test_filter:
        command.extend(("-k", options.test_filter))
    raise SystemExit(subprocess.run(command, cwd=source, env=environment, check=False).returncode)


if __name__ == "__main__":
    main()

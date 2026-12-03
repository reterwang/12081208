"""Shared temporary-directory policy for isolated SCRM tests."""

import os
import tempfile
from pathlib import Path


def temporary_directory(prefix="scrm-test-"):
    """Return a temporary directory, optionally rooted outside a read-only snapshot."""
    configured_root = os.environ.get("SCRM_TEST_ROOT")
    if configured_root:
        root = Path(configured_root).expanduser()
        root.mkdir(parents=True, exist_ok=True)
        return tempfile.TemporaryDirectory(prefix=prefix, dir=str(root), ignore_cleanup_errors=True)
    return tempfile.TemporaryDirectory(prefix=prefix, ignore_cleanup_errors=True)

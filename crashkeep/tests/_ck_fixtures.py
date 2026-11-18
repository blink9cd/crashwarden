"""Invented crash-report bytes and file helpers for the crashkeep suites.

Every report here is made up: the process names, versions and frames are not from any real
crash, so the suites and samples carry no personal data.
"""

from __future__ import annotations

import json
import os
from pathlib import Path


def crash_ips(
    proc: str = "samplecrash", *, simulated: bool = False, bug_type: str = "309"
) -> bytes:
    """Return an invented `.ips` report: a one-line JSON header, then a JSON body."""
    header = {
        "app_name": proc,
        "bug_type": bug_type,
        "name": proc,
        "os_version": "macOS 0.0",
    }
    body: dict[str, object] = {
        "procName": proc,
        "exception": {"type": "EXC_BAD_ACCESS", "signal": "SIGSEGV"},
    }
    if simulated:
        body["isSimulated"] = 1  # the form macOS writes, not `true`
    return (json.dumps(header) + "\n" + json.dumps(body, indent=2) + "\n").encode()


def write_file(
    folder: Path, name: str, data: bytes, *, mtime: float | None = None
) -> Path:
    """Write `data` to `folder/name` (creating `folder`), optionally setting its mtime."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(data)
    if mtime is not None:
        os.utime(path, (mtime, mtime))
    return path

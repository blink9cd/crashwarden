"""Invented `.ips` crash reports for the crashsieve suites.

Every value is made up: process names, library names, symbols, build IDs and times. The
build IDs are zero-padded UUIDs so none can match a real binary.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

BUILD_A = "00000000-0000-0000-0000-00000000000a"
BUILD_B = "00000000-0000-0000-0000-00000000000b"
DEFAULT_FRAMES = (
    ("libsample.dylib", "sample_free"),
    ("libsample.dylib", "sample_unref"),
    ("samplecrash", "main"),
)


def report_bytes(
    proc: str = "samplecrash",
    *,
    frames: Sequence[tuple[str, str | None]] = DEFAULT_FRAMES,
    exception: str = "EXC_BAD_ACCESS",
    signal: str = "SIGSEGV",
    build: str = BUILD_A,
    time: str = "2021-03-04 05:06:07.0000 +0000",
    asi: dict[str, list[str]] | None = None,
    thread_name: str = "worker",
    mark_triggered: bool = True,
    os_version: str | None = None,
    subtype: str = "KERN_INVALID_ADDRESS",
    responsible: str = "sampleterm",
    pid: int | None = None,
    coalition: str | None = None,
    esr: dict[str, object] | None = None,
) -> bytes:
    """Return an invented `.ips` report: a header line, then a pretty-printed body.

    Each frame is (image name, symbol); a None symbol is an unsymbolized frame. The main
    binary is image 0 and named `proc`; every other image follows in name order. An
    `os_version` goes into the header line, as macOS writes it; a `pid` and a `coalition`
    (the body's `coalitionName`) go into the body, each absent when None; an `esr` goes
    into the triggered thread's `threadState`, absent when None.
    """
    images = [proc] + sorted({image for image, _ in frames if image != proc})
    used = [
        {
            "name": name,
            "uuid": build if name == proc else f"{i:08d}-0000-0000-0000-000000000000",
        }
        for i, name in enumerate(images)
    ]
    thread_frames = []
    for image, symbol in frames:
        frame: dict[str, object] = {
            "imageIndex": images.index(image),
            "imageOffset": 16,
        }
        if symbol is not None:
            frame["symbol"] = symbol
        thread_frames.append(frame)
    thread: dict[str, object] = {"id": 1, "name": thread_name, "frames": thread_frames}
    if mark_triggered:
        thread["triggered"] = True
    if esr is not None:
        thread["threadState"] = {"esr": esr}
    body: dict[str, object] = {
        "captureTime": time,
        "procName": proc,
        "procPath": f"/opt/sample/bin/{proc}",
        "parentProc": "sampleshell",
        "responsibleProc": responsible,
        "exception": {
            "type": exception,
            "signal": signal,
            "subtype": subtype,
        },
        "termination": {"indicator": "Segmentation fault: 11"},
        "faultingThread": 1,
        "threads": [{"id": 0, "frames": []}, thread],
        "usedImages": used,
    }
    if asi is not None:
        body["asi"] = asi
    if pid is not None:
        body["pid"] = pid
    if coalition is not None:
        body["coalitionName"] = coalition
    head = {"bug_type": "309", "app_name": proc, "name": proc}
    if os_version is not None:
        head["os_version"] = os_version
    return (json.dumps(head) + "\n" + json.dumps(body, indent=2) + "\n").encode()


def write_report(folder: Path, name: str, data: bytes) -> Path:
    """Write `data` to `folder/name`, creating `folder`."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_bytes(data)
    return path

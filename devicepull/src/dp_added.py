"""When each device was added, so status never counts one from before it was there.

A device never copied counts from the install time, which can be long past when the device is
added, so `add-device` records its own time in `added.json` in the state folder. It has a file
of its own, not a field in the run record, because a run already going when the device is added
owns that record and would write the time away; no run ever writes this file.

Only the start of a device's clock depends on it, so a file that is missing, unreadable or
malformed reads as no times, and those devices count from the install time as before.

Importing this module puts the shared `atomic_write` library on `sys.path` through `dp_libs`,
so it imports alone as well as from the entry point.
"""

from __future__ import annotations

import json
import time
from collections.abc import Collection, Mapping
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Final

import dp_libs

dp_libs.install(Path(__file__).resolve(), ("atomic_write",))

import atomic_write  # noqa: E402 - found only once dp_libs.install above has run
import dp_lock  # noqa: E402 - as above

ADDED_NAME: Final = "added.json"
ADDED_LOCK_NAME: Final = "added.lock"
#: Far above any file an add writes; a larger one is not ours and is not parsed.
MAX_ADDED_BYTES: Final = 64 * 1024
_FILE_MODE: Final = 0o600


# fuzz-target
def parse_added(data: bytes) -> dict[str, str] | None:
    """Each device's time as written, by id, or None for anything malformed."""
    if len(data) > MAX_ADDED_BYTES:
        return None
    try:
        obj = json.loads(data)
    except (ValueError, RecursionError):
        # Bad JSON, bad UTF-8 or an over-long integer; or a pathologically nested file.
        return None
    raw = obj.get("devices") if isinstance(obj, dict) else None
    if not isinstance(raw, dict):
        return None
    kept = {key: value for key, value in raw.items() if isinstance(value, str)}
    return kept if len(kept) == len(raw) else None


def read_added(state: Path) -> dict[str, str]:
    """The times in `state`; none when the file is missing, unreadable or malformed."""
    try:
        data = atomic_write.read_bytes_nofollow(
            state / ADDED_NAME, max_bytes=MAX_ADDED_BYTES
        ).data
    except OSError:
        return {}
    return parse_added(data) or {}


def _write(state: Path, added: Mapping[str, str]) -> None:
    """Replace the file atomically and privately; the caller holds the lock."""
    data = json.dumps({"devices": dict(added)}, indent=2).encode()
    atomic_write.replace_bytes(state / ADDED_NAME, data, mode=_FILE_MODE)


def _locked(state: Path) -> AbstractContextManager[None]:
    """Hold the file's lock, so two edits at once never lose each other's change."""
    busy = OSError("another devicepull is recording a device; try again")
    return dp_lock.held(state, ADDED_LOCK_NAME, busy, time.sleep)


def record(
    state: Path, device_id: str, stamp: str, configured: Collection[str]
) -> None:
    """Record that `device_id` was added at `stamp`, dropping any id not in `configured`.

    :raises OSError: the lock stayed held, or the file could not be written.
    """
    with _locked(state):
        kept = {k: v for k, v in read_added(state).items() if k in configured}
        _write(state, {**kept, device_id: stamp})


def forget(state: Path, device_id: str) -> None:
    """Drop `device_id`'s time; no write when it has none.

    :raises OSError: as `record` does.
    """
    if device_id not in read_added(state):
        return
    with _locked(state):
        added = read_added(state)
        added.pop(device_id, None)
        _write(state, added)

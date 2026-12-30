"""The install record: what `--mode install` baked into the agent, kept in the state folder.

The plist's `WatchPaths` holds only the configured folders that existed at install, plus the
discovered ones, so it cannot tell a config edit from a folder appearing. Install therefore
writes the config's own `sources`, exactly as configured (resolved, before discovery and
before the existence filter), and the `daily_at` it installed, to `installed.json`; status
compares the config with this record. An agent installed before the record existed has none,
and its first reinstall writes one.

It also names every discovered folder install put in `WatchPaths` (`discovered`: the install's
own discovery and the last run record's), in the run record's shape, relative to Application
Support. Status compares a later run's discovered folders with it, so a folder a run found
since install is named until a reinstall watches it. A record written before this key existed
reads it as None, and nothing is compared until the next reinstall writes it.

It names the sanitizer `inbox` install watched, as resolved from the config, or null for
none. A record written before this key existed reads it as None, which is right: no earlier
install watched an inbox, so a config naming one since is an edit to report.

`devices` says install watched the shared folder added devices use. A record written before
this key existed reads it as false, so status asks for the one reinstall that agent needs.

The record is read back from disk, so its parser treats the file as untrusted: anything
malformed or oversized raises `RecordError`, which status shows as one attention line.

Importing this module puts the shared `atomic_write` library on `sys.path` through
`ck_libs`, so it imports alone as well as from the entry point.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

import ck_libs

ck_libs.install(Path(__file__).resolve(), ("atomic_write",))

import atomic_write  # noqa: E402 - found only once ck_libs.install above has run
import ck_state  # noqa: E402 - as above, through its own imports
from ck_config import Config  # noqa: E402 - as above

INSTALLED_NAME = "installed.json"
RECORD_FILE_MODE = 0o600
RECORD_DIR_MODE = 0o700
#: Far above any record install writes; a larger file is not one of ours and is not parsed.
MAX_RECORD_BYTES = 1024 * 1024
_TIME_KEYS = frozenset({"Hour", "Minute"})


class RecordError(Exception):
    """The install record is there but is not one; the message says why."""


@dataclass(frozen=True)
class InstallRecord:
    """The configured sources, daily time and discovered folders an install baked in."""

    sources: tuple[str, ...]
    daily_at: dict[str, int]
    #: The discovered folders install watched, relative to Application Support; None for
    #: a record written before install recorded them.
    discovered: tuple[str, ...] | None = None
    #: The inbox install watched, as the config resolved it; None for none.
    inbox: str | None = None
    #: Whether install watched the shared devices folder; False for a record written before
    #: it did, which parsing reads as False.
    devices: bool = True


def record_for(
    configured: Config, discovered: tuple[str, ...], recorded: tuple[str, ...]
) -> InstallRecord:
    """The record of an install of `configured`, watching `discovered` then `recorded`.

    The configured sources as resolved, before discovery and the existence filter; the
    discovered folders capped and bounded as the run record's are (`ck_state.fit_names`),
    so the parser never refuses what install wrote, and a name too long for the run
    record is not one status could find missing from this one.
    """
    watched, _not_named = ck_state.fit_names(
        tuple(dict.fromkeys((*discovered, *recorded)))
    )
    return InstallRecord(
        sources=tuple(str(path) for path in configured.sources),
        daily_at=dict(configured.daily_at),
        discovered=watched,
        inbox=None if configured.inbox is None else str(configured.inbox),
    )


def record_path(state: Path) -> Path:
    """Where the install record lives in the state folder `state`."""
    return state / INSTALLED_NAME


def record_bytes(record: InstallRecord) -> bytes:
    """Serialize `record` as JSON; `discovered` is left out when it is None."""
    made: dict[str, object] = {
        "sources": list(record.sources),
        "daily_at": dict(record.daily_at),
        "inbox": record.inbox,
        "devices": record.devices,
    }
    if record.discovered is not None:
        made["discovered"] = list(record.discovered)
    return json.dumps(made, indent=2).encode()


def _is_time(value: object) -> TypeGuard[dict[str, int]]:
    """An `{"Hour": int, "Minute": int}` dict; JSON `true` is a bool, so it is refused."""
    return (
        isinstance(value, dict)
        and set(value) == _TIME_KEYS
        and all(isinstance(n, int) and not isinstance(n, bool) for n in value.values())
    )


# fuzz-target
def parse_install_record(data: bytes) -> InstallRecord:
    """Parse a record.

    :raises RecordError: the bytes are oversized, not JSON, or not a record's shape.
    """
    if len(data) > MAX_RECORD_BYTES:
        raise RecordError("it is larger than any install record")
    try:
        obj = json.loads(data)
    except (ValueError, RecursionError) as exc:
        # ValueError covers bad JSON, bad UTF-8 and an over-long integer literal;
        # RecursionError a pathologically nested document.
        raise RecordError(f"it is not JSON: {type(exc).__name__}") from None
    if not isinstance(obj, dict):
        raise RecordError("it is not a JSON object")
    sources = obj.get("sources")
    if not isinstance(sources, list) or not all(isinstance(s, str) for s in sources):
        raise RecordError("its `sources` is not a list of strings")
    daily_at = obj.get("daily_at")
    if not _is_time(daily_at):
        raise RecordError("its `daily_at` is not an hour and a minute")
    inbox = obj.get("inbox")
    if inbox is not None and not isinstance(inbox, str):
        raise RecordError("its `inbox` is neither a path nor null")
    devices = obj.get("devices", False)
    if not isinstance(devices, bool):
        raise RecordError("its `devices` is not true or false")
    if "discovered" not in obj:
        return InstallRecord(
            tuple(sources), dict(daily_at), inbox=inbox, devices=devices
        )
    discovered = obj["discovered"]
    if not ck_state.is_names(discovered, report_folders=True):
        raise RecordError("its `discovered` is not a list of crash folder names")
    return InstallRecord(
        tuple(sources), dict(daily_at), tuple(discovered), inbox, devices
    )


def write_install_record(state: Path, record: InstallRecord) -> None:
    """Replace the install record in `state` atomically, creating `state` privately."""
    state.mkdir(parents=True, exist_ok=True, mode=RECORD_DIR_MODE)
    atomic_write.replace_bytes(
        record_path(state), record_bytes(record), mode=RECORD_FILE_MODE
    )


def read_install_record(state: Path) -> InstallRecord | None:
    """The install record in `state`, or None when install never wrote one.

    :raises RecordError: the file is there but is not a record.
    :raises OSError: the file is there but cannot be read.
    """
    try:
        data = atomic_write.read_bytes_nofollow(
            record_path(state), max_bytes=MAX_RECORD_BYTES
        ).data
    except FileNotFoundError:
        return None
    return parse_install_record(data)

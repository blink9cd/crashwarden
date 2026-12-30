"""Presence snapshot of live source reports matched into crashkeep's archive.

Each `--mode run` writes `<state>/presence.json` alongside `last.json` so downstream readers
such as `crashsieve` can classify archived `.ips`, `.hang`, `.panic`, and `.dmp` reports as
active, retired, or deleted without touching the system's crash folders or searching for
others. On
Windows only `.dmp` files are kept, and none is ever retired: its crash folders have no
`Retired` folder, so an archived dump there is active or deleted.

Importing this module puts the shared `atomic_write` library on `sys.path` through `ck_libs`,
so it imports alone as well as from the entry point.
"""

from __future__ import annotations

import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import TypeGuard

import ck_libs

ck_libs.install(Path(__file__).resolve(), ("atomic_write",))

import atomic_write  # noqa: E402 - found only once ck_libs.install above has run
from ck_config import has_control_character  # noqa: E402 - as above

PRESENCE_NAME = "presence.json"
PRESENCE_FORMAT = 1
#: Cap on serialized presence.json bytes (4 MiB), matching the reader's ceiling.
MAX_PRESENCE_BYTES = 4 * 1024 * 1024
STATE_FILE_MODE = 0o600
STATE_DIR_MODE = 0o700
#: Source report extensions tracked for the system's pruning; inbox files are excluded.
SOURCE_SUFFIXES = (".ips", ".hang", ".panic", ".dmp")


@dataclass(frozen=True)
class PresenceSnapshot:
    """Archive-relative paths currently matched by active and Retired source folders."""

    finished: str
    archive: str
    complete: bool
    active: tuple[str, ...]
    retired: tuple[str, ...]


class PresenceTooLarge(OSError):
    """A presence snapshot would serialize past `MAX_PRESENCE_BYTES`."""


def is_source_report_name(name: str) -> bool:
    """True when `name` is a watched source report (`.ips`, `.hang`, `.panic`, or `.dmp`)."""
    return name.lower().endswith(SOURCE_SUFFIXES)


def archived_source_reports(archive: Path) -> set[str]:
    """Relative POSIX paths of every regular `.ips`, `.hang`, `.panic`, or `.dmp` file under `archive`.

    Symlinks are never followed, and files vanishing mid-walk are silently skipped.
    """
    found: set[str] = set()
    for folder, _dirs, files in os.walk(archive, followlinks=False):
        for name in files:
            if not is_source_report_name(name):
                continue
            path = Path(folder, name)
            try:
                info = os.lstat(path)
            except OSError:
                continue
            if stat.S_ISREG(info.st_mode):
                found.add(path.relative_to(archive).as_posix())
    return found


def presence_bytes(snapshot: PresenceSnapshot) -> bytes:
    """Serialize `snapshot` as canonical JSON with sorted `active` and `retired` lists."""
    payload = {
        "format": PRESENCE_FORMAT,
        "finished": snapshot.finished,
        "archive": snapshot.archive,
        "complete": snapshot.complete,
        "active": sorted(snapshot.active),
        "retired": sorted(snapshot.retired),
    }
    return json.dumps(payload, indent=2).encode()


def _is_relative_path(text: object) -> TypeGuard[str]:
    """A relative POSIX path with no empty, `.`, or `..` segments and no control chars."""
    if (
        not isinstance(text, str)
        or not text
        or text.startswith("/")
        or has_control_character(text)
    ):
        return False
    return all(part not in ("", ".", "..") for part in text.split("/"))


def _is_relative_list(value: object) -> TypeGuard[list[str]]:
    """A JSON list whose every entry satisfies `_is_relative_path`."""
    return isinstance(value, list) and all(_is_relative_path(item) for item in value)


# fuzz-target
def parse_presence(data: bytes) -> PresenceSnapshot | None:
    """Parse a presence snapshot from `data`, or return None for anything invalid."""
    if len(data) > MAX_PRESENCE_BYTES:
        return None
    try:
        obj = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return None
    if not isinstance(obj, dict):
        return None
    fmt = obj.get("format")
    if not isinstance(fmt, int) or isinstance(fmt, bool) or fmt != PRESENCE_FORMAT:
        return None
    finished = obj.get("finished")
    archive = obj.get("archive")
    complete = obj.get("complete")
    if (
        not isinstance(finished, str)
        or not finished
        or has_control_character(finished)
        or not isinstance(archive, str)
        or not archive
        or has_control_character(archive)
        or not Path(archive).is_absolute()
        or not isinstance(complete, bool)
    ):
        return None
    active = obj.get("active")
    retired = obj.get("retired")
    if not _is_relative_list(active) or not _is_relative_list(retired):
        return None
    if set(active) & set(retired):
        return None
    return PresenceSnapshot(
        finished=finished,
        archive=archive,
        complete=complete,
        active=tuple(sorted(active)),
        retired=tuple(sorted(retired)),
    )


def write_presence(state: Path, snapshot: PresenceSnapshot) -> None:
    """Write `presence.json` atomically into `state` at mode 0600.

    If serialized bytes exceed `MAX_PRESENCE_BYTES`, any stale `presence.json` is removed so
    downstream readers do not act on outdated data, and `PresenceTooLarge` is raised.
    """
    data = presence_bytes(snapshot)
    target = state / PRESENCE_NAME
    if len(data) > MAX_PRESENCE_BYTES:
        try:
            target.unlink()
        except FileNotFoundError:
            pass
        raise PresenceTooLarge(
            f"{PRESENCE_NAME} would be {len(data)} bytes, past the {MAX_PRESENCE_BYTES} "
            "limit; stale snapshot removed"
        )
    state.mkdir(parents=True, exist_ok=True, mode=STATE_DIR_MODE)
    atomic_write.replace_bytes(target, data, mode=STATE_FILE_MODE)

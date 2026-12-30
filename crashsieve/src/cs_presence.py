"""Read crashkeep's presence.json snapshot and classify archived reports.

`presence.json` sits beside crashkeep's `last.json` in its state folder and lists which
archived source reports (`.ips`, `.hang`, `.panic`, `.dmp`) are still live in an active source folder
or in a `Retired` folder. Any archived source report absent from both sets is treated as
deleted from macOS's source folders when the snapshot is marked `complete`.

The file is treated as untrusted input: symlinks, oversized payloads, malformed JSON, and
invalid paths all fail closed to `None` so a sweep never fails because of presence state.

``cs_libs.install`` must run before this module is imported.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import atomic_write
import cs_config
from cs_row import Row

#: Presence snapshot file name, schema version, and maximum accepted byte size.
PRESENCE_NAME: Final = "presence.json"
PRESENCE_FORMAT: Final = 1
MAX_PRESENCE_BYTES: Final = 4 * 1024 * 1024
#: Source report suffixes tracked by crashkeep (sanitizer inbox files are excluded).
SOURCE_SUFFIXES: Final = (".ips", ".hang", ".panic", ".dmp")
#: Report source states shown on the sweep page.
RETIRED: Final = "retired"
DELETED: Final = "deleted"
#: ASCII control character bounds rejected in path and timestamp fields.
_ASCII_SPACE: Final = 0x20
_ASCII_DEL: Final = 0x7F


@dataclass(frozen=True)
class Presence:
    """Validated presence snapshot loaded from crashkeep's `presence.json`."""

    archive: Path
    complete: bool
    active: frozenset[str]
    retired: frozenset[str]


@dataclass(frozen=True)
class ArchivePresence:
    """Swept archive counts of retired and deleted source reports."""

    total: int
    retired: int
    deleted: int | None


def presence_path(env: Mapping[str, str], home: Path) -> Path:
    """Path to crashkeep's `presence.json` under `XDG_STATE_HOME` or `home`.

    A relative `XDG_STATE_HOME` is ignored per the XDG Base Directory Specification,
    falling back to `<home>/.local/state`.
    """
    xdg = env.get("XDG_STATE_HOME", "")
    if xdg and Path(xdg).is_absolute():
        return cs_config.crashkeep_last_run(env, home).with_name(PRESENCE_NAME)
    return cs_config.crashkeep_last_run({}, home).with_name(PRESENCE_NAME)


def _has_control_char(text: str) -> bool:
    """True when *text* holds any ASCII control character or DEL."""
    return any(ord(ch) < _ASCII_SPACE or ord(ch) == _ASCII_DEL for ch in text)


def _is_relative_path(value: object) -> bool:
    """True when *value* is a clean relative POSIX path with no traversal or controls."""
    if not isinstance(value, str) or not value:
        return False
    if value.startswith("/") or value.endswith("/") or _has_control_char(value):
        return False
    return all(part not in ("", ".", "..") for part in value.split("/"))


def _parse_path_set(value: object) -> frozenset[str] | None:
    """Validate a JSON list of clean relative POSIX paths into a frozenset."""
    if not isinstance(value, list):
        return None
    paths: list[str] = []
    for item in value:
        if not _is_relative_path(item):
            return None
        paths.append(item)
    return frozenset(paths)


# fuzz-target
def parse_presence(data: bytes) -> Presence | None:
    """Parse and validate untrusted `presence.json` bytes, returning None on any error."""
    if len(data) > MAX_PRESENCE_BYTES:
        return None
    try:
        raw = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError, RecursionError):
        return None
    if not isinstance(raw, dict):
        return None
    fmt = raw.get("format")
    if not isinstance(fmt, int) or isinstance(fmt, bool) or fmt != PRESENCE_FORMAT:
        return None
    finished = raw.get("finished")
    if not isinstance(finished, str) or not finished or _has_control_char(finished):
        return None
    archive_text = raw.get("archive")
    if (
        not isinstance(archive_text, str)
        or not archive_text
        or _has_control_char(archive_text)
    ):
        return None
    archive = Path(archive_text)
    if not archive.is_absolute():
        return None
    complete = raw.get("complete")
    if not isinstance(complete, bool):
        return None
    active = _parse_path_set(raw.get("active"))
    retired = _parse_path_set(raw.get("retired"))
    if active is None or retired is None or not active.isdisjoint(retired):
        return None
    return Presence(archive=archive, complete=complete, active=active, retired=retired)


def load_presence(env: Mapping[str, str], home: Path) -> Presence | None:
    """Read and parse crashkeep's `presence.json`, failing closed to None on any error."""
    path = presence_path(env, home)
    try:
        raw = atomic_write.read_bytes_nofollow(path, max_bytes=MAX_PRESENCE_BYTES).data
    except OSError:
        return None
    return parse_presence(raw)


def _resolve_path(path: Path) -> Path | None:
    """Resolve *path* to its canonical form, returning None on filesystem errors."""
    try:
        return path.resolve()
    except (OSError, RuntimeError):
        return None


def _relative_to_archive(path: Path, archive_resolved: Path) -> str | None:
    """Return *path* relative to *archive_resolved* as POSIX text, or None if outside."""
    resolved = _resolve_path(path)
    if resolved is None:
        return None
    try:
        return resolved.relative_to(archive_resolved).as_posix()
    except ValueError:
        return None


def _classify_relative(rel: str, presence: Presence) -> str:
    """Classify an archive-relative POSIX path against *presence*."""
    if rel in presence.active:
        return ""
    if rel in presence.retired:
        return RETIRED
    return DELETED if presence.complete else ""


def classify_file(path: Path, presence: Presence | None) -> str:
    """Return ``""``, ``"retired"``, or ``"deleted"`` for *path* under *presence*."""
    if presence is None or not path.name.lower().endswith(SOURCE_SUFFIXES):
        return ""
    archive_resolved = _resolve_path(presence.archive)
    if archive_resolved is None:
        return ""
    rel = _relative_to_archive(path, archive_resolved)
    if rel is None:
        return ""
    return _classify_relative(rel, presence)


def archive_counts(
    rows: Sequence[Row],
    archive_paths: Sequence[str | Path],
    presence: Presence | None,
) -> ArchivePresence | None:
    """Count swept source reports under *presence*'s archive, or None when inapplicable."""
    if presence is None:
        return None
    archive_resolved = _resolve_path(presence.archive)
    if archive_resolved is None:
        return None
    if not any(_resolve_path(Path(p)) == archive_resolved for p in archive_paths):
        return None
    total = 0
    retired = 0
    deleted = 0
    for row in rows:
        path = Path(row.file)
        if not path.name.lower().endswith(SOURCE_SUFFIXES):
            continue
        rel = _relative_to_archive(path, archive_resolved)
        if rel is None:
            continue
        total += 1
        state = _classify_relative(rel, presence)
        if state == RETIRED:
            retired += 1
        elif state == DELETED:
            deleted += 1
    if total == 0:
        return None
    return ArchivePresence(
        total=total,
        retired=retired,
        deleted=deleted if presence.complete else None,
    )

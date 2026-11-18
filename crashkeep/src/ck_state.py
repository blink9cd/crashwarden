"""The record of crashkeep's last run, kept as JSON in the state folder for `--mode status`.

The record is read back from disk, so its parser treats the file as untrusted: a malformed,
oversized or mistyped record yields no record, and the read says it was malformed, so
status can tell it from a run that never recorded.

A line a run stores names files the tool did not name, so it goes through `shown`, and
status prints what it reads back through `shown` again, for a record an earlier version
wrote.

Importing this module puts the shared `atomic_write` and `stdio_utf8` libraries on
`sys.path` through `ck_libs`, so it imports alone as well as from the entry point.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path

import ck_libs

ck_libs.install(Path(__file__).resolve(), ("atomic_write", "stdio_utf8"))

import atomic_write  # noqa: E402 - found only once ck_libs.install above has run
import stdio_utf8  # noqa: E402 - as above


def shown(line: str) -> str:
    """`line` safe to print and store: control characters and lone surrogates spelled out.

    A fixed point, so a line already spelled out is unchanged.
    """
    return stdio_utf8.spell_unsafe(stdio_utf8.printable(line))


LAST_RUN_NAME = "last.json"
LOCK_NAME = "run.lock"
STATE_FILE_MODE = 0o600
STATE_DIR_MODE = 0o700
#: Far above any record a run writes (its failure lines are capped below); a larger file
#: is not one of ours and is not parsed.
MAX_RECORD_BYTES = 1024 * 1024
#: How many failure lines a record keeps; the counts stay exact beyond it.
MAX_FAILURES_KEPT = 20
_COUNTS = ("copied", "present", "skipped", "failed")
_LISTS = ("unreadable", "failures")


@dataclass(frozen=True)
class RunRecord:
    """One run's outcome: when it finished, its counts, and what went wrong."""

    finished: str
    copied: int
    present: int
    skipped: int
    failed: int
    unreadable: tuple[str, ...]
    failures: tuple[str, ...]


@dataclass(frozen=True)
class RecordRead:
    """The record as read: None when the file is missing or malformed, and which."""

    record: RunRecord | None
    #: True when the file is there but does not parse as a record.
    malformed: bool = False


def record_bytes(record: RunRecord) -> bytes:
    """Serialize `record` as JSON."""
    return json.dumps(asdict(record), indent=2).encode()


def _is_count(value: object) -> bool:
    """A non-negative int; JSON `true` loads as a bool, which is an int, so it is refused."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_lines(value: object) -> bool:
    """A list of strings."""
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


# fuzz-target
def parse_run_record(data: bytes) -> RunRecord | None:
    """Parse a record, or return None for anything malformed."""
    if len(data) > MAX_RECORD_BYTES:
        return None
    try:
        obj = json.loads(data)
    except (ValueError, RecursionError):
        # ValueError covers bad JSON, bad UTF-8 and an over-long integer literal;
        # RecursionError a pathologically nested document.
        return None
    if not isinstance(obj, dict) or not isinstance(obj.get("finished"), str):
        return None
    if not all(_is_count(obj.get(key)) for key in _COUNTS):
        return None
    if not all(_is_lines(obj.get(key)) for key in _LISTS):
        return None
    return RunRecord(
        finished=obj["finished"],
        copied=obj["copied"],
        present=obj["present"],
        skipped=obj["skipped"],
        failed=obj["failed"],
        unreadable=tuple(obj["unreadable"]),
        failures=tuple(obj["failures"]),
    )


def write_last_run(state: Path, record: RunRecord) -> None:
    """Replace the last-run record in `state` atomically, creating `state` privately.

    `mkdir`'s mode reaches the leaf only; a run takes its lock in `state` first, and
    `run_lock`'s private mode makes every missing parent 0700 before this is reached.
    """
    state.mkdir(parents=True, exist_ok=True, mode=STATE_DIR_MODE)
    atomic_write.replace_bytes(
        state / LAST_RUN_NAME, record_bytes(record), mode=STATE_FILE_MODE
    )


def read_last_run(state: Path) -> RecordRead:
    """Read the last-run record in `state`, telling a missing file from a malformed one.

    :raises OSError: the file is there but cannot be read.
    """
    try:
        data = (state / LAST_RUN_NAME).read_bytes()
    except FileNotFoundError:
        return RecordRead(None)
    record = parse_run_record(data)
    return RecordRead(record, malformed=record is None)

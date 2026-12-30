"""The record of crashkeep's last run, kept as JSON in the state folder for `--mode status`.

The record is read back from disk, so its parser treats the file as untrusted: a malformed,
oversized or mistyped record yields no record, and the read says it was malformed, so
status can tell it from a run that never recorded. A count added after the first version
(`pruned`, `waiting`) is optional on read, so a record an earlier version wrote still loads,
as 0; so are the folder names added later (`discovered`, `unlisted`), which load as empty.
`waiting`, `unreadable_more`, `discovered_more` and `unlisted_more` are left out of a
record when 0, so a run with nothing waiting writes no `waiting` key, as a record from
before the inbox had none; `pruned`, `discovered`
and `unlisted` are always written, so such a record is not byte for byte one an earlier
version wrote.

The record is bounded on the write side too. A run keeps at most `MAX_FAILURES_KEPT`
failure lines and `MAX_UNREADABLE_KEPT` unreadable-source lines, with exact counts beyond
them (`failed`, `unreadable_more`): any process running as you can plant thousands of
unlistable crash folders for discovery to find, one line each. Each entry is bounded too,
by its JSON-encoded size (`MAX_ENTRY_JSON_BYTES`): a line past it is clipped (`clip_line`),
and a folder name past it is dropped and counted (`fit_names`), because a name near the
file system's 255-byte limit costs six JSON bytes per control character or two-byte
character, and 200 of them each way overran the record. The count caps times that bound
stay under `MAX_RECORD_BYTES` (a test derives it), so a record that would still serialize
past it, never written (`RecordTooLarge`), is a backstop only: the reader would refuse it
as malformed, so the write fails loudly and the previous record stays.

`discovered` names each crash folder the run's discovery found and `unlisted` each folder
it could not list, both relative to Application Support (on Windows, to the folder
holding `Local` and `Roaming`), as POSIX paths, at most
`MAX_DISCOVERY_KEPT` of each, with `discovered_more` and `unlisted_more` counting the names
not kept (past the cap, or too long to carry). A name is a path only: nothing read from inside a folder is
ever recorded. Install watches the `discovered` ones, so a name of any other shape (an
absolute path, a `..` part, a discovered name not ending in a report folder or holding a
control character, which the plist refuses) makes the record malformed rather than steering
the watch list or failing install.

A line a run stores names files the tool did not name, so it goes through `shown`, and
status prints what it reads back through `shown` again, for a record an earlier version
wrote.

Importing this module puts the shared `atomic_write` and `stdio_utf8` libraries on
`sys.path` through `ck_libs`, so it imports alone as well as from the entry point.
"""

from __future__ import annotations

import itertools
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TypeGuard

import ck_libs

ck_libs.install(Path(__file__).resolve())

import atomic_write  # noqa: E402 - found only once ck_libs.install above has run
import cw_windows  # noqa: E402 - as above
import stdio_utf8  # noqa: E402 - as above
from ck_config import has_control_character  # noqa: E402 - as above
from ck_discover import REPORT_FOLDERS, WINDOWS_REPORT_FOLDER  # noqa: E402 - as above


def shown(line: str) -> str:
    """`line` safe to print and store: control characters and lone surrogates spelled out.

    A fixed point, so a line already spelled out is unchanged.
    """
    return stdio_utf8.spell_unsafe(stdio_utf8.printable(line))


LAST_RUN_NAME = "last.json"
LOCK_NAME = "run.lock"
STATE_FILE_MODE = 0o600
STATE_DIR_MODE = 0o700
#: Far above any record a run writes (its entries are capped by count and by size below);
#: a larger file is not one of ours and is not parsed, nor written (`RecordTooLarge`).
MAX_RECORD_BYTES = 1024 * 1024
#: How many failure lines a record keeps; the counts stay exact beyond it.
MAX_FAILURES_KEPT = 20
#: How many unreadable-source lines a record keeps; `unreadable_more` counts the rest.
MAX_UNREADABLE_KEPT = 20
_COUNTS = ("copied", "present", "skipped", "failed")
_LISTS = ("unreadable", "failures")
#: Counts an earlier version's record lacks; each reads as 0 when missing.
_OPTIONAL_COUNTS = (
    "pruned",
    "waiting",
    "unreadable_more",
    "discovered_more",
    "unlisted_more",
    "waiting_dumps",
    "no_excerpt",
)
#: Written only when not 0, so a run with nothing waiting, with every source read, with
#: every folder named, and with no dump too big to keep, writes none of these keys.
_OMITTED_AT_ZERO = (
    "waiting",
    "unreadable_more",
    "discovered_more",
    "unlisted_more",
    "waiting_dumps",
    "no_excerpt",
)
#: Optional archive-level pruning counts; omitted when None.
_ARCHIVE_COUNTS = ("archive_total", "archive_retired", "archive_deleted")
#: Keys left out when None: those, and the awake time, which only Windows has.
_OMITTED_AT_NONE = (*_ARCHIVE_COUNTS, "awake_s")
#: How many folder names a record keeps in each of `discovered` and `unlisted`; far above
#: any Mac's count, so a longer list is not one a run wrote.
MAX_DISCOVERY_KEPT = 200
#: The relative name of Application Support itself, which only `unlisted` may hold.
APP_SUPPORT_NAME = "."
#: The most JSON bytes, quotes included, one stored line or folder name may take. Folder
#: names sit near 255 bytes per part, so an ordinary name is far below it.
MAX_ENTRY_JSON_BYTES = 1024
#: Ends a line `clip_line` shortened, so a reader knows the rest was cut.
CLIP_MARK = " [clipped]"


def json_size(text: str) -> int:
    """How many bytes `text` takes as a JSON string, quotes included, as `record_bytes` writes it."""
    return len(json.dumps(text))


def clip_line(line: str) -> str:
    """`line`, cut to end in `CLIP_MARK` when its JSON form is past `MAX_ENTRY_JSON_BYTES`."""
    if json_size(line) <= MAX_ENTRY_JSON_BYTES:
        return line
    budget = MAX_ENTRY_JSON_BYTES - json_size(CLIP_MARK)
    # Each character's own cost, without the two quotes `json_size` adds around it.
    costs = itertools.accumulate(json_size(character) - 2 for character in line)
    kept = sum(1 for total in itertools.takewhile(lambda t: t <= budget, costs))
    return line[:kept] + CLIP_MARK


def fit_names(names: tuple[str, ...]) -> tuple[tuple[str, ...], int]:
    """The names a record keeps, and how many it does not.

    A name past `MAX_ENTRY_JSON_BYTES` is dropped, not clipped, since a clipped path names
    another folder; then at most `MAX_DISCOVERY_KEPT` are kept, in order.
    """
    fitting = tuple(name for name in names if json_size(name) <= MAX_ENTRY_JSON_BYTES)
    kept = fitting[:MAX_DISCOVERY_KEPT]
    return kept, len(names) - len(kept)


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
    #: Files listed but gone before they were read (a source's pruned by macOS): not failures.
    pruned: int = 0
    #: The crash folders discovery found, relative to Application Support.
    discovered: tuple[str, ...] = ()
    #: The folders discovery could not list, by path only, relative to Application Support.
    unlisted: tuple[str, ...] = ()
    #: Files left for a later run, not failures: inbox reports with a start line and no
    #: SUMMARY line yet, and on Windows dumps not settled, or not copied for want of room.
    waiting: int = 0
    #: Unreadable sources past the `MAX_UNREADABLE_KEPT` lines kept in `unreadable`.
    unreadable_more: int = 0
    #: Discovered folders past those named in `discovered`: over the cap, or too long.
    discovered_more: int = 0
    #: Unlisted folders past those named in `unlisted`: over the cap, or too long.
    unlisted_more: int = 0
    #: Total watched source reports (`.ips`, `.hang`, `.dmp`) in the archive at run end.
    archive_total: int | None = None
    #: Archived source reports matched only in a `Retired` source folder.
    archive_retired: int | None = None
    #: Archived source reports missing from all watched sources; None if run was incomplete.
    archive_deleted: int | None = None
    #: How many of `waiting` are dumps; the rest are inbox reports.
    waiting_dumps: int = 0
    #: The seconds this boot had been awake when the run finished; None where not known.
    awake_s: int | None = None
    #: How many of `skipped` are dumps over their size limit that gave no excerpt.
    no_excerpt: int = 0


@dataclass(frozen=True)
class RecordRead:
    """The record as read: None when the file is missing or malformed, and which."""

    record: RunRecord | None
    #: True when the file is there but does not parse as a record.
    malformed: bool = False


class RecordTooLarge(OSError):
    """A record would serialize past `MAX_RECORD_BYTES`, which its reader refuses.

    An `OSError`, like every other failure to write the record, so the run reports it as
    it would an unwritable state folder, and the previous record is left in place.
    """


def record_bytes(record: RunRecord) -> bytes:
    """Serialize `record` as JSON, without `_OMITTED_AT_ZERO` at 0 or `_OMITTED_AT_NONE` at None."""
    data = asdict(record)
    for key in _OMITTED_AT_ZERO:
        if not data[key]:
            del data[key]
    for key in _OMITTED_AT_NONE:
        if data[key] is None:
            del data[key]
    return json.dumps(data, indent=2).encode()


def _is_count(value: object) -> TypeGuard[int]:
    """A non-negative int; JSON `true` loads as a bool, which is an int, so it is refused."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _parse_archive_counts(
    obj: dict[str, object],
) -> tuple[int | None, int | None, int | None] | None:
    """Parse optional archive counts, returning None if mistyped or inconsistent."""
    values: list[int | None] = []
    for key in _ARCHIVE_COUNTS:
        if key not in obj:
            values.append(None)
            continue
        val = obj[key]
        if not _is_count(val):
            return None
        values.append(val)
    total, retired, deleted = values
    if total is None:
        if retired is not None or deleted is not None:
            return None
        return (None, None, None)
    if (retired or 0) + (deleted or 0) > total:
        return None
    return (total, retired, deleted)


def _is_lines(value: object) -> bool:
    """A list of strings."""
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _is_relative_name(text: object) -> TypeGuard[str]:
    """A relative POSIX path with no empty, `.` or `..` part: a recorded folder's shape."""
    if not isinstance(text, str) or not text or text.startswith("/"):
        return False
    return all(part not in ("", ".", "..") for part in text.split("/"))


def is_names(value: object, *, report_folders: bool) -> bool:
    """A capped list of relative names; discovered ones must end in a report folder.

    A discovered name, which install bakes into the plist, also holds no control character
    or DEL, the plist's own refusal (`ck_config.has_control_character`), so such a name
    makes the record malformed rather than failing install. An unlisted name is only
    shown, spelled out, so it is not held to that; an unlisted list may also name
    Application Support itself, as `APP_SUPPORT_NAME`. Shared with the install record,
    which holds discovered names of the same shape.
    """
    if not isinstance(value, list) or len(value) > MAX_DISCOVERY_KEPT:
        return False
    if report_folders:
        return all(
            _is_relative_name(item)
            and not has_control_character(item)
            and item.rsplit("/", 1)[-1] in (*REPORT_FOLDERS, WINDOWS_REPORT_FOLDER)
            for item in value
        )
    return all(item == APP_SUPPORT_NAME or _is_relative_name(item) for item in value)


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
    if not all(_is_count(obj.get(key, 0)) for key in _OPTIONAL_COUNTS):
        return None
    if obj.get("waiting_dumps", 0) > obj.get("waiting", 0):
        return None
    if obj.get("no_excerpt", 0) > obj["skipped"]:
        return None
    if not all(_is_lines(obj.get(key)) for key in _LISTS):
        return None
    if not is_names(obj.get("discovered", []), report_folders=True):
        return None
    if not is_names(obj.get("unlisted", []), report_folders=False):
        return None
    archive_counts = _parse_archive_counts(obj)
    if archive_counts is None:
        return None
    archive_total, archive_retired, archive_deleted = archive_counts
    return RunRecord(
        finished=obj["finished"],
        copied=obj["copied"],
        present=obj["present"],
        skipped=obj["skipped"],
        failed=obj["failed"],
        unreadable=tuple(obj["unreadable"]),
        failures=tuple(obj["failures"]),
        pruned=obj.get("pruned", 0),
        discovered=tuple(obj.get("discovered", [])),
        unlisted=tuple(obj.get("unlisted", [])),
        waiting=obj.get("waiting", 0),
        unreadable_more=obj.get("unreadable_more", 0),
        discovered_more=obj.get("discovered_more", 0),
        unlisted_more=obj.get("unlisted_more", 0),
        archive_total=archive_total,
        archive_retired=archive_retired,
        archive_deleted=archive_deleted,
        waiting_dumps=obj.get("waiting_dumps", 0),
        # One no boot could have reads as unknown, and costs the record nothing else.
        awake_s=cw_windows.usable_awake_s(obj.get("awake_s")),
        no_excerpt=obj.get("no_excerpt", 0),
    )


def write_last_run(state: Path, record: RunRecord) -> None:
    """Replace the last-run record in `state` atomically, creating `state` privately.

    `mkdir`'s mode reaches the leaf only; a run takes its lock in `state` first, and
    `run_lock`'s private mode makes every missing parent 0700 before this is reached.

    :raises RecordTooLarge: the record is past `MAX_RECORD_BYTES`; nothing is written.
    """
    data = record_bytes(record)
    if len(data) > MAX_RECORD_BYTES:
        raise RecordTooLarge(
            f"{LAST_RUN_NAME} would be {len(data)} bytes, past the {MAX_RECORD_BYTES} "
            "its reader accepts; the previous record is kept"
        )
    state.mkdir(parents=True, exist_ok=True, mode=STATE_DIR_MODE)
    atomic_write.replace_bytes(state / LAST_RUN_NAME, data, mode=STATE_FILE_MODE)


def read_last_run(state: Path) -> RecordRead:
    """Read the last-run record in `state`, telling a missing file from a malformed one.

    :raises OSError: the file is there but cannot be read.
    """
    try:
        data = atomic_write.read_bytes_nofollow(
            state / LAST_RUN_NAME, max_bytes=MAX_RECORD_BYTES
        ).data
    except FileNotFoundError:
        return RecordRead(None)
    record = parse_run_record(data)
    return RecordRead(record, malformed=record is None)

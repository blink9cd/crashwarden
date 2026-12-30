"""The record of devicepull's runs, per device, kept as JSON in the state folder.

Each run reads the previous record, updates the entry of every device it tried, drops any
device no longer configured, and replaces the file atomically, after each device and at its
end. `--mode status` reads it back.
The parser treats the file as untrusted: a malformed, oversized or mistyped record yields no
record, and the read says it was malformed, so status can tell it from a missing one.

An error line names output the tool did not write (devicectl's, or a file name from the
device), so it goes through `reason` before it is stored or printed: `shown`, then clipped
to `MAX_REASON_CHARS`, since a device chooses the length of the line its tool fails with.
A record that would still serialize past `MAX_RECORD_BYTES` is never written
(`RecordTooLarge`): the reader would refuse it, and the next run would drop every device's
history with it, so the write fails loudly and the previous record stays.

A copy can fail on this Mac for several files at once, so a record keeps a line for each
(`failures`), at most `MAX_FAILURES_KEPT` and `MAX_FAILURES_BYTES` of them (`kept_failures`),
and counts them all (`failed`). A record written before they existed reads with none, and its
`error` is then its one failure.

Each device's record also keeps its type (`device_type`), read after a successful pull
(`dp_device_type`) and kept when a later read fails; status labels the device with it. A
record written before the type existed reads with none.

Install also writes the time it ran (`installed`, one line), so status can tell an agent
that has not run yet from one that never runs: a device with no successful copy counts from
the later of that time and its first attempt.

Importing this module puts the shared `atomic_write` and `stdio_utf8` libraries on
`sys.path` through `dp_libs`, so it imports alone as well as from the entry point.
"""

from __future__ import annotations

import bisect
import itertools
import json
import os
import stat
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

import dp_libs

dp_libs.install(Path(__file__).resolve(), ("atomic_write", "stdio_utf8"))

import atomic_write  # noqa: E402 - found only once dp_libs.install above has run
import stdio_utf8  # noqa: E402 - as above

LAST_RUN_NAME = "last.json"
LOCK_NAME = "run.lock"
#: The time `--mode install` last ran, as one ISO line.
INSTALLED_NAME = "installed"
#: Far above any time install writes; only this much of the file is ever read.
MAX_INSTALLED_BYTES = 64
STATE_FILE_MODE = 0o600
STATE_DIR_MODE = 0o700
#: Far above any record a run writes; a larger file is not one of ours and is not parsed.
MAX_RECORD_BYTES = 1024 * 1024
#: The longest reason stored or printed: one status line, whatever the device's tool wrote.
MAX_REASON_CHARS = 500
#: How many of one attempt's failures a record keeps; `failed` counts them all.
MAX_FAILURES_KEPT = 20
#: The most bytes they may take in the record, for one device: far above twenty ordinary
#: lines, and small enough that a hostile device's names never fill the record's cap.
MAX_FAILURES_BYTES = 16 * 1024
#: Ends a reason `reason` clipped, so a reader knows the line went on.
CLIPPED_MARK = "..."
#: The last attempt could not copy from the device: unreachable, not paired, devicectl gone.
FAILURE_DEVICE = "device"
#: The last attempt copied, but something on this Mac failed: the flatten, or the temp folder.
FAILURE_LOCAL = "local"
_FAILURES = (None, FAILURE_DEVICE, FAILURE_LOCAL)


def shown(line: str) -> str:
    """`line` safe to print and store: control characters and lone surrogates spelled out.

    A fixed point, so a line already spelled out is unchanged.
    """
    return stdio_utf8.spell_unsafe(stdio_utf8.printable(line))


def reason(text: str) -> str:
    """`text` as `shown` gives it, clipped to at most `MAX_REASON_CHARS` characters.

    The cut falls between two characters of `text`, so an escape `shown` spelled out is
    kept whole or dropped whole, never cut in half; a clipped reason ends `CLIPPED_MARK`.
    `shown` escapes each character on its own and never shortens one, so only the first
    `MAX_REASON_CHARS + 1` characters of `text` can matter. A fixed point, like `shown`.
    """
    whole = shown(text[: MAX_REASON_CHARS + 1])
    if len(whole) <= MAX_REASON_CHARS:
        return whole
    pieces = [shown(char) for char in text[:MAX_REASON_CHARS]]
    # The most whole pieces whose spelled-out length leaves room for the mark.
    ends = list(itertools.accumulate(len(piece) for piece in pieces))
    count = bisect.bisect_right(ends, MAX_REASON_CHARS - len(CLIPPED_MARK))
    return "".join(pieces[:count]) + CLIPPED_MARK


def kept_failures(lines: tuple[str, ...]) -> tuple[str, ...]:
    """The first of `lines` a record keeps, by `MAX_FAILURES_KEPT` and `MAX_FAILURES_BYTES`.

    One line `reason` clipped always fits, so an attempt that failed never keeps none.
    """
    sizes = itertools.accumulate(len(json.dumps(line)) for line in lines)
    fitting = bisect.bisect_right(list(sizes), MAX_FAILURES_BYTES)
    return lines[: min(fitting, MAX_FAILURES_KEPT)]


def read_time(text: str | None) -> datetime | None:
    """`text` as an aware time, or None when it is none or not one (a run writes its offset)."""
    if text is None:
        return None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else None


class RecordTooLarge(OSError):
    """A record would serialize past `MAX_RECORD_BYTES`, which its reader refuses.

    An `OSError`, like every other failure to write the record, so the run reports it as
    it would a full disk, and the previous record is left in place.
    """


@dataclass(frozen=True)
class DeviceRecord:
    """One device's history: when it was tried, when it last copied, and the last outcome."""

    #: The first attempt this record knows of; a device never copied counts from it.
    first_attempt: str
    last_attempt: str
    #: None until a copy has succeeded.
    last_success: str | None
    #: Files the last attempt added to the destination.
    files_added: int
    #: The first line of the last attempt's error, clipped by `reason`; None on success.
    error: str | None
    #: `FAILURE_DEVICE`, `FAILURE_LOCAL`, or None when the last attempt succeeded.
    failure: str | None
    #: What the device is (`AppleTV`, `iPhone`), as last read after a pull; None until then.
    device_type: str | None = None
    #: What failed on this Mac in the last attempt, a line each, as `kept_failures` keeps them.
    failures: tuple[str, ...] = ()
    #: How many failed there, those not kept included.
    failed: int = 0


@dataclass(frozen=True)
class RunRecord:
    """Every configured device's record, by id, as the last write of a run left it."""

    #: When the run ended; in a record written part way, when its latest device was begun.
    finished: str
    devices: Mapping[str, DeviceRecord]


@dataclass(frozen=True)
class RecordRead:
    """The record as read: None when the file is missing or malformed, and which."""

    record: RunRecord | None
    #: True when the file is there but does not parse as a record.
    malformed: bool = False


def record_bytes(record: RunRecord) -> bytes:
    """Serialize `record` as JSON."""
    devices = {key: asdict(value) for key, value in record.devices.items()}
    return json.dumps(
        {"finished": record.finished, "devices": devices}, indent=2
    ).encode()


def _optional_str(value: object) -> bool:
    """A string or None."""
    return value is None or isinstance(value, str)


def _is_count(value: object) -> bool:
    """A non-negative int; JSON `true` loads as a bool, which is an int, so it is refused."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _is_lines(value: object) -> bool:
    """A list of strings."""
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _parse_device(obj: object) -> DeviceRecord | None:
    """One device's record, or None when any field is missing or mistyped."""
    if not isinstance(obj, dict):
        return None
    valid = (
        isinstance(obj.get("first_attempt"), str)
        and isinstance(obj.get("last_attempt"), str)
        and _optional_str(obj.get("last_success"))
        and _optional_str(obj.get("error"))
        and obj.get("failure") in _FAILURES
        and _optional_str(obj.get("device_type"))
        and _is_count(obj.get("files_added"))
        # Added later, so a record without them still reads.
        and _is_lines(obj.get("failures", []))
        and _is_count(obj.get("failed", 0))
    )
    if not valid:
        return None
    return DeviceRecord(
        first_attempt=obj["first_attempt"],
        last_attempt=obj["last_attempt"],
        last_success=obj["last_success"],
        files_added=obj["files_added"],
        error=obj["error"],
        failure=obj["failure"],
        device_type=obj.get("device_type"),
        failures=tuple(obj.get("failures", [])),
        failed=obj.get("failed", 0),
    )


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
    raw = obj.get("devices")
    if not isinstance(raw, dict):
        return None
    devices = {key: _parse_device(value) for key, value in raw.items()}
    parsed = {key: value for key, value in devices.items() if value is not None}
    if len(parsed) != len(devices):
        return None
    return RunRecord(finished=obj["finished"], devices=parsed)


def write_last_run(state: Path, record: RunRecord) -> None:
    """Replace the record in `state` atomically, creating `state` privately.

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
    """Read the record in `state`, telling a missing file from a malformed one.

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


def recorded_types(state: Path) -> dict[str, str]:
    """Each device's recorded type, by id; empty when the record is missing or unreadable.

    Only labels depend on it, so a record that cannot be read costs the labels, never
    the status verdict, which reads the record itself and says what is wrong with it.
    """
    try:
        record = read_last_run(state).record
    except OSError:
        return {}
    if record is None:
        return {}
    return {
        key: value.device_type
        for key, value in record.devices.items()
        if value.device_type is not None
    }


def write_install_time(state: Path, stamp: str) -> None:
    """Replace the install time in `state` atomically, creating `state` privately."""
    state.mkdir(parents=True, exist_ok=True, mode=STATE_DIR_MODE)
    atomic_write.replace_bytes(
        state / INSTALLED_NAME, f"{stamp}\n".encode(), mode=STATE_FILE_MODE
    )


def read_install_time(state: Path) -> str | None:
    """The install time's text, spelled out by `shown`; None when install never wrote one.

    Only the first `MAX_INSTALLED_BYTES` are read, without following symlinks or blocking
    on non-regular files. Status reads the text as a time, and says so when it is not one.

    :raises OSError: the file is there but cannot be read or is not a regular file.
    """
    path = state / INSTALLED_NAME
    if path.is_symlink():
        raise OSError(f"{path} is a link")
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_BINARY", 0)
    )
    try:
        descriptor = os.open(path, flags)
    except FileNotFoundError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise OSError(f"{path} is not a regular file")
        with os.fdopen(descriptor, "rb") as handle:
            descriptor = -1
            data = handle.read(MAX_INSTALLED_BYTES)
    finally:
        if descriptor >= 0:
            os.close(descriptor)
    return shown(data.decode("utf-8", errors="replace").strip())

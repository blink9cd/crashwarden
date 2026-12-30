"""crashsieve's alert record: what the alert agent has already announced, and its last run.

Kept as JSON in crashsieve's state folder (`cs_config.default_state_dir`), beside crashkeep's
own state. It holds the signature IDs and suspect-burst IDs already announced, the report
count last seen for each open-lead signature, a mark per open lead (its report count when
its store entry was last seen to change), the store the last run read (so the session
line can find it), and that run's finish time, problem and last failure notification day.
`reset_pending` marks a record that started fresh but whose run failed before notifying,
so the run that does notify still says the record was reset.

The file is read back from disk, so its parser treats it as untrusted: a record that is
oversized, malformed or mistyped reads as no record at all, and the reader says which, so
the next alert run announces everything currently new once and says why, rather than
failing silently. For the same reason a record is never written past the bound its reader
holds it to: one it could not read back would make every later run start fresh.

The shared `atomic_write` library must already be importable: the caller installs it
through `cs_libs.install` first, as crashsieve.py and the suites do.
"""

from __future__ import annotations

import base64
import errno
import json
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path

import atomic_write

RECORD_NAME = "alerts.json"
LOCK_NAME = "alert.lock"
#: Private locks need POSIX O_NOFOLLOW and ownership; Windows takes a standard byte lock.
PRIVATE_LOCK = hasattr(os, "O_NOFOLLOW")
STATE_FILE_MODE = 0o600
STATE_DIR_MODE = 0o700
#: Far above any record a run writes (one 12-character ID per signature or burst, and a
#: count and a mark per open lead); a larger file is not one of ours and is not parsed.
MAX_RECORD_BYTES = 1024 * 1024
#: The record's format; a file of any other version reads as malformed.
VERSION = 1
#: What `read_alert_record` found: a usable record, no file, or a file it refused.
READ_OK = "ok"
READ_MISSING = "missing"
READ_MALFORMED = "malformed"
_ID = re.compile(r"[0-9a-f]{12}\Z")
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")
_TEXTS = ("store", "finished", "problem")
_MARK_KEYS = frozenset({"count", "entry"})
_KEYS = frozenset(
    {
        "version",
        "signatures",
        "bursts",
        "leads",
        "lead_marks",
        "failure_notified",
        *_TEXTS,
    }
)
#: Each present only when it says something, so a record without it keeps the bytes it
#: always had.
_RESET = "reset_pending"
_OVERFLOW = "overflow"
_PACKED = "packed"
_OPTIONAL = frozenset({_RESET, _OVERFLOW, _PACKED})
#: A day and the digest `cs_alert_full` made of the findings left out.
_OVERFLOW_TEXT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9a-f]{12}\Z")
#: The lists a packed record holds as one string each: every ID is 6 bytes, 8 characters
#: in base64, where a listed one takes 20.
_PACKED_KEYS = ("bursts", "signatures")
_ID_BYTES = 6
_PACKED_ID_CHARS = 8
#: The share of the bound a packed record leaves free, so that a later problem or store
#: path still fits.
_SPARE = 64


class RecordTooLarge(OSError):
    """A record would be written past `MAX_RECORD_BYTES`, which its reader refuses.

    An `OSError`, like every other failure to write the record, so a caller that does not
    check `fits` first still fails as it would on a full disk.
    """


@dataclass(frozen=True)
class LeadMark:
    """An open lead's report count when its store entry was last seen to change."""

    count: int
    #: `entry_fingerprint` of the lead's store entry at that moment.
    entry: str


@dataclass(frozen=True)
class AlertRecord:
    """What has been announced, and how the last run went; `AlertRecord()` is empty."""

    #: Signatures the store did not know, already announced as new.
    signatures: frozenset[str] = frozenset()
    #: Suspect bursts already announced.
    bursts: frozenset[str] = frozenset()
    #: Each open-lead signature's report count at the last run.
    leads: Mapping[str, int] = field(default_factory=dict)
    #: Each open-lead signature's mark: its count when its entry last changed.
    lead_marks: Mapping[str, LeadMark] = field(default_factory=dict)
    #: The store the last run read, absolute; empty before the first run.
    store: str = ""
    #: When the last run finished, ISO 8601 with its UTC offset; empty before the first.
    finished: str = ""
    #: Why the last run could not alert; empty when it could.
    problem: str = ""
    #: The day (YYYY-MM-DD) a failure notification was last shown; empty when never.
    failure_notified: str = ""
    #: The record was missing or refused and no notification has said so yet.
    reset_pending: bool = False
    #: The day and a digest of the findings announced that day that a full record could
    #: not hold (`cs_alert_full`); empty when it held them all.
    overflow: str = ""


@dataclass(frozen=True)
class RecordRead:
    """A record as read, and whether the file was there and usable."""

    record: AlertRecord
    state: str

    @property
    def fresh(self) -> bool:
        """True when the file was missing or refused, so the record starts empty."""
        return self.state != READ_OK


def _pack(ids: frozenset[str]) -> str:
    """The IDs, sorted, as one base64 string."""
    return base64.b64encode(bytes.fromhex("".join(sorted(ids)))).decode("ascii")


def _serialized(record: AlertRecord, *, packed: bool) -> bytes:
    """`record` as ASCII JSON, its announced IDs listed, or packed when `packed`."""
    document: dict[str, object] = {
        "version": VERSION,
        "signatures": sorted(record.signatures),
        "bursts": sorted(record.bursts),
        "leads": dict(sorted(record.leads.items())),
        "lead_marks": {
            signature: {"count": mark.count, "entry": mark.entry}
            for signature, mark in sorted(record.lead_marks.items())
        },
        "store": record.store,
        "finished": record.finished,
        "problem": record.problem,
        "failure_notified": record.failure_notified,
    }
    if record.reset_pending:
        document[_RESET] = True
    if record.overflow:
        document[_OVERFLOW] = record.overflow
    if packed:
        document |= {"signatures": [], "bursts": []}
        document[_PACKED] = {
            "bursts": _pack(record.bursts),
            "signatures": _pack(record.signatures),
        }
    return json.dumps(document, indent=2, ensure_ascii=True).encode("ascii") + b"\n"


def record_bytes(record: AlertRecord) -> bytes:
    """Serialize `record` as ASCII JSON, every collection sorted, so equal records match.

    Its announced IDs are listed, or packed when the listed form passes the bound.
    """
    listed = _serialized(record, packed=False)
    if len(listed) <= MAX_RECORD_BYTES:
        return listed
    return _serialized(record, packed=True)


def fits(record: AlertRecord) -> bool:
    """True when `record` is within `MAX_RECORD_BYTES` with its IDs listed: not full."""
    return len(_serialized(record, packed=False)) <= MAX_RECORD_BYTES


def fits_packed(record: AlertRecord) -> bool:
    """True when `record` can be written at all, in either form, so it reads back."""
    return len(record_bytes(record)) <= MAX_RECORD_BYTES


def packed_room(record: AlertRecord) -> int:
    """How many announced IDs a packed `record` holds beside its other fields."""
    bare = replace(record, signatures=frozenset(), bursts=frozenset())
    free = MAX_RECORD_BYTES - MAX_RECORD_BYTES // _SPARE
    free -= len(_serialized(bare, packed=True))
    return max(free // _PACKED_ID_CHARS, 0)


def _is_count(value: object) -> bool:
    """A non-negative int; JSON `true` loads as a bool, which is an int, so it is refused."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _ids(value: object) -> frozenset[str] | None:
    """`value` as a set of 12-character lowercase hex IDs, or None when it is not one."""
    if not isinstance(value, list) or not all(
        isinstance(item, str) and _ID.match(item) for item in value
    ):
        return None
    return frozenset(value)


def _unpack(value: object) -> dict[str, frozenset[str]] | None:
    """A packed record's IDs under each of its keys, or None when `value` is not that."""
    if not isinstance(value, dict) or set(value) != set(_PACKED_KEYS):
        return None
    unpacked: dict[str, frozenset[str]] = {}
    for key, text in value.items():
        if not isinstance(text, str):
            return None
        try:
            raw = base64.b64decode(text, validate=True)
        except ValueError:
            return None
        if len(raw) % _ID_BYTES:
            return None
        starts = range(0, len(raw), _ID_BYTES)
        unpacked[key] = frozenset(raw[at : at + _ID_BYTES].hex() for at in starts)
    return unpacked


def _leads(value: object) -> dict[str, int] | None:
    """`value` as ID-to-count pairs, or None when it is not one; JSON keys are strings."""
    if not isinstance(value, dict) or not all(
        _ID.match(key) and _is_count(count) for key, count in value.items()
    ):
        return None
    return dict(value)


def _mark(value: object) -> LeadMark | None:
    """`value` as a lead mark, or None unless it is exactly a count and an entry ID."""
    if not isinstance(value, dict) or set(value) != _MARK_KEYS:
        return None
    count, entry = value["count"], value["entry"]
    if not _is_count(count) or not isinstance(entry, str) or not _ID.match(entry):
        return None
    return LeadMark(count, entry)


def _lead_marks(value: object) -> dict[str, LeadMark] | None:
    """`value` as signature-to-mark pairs, or None when it is not one."""
    if not isinstance(value, dict):
        return None
    marks: dict[str, LeadMark] = {}
    for key, raw in value.items():
        mark = _mark(raw)
        if not _ID.match(key) or mark is None:
            return None
        marks[key] = mark
    return marks


def _scalars_ok(obj: dict[str, object]) -> bool:
    """The exact key set, this version, the texts, a day or nothing, and a flag."""
    if set(obj) - _OPTIONAL != _KEYS or not isinstance(obj.get(_RESET, False), bool):
        return False
    if not _is_count(obj["version"]) or obj["version"] != VERSION:
        return False
    if not all(isinstance(obj[key], str) for key in _TEXTS):
        return False
    overflow = obj.get(_OVERFLOW)
    if _OVERFLOW in obj and not (
        isinstance(overflow, str) and _OVERFLOW_TEXT.match(overflow)
    ):
        return False
    notified = obj["failure_notified"]
    return isinstance(notified, str) and (notified == "" or bool(_DAY.match(notified)))


# fuzz-target
def parse_alert_record(data: bytes) -> AlertRecord | None:
    """Parse a record, or return None for anything oversized, malformed or mistyped.

    Never raises: the bytes come from disk, and a refused record only means a fresh start.
    """
    if len(data) > MAX_RECORD_BYTES:
        return None
    try:
        obj = json.loads(data)
    except (ValueError, RecursionError):
        # ValueError covers bad JSON, bad UTF-8 and an over-long integer literal;
        # RecursionError a pathologically nested document.
        return None
    if not isinstance(obj, dict) or not _scalars_ok(obj):
        return None
    signatures, bursts = _ids(obj["signatures"]), _ids(obj["bursts"])
    leads, marks = _leads(obj["leads"]), _lead_marks(obj["lead_marks"])
    packed = _unpack(obj.get(_PACKED, {"bursts": "", "signatures": ""}))
    if signatures is None or bursts is None or leads is None or marks is None:
        return None
    if packed is None:
        return None
    return AlertRecord(
        signatures=signatures | packed["signatures"],
        bursts=bursts | packed["bursts"],
        leads=leads,
        lead_marks=marks,
        store=obj["store"],
        finished=obj["finished"],
        problem=obj["problem"],
        failure_notified=obj["failure_notified"],
        reset_pending=obj.get(_RESET, False),
        overflow=obj.get(_OVERFLOW, ""),
    )


def read_alert_record(state: Path) -> RecordRead:
    """The record in `state`, or an empty one saying whether the file was missing or refused.

    :raises OSError: the file exists but cannot be read (a permission refused, say).
    """
    if state.exists() and not state.is_dir():
        raise NotADirectoryError(errno.ENOTDIR, "not a directory", str(state))
    try:
        data = atomic_write.read_bytes_nofollow(
            state / RECORD_NAME, max_bytes=MAX_RECORD_BYTES
        ).data
    except FileNotFoundError:
        return RecordRead(AlertRecord(), READ_MISSING)
    record = parse_alert_record(data)
    if record is None:
        return RecordRead(AlertRecord(), READ_MALFORMED)
    return RecordRead(record, READ_OK)


def write_alert_record(state: Path, record: AlertRecord) -> None:
    """Replace the record in `state` atomically, creating `state` privately.

    `mkdir`'s mode reaches the leaf only; an alert run takes its lock in `state` first,
    and `run_lock`'s private mode makes every missing parent 0700 before this is reached.

    :raises RecordTooLarge: the record is past `MAX_RECORD_BYTES`; nothing is written.
    """
    data = record_bytes(record)
    if len(data) > MAX_RECORD_BYTES:
        raise RecordTooLarge(
            f"the alert record would be {len(data)} bytes, past the {MAX_RECORD_BYTES} "
            "it can read back"
        )
    state.mkdir(parents=True, exist_ok=True, mode=STATE_DIR_MODE)
    atomic_write.replace_bytes(state / RECORD_NAME, data, mode=STATE_FILE_MODE)

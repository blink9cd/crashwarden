"""Claims: a tool's statement that a crash it caused is its own.

A claim is a small JSON file another tool drops into crashkeep's inbox (crashkeep archives it
beside the reports). This module is the contract's reader; the contract itself is documented
in crashsieve.md, with samples other tools test against. A claim matches a report on pid,
process name, and time together, never on pid alone: pids are reused.

The reader is strict, as `cs_store` is: an unknown or repeated key, a mistyped value, `NaN`
or an infinity, a NUL, a lone surrogate, or a home-folder path in any text value refuses the
whole claim, and the refusal is a reason
string, never an exception. Every file is read through `cs_read`, never through a link or
on a pipe, and never past `MAX_CLAIM_BYTES`.

The `atomic_write` library must already be importable: the caller installs it through
`cs_libs.install` first.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

import cs_store
from cs_read import OverCap, read_capped
from cs_row import Row, Unreadable, capture_time

#: The name every claim file ends in.
CLAIM_SUFFIX = ".claim.json"
#: The largest claim file read; a claim is a few hundred bytes.
MAX_CLAIM_BYTES = 64 * 1024
#: ReportCrash can stamp a report just after the claimed child ends.
CLAIM_GRACE = timedelta(seconds=60)
#: The one contract version this reader takes.
_FORMAT = 1
#: Every key a claim may hold; `link` alone may be absent.
_KEYS = ("format", "producer", "process", "pid", "started", "ended", "bucket", "link")
#: The keys that must be non-empty text.
_STRINGS = ("producer", "process", "bucket")
#: What a refused claim file reads as when it is over the cap.
_TOO_LARGE = f"claim larger than {MAX_CLAIM_BYTES} bytes"


@dataclass(frozen=True)
class Claim:
    """One parsed claim."""

    producer: str
    process: str
    pid: int
    started: datetime
    ended: datetime
    bucket: str
    link: str


def _is_text(value: object) -> bool:
    """Whether `value` is a string with no NUL and no lone surrogate."""
    if not isinstance(value, str) or "\x00" in value:
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        # A lone surrogate (JSON's `\ud800`) is a str but not Unicode text.
        return False
    return True


def _is_whole(value: object) -> bool:
    """Whether `value` is an integer and not a bool (bool is an int subclass)."""
    return isinstance(value, int) and not isinstance(value, bool)


def _moment(raw: dict[str, object], key: str) -> datetime | str:
    """An ISO 8601 time with an offset, or the refusal."""
    value = raw.get(key)
    try:
        moment = datetime.fromisoformat(value) if isinstance(value, str) else None
    except ValueError:
        moment = None
    if moment is None or moment.tzinfo is None:
        return f"`{key}` must be an ISO 8601 time with an offset"
    return moment


class _Repeats:
    """An `object_pairs_hook` that builds each object and notes a repeated key.

    It mirrors `cs_sidecar`'s: the repeat is reported only once the whole document has
    parsed, so a syntax error anywhere outranks it.
    """

    def __init__(self) -> None:
        self.found = False

    def __call__(self, pairs: list[tuple[str, object]]) -> dict[str, object]:
        """The object for `pairs`, noting whether a key came twice."""
        built = dict(pairs)
        self.found = self.found or len(built) != len(pairs)
        return built


def _refuse_constant(token: str) -> object:
    """`parse_constant`: `NaN`, `Infinity` and `-Infinity` are not JSON."""
    raise ValueError(f"not JSON: {token}")


def _decode(data: bytes) -> tuple[object, str | None]:
    """The JSON document in `data` and None, or None and the refusal."""
    repeats = _Repeats()
    try:
        raw: object = json.loads(
            data, object_pairs_hook=repeats, parse_constant=_refuse_constant
        )
    except (ValueError, RecursionError):
        # ValueError covers bad JSON, bad UTF-8 and the refused constants;
        # RecursionError, deep nesting.
        return None, "not JSON"
    if repeats.found:
        return None, "a claim may not hold a repeated key"
    return raw, None


def _refusal(raw: dict[str, object]) -> str | None:
    """Why the claim's keys and scalar values are unusable, or None."""
    unknown = sorted(set(raw) - set(_KEYS))
    if unknown:
        return f"unknown key(s): {', '.join(unknown)}"
    fmt = raw.get("format")
    if not _is_whole(fmt) or fmt != _FORMAT:
        return f"`format` must be {_FORMAT}"
    for key in _STRINGS:
        value = raw.get(key)
        if not _is_text(value) or not value or cs_store.holds_home_path(str(value)):
            return f"`{key}` must be a non-empty string with no home-folder path"
    pid = raw.get("pid")
    # bool is an int subclass, and `True` is not a pid.
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return "`pid` must be a positive integer"
    link = raw.get("link", "")
    if not _is_text(link) or cs_store.holds_home_path(str(link)):
        return "`link` must be a string with no home-folder path"
    return None


# fuzz-target
def parse_claim(data: bytes) -> Claim | str:
    """Parse one claim file's bytes; never raises, a str return is the refusal."""
    if len(data) > MAX_CLAIM_BYTES:
        return _TOO_LARGE
    raw, bad = _decode(data)
    if bad is not None:
        return bad
    if not isinstance(raw, dict):
        return "a claim must be an object"
    refusal = _refusal(raw)
    if refusal is not None:
        return refusal
    started = _moment(raw, "started")
    if isinstance(started, str):
        return started
    ended = _moment(raw, "ended")
    if isinstance(ended, str):
        return ended
    if ended < started:
        return "`ended` is before `started`"
    return Claim(
        producer=raw["producer"],
        process=raw["process"],
        pid=raw["pid"],
        started=started,
        ended=ended,
        bucket=raw["bucket"],
        link=raw.get("link", ""),
    )


def _claim_files(paths: Sequence[Path]) -> list[Path]:
    """Every claim file named or under a named folder, in a stable order."""
    found: list[Path] = []
    for path in paths:
        if path.is_dir():
            found.extend(sorted(path.rglob(f"*{CLAIM_SUFFIX}")))
        elif path.name.endswith(CLAIM_SUFFIX):
            found.append(path)
    return found


def _read_claim(path: Path) -> Claim | str:
    """One claim file, parsed, or why it is unusable; the read reasons match reports'."""
    try:
        data = read_capped(path, MAX_CLAIM_BYTES).data
    except OverCap:
        return _TOO_LARGE
    except OSError as exc:
        return f"could not read: {exc.strerror or exc}"
    return parse_claim(data)


def collect_claims(
    paths: Sequence[Path],
) -> tuple[tuple[Claim, ...], tuple[Unreadable, ...]]:
    """Read every claim under `paths`; a bad one is reported, never fatal."""
    claims: list[Claim] = []
    bad: list[Unreadable] = []
    for path in _claim_files(paths):
        parsed = _read_claim(path)
        if isinstance(parsed, str):
            bad.append(Unreadable(str(path), parsed))
        else:
            claims.append(parsed)
    return tuple(claims), tuple(bad)


def claim_for(row: Row, claims: Sequence[Claim]) -> Claim | None:
    """The first claim covering this report, or None (no pid, no time, or no match)."""
    when = capture_time(row)
    if not row.pid or when is None:
        return None
    for claim in claims:
        if (
            str(claim.pid) == row.pid
            and claim.process == row.process
            and claim.started <= when
            # Compare the difference, never `ended + CLAIM_GRACE` or `when - CLAIM_GRACE`:
            # either overflows a datetime near year 9999 or year 1, a difference never does.
            and when - claim.ended <= CLAIM_GRACE
        ):
            return claim
    return None

"""Device snoozes: a device knowingly out of reach stops making status need attention.

A snooze is kept per device id in `snoozes.json` in the state folder, as the time it
started (`since`) and the time it ends (`until`). It lifts on whichever comes first: the
device's next successful copy (a run clears it, and status treats a copy after `since` as
lifting it even before that), or its end. A snooze that ended with the device still not
copied has lapsed: status needs attention again, and says when the snooze started.

Snoozing a device already snoozed keeps its `since`, so the lapsed wording names the first
snooze of the stretch; one a copy has voided starts afresh. The file is read as untrusted
(`parse_snoozes`), replaced atomically at mode `0600`, and every read-modify-write holds
`snooze.lock`, so a run clearing a snooze and a person setting one never lose each other's
change. That lock is separate from the run lock, since a run can hold its own for an hour.

A file no one can read or parse is moved aside by `reset`, whole, and never deleted.

Importing this module puts the shared `atomic_write` library on `sys.path` through
`dp_libs`, so it imports alone as well as from the entry point.
"""

from __future__ import annotations

import json
import os
import time
from collections.abc import Callable, Iterable, Mapping
from contextlib import AbstractContextManager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

import dp_libs

dp_libs.install(Path(__file__).resolve(), ("atomic_write",))

import atomic_write  # noqa: E402 - found only once dp_libs.install above has run
import dp_lock  # noqa: E402 - as above
from dp_state import read_time  # noqa: E402 - as above

SNOOZE_NAME = "snoozes.json"
SNOOZE_LOCK_NAME = "snooze.lock"
STATE_FILE_MODE = 0o600
STATE_DIR_MODE = 0o700
#: Far above any file a snooze writes; a larger file is not ours and is not parsed.
MAX_SNOOZE_BYTES = 64 * 1024
#: The days `--mode snooze` gives when none are asked for, and the range it accepts.
DEFAULT_DAYS = 14
MIN_DAYS = 1
MAX_DAYS = 90
#: A snooze before its end, the device not copied since it started.
ACTIVE = "active"
#: A snooze past its end, the device still not copied since it started.
LAPSED = "lapsed"
#: What `unsnooze` did: lifted the device's snooze, found none, or found none in a
#: malformed file, which it replaced with an empty one.
UNSNOOZED = "unsnoozed"
NOT_SNOOZED = "not snoozed"
REPLACED = "not snoozed; the malformed snooze file was replaced"

#: What a snooze file moved aside is renamed to, before the time it was moved.
ASIDE_PREFIX = f"{SNOOZE_NAME}.bad-"


class SnoozeBusy(OSError):
    """The snooze lock stayed held through every wait; nothing was written."""


@dataclass(frozen=True)
class Snooze:
    """One device's snooze: when it started and when it ends, ISO times with offsets."""

    since: str
    until: str


@dataclass(frozen=True)
class SnoozeRead:
    """The snoozes as read, by device id; `malformed` when the file did not parse."""

    snoozes: Mapping[str, Snooze] = field(default_factory=dict)
    malformed: bool = False


def snoozes_bytes(snoozes: Mapping[str, Snooze]) -> bytes:
    """Serialize `snoozes` as JSON."""
    devices = {key: asdict(value) for key, value in snoozes.items()}
    return json.dumps({"devices": devices}, indent=2).encode()


def _parse_entry(obj: object) -> Snooze | None:
    """One snooze, or None when a field is missing or not a string."""
    if not isinstance(obj, dict):
        return None
    since, until = obj.get("since"), obj.get("until")
    if not isinstance(since, str) or not isinstance(until, str):
        return None
    return Snooze(since=since, until=until)


# fuzz-target
def parse_snoozes(data: bytes) -> dict[str, Snooze] | None:
    """Parse a snooze file, or return None for anything malformed."""
    if len(data) > MAX_SNOOZE_BYTES:
        return None
    try:
        obj = json.loads(data)
    except (ValueError, RecursionError):
        # Bad JSON, bad UTF-8 or an over-long integer; or a pathologically nested file.
        return None
    raw = obj.get("devices") if isinstance(obj, dict) else None
    if not isinstance(raw, dict):
        return None
    parsed = {key: _parse_entry(value) for key, value in raw.items()}
    kept = {key: value for key, value in parsed.items() if value is not None}
    return kept if len(kept) == len(parsed) else None


def read_snoozes(state: Path) -> SnoozeRead:
    """The snoozes in `state`: none when there is no file, malformed when it won't parse.

    :raises OSError: the file is there but cannot be read.
    """
    try:
        data = atomic_write.read_bytes_nofollow(
            state / SNOOZE_NAME, max_bytes=MAX_SNOOZE_BYTES
        ).data
    except FileNotFoundError:
        return SnoozeRead()
    parsed = parse_snoozes(data)
    return SnoozeRead({}, malformed=True) if parsed is None else SnoozeRead(parsed)


def write_snoozes(state: Path, snoozes: Mapping[str, Snooze]) -> None:
    """Replace the snooze file in `state` atomically, creating `state` privately."""
    state.mkdir(parents=True, exist_ok=True, mode=STATE_DIR_MODE)
    atomic_write.replace_bytes(
        state / SNOOZE_NAME, snoozes_bytes(snoozes), mode=STATE_FILE_MODE
    )


def _locked(
    state: Path, sleep: Callable[[float], None]
) -> AbstractContextManager[None]:
    """Hold the snooze lock, waiting for a holder to finish (`dp_lock.held`).

    :raises SnoozeBusy: it was still held after the last wait.
    """
    busy = SnoozeBusy("another devicepull is changing the snoozes; try again")
    return dp_lock.held(state, SNOOZE_LOCK_NAME, busy, sleep)


def standing(snooze: Snooze, last_success: str | None, now: datetime) -> str | None:
    """`ACTIVE`, `LAPSED`, or None when a copy since it started voided it.

    A snooze whose own times do not read as times is void too: it cannot say when it
    ends, so it never hides staleness. So is one ending more than `MAX_DAYS` from now,
    which no snooze writes (a hand-edited end), so it cannot hide staleness for good. The
    end is measured from now, not from `since`, because snoozing again keeps `since`, so
    a long stretch of snoozes is legitimate. A last success that does not read as a time
    voids nothing; status says what is wrong with it on its own line.
    """
    since, until = read_time(snooze.since), read_time(snooze.until)
    if since is None or until is None or until - now > timedelta(days=MAX_DAYS):
        return None
    copied = read_time(last_success)
    if copied is not None and copied > since:
        return None
    return ACTIVE if now < until else LAPSED


def snooze(
    state: Path,
    device_id: str,
    days: int,
    now: datetime,
    *,
    last_success: str | None,
    sleep: Callable[[float], None] = time.sleep,
) -> Snooze:
    """Snooze `device_id` for `days` from `now`, keeping a standing snooze's start.

    A malformed file is replaced, keeping none of it: it could not be read anyway.
    """
    with _locked(state, sleep):
        current = dict(read_snoozes(state).snoozes)
        previous = current.get(device_id)
        kept = (
            previous is not None and standing(previous, last_success, now) is not None
        )
        stamp = now.isoformat(timespec="seconds")
        since = previous.since if previous is not None and kept else stamp
        until = (now + timedelta(days=days)).isoformat(timespec="seconds")
        current[device_id] = made = Snooze(since=since, until=until)
        write_snoozes(state, current)
    return made


def unsnooze(
    state: Path, device_id: str, *, sleep: Callable[[float], None] = time.sleep
) -> str:
    """Lift `device_id`'s snooze, saying what was done.

    `UNSNOOZED`; `NOT_SNOOZED`, writing nothing; or `REPLACED`, when the file was
    malformed and is rewritten with the parsed remainder, which is empty.

    :raises OSError: the file cannot be read (`reset` moves it aside), or not written.
    """
    first = read_snoozes(state)
    if not first.malformed and device_id not in first.snoozes:
        return NOT_SNOOZED
    with _locked(state, sleep):
        read = read_snoozes(state)
        current = dict(read.snoozes)
        lifted = current.pop(device_id, None) is not None
        write_snoozes(state, current)
    if lifted:
        return UNSNOOZED
    return REPLACED if read.malformed else NOT_SNOOZED


def _usable(state: Path) -> bool:
    """Whether the snooze file reads and parses; no file at all does."""
    try:
        return not read_snoozes(state).malformed
    except OSError:
        return False


def _aside(state: Path, now: datetime) -> Path:
    """A name in `state` that nothing has, for the file moved aside at `now`."""
    first = state / f"{ASIDE_PREFIX}{now.strftime('%Y%m%dT%H%M%S')}"
    path, count = first, 1
    while os.path.lexists(path):
        count += 1
        path = first.with_name(f"{first.name}-{count}")
    return path


def reset(
    state: Path, now: datetime, *, sleep: Callable[[float], None] = time.sleep
) -> str | None:
    """Move an unusable snooze file aside, so snoozing works again; the name it is kept as.

    None, touching nothing, when the file is usable or absent. Whatever stands in the
    file's place is moved, a folder too, and nothing is deleted or written over.

    :raises OSError: it could not be moved, or the snoozes are being changed.
    """
    if _usable(state):
        return None
    with _locked(state, sleep):
        # Looked at again under the lock: a snooze may have replaced a malformed file.
        if _usable(state):
            return None
        aside = _aside(state, now)
        os.rename(state / SNOOZE_NAME, aside)
    return aside.name


def clear(
    state: Path, copied: Iterable[str], *, sleep: Callable[[float], None] = time.sleep
) -> None:
    """Drop the snoozes of the devices a run just `copied`; no write when none has one."""
    wanted = set(copied)
    if not wanted & set(read_snoozes(state).snoozes):
        return
    with _locked(state, sleep):
        read = read_snoozes(state)
        if read.malformed:
            return
        write_snoozes(
            state,
            {key: value for key, value in read.snoozes.items() if key not in wanted},
        )

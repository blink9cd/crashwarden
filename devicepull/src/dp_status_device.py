"""Judge one device for `--mode status`: its line, its snooze row, and what the line is about.

A device out of reach needs attention once it has had no successful copy for more than
`stale_days`, counted as `_counted_since` says; one whose last attempt failed on this Mac
needs it at once. A snooze is applied to staleness alone.

`mark` names what a line is about for a tray, so a failure already seen stays quiet while it
lasts and a new one never does: a stale device by when it went stale, not by its last
attempt's error, and a failure on this Mac by its error and the last copy that worked, not by
the run. `run_note` says that error and that run, since a line that held either would be a new
one to a reader of the text at every attempt. So a failure that went away and came back is a
new one, since a copy worked between the two, and one that only happened again is not. Each
file that could not be placed is a failure of its own (`_local_failures`).

Pure, as `dp_status.judge` is, which walks the devices with it. Importing this module puts the
shared libraries on `sys.path` first, through `dp_libs`.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Final

import dp_libs

dp_libs.install(Path(__file__).resolve())

import cw_agent  # noqa: E402 - findable only after dp_libs.install
import cw_status  # noqa: E402 - as above
from dp_snooze import ACTIVE, LAPSED, Snooze, standing  # noqa: E402 - after dp_libs
from dp_state import (  # noqa: E402 - as above
    FAILURE_DEVICE,
    FAILURE_LOCAL,
    DeviceRecord,
    RunRecord,
    read_time,
    shown,
)
from launchd_agent import AgentState  # noqa: E402 - findable only after dp_libs.install

#: A `snooze <id>` row's value for a device needing attention for staleness, unsnoozed;
#: a snoozed one's is `until <end>`, a lapsed one's `lapsed <start>`.
SNOOZE_STALE = "stale"
#: What a device's line is: a problem, a healthy finding, or a snooze said, not judged.
ATTENTION = "attention"
HEALTHY = "healthy"
SNOOZED = "snoozed"


#: The random part of a temporary folder's name, which a record written before the folders were
#: numbered may quote.
_WORK_TOKEN: Final = re.compile(r"(?<=/work-)[a-z0-9_]{8}(?=['/]|$)")


@dataclass(frozen=True)
class StatusFacts:
    """What status judges: the agent, the configured devices, the record, and now."""

    #: None when launchd could not be asked at all, or did not answer in time;
    #: `unread` or `late` then names why, so no second line repeats it.
    agent: AgentState | None
    device_ids: tuple[str, ...]
    record: RunRecord | None
    stale_days: int
    #: Timezone-aware, as the run's own clock is, so an age is one subtraction.
    now: datetime
    #: One line per configured destination that is not a folder.
    bad_destinations: tuple[str, ...] = ()
    #: The install time's text, as `dp_state.read_install_time` gives it; None when none.
    installed: str | None = None
    #: One attention line per way the installed agent's plist no longer matches the config
    #: (`dp_agent.drift`).
    agent_problems: tuple[str, ...] = ()
    #: One line per launchd read that failed for any reason but its time limit.
    unread: tuple[str, ...] = ()
    #: Each device's snooze, by id (`dp_snooze`); a device absent here has none.
    snoozes: Mapping[str, Snooze] = dataclasses.field(default_factory=dict)
    #: The attention line when the snooze file is malformed or unreadable, else None;
    #: while set, no snooze is honored.
    snooze_problem: str | None = None
    #: Each device's label (its `name`, else its recorded type), by id, for wording.
    labels: Mapping[str, str] = dataclasses.field(default_factory=dict)
    #: When each device was added, by id (`dp_added`), as written; absent when not known.
    added: Mapping[str, str] = dataclasses.field(default_factory=dict)
    #: One line per launchd read that ran out of time.
    late: tuple[str, ...] = ()
    #: Whether the switch's read is one of them; the state's alone leaves nothing open.
    switch_late: bool = False

    @property
    def may_be_off(self) -> bool:
        """Whether launchd left it open that the agent is off (`cw_agent.may_be_off`)."""
        return cw_agent.may_be_off(self.agent, switch_late=self.switch_late)


#: One device's judgment: its kind (`ATTENTION`, `HEALTHY`, `SNOOZED`), its line, and
#: its `snooze <id>` row value, or None when it offers no snooze.
Judged = tuple[str, str, str | None]


def _clock_start(
    device_id: str, facts: StatusFacts, installed: datetime | None
) -> tuple[datetime, str, str] | None:
    """(when, what, when as written) a device with no copy starts from, or None.

    The later of the install time and the time it was added, so an agent installed long ago
    raises no alarm about a device added today. An added time still to come is ignored: no
    add writes one, and it would hide a device never copied until then.
    """
    starts = []
    if installed is not None:
        starts.append((installed, "install", str(facts.installed)))
    text = facts.added.get(device_id)
    added = read_time(text)
    if text is not None and added is not None and added <= facts.now:
        starts.append((added, "it was added", text))
    return max(starts, default=None)


def _counted_since(
    device_id: str, entry: DeviceRecord, facts: StatusFacts, installed: datetime | None
) -> tuple[str, str]:
    """(what, when) a device's age counts from.

    Its last success when it has one; otherwise the later of `_clock_start` and its first
    attempt, so a reinstall restarts the clock for a device never copied.
    """
    if entry.last_success:
        return "last success", entry.last_success
    first = read_time(entry.first_attempt)
    start = _clock_start(device_id, facts, installed)
    if start is not None and first is not None and start[0] > first:
        return start[1], start[2]
    return "its first attempt", entry.first_attempt


def _local_failures(entry: DeviceRecord) -> tuple[str, ...]:
    """What failed on this Mac, a line each, sorted, so their order is no news.

    Those with no line of their own (past the ones kept, or worded as another is) are one
    more, by their count. A record from before failures were kept has its `error` alone, and
    one with no words at all has one empty line.
    """
    said = entry.failures or (entry.error or "",)
    named = sorted({shown(cw_status.steady_error(line)) for line in said})
    rest = entry.failed - len(named)
    if rest > 0:
        named.append(f"{rest} more failure(s), with no detail kept")
    return tuple(named)


def _local_line(device_id: str, failure: str) -> str:
    """The line of `failure` on this Mac.

    The run is named in a note: this line is a text reader's only cause, and one lasting
    failure would otherwise be a new one after every run.
    """
    reason = f": {failure}" if failure else ""
    return f"{device_id}: the last run failed on this Mac{reason}"


def _device_line(
    device_id: str, entry: DeviceRecord, facts: StatusFacts, installed: datetime | None
) -> tuple[bool, str]:
    """(needs attention, line) for one device's record."""
    since_label, since_text = _counted_since(device_id, entry, facts, installed)
    since = read_time(since_text)
    if since is None:
        return True, f"{device_id}: the time {since_text!r} cannot be read as a time"
    if entry.failure == FAILURE_LOCAL:
        first, *others = _local_failures(entry)
        more = max(entry.failed - 1, len(others))
        rest = f", and {more} more" if more else ""
        return True, f"{_local_line(device_id, first)}{rest}"
    if _is_stale(device_id, entry, facts, installed):
        what = (
            f"no successful copy since {since_text}"
            if entry.last_success
            else f"never copied since {since_label}, {since_text}"
        )
        return True, f"{device_id}: {what}, over {facts.stale_days} days ago"
    reason = f": {cw_status.steady_error(entry.error)}" if entry.error else ""
    if entry.last_success is None:
        return False, (
            f"{device_id}: not copied yet; counting since {since_label}, "
            f"{since_text}{reason}"
        )
    if entry.error:
        return False, (
            f"{device_id}: last copied {since_text}; the last attempt could not be "
            f"reached{reason}"
        )
    return False, f"{device_id}: last copied {since_text}"


def _who(device_id: str, facts: StatusFacts) -> str:
    """The device as a snooze line names it: its id, then its label when it has one."""
    label = facts.labels.get(device_id)
    return f"{device_id} ({label})" if label else device_id


def _is_stale(
    device_id: str, entry: DeviceRecord, facts: StatusFacts, installed: datetime | None
) -> bool:
    """Whether the device needs attention for staleness alone, and for nothing else.

    The one staleness rule: `_device_line` words it, and a snooze is applied to it alone.
    """
    if entry.failure == FAILURE_LOCAL:
        return False
    since = read_time(_counted_since(device_id, entry, facts, installed)[1])
    return since is not None and facts.now - since > timedelta(days=facts.stale_days)


def _judged_device(
    device_id: str, entry: DeviceRecord, facts: StatusFacts, installed: datetime | None
) -> Judged:
    """One recorded device's judgment, a snooze applied to its staleness alone.

    A snooze in effect says the device instead of judging it, unless it needs attention
    for something besides staleness; a lapsed one is attention again only while the
    device is stale, worded with the snooze's start.
    """
    attention, line = _device_line(device_id, entry, facts, installed)
    stale = _is_stale(device_id, entry, facts, installed)
    snooze = None if facts.snooze_problem else facts.snoozes.get(device_id)
    state = None if snooze is None else standing(snooze, entry.last_success, facts.now)
    if snooze is None or state is None or (state == LAPSED and not stale):
        return (
            (ATTENTION if attention else HEALTHY),
            line,
            (SNOOZE_STALE if stale else None),
        )
    last = (
        f"last success {entry.last_success}" if entry.last_success else "never copied"
    )
    if state == ACTIVE and (stale or not attention):
        return (
            SNOOZED,
            (f"{_who(device_id, facts)}: snoozed until {snooze.until}; {last}"),
            f"until {snooze.until}",
        )
    if state == ACTIVE:
        return ATTENTION, line, f"until {snooze.until}"
    return (
        ATTENTION,
        (
            f"{_who(device_id, facts)}: snoozed since {snooze.since}, the snooze ended "
            f"{snooze.until}, and it is still not copied; "
            f"{line.removeprefix(f'{device_id}: ')}"
        ),
        f"lapsed {snooze.since}",
    )


def _unattempted_line(
    device_id: str, facts: StatusFacts, installed: datetime | None
) -> tuple[bool, str]:
    """(needs attention, line) for a configured device with no record yet."""
    start = _clock_start(device_id, facts, installed)
    if start is None:
        return True, (
            f"{device_id}: no copy attempted, and no readable install time; "
            "run --mode install again to start the clock"
        )
    since, what, text = start
    if facts.now - since > timedelta(days=facts.stale_days):
        return True, (
            f"{device_id}: no copy attempted since {what}, {text}, over "
            f"{facts.stale_days} days ago; the agent's log says why"
        )
    return False, f"{device_id}: pending, no copy attempted since {what}, {text}"


def judged(
    device_id: str,
    entry: DeviceRecord | None,
    facts: StatusFacts,
    installed: datetime | None,
) -> Judged:
    """One device's judgment; one never attempted is never snoozed: the agent is at fault."""
    if entry is not None:
        return _judged_device(device_id, entry, facts, installed)
    attention, line = _unattempted_line(device_id, facts, installed)
    return (ATTENTION if attention else HEALTHY), line, None


def _fails_here(
    device_id: str, entry: DeviceRecord, facts: StatusFacts, installed: datetime | None
) -> bool:
    """Whether the device's line is its last attempt's failure on this Mac."""
    since = _counted_since(device_id, entry, facts, installed)[1]
    return entry.failure == FAILURE_LOCAL and read_time(since) is not None


def _local_mark(device_id: str, entry: DeviceRecord) -> cw_status.Mark:
    """The mark of a failure on this Mac: the device, its last copy, and each error."""
    copied = f"the copy at {entry.last_success}" if entry.last_success else "no copy"
    head = f"{device_id}: failed on this Mac since {copied}: "
    failures = _local_failures(entry)
    causes = [head + _WORK_TOKEN.sub("", failure) for failure in failures]
    if len(causes) == 1:
        return cw_status.Mark(causes[0])
    return cw_status.Mark(
        head + "; ".join(_WORK_TOKEN.sub("", failure) for failure in failures),
        causes=tuple(causes),
        lines=tuple(_local_line(device_id, failure) for failure in failures),
    )


def run_note(
    device_id: str,
    entry: DeviceRecord | None,
    facts: StatusFacts,
    installed: datetime | None,
) -> str | None:
    """The note saying what a device's line leaves out, since each attempt may change it.

    That is the run of a failure on this Mac, and a stale device's last error.
    """
    if entry is None:
        return None
    if _fails_here(device_id, entry, facts, installed):
        return f"{device_id}: the last run was at {entry.last_attempt}"
    if entry.error and _is_stale(device_id, entry, facts, installed):
        error = cw_status.steady_error(entry.error)
        return f"{device_id}: the last attempt could not be reached: {error}"
    return None


def unreachable(facts: StatusFacts) -> tuple[str, ...]:
    """The devices whose last attempt did not reach them.

    Such an attempt tried nothing on this Mac, so it says nothing of a failure there before
    it, and a client must not take that failure for mended.
    """
    devices = facts.record.devices if facts.record is not None else {}
    return tuple(
        device_id
        for device_id in facts.device_ids
        if device_id in devices and devices[device_id].failure == FAILURE_DEVICE
    )


def mark(
    device_id: str,
    entry: DeviceRecord | None,
    facts: StatusFacts,
    installed: datetime | None,
) -> cw_status.Mark | None:
    """The mark of a device failing on this Mac or stale, else None: its line is its cause.

    Staleness is one failure from the last copy until the next, whatever each attempt's
    error, as one snooze covers it; a snooze that ends on it still not copied is a new one.
    """
    if entry is None:
        return None
    if _fails_here(device_id, entry, facts, installed):
        return _local_mark(device_id, entry)
    if not _is_stale(device_id, entry, facts, installed):
        return None
    what, since = _counted_since(device_id, entry, facts, installed)
    cause = f"{device_id}: not copied since {what}, {since}"
    snooze = None if facts.snooze_problem else facts.snoozes.get(device_id)
    if snooze and standing(snooze, entry.last_success, facts.now) == LAPSED:
        cause += f"; the snooze ended {snooze.until}"
    return cw_status.Mark(cause, snooze=device_id)


def uncopied(
    device_id: str,
    entry: DeviceRecord | None,
    facts: StatusFacts,
    installed: datetime | None,
) -> bool:
    """Whether the device only lacks a recent copy, which a switched-off agent explains."""
    return entry is None or _is_stale(device_id, entry, facts, installed)

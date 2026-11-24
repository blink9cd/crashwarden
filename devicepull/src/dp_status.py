"""Judge devicepull's health for `--mode status`: 0 healthy, 1 needs attention, 2 unjudged.

A device that cannot be reached is normal for a day or two (asleep, away, on another
network), so it only needs attention once it has had no successful copy for more than
`stale_days`. A device never copied counts from the later of the install time and its
first attempt; one never attempted counts from the install time, and is pending, which is
healthy, until `stale_days` have passed. So an agent that never runs, or whose every run
dies before the record is written, needs attention rather than reading pending forever.
Never attempted with no install time recorded needs attention at once (install again to
start the clock); with the agent not installed at all, status cannot judge. A failure on
this Mac on the last attempt needs attention at once, as does a destination that is not a
folder, since every run would then refuse to start. So does an installed plist whose daily
time no longer matches the config's (`dp_agent.drift`). An installed agent switched off in
launchd (`--mode disable`) is `off`, exit 0, decided by the caller before any of these is
judged (`off_verdict`), so `judge` never sees one.

`judge` is pure: the caller gathers the facts (the agent's state from launchd, the record,
the destinations that are not folders, the time now) and prints the verdict's lines, each
spelled out by `dp_state.shown`.

Importing this module puts the shared libraries on `sys.path` first, through `dp_libs`, so
it imports alone as well as from the tool or the suite.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from types import MappingProxyType

import dp_libs

dp_libs.install(Path(__file__).resolve())

import cw_status  # noqa: E402 - findable only after dp_libs.install
import dp_device_type  # noqa: E402 - after dp_libs, as the imports around it
from dp_config import Device  # noqa: E402 - after dp_libs, as the imports around it
from dp_state import read_install_time, read_last_run, recorded_types  # noqa: E402 - after dp_libs
from dp_state import FAILURE_LOCAL, DeviceRecord, RunRecord, shown  # noqa: E402 - after dp_libs
from launchd_agent import AgentState  # noqa: E402 - findable only after dp_libs.install

EXIT_HEALTHY = 0
EXIT_ATTENTION = 1
EXIT_UNJUDGED = 2
#: The one text line of a healthy verdict with nothing to list: every device switched off.
HEALTHY_SUMMARY = "healthy"
#: The label of the row giving the newest copy; it starts unlike "device ", so a client
#: never reads it as a device's switch.
LAST_PULL_LABEL = "last pull"
#: The last pull's value when no device counted has ever been copied.
NEVER_PULLED = "never"


@dataclass(frozen=True)
class StatusFacts:
    """What status judges: the agent, the configured devices, the record, and now."""

    #: None when launchd could not be asked at all; `agent_problems` then names why, so
    #: no second "answer was unknown" line repeats it.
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
    #: One attention line per problem with the installed agent: a way its plist no longer
    #: matches the config (`dp_agent.drift`), or a switch launchd's answer left unread.
    agent_problems: tuple[str, ...] = ()


@dataclass(frozen=True)
class Verdict:
    """The exit code and the lines to print; `off` marks a switched-off agent (exit 0)."""

    code: int
    lines: tuple[str, ...]
    off: bool = False


def _time(text: str) -> datetime | None:
    """`text` as an aware time, or None when it is not one (a run writes its offset)."""
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    return moment if moment.tzinfo is not None else None


def _counted_since(
    entry: DeviceRecord, facts: StatusFacts, installed: datetime | None
) -> tuple[str, str]:
    """(what, when) a device's age counts from.

    Its last success when it has one; otherwise the later of the install time and its
    first attempt, so a reinstall restarts the clock for a device never copied.
    """
    if entry.last_success:
        return "last success", entry.last_success
    first = _time(entry.first_attempt)
    if installed is not None and first is not None and installed > first:
        return "install", str(facts.installed)
    return "its first attempt", entry.first_attempt


def _device_line(
    device_id: str, entry: DeviceRecord, facts: StatusFacts, installed: datetime | None
) -> tuple[bool, str]:
    """(needs attention, line) for one device's record."""
    since_label, since_text = _counted_since(entry, facts, installed)
    since = _time(since_text)
    if since is None:
        return True, f"{device_id}: the time {since_text!r} cannot be read as a time"
    reason = f": {entry.error}" if entry.error else ""
    if entry.failure == FAILURE_LOCAL:
        return True, f"{device_id}: the last run failed on this Mac{reason}"
    if facts.now - since > timedelta(days=facts.stale_days):
        what = (
            f"no successful copy since {since_text}"
            if entry.last_success
            else f"never copied since {since_label}, {since_text}"
        )
        return True, f"{device_id}: {what}, over {facts.stale_days} days ago{reason}"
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


def _unattempted_line(
    device_id: str, facts: StatusFacts, installed: datetime | None
) -> tuple[bool, str]:
    """(needs attention, line) for a configured device with no record yet."""
    if installed is None:
        return True, (
            f"{device_id}: no copy attempted, and no readable install time; "
            "run --mode install again to start the clock"
        )
    if facts.now - installed > timedelta(days=facts.stale_days):
        return True, (
            f"{device_id}: no copy attempted since install, {facts.installed}, over "
            f"{facts.stale_days} days ago; the agent's log says why"
        )
    return (
        False,
        f"{device_id}: pending, no copy attempted since install, {facts.installed}",
    )


def _install_time(facts: StatusFacts, problems: list[str]) -> datetime | None:
    """The install time, or None; an install time that is not a time is a problem."""
    if facts.installed is None:
        return None
    installed = _time(facts.installed)
    if installed is None:
        problems.append(
            f"the install time {facts.installed!r} cannot be read as a time; run "
            "--mode install again"
        )
    return installed


def _lines(facts: StatusFacts) -> tuple[list[str], list[str]]:
    """(problems, healthy lines) over the agent, the destinations, and every device."""
    problems = [*facts.bad_destinations, *facts.agent_problems]
    if facts.agent is AgentState.UNKNOWN:
        problems.insert(0, "launchd's answer about the agent was unknown")
    installed = _install_time(facts, problems)
    healthy: list[str] = []
    devices = facts.record.devices if facts.record is not None else {}
    for device_id in facts.device_ids:
        entry = devices.get(device_id)
        attention, line = (
            _unattempted_line(device_id, facts, installed)
            if entry is None
            else _device_line(device_id, entry, facts, installed)
        )
        (problems if attention else healthy).append(line)
    return problems, healthy


def device_rows(
    devices: Sequence[Device], types: Mapping[str, str] = MappingProxyType({})
) -> tuple[cw_status.Row, ...]:
    """One status row per device, in config order: `device <id>`, `on|off <route>`.

    The value ends with a space and a label when the device has one: its config `name`,
    else its type from `types`, cleaned by `dp_device_type.clean_label`. A client (a
    menu-bar app, say) lists devices from these rows and accepts exactly two strings per
    row, so their shape is a contract, not a format to tidy: the route is one word, and
    the label all the rest.
    """
    return tuple(_device_row(device, types) for device in devices)


def _device_row(device: Device, types: Mapping[str, str]) -> cw_status.Row:
    """One device's row: its switch, its route, and its label when it has one."""
    value = f"{'on' if device.enabled else 'off'} {device.route}"
    label = dp_device_type.clean_label(device.name or types.get(device.id))
    return (f"device {device.id}", value if label is None else f"{value} {label}")


def last_pull_row(devices: Sequence[Device], record: RunRecord | None) -> cw_status.Row:
    """The `last pull` row: the newest last success among the devices counted, or never.

    The devices counted are those switched on in the config, or every configured device
    when none is on, so a switched-off agent or device still has a last pull. The value
    is the record's own text for that success (local time with its offset, as a run
    writes it), compared by instant; a time that cannot be read is passed over. It never
    names a device: it is the last pull overall.
    """
    counted = [device.id for device in devices if device.enabled] or [
        device.id for device in devices
    ]
    entries = record.devices if record is not None else {}
    copies = [
        (moment, text)
        for text in (entries[key].last_success for key in counted if key in entries)
        if text is not None and (moment := _time(text)) is not None
    ]
    newest = max(copies)[1] if copies else NEVER_PULLED
    return (LAST_PULL_LABEL, newest)


def _last_pull_rows(
    devices: Sequence[Device], state: Path
) -> tuple[cw_status.Row, ...]:
    """The `last pull` row from the record in `state`; none when it cannot be read.

    An unreadable or malformed record is unknown, not never, so the row is left out and
    a client shows no time; the verdict, which reads the record itself, says what is wrong.
    No configured device (no config, or one that does not load) leaves it out too: there
    is nothing it could be the last pull of.
    """
    if not devices:
        return ()
    try:
        read = read_last_run(state)
    except OSError:
        return ()
    if read.malformed:
        return ()
    return (last_pull_row(devices, read.record),)


def status_record(state: Path) -> RunRecord | None | Verdict:
    """The record in `state` (None before any run), or exit 1 when unreadable or malformed.

    devicepull writes the record itself, so one it cannot read is a fault to fix, not a
    state with nothing to judge yet: it needs attention, as crashkeep's does.
    """
    try:
        read = read_last_run(state)
    except OSError as exc:
        return Verdict(EXIT_ATTENTION, (f"the record cannot be read: {exc}",))
    if read.malformed:
        return Verdict(
            EXIT_ATTENTION, ("the record is malformed; the next run replaces it",)
        )
    return read.record


def status_install_time(state: Path) -> str | None | Verdict:
    """The install time's text in `state` (None when never written), or exit 2 unreadable."""
    try:
        return read_install_time(state)
    except OSError as exc:
        return Verdict(EXIT_UNJUDGED, (f"the install time cannot be read: {exc}",))


def text_lines(verdict: Verdict) -> tuple[str, ...]:
    """The lines text status prints: the verdict's, else the healthy summary alone.

    Healthy has one line per device judged, so with every device switched off it has
    none, and status would print nothing at all; the summary stands in. The JSON form
    needs no stand-in, since its object always carries a verdict and a summary.
    """
    return verdict.lines or (HEALTHY_SUMMARY,)


def off_verdict() -> Verdict:
    """The verdict of an agent switched off in launchd: `off`, exit 0, one summary line."""
    return Verdict(EXIT_HEALTHY, (cw_status.OFF_SUMMARY,), off=True)


def status_report(
    tool: str, verdict: Verdict, devices: Sequence[Device], state: Path
) -> cw_status.StatusReport:
    """The JSON report: one row per device, then the last pull, whatever the verdict.

    A client lists the devices from these rows, so they are there even when the agent is
    switched off or something needs attention. Each row's label comes from the types
    recorded in `state`.
    """
    rows = device_rows(devices, recorded_types(state)) + _last_pull_rows(devices, state)
    if verdict.off:
        return cw_status.off_report(tool, rows)
    report = cw_status.report_from_lines(tool, verdict.code, verdict.lines)
    return dataclasses.replace(report, rows=rows + report.rows)


def judge(facts: StatusFacts) -> Verdict:
    """Turn the facts into an exit code and one line per finding, each spelled out.

    A switched-off agent never reaches here: the caller decides off first. With the agent
    absent, the agent problems (an unread switch, a plist that drifted) are kept ahead of
    the not-installed line, as crashkeep keeps its further reasons.
    """
    if facts.agent is AgentState.ABSENT:
        kept = (*facts.agent_problems, "the launchd agent is not installed")
        return Verdict(EXIT_UNJUDGED, tuple(shown(line) for line in kept))
    problems, healthy = _lines(facts)
    if problems:
        return Verdict(EXIT_ATTENTION, tuple(shown(line) for line in problems))
    return Verdict(EXIT_HEALTHY, tuple(shown(f"healthy: {line}") for line in healthy))

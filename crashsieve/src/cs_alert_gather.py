"""Gather the alert agent's status facts and judge them: the one path status and the page share.

`--mode status` and the sweep page's alert row both ask `host_verdict`, so the page can
never judge the agent on fewer facts than status does. On macOS that is `agent_verdict`, which
reads, in order: launchd's off switch, asked only while the agent's plist is installed, since
uninstall never clears it; then the alert record, through the caller's reader; then launchd's
loaded answer and the drift between the installed plist and the config. A switched-off agent is
`OFF` before the record or launchd's loaded answer is asked, since `disable` unloads it and its
record goes stale by design.

On Windows it is `task_verdict`. Task Scheduler's one reading says both whether the task is
there and whether it is on, so it comes first; then the record, through the same reader; then,
for a task that is there, the drift between the task file install left and the config. No read
there is ever only late: one that ran out of time is an unknown answer.

``cs_libs.install`` must run before this module is imported, for ``launchd_agent``.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import cs_agent
import cs_agent_windows
import cs_config
import cw_agent
import launchd_agent
from agent_scheduler import JobState, Scheduler
from cs_alert_record import RecordRead
from cs_alert_status import EXIT_ATTENTION, OFF, StatusFacts, Verdict, judge
from cs_host import WINDOWS, Host
from launchd_agent import AgentState, Launchctl, LaunchdError

#: How status's lines name the agent.
_AGENT = "the alert agent"


def switch_state(ctl: Launchctl, home: Path) -> cw_agent.Switch:
    """The installed agent's switch, with a line when launchd did not say.

    With no plist installed the switch is not asked: the agent is not installed, whatever
    launchd still records. An unread switch is taken as on, so every other check still
    runs, and its line keeps the verdict from reading healthy.
    """
    if not cs_agent.plist_path(home).is_file():
        return cw_agent.Switch()
    return cw_agent.read_switch(ctl, cs_agent.LABEL, name=_AGENT, installed=True)


def drift_lines(config: cs_config.SieveConfig, home: Path) -> tuple[str, ...]:
    """The drift lines between the installed agent and the config, one when unreadable."""
    try:
        installed = cs_agent.installed(home)
    except (LaunchdError, OSError) as exc:
        # A plist that cannot be parsed or opened is one line, so JSON still prints.
        return (f"the installed plist cannot be read: {exc}; reinstall it",)
    return cs_agent.drift(config, installed)


def agent_verdict(
    *,
    ctl: Launchctl,
    home: Path,
    config: cs_config.SieveConfig,
    now: Callable[[], datetime],
    read: Callable[[], RecordRead],
) -> Verdict:
    """The alert agent's verdict: off first, then its exit code and the lines that explain it.

    `read` returns the alert record as read; an `OSError` from it is one attention line.
    """
    switch = switch_state(ctl, home)
    if switch.off:
        # Before launchd's loaded answer and the record: a switched-off agent is neither.
        return OFF
    try:
        record = read()
    except OSError as exc:
        return Verdict(
            EXIT_ATTENTION,
            (f"the alert record cannot be read: {exc}",),
            late=switch.late,
            unread=switch.problems,
            partial=True,
        )
    agent, late = cw_agent.read_state(ctl, cs_agent.LABEL, name=_AGENT)
    return judge(
        StatusFacts(
            agent=agent,
            read=record,
            now=now(),
            drift=drift_lines(config, home),
            unread=switch.problems,
            late=switch.late + late,
            switch_late=bool(switch.late),
        )
    )


def task_verdict(
    scheduler: Scheduler,
    *,
    home: Path,
    config: cs_config.SieveConfig,
    now: Callable[[], datetime],
    read: Callable[[], RecordRead],
) -> Verdict:
    """The Windows task's verdict, in `agent_verdict`'s order and from its same facts.

    Task Scheduler's answer has no form of its own for a read that ran out of time, so one
    is a failed read like any other, never the waiting verdict.
    """
    reading = scheduler.read(cs_agent.LABEL)
    if reading.state is JobState.DISABLED:
        return OFF
    problems: tuple[str, ...] = ()
    if reading.state is JobState.UNKNOWN:
        problems = (
            f"Task Scheduler's answer about {_AGENT} is unknown: {reading.why}",
        )
    try:
        record = read()
    except OSError as exc:
        return Verdict(
            EXIT_ATTENTION,
            (f"the alert record cannot be read: {exc}",),
            unread=problems,
            partial=True,
        )
    absent = reading.state is JobState.ABSENT
    drift = () if absent else cs_agent.drift(config, cs_agent_windows.installed(home))
    return judge(
        StatusFacts(
            # An unknown answer is taken as installed, so every other check still runs.
            agent=AgentState.ABSENT if absent else AgentState.LOADED,
            read=record,
            now=now(),
            drift=drift,
            unread=problems,
        )
    )


def host_verdict(
    host: Host,
    config: cs_config.SieveConfig,
    read: Callable[[], RecordRead],
    *,
    limit_s: float | None = None,
) -> Verdict:
    """The verdict of `host`'s alert agent: its task on Windows, its LaunchAgent elsewhere.

    `limit_s` bounds each launchctl or schtasks call below the library's own bound, for a
    caller that cannot wait that long.
    """
    if host.platform == WINDOWS:
        return task_verdict(
            host.scheduler(limit_s),
            home=host.home,
            config=config,
            now=host.now,
            read=read,
        )
    ctl = host.launchctl()
    if limit_s is not None:
        ctl = launchd_agent.capped(ctl, limit_s)
    return agent_verdict(
        ctl=ctl, home=host.home, config=config, now=host.now, read=read
    )


def switched_off(host: Host) -> bool:
    """Whether `host`'s installed alert agent reads switched off; an unread switch is on.

    :raises LaunchdError: the host has no launchd to ask.
    """
    if host.platform == WINDOWS:
        return host.scheduler().read(cs_agent.LABEL).state is JobState.DISABLED
    return switch_state(host.launchctl(), host.home).off

"""Judge the alert agent's health for `--mode status`: 0 healthy, 1 attention, 2 unjudged, 75 slow.

The codes match crashkeep's, so one health checker can judge both by exit code alone. A run
that cannot alert records why (a missing or invalid store, a missing archive, a notification
that was not shown), and that line is what status prints. A run that dies before it records
leaves the previous record standing, so a record older than `STALE_AFTER` needs attention
too: without it, every run could fail while status still read healthy. An installed agent
whose daily time is not the config's needs attention, one drift line each. When a failed run
finished is a note, never part of its line: this agent runs many times a day, and a reader that
has only the text would take each run's line for a new failure.

A launchd read that failed is a problem kept apart from the lines (`Verdict.unread`), since a
reader of the text must know the answer is partial. One that only ran out of time is a late
line, never a problem: 75 when nothing else is wrong, and any other finding keeps its own code.
While `cw_agent.may_be_off` leaves it open that the agent is switched off, it is not called missing, and a run overdue or never
recorded, which being off would explain, is not held against it.

`judge` is pure: the caller gathers the facts (launchd's answer, the record as read, the
time now) and prints the verdict's lines. An agent the user switched off is never judged:
the gathering (`cs_alert_gather`) returns `OFF` before it reads a fact.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import cw_agent
from cs_alert_record import (
    READ_MALFORMED,
    READ_MISSING,
    READ_OK,
    AlertRecord,
    RecordRead,
)
from cw_status import EXIT_TIMED_OUT, OFF_SUMMARY, Mark, steady_error
from launchd_agent import AgentState

EXIT_HEALTHY = 0
EXIT_ATTENTION = 1
EXIT_UNJUDGED = 2
#: The agent runs at each login and daily, so a record older than this means runs are
#: failing before they record; three days leaves room for a Mac asleep over a weekend.
STALE_AFTER = timedelta(days=3)


@dataclass(frozen=True)
class StatusFacts:
    """What status judges: launchd's answer, the record as read, and the time now."""

    #: None when launchd did not answer in time; `late` then says so.
    agent: AgentState | None
    read: RecordRead
    #: Timezone-aware, as the run's own clock is, so the record's age is one subtraction.
    now: datetime
    #: Attention lines about the installed agent: where it no longer matches the config,
    #: and a plist that could not be read.
    drift: tuple[str, ...] = ()
    #: One line per launchd read that failed for any reason but its time limit.
    unread: tuple[str, ...] = ()
    #: One line per launchd read that ran out of time.
    late: tuple[str, ...] = ()
    #: Whether the switch's read is one of them; the state's alone leaves nothing open.
    switch_late: bool = False

    @property
    def may_be_off(self) -> bool:
        """Whether launchd left it open that the agent is off (`cw_agent.may_be_off`)."""
        return cw_agent.may_be_off(self.agent, switch_late=self.switch_late)


@dataclass(frozen=True)
class Verdict:
    """The exit code and the lines to print; `off` marks an agent switched off.

    `late` lines are reads that ran out of time: exit 75 when alone. `unread` ones are
    launchd reads that failed, which need attention as `lines` do and are printed apart.
    `notes` say when a failed run was, and change no code.
    `marks` holds the cause of each line whose words move while its failure lasts, and
    `partial` says judging ended early, so a problem not named here may still stand.
    """

    code: int
    lines: tuple[str, ...]
    off: bool = False
    late: tuple[str, ...] = ()
    unread: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()
    marks: Mapping[str, Mark] = field(default_factory=dict)
    partial: bool = False


#: A problem's line, and its cause: the line itself where nothing in it moves.
_Problem = tuple[str, str]

#: The verdict of an agent the user switched off: exit 0, one line, `cw_status`'s summary.
OFF = Verdict(EXIT_HEALTHY, (OFF_SUMMARY,), off=True)


def _age_problem(finished: str, facts: StatusFacts) -> _Problem | None:
    """One line when `finished` is not an aware time, or is older than STALE_AFTER.

    An agent that may be off owes no fresh run, but its unreadable time is still a fault.
    """
    try:
        when = datetime.fromisoformat(finished)
    except ValueError:
        when = None
    if when is None or when.tzinfo is None:
        line = f"the last alert run's finish time {finished!r} cannot be read as a time"
        return line, line
    if facts.now - when > STALE_AFTER and not facts.may_be_off:
        cause = f"no alert run has recorded since {finished}"
        return (
            f"{cause}, over {STALE_AFTER.days} days ago: runs may be failing before "
            "they record",
            cause,
        )
    return None


def _problems(facts: StatusFacts) -> list[_Problem]:
    """Every reason the facts need attention, one line each, in a fixed order."""
    lines = list(facts.drift)
    if facts.read.state == READ_MALFORMED:
        lines.append("the alert record cannot be read; the next run starts it afresh")
    problems = [(line, line) for line in lines]
    if facts.read.state != READ_OK:
        return problems  # a missing one gets here only when being off would explain it
    record = facts.read.record
    if record.problem:
        cause = steady_error(record.problem)
        problems.append((f"the last alert run failed: {cause}", cause))
    age = _age_problem(record.finished, facts)
    if age is not None:
        problems.append(age)
    return problems


def _unread(facts: StatusFacts) -> tuple[str, ...]:
    """The launchd reads that failed, the agent's own state among them."""
    if facts.agent is AgentState.UNKNOWN:
        unknown = "launchd's answer about the alert agent was unknown"
        return (*facts.unread, unknown)
    return facts.unread


def _run_notes(record: AlertRecord) -> tuple[str, ...]:
    """When the last run was, said only for one that recorded a problem."""
    return (f"the last alert run was at {record.finished}",) if record.problem else ()


def judge(facts: StatusFacts) -> Verdict:
    """Turn the facts into an exit code and one line per finding."""
    unread = _unread(facts)
    # The drift lines lead even an unjudged verdict, so none is lost.
    if not facts.may_be_off:
        missing = None
        if facts.agent is AgentState.ABSENT:
            missing = "the alert agent is not installed"
        elif facts.read.state == READ_MISSING:
            missing = "no recorded alert run yet"
        if missing is not None:
            return Verdict(
                EXIT_UNJUDGED,
                (*facts.drift, missing),
                late=facts.late,
                unread=unread,
                partial=True,
            )
    problems = _problems(facts)
    if problems or unread:
        return Verdict(
            EXIT_ATTENTION,
            tuple(line for line, _cause in problems),
            late=facts.late,
            unread=unread,
            notes=_run_notes(facts.read.record),
            marks={line: Mark(cause) for line, cause in problems},
            partial=facts.read.state != READ_OK or bool(unread),
        )
    if facts.late:
        return Verdict(EXIT_TIMED_OUT, (), late=facts.late)
    record = facts.read.record
    return Verdict(
        EXIT_HEALTHY,
        (
            f"healthy: last run {record.finished}, {len(record.signatures)} "
            "unrecorded signature(s) announced",
        ),
    )

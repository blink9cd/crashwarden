"""Judge the alert agent's health for `--mode status`: 0 healthy, 1 attention, 2 unjudged.

The codes match crashkeep's, so one health checker can judge both by exit code alone. A run
that cannot alert records why (a missing or invalid store, a missing archive, a notification
that was not shown), and that line is what status prints. A run that dies before it records
leaves the previous record standing, so a record older than `STALE_AFTER` needs attention
too: without it, every run could fail while status still read healthy. An installed agent
whose daily time is not the config's needs attention, one drift line each.

`judge` is pure: the caller gathers the facts (launchd's answer, the record as read, the
time now) and prints the verdict's lines. An agent the user switched off is never judged:
the gathering (`cs_alert_gather`) returns `OFF` before it reads a fact.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from cs_alert_record import READ_MALFORMED, READ_MISSING, RecordRead
from cw_status import OFF_SUMMARY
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

    agent: AgentState
    read: RecordRead
    #: Timezone-aware, as the run's own clock is, so the record's age is one subtraction.
    now: datetime
    #: Attention lines about the installed agent: where it no longer matches the config,
    #: and a switch or plist that could not be read.
    drift: tuple[str, ...] = ()


@dataclass(frozen=True)
class Verdict:
    """The exit code and the lines to print; `off` marks an agent switched off."""

    code: int
    lines: tuple[str, ...]
    off: bool = False


#: The verdict of an agent the user switched off: exit 0, one line, `cw_status`'s summary.
OFF = Verdict(EXIT_HEALTHY, (OFF_SUMMARY,), off=True)


def _age_problem(finished: str, now: datetime) -> str | None:
    """One line when `finished` is not an aware time, or is older than STALE_AFTER."""
    try:
        when = datetime.fromisoformat(finished)
    except ValueError:
        when = None
    if when is None or when.tzinfo is None:
        return f"the last alert run's finish time {finished!r} cannot be read as a time"
    if now - when > STALE_AFTER:
        return (
            f"no alert run has recorded since {finished}, over {STALE_AFTER.days} days "
            "ago: runs may be failing before they record"
        )
    return None


def _problems(facts: StatusFacts) -> list[str]:
    """Every reason the facts need attention, one line each, in a fixed order."""
    problems = list(facts.drift)
    if facts.agent is AgentState.UNKNOWN:
        problems.append("launchd's answer about the alert agent was unknown")
    if facts.read.state == READ_MALFORMED:
        problems.append(
            "the alert record cannot be read; the next run starts it afresh"
        )
        return problems
    record = facts.read.record
    if record.problem:
        problems.append(record.problem)
    age = _age_problem(record.finished, facts.now)
    if age is not None:
        problems.append(age)
    return problems


def judge(facts: StatusFacts) -> Verdict:
    """Turn the facts into an exit code and one line per finding."""
    # The attention lines lead even an unjudged verdict, so an unread switch is never lost.
    if facts.agent is AgentState.ABSENT:
        return Verdict(
            EXIT_UNJUDGED, (*facts.drift, "the alert agent is not installed")
        )
    if facts.read.state == READ_MISSING:
        return Verdict(EXIT_UNJUDGED, (*facts.drift, "no recorded alert run yet"))
    problems = _problems(facts)
    if problems:
        return Verdict(EXIT_ATTENTION, tuple(problems))
    record = facts.read.record
    return Verdict(
        EXIT_HEALTHY,
        (
            f"healthy: last run {record.finished}, {len(record.signatures)} "
            "unrecorded signature(s) announced",
        ),
    )

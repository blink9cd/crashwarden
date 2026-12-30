"""Whether crashkeep's hourly Windows task has stopped, by hours awake and by the clock.

A collector that stops working looks like a PC with no crashes, so the session line says when
crashkeep's last run is too old. Time spent awake counts first, since a task cannot run while
the PC sleeps. crashkeep's run record holds `awake_s`, the seconds that boot had been awake
when the run finished; `cw_windows.awake_since` compares it with now's. Restarts can keep that
count short, so the record's finish time is judged too (`cw_windows.stopped_by_clock`).

A collector that has never finished a run leaves no record at all. The task file crashkeep's
install left then says how long ago that was, and where its runs were told to record
(`_never_ran`).

It says nothing where it cannot know: on another system, with a record that lacks both keys or
cannot be read, with no record and no such file, or when crashkeep's task is not installed or
is switched off.
Task Scheduler's answer can be unknown (it took too long, or a Windows in another language
words it otherwise); the task file crashkeep's install leaves then says whether it is installed.

The shared libraries must already be importable: the caller installs them through
`cs_libs.install` first.
"""

from __future__ import annotations

import html
import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Final

import atomic_write
import cs_agent_windows
import cs_config
import cw_windows
import launchd_agent
from cs_host import WINDOWS, Host

#: The name crashkeep installs its task under.
CRASHKEEP_LABEL: Final = "local.crashkeep"
_HOUR_S: Final = 60 * 60
#: crashkeep's own bound on its run record.
_MAX_RECORD_BYTES: Final = 1024 * 1024


@dataclass(frozen=True)
class RecordedRun:
    """What crashkeep's run record says of when it finished; None for what it does not."""

    awake_s: int | None
    finished: datetime | None


# fuzz-target
def recorded_run(data: bytes) -> RecordedRun:
    """Read crashkeep's run record, each value None when it is missing or not usable."""
    try:
        record = json.loads(data)
    except (ValueError, RecursionError):
        record = None
    if not isinstance(record, dict):
        return RecordedRun(None, None)
    return RecordedRun(
        cw_windows.usable_awake_s(record.get("awake_s")),
        cw_windows.aware_time(record.get("finished")),
    )


def _never_ran(host: Host, record: Path, awake_s: int) -> bool:
    """Whether crashkeep, with no `record`, was installed long enough ago to have made one.

    Its install must be over `STOPPED_AFTER_S` old, and this boot awake for over `DUE_AFTER_S`,
    so a PC installed and then switched off has an hour to run the task. A task told to record
    in another folder is not judged, since its record is not looked for there.
    """
    if awake_s <= cw_windows.DUE_AFTER_S:
        return False
    read = cs_agent_windows.read_task_file(host.home, CRASHKEEP_LABEL)
    if read is None:
        return False
    xml, written = read
    # The state folder is the last argument, so a quote or the element's end follows it.
    records_there = re.search(
        f'--state "?{re.escape(str(record.parent))}["<]', html.unescape(xml)
    )
    age_s = host.now().timestamp() - written
    return records_there is not None and age_s > cw_windows.STOPPED_AFTER_S


def _without_a_run(host: Host) -> str | None:
    """How crashkeep has gone without a run, once that is for too long, else None."""
    current = host.awake_s()
    if current is None:
        return None
    record = cs_config.crashkeep_last_run(host.env, host.home)
    try:
        data = atomic_write.read_bytes_nofollow(
            record, max_bytes=_MAX_RECORD_BYTES
        ).data
    except FileNotFoundError:
        never = _never_ran(host, record, current)
        return "has never finished a run" if never else None
    except OSError:
        return None
    run = recorded_run(data)
    since = current
    if run.awake_s is not None:
        since = cw_windows.awake_since(current, run.awake_s)
        if since > cw_windows.STOPPED_AFTER_S:
            return f"has not finished a run in {since // _HOUR_S} hours awake"
    if run.finished is not None and cw_windows.stopped_by_clock(
        run.finished, now=host.now(), awake_s=since
    ):
        # The parsed time, never the record's own text, which could hold anything.
        return (
            f"has not finished a run since {run.finished.isoformat()}, over "
            f"{cw_windows.STALE_AFTER.days} days ago"
        )
    return None


def _is_installed(host: Host) -> bool:
    """Whether crashkeep's task is installed and, as far as can be told, switched on.

    Asked while a session is opening, so within the bound such a check has.
    """
    scheduler = host.scheduler(launchd_agent.SESSION_CALL_TIMEOUT_S)
    return cw_windows.is_on(scheduler, host.home, CRASHKEEP_LABEL)


def stopped_line(host: Host) -> str | None:
    """The line saying crashkeep has stopped, or None when it has not or cannot be told."""
    if host.platform != WINDOWS:
        return None
    stopped = _without_a_run(host)
    if stopped is None:
        return None
    # Asked last, since it starts a process.
    if not _is_installed(host):
        return None
    return (
        f"crashkeep {stopped}, so new crashes may not be kept; "
        "run crashkeep.py --mode status"
    )

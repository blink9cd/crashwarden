r"""crashsieve's alert agent on Windows: the task ``\LocalAgents\local.crashsieve.alert``.

The task runs `--mode alert` once a day, at the config's `daily_at`, and once at install.
Windows has nothing like launchd's `WatchPaths`, so crashkeep starts the task by name after a
run that kept something, and the daily run is the backstop. It runs under `pythonw.exe`, which opens no console window.

A task carries no environment, so everything a run must know is on its command line: the
store, the state folder, and, when `XDG_CONFIG_HOME` was set at install, crashsieve's config
and crashkeep's archive as install found them.

Task Scheduler answers whether the task is installed and switched on. Its daily time is read
back from the XML file `agent_scheduler` registers the task from and leaves in the home
folder, the counterpart of the macOS agent's plist.

The shared libraries must already be importable: the caller installs them through
`cs_libs.install` first.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path
from typing import Final

import atomic_write
import cs_agent
import cs_config
import schtasks_agent
import cw_windows
from agent_scheduler import JobSpec
from cs_host import WINDOWS, Host, UsageError
from os_schedule_gen import DailySchedule

#: An alert run sweeps the whole archive, so it gets longer than the scheduler's default.
EXECUTION_LIMIT: Final = "PT30M"
_DESCRIPTION: Final = (
    "Announces new crash signatures daily, and after crashkeep keeps a crash."
)
#: Far above any task file `agent_scheduler` writes; a larger file is not one of ours.
_MAX_TASK_FILE_BYTES: Final = 64 * 1024
_START: Final = re.compile(
    r"<StartBoundary>[0-9]{4}-[0-9]{2}-[0-9]{2}T([0-9]{2}):([0-9]{2}):[0-9]{2}"
    r"</StartBoundary>"
)


def _pinned(env: Mapping[str, str], home: Path) -> tuple[str, ...]:
    """The options naming what `XDG_CONFIG_HOME` chose, which a task would not see.

    None when it is unset, since a run then finds both files at the default place itself.
    """
    xdg = env.get("XDG_CONFIG_HOME", "")
    if not xdg or not Path(xdg).is_absolute():
        return ()
    found = (
        ("--config", cs_config.default_config_path(env, home)),
        ("--path", cs_config.crashkeep_archive(env, home, WINDOWS)),
    )
    # `--config` must name a file that exists; the archive is checked by each run.
    return tuple(
        word
        for option, path in found
        if path is not None and (option != "--config" or path.is_file())
        for word in (option, str(path))
    )


def job_spec(
    *,
    pythonw: str,
    script: Path,
    store: Path,
    state: Path,
    daily_at: Mapping[str, int],
    pinned: tuple[str, ...] = (),
) -> JobSpec:
    """The alert task: `pythonw` running `script` once a day at `daily_at`.

    `pinned` is the options `_pinned` answered at install.

    :raises ValueError: a path is relative or holds a control character.
    """
    problem = cs_agent.path_problem((script, store, state, *map(Path, pinned[1::2])))
    if problem is not None:
        raise ValueError(f"crashsieve alert task: {problem}")
    return JobSpec(
        name=cs_agent.LABEL,
        program=pythonw,
        arguments=(str(script), *cs_agent.script_args(store, state), *pinned),
        description=_DESCRIPTION,
        schedule=DailySchedule(daily_at["Hour"], daily_at["Minute"]),
        at_login=False,
        execution_limit=EXECUTION_LIMIT,
    )


def _clock(config: cs_config.SieveConfig) -> str:
    """The config's daily time, as its lines print it."""
    return "{Hour:02d}:{Minute:02d}".format(**config.daily_at)


def install(host: Host, store: Path, state: Path, config: cs_config.SieveConfig) -> str:
    """Install the alert task, confirmed by Task Scheduler; returns the line to print.

    :raises UsageError: a path the task cannot carry, or no `pythonw.exe` beside the
        interpreter.
    :raises SchedulerError: Task Scheduler refused, or did not confirm.
    """
    scheduler = host.scheduler()
    try:
        spec = job_spec(
            pythonw=schtasks_agent.pythonw_beside(host.python),
            script=host.script,
            store=store,
            state=state,
            daily_at=config.daily_at,
            pinned=_pinned(host.env, host.home),
        )
        scheduler.install(spec)
    except (ValueError, schtasks_agent.SchtasksError) as exc:
        raise UsageError(str(exc)) from exc
    return (
        f"installed {spec.name} ({scheduler.label}), daily at {_clock(config)}; "
        "crashkeep also starts it after a run that kept something"
    )


def start_first_run(host: Host, config: cs_config.SieveConfig) -> str:
    """Start the task just installed; returns the line to print.

    Apart from `install`, so its line is printed first: confirming a start can take a while.
    """
    return cw_windows.start_first_run(
        host.scheduler(),
        cs_agent.LABEL,
        otherwise=f"the task runs daily at {_clock(config)}",
    )


def read_task_file(home: Path, label: str) -> tuple[str, float] | None:
    """The XML the task `label` was registered from, and when it was written.

    None when there is no such file, or it is not one install writes.
    """
    try:
        read = atomic_write.read_bytes_nofollow(
            cw_windows.task_file(home, label), max_bytes=_MAX_TASK_FILE_BYTES
        )
        return read.data.decode("utf-16"), read.status.st_mtime
    except (OSError, UnicodeDecodeError):
        return None


def installed(home: Path) -> dict[str, object]:
    """The installed task's daily time, as `cs_agent.drift` reads it from a plist.

    Empty when the task's file is missing or names no time, which `drift` reports as a time
    that cannot be read. Matched as text, never parsed as XML: one element is wanted.
    """
    read = read_task_file(home, cs_agent.LABEL)
    found = None if read is None else _START.search(read[0])
    if found is None:
        return {}
    hour, minute = map(int, found.groups())
    return {"StartCalendarInterval": {"Hour": hour, "Minute": minute}}

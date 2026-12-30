r"""crashkeep's hourly task on Windows: ``\LocalAgents\local.crashkeep``.

Windows has nothing like launchd's `WatchPaths`, so Task Scheduler runs `--mode run` every hour
and at each sign-in. The task runs under `pythonw.exe`, which opens no console window, and
carries no environment, so the config's path and the state folder are on its command line.

Those two paths are all install bakes in. Each run reads the config again and searches for
folders again, so a config edit needs no reinstall, and status has no drift to look for.

A run that kept something starts crashsieve's alert task, which is what a watched file does on
macOS (`start_alert`). `status_facts` gathers what status judges: Task Scheduler's answer, how
long the PC has been awake, in this boot and since the last run, and Windows' own dump settings.

The shared libraries must already be importable: the caller installs them through
`ck_libs.install` first.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Final

import ck_agent
import ck_config
import ck_status
import ck_windows
import ck_winsetup
import ck_winsetup_modes
import cw_windows
import launchd_agent
import schtasks_agent
from agent_scheduler import JobReading, JobSpec, JobState, SchedulerError
from ck_host import Host
from ck_state import RecordRead, RunRecord, shown
from os_schedule_gen import HourlySchedule

#: How every line names the task.
TASK_NAME: Final = "the hourly task"
#: The name crashsieve installs its alert task under.
ALERT_LABEL: Final = "local.crashsieve.alert"
#: A lab program's full dump runs to gigabytes, so a run gets longer than the default.
EXECUTION_LIMIT: Final = "PT30M"
#: The bound on each Task Scheduler call that a run or a status waits for.
CALL_LIMIT_S: Final = launchd_agent.SESSION_CALL_TIMEOUT_S
_MINUTE: Final = 0
_DESCRIPTION: Final = "Copies crash dumps to an archive before Windows deletes them."


def job_spec(*, pythonw: str, script: Path, config_path: Path, state: Path) -> JobSpec:
    """The task: `pythonw` running `script` every hour and at sign-in.

    :raises ValueError: a path is relative or holds a control character.
    """
    problem = ck_agent.path_problem((script, config_path, state))
    if problem is not None:
        raise ValueError(f"crashkeep task: {problem}")
    return JobSpec(
        name=ck_agent.LABEL,
        program=pythonw,
        arguments=(str(script), *ck_agent.script_args(config_path, state)),
        description=_DESCRIPTION,
        schedule=HourlySchedule(_MINUTE),
        at_login=True,
        execution_limit=EXECUTION_LIMIT,
    )


def host_spec(host: Host, config_path: Path, state: Path) -> JobSpec:
    """The task for `host`'s own interpreter and script.

    :raises SchedulerError: there is no `pythonw.exe` beside the interpreter.
    :raises ValueError: a path the task cannot carry.
    """
    try:
        pythonw = schtasks_agent.pythonw_beside(host.python)
    except schtasks_agent.SchtasksError as exc:
        raise SchedulerError(str(exc)) from exc
    return job_spec(
        pythonw=pythonw, script=host.script, config_path=config_path, state=state
    )


def make_lab_folder(folders: ck_windows.WindowsFolders) -> None:
    """Create the folder of the lab programs' full dumps, when it is missing.

    :raises ck_config.ConfigError: a link stands on the way, which no run would follow.
    """
    lab = ck_windows.lab_folder(folders)
    problem = ck_windows.link_problem(lab, folders.local)
    if problem is not None:
        raise ck_config.ConfigError(problem)
    lab.mkdir(parents=True, exist_ok=True)


def start_alert(host: Host) -> str | None:
    """Start crashsieve's alert task when it is installed and on; a line when that failed.

    `Scheduler.start` also raises when a short run ends before it is seen running, so the
    line says only that the start could not be confirmed.
    """
    try:
        scheduler = host.scheduler(CALL_LIMIT_S)
        if cw_windows.is_on(scheduler, host.home, ALERT_LABEL):
            scheduler.start(ALERT_LABEL)
    # Every error stops here: the dumps are kept by now, and the alert task also runs once a
    # day by itself, so nothing about starting it may change how the run ends.
    except Exception as exc:
        return shown(f"the start of {ALERT_LABEL} could not be confirmed: {exc}")
    return None


def _setup_lines(
    config: ck_config.Config,
    host: Host,
    folders: ck_windows.WindowsFolders,
    readable: Mapping[Path, bool | None],
) -> tuple[str, ...]:
    """Windows' own settings that are not as crashkeep wants them, one line each.

    `readable` says of each service folder what `ck_winsetup_modes.folder_readable` answered.

    A registry that cannot be read is one line. The folders are still checked then, and
    nothing is called missing from a registry whose content is unknown.
    """
    lab_programs = config.lab_programs
    try:
        keys = host.dump_keys()
    except OSError as exc:
        why = f"the LocalDumps registry key cannot be read: {exc.strerror or exc}"
        keys = (ck_windows.DumpKey(None, None, None, None, problem=why),)
        lab_programs = ()
    return ck_winsetup.setup_problems(
        keys,
        lab_programs=lab_programs,
        folders=folders,
        readable=readable.__getitem__,
    )


def _names_folder(line: str, folder: Path) -> bool:
    """Whether a run's unreadable-source `line` is about `folder`, whatever the case.

    A run and a status can be given the Windows folder spelled two ways.
    """
    return line.casefold().startswith(shown(f"{folder}: ").casefold())


def _unread_lines(
    record: RunRecord,
    folders: ck_windows.WindowsFolders,
    readable: Mapping[Path, bool | None],
) -> tuple[tuple[str, str], ...]:
    """What the last run could not read, each line saying it is that run's, with its time.

    With each is its cause, which leaves the time out: it moves every hour, and the fault does
    not.

    The setup script can have fixed a service folder since, so a line about one that a run
    could read now says so. One that cannot be read now has its line from `_setup_lines`
    already, and gets no second one. Nothing else the record names is looked at, since a
    record is a file any program may have written.
    """
    head = f"the last run ({record.finished}) could not read"
    steady = "a run could not read"
    lines = []
    for line in record.unreadable:
        folder = next((path for path in readable if _names_folder(line, path)), None)
        now = ""
        if folder is not None:
            if not readable[folder]:
                continue
            if ck_windows.link_problem(folder, folders.windows) is None:
                now = "; this account can read it now"
        lines.append(
            (f"{head} a source: {line}{now}", f"{steady} a source: {line}{now}")
        )
    if record.unreadable_more:
        rest = f"{record.unreadable_more} more source(s)"
        lines.append((f"{head} {rest}", f"{steady} {rest}"))
    return tuple(lines)


def _awake_since(record: RunRecord | None, current: int | None) -> int | None:
    """The seconds awake since the last run, or None when either count is not known."""
    if record is None or record.awake_s is None or current is None:
        return None
    return cw_windows.awake_since(current, record.awake_s)


def status_facts(
    reading: JobReading, read: RecordRead, config: ck_config.Config, host: Host
) -> ck_status.StatusFacts:
    """What status judges on Windows, `reading` being Task Scheduler's answer.

    That answer has no form of its own for a read that ran out of time, so one is a
    failed read like any other, never the waiting verdict.
    """
    unknown: tuple[str, ...] = ()
    if reading.state is JobState.UNKNOWN:
        unknown = (
            f"Task Scheduler's answer about {TASK_NAME} is unknown: {reading.why}",
        )
    absent = reading.state is JobState.ABSENT
    states = launchd_agent.AgentState
    boot_awake_s = host.awake_s()
    folders = ck_windows.folders_from_env(host.env)
    # It opens each folder's listing, once, and reads no name from it.
    readable = {
        folder: ck_winsetup_modes.folder_readable(folder)
        for folder in (
            *ck_windows.service_folders(folders),
            *ck_windows.kernel_folders(folders.windows),
        )
    }
    record = read.record
    return ck_status.StatusFacts(
        # An unknown answer is taken as installed, so every other check still runs.
        agent=states.ABSENT if absent else states.LOADED,
        agent_name=TASK_NAME,
        record=record,
        record_malformed=read.malformed,
        archive_bytes=ck_status.archive_bytes(config.archive),
        warn_size_mb=config.warn_size_mb,
        now=host.now(),
        attention=_setup_lines(config, host, folders, readable),
        unread=unknown,
        run_unread=(
            None if record is None else _unread_lines(record, folders, readable)
        ),
        awake_since_run=_awake_since(record, boot_awake_s),
        boot_awake_s=boot_awake_s,
    )

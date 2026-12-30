"""What crashkeep and crashsieve share when Task Scheduler runs them on Windows.

- **Task Scheduler's handle** (`real_scheduler`), with an optional bound on each call for a
  caller that cannot wait the library's own, and what both ask of a task: whether it is on
  (`is_on`), to switch it (`switch`), and to run once at install (`start_first_run`).
- **crashkeep's archive on Windows** (`default_archive`), where its config names none, so
  crashkeep's reading of that config and crashsieve's cannot differ.
- **The awake clock.** crashkeep's run record holds `awake_s`, the seconds that boot had been
  awake when the run finished, so both tools can tell a collector that stopped from a PC that
  slept (`awake_since`). One function reads the clock and one judges a recorded value, so the
  writer and the readers cannot disagree about it. The run's finish time is the second way to
  tell (`stopped_by_clock`), for a PC that restarts too often for that count to grow.
- **The log for missing streams** (`with_log`). `pythonw.exe`, which every task runs, gives
  `sys.stdout` and `sys.stderr` as None, and Task Scheduler keeps no output. Each missing
  stream becomes `agent.log` in the command's state folder, so what a run said, a traceback
  included, can still be read. A log that cannot be opened costs the lines, never the run.

Entry point assumptions: imported only, with the shared libraries on `sys.path`, as each
command's bounded library lookup puts them there.
"""

from __future__ import annotations

import ctypes
import io
import os
import subprocess
import sys
import time
from collections.abc import Sequence
from datetime import datetime, timedelta
from pathlib import Path
from typing import BinaryIO, Final, Protocol, TextIO

import agent_scheduler
import stdio_utf8
from agent_scheduler import JobState, RunCmd, Scheduler, SchedulerError
from bounded_run import run_bounded

#: `sys.platform` where the commands' agents are Task Scheduler tasks.
WINDOWS: Final = "win32"
#: How long awake without a crashkeep run needs attention: three of its hourly runs missed.
STOPPED_AFTER_S: Final = 3 * 60 * 60
#: How old by the clock a run may be before it needs attention.
STALE_AFTER: Final = timedelta(days=3)
#: How long into a boot both the hourly task and the one at sign-in were due.
DUE_AFTER_S: Final = 60 * 60
#: Ten years: longer than any real uptime, so a larger count is not one.
MAX_AWAKE_S: Final = 10 * 365 * 24 * 60 * 60
#: `QueryUnbiasedInterruptTime` counts in units of 100 nanoseconds.
_UNITS_PER_S: Final = 10_000_000
LOG_NAME: Final = "agent.log"
#: How large the log may be when a run opens it; past this the run starts it afresh.
MAX_LOG_BYTES: Final = 1024 * 1024
_STATE_DIR_MODE: Final = 0o700
_STATE: Final = "--state"


class SchedulerSource(Protocol):
    """Builds Task Scheduler's handle."""

    def __call__(self, limit_s: float | None = None) -> Scheduler:
        """The handle, each call bounded at `limit_s` seconds, or at its own bound when shorter.

        None leaves the library's own bound, for a caller that can wait that long.
        """


def capped_run(run: RunCmd, limit_s: float | None) -> RunCmd:
    """`run` with every call bounded at `limit_s` seconds, or at its own bound when shorter.

    The Task Scheduler counterpart of `launchd_agent.capped`; None changes nothing.
    """
    if limit_s is None:
        return run
    # Its own name, so the type stays a float inside the closure.
    limit = limit_s

    def capped(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
        return run(argv, min(timeout, limit))

    return capped


def _run_hidden(
    argv: Sequence[str], timeout: float
) -> subprocess.CompletedProcess[str]:
    """Run `argv` under `timeout`, opening no console window."""
    return run_bounded(argv, timeout=timeout, hide_window=True)


def real_scheduler(limit_s: float | None = None) -> Scheduler:
    """This system's scheduler, as `SchedulerSource` describes it."""
    return agent_scheduler.select_scheduler(
        sys.platform,
        home=Path.home(),
        environ=os.environ,
        run=capped_run(_run_hidden, limit_s),
        clock=time.monotonic,
        sleep=time.sleep,
    )


def task_file(home: Path, label: str) -> Path:
    """Where `agent_scheduler` leaves the XML it registered the task `label` from.

    It is written at install and removed at uninstall.
    """
    return home / "AppData" / "Local" / agent_scheduler.TASK_FOLDER / f"{label}.xml"


def is_on(scheduler: Scheduler, home: Path, label: str) -> bool:
    """Whether the task `label` is installed and, as far as can be told, switched on.

    Task Scheduler's answer can be unknown: it took too long, or a Windows in another
    language words it otherwise. The file install leaves then says whether there is a task.
    """
    state = scheduler.read(label).state
    if state is JobState.UNKNOWN:
        return task_file(home, label).is_file()
    return state is JobState.INSTALLED


def default_archive(local: Path) -> Path:
    """The archive of crashkeep on Windows, unless its config names one.

    `local` is the account's local application data folder, `%LOCALAPPDATA%`.
    """
    return local / "crashwarden" / "archive"


def switch(scheduler: Scheduler, label: str, enabled: bool) -> None:
    """Switch the installed task `label` on or off, confirmed by Task Scheduler.

    :raises SchedulerError: nothing is installed, or Task Scheduler did not confirm.
    """
    if scheduler.read(label).state is JobState.ABSENT:
        raise SchedulerError(f"{label}: no installed task; install it first")
    scheduler.set_enabled(label, enabled)


def start_first_run(scheduler: Scheduler, label: str, *, otherwise: str) -> str:
    """Start the task `label`, just installed, and return the line that says how it went.

    A LaunchAgent runs as it is loaded; a new task would wait for its own time. A start that
    cannot be confirmed is no failure, since `Scheduler.start` also raises when a short run
    ends before it is seen running: the line then adds `otherwise`, when the task runs anyway.
    """
    try:
        scheduler.start(label)
    # Every error stops here: the task is installed by now, and runs by itself.
    except Exception as exc:
        return f"the first run could not be confirmed as started ({exc}); {otherwise}"
    return "the first run has started"


def real_awake_s() -> int | None:
    """The seconds this boot has been awake, sleep excluded; None off Windows."""
    if sys.platform == "win32":  # pragma: only-on win32
        units = ctypes.c_ulonglong()
        ok = ctypes.windll.kernel32.QueryUnbiasedInterruptTime(ctypes.byref(units))
        return units.value // _UNITS_PER_S if ok else None
    else:  # pragma: only-on posix
        return None


def usable_awake_s(value: object) -> int | None:
    """`value` when it is a count of seconds a boot could have been awake, else None."""
    # `type`, not isinstance: JSON's true is an int to Python.
    return value if type(value) is int and 0 <= value <= MAX_AWAKE_S else None


def awake_since(current: int, recorded: int) -> int:
    """The seconds awake since a run recorded at `recorded`, `current` being now's value.

    A current value below the recorded one means the PC has started again, and the count with
    it, so that value is the awake time since by itself. A new boot awake for longer than the
    recorded value undercounts, and on a PC that restarts often the count may never pass
    `STOPPED_AFTER_S`, however long ago the run was: `stopped_by_clock` is for that.
    """
    return current - recorded if current >= recorded else current


def aware_time(text: object) -> datetime | None:
    """`text` as a time when it is ISO text naming one with its UTC offset, else None.

    A run writes its finish time that way, so any other text is not a run's, and a time
    without an offset cannot be compared with now.
    """
    try:
        when = datetime.fromisoformat(text) if isinstance(text, str) else None
    except ValueError:
        return None
    return when if when is not None and when.tzinfo is not None else None


def stopped_by_clock(finished: datetime, *, now: datetime, awake_s: int) -> bool:
    """Whether a last run at `finished` is too old, the PC awake for `awake_s` since.

    `awake_s` is `awake_since`'s answer, or this boot's own count where the run recorded none.
    The run must be over `STALE_AFTER` old and that count over `DUE_AFTER_S`, so a PC that was
    off or asleep for a week has an hour to run the task. A time still to come never counts.
    """
    return now - finished > STALE_AFTER and awake_s > DUE_AFTER_S


def _state_dir(argv: Sequence[str], default: Path) -> Path:
    """The state folder `argv` names, else `default`.

    Read before the options are parsed, since a refused option is a line to keep too.
    """
    for word, following in zip(argv, (*argv[1:], ""), strict=False):
        if word == "--":
            break
        name, equals, value = word.partition("=")
        if name == _STATE:
            chosen = value if equals else following
            if chosen and (equals or not chosen.startswith("-")):
                return Path(chosen).absolute()
    return default


class LogStream(io.TextIOWrapper):
    """A stream standing in for a missing one: UTF-8, and it escapes what that cannot hold."""

    def __init__(self, raw: BinaryIO) -> None:
        """Write to `raw`, line buffered, so a run that is killed leaves what it had said."""
        super().__init__(
            raw,
            encoding="utf-8",
            errors=stdio_utf8.ESCAPE_ERRORS,
            newline="\n",
            line_buffering=True,
        )


def _open_log(state: Path) -> LogStream:
    """`agent.log` in `state`, to append to, emptied first when it is past its bound."""
    raw: BinaryIO | None = None
    try:
        state.mkdir(parents=True, exist_ok=True, mode=_STATE_DIR_MODE)
        log_path = state / LOG_NAME
        if log_path.is_symlink():
            raise OSError(f"{log_path} is a link")
        # Always an append handle, emptied through itself: one opened to overwrite would
        # write over the lines an overlapping run appends.
        flags = (
            os.O_WRONLY
            | os.O_CREAT
            | os.O_APPEND
            | getattr(os, "O_NOFOLLOW", 0)
            | getattr(os, "O_BINARY", 0)
        )
        descriptor = os.open(log_path, flags, 0o600)
        try:
            raw = os.fdopen(descriptor, "ab")
        except BaseException:  # pragma: no cover - fdopen failure on a valid fd
            os.close(descriptor)
            raise
        if os.fstat(raw.fileno()).st_size > MAX_LOG_BYTES:
            raw.truncate(0)
        return LogStream(raw)
    except OSError:
        if raw is not None:
            raw.close()
        return LogStream(open(os.devnull, "wb"))


def keep_log_escaping(*streams: TextIO) -> None:
    """Give each `LogStream` back its escaping, once `force_utf8_streams` has run.

    That makes every stream but the process's own stderr strict, since stdout carries data.
    The log holds only what a run said, and a strict one would raise on a lone surrogate, a
    traceback's included, and lose the line.
    """
    for stream in streams:
        if isinstance(stream, LogStream):
            stream.reconfigure(errors=stdio_utf8.ESCAPE_ERRORS)


def with_log(
    out: TextIO | None,
    err: TextIO | None,
    *,
    argv: Sequence[str],
    default_state: Path,
) -> tuple[TextIO, TextIO]:
    """`out` and `err`, with the state folder's log in place of each one missing.

    The folder is the one `argv` names with `--state`, else `default_state`.
    """
    if out is not None and err is not None:
        return out, err
    log = _open_log(_state_dir(argv, default_state))
    return out if out is not None else log, err if err is not None else log

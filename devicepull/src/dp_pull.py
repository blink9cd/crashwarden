"""Start devicepull's own agent, and say whether it is running.

Every pull a person asks for goes through the agent, because the agent's launcher holds the
Local Network grant that a menu-bar app or a terminal may not.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Final

import dp_agent  # puts the shared libraries on sys.path, so it comes first

import launchd_agent
from launchd_agent import AgentState, Launchctl, LaunchdError, LaunchdTimeout

STARTED: Final = "started"
RUNNING: Final = "running"
OFF: Final = "off"
#: What a caller reports when `start` raised.
FAILED: Final = "failed"
#: launchd's states for a job with a process, or with one on its way. `xpcproxy` is the
#: time between spawn and exec, a live pid already there; it can last over a minute.
_BUSY_STATES: Final = frozenset({"running", "xpcproxy", "spawn scheduled"})
#: The one state known to mean a loaded job has no process.
_IDLE_STATE: Final = "not running"


def _busy(reading: launchd_agent.ServicePrint) -> bool | None:
    """Whether the job read has a process, or is getting one; None when that is not known.

    Idle is matched positively, as busy is: the print is no documented format, so a state
    this tool does not know, or none at all, is never taken for an ended run.
    """
    if reading.state is AgentState.ABSENT:
        return False
    state = launchd_agent.print_fields(reading.stdout).state
    if state in _BUSY_STATES:
        return True
    return False if state == _IDLE_STATE else None


def running(ctl: Launchctl) -> bool | None:
    """Whether the agent's job is running or being started; None when that is not known."""
    return _busy(launchd_agent.print_service(ctl, dp_agent.LABEL))


def _switched_off(ctl: Launchctl, home: Path) -> bool:
    """Off counts only with a plist installed, as status judges it."""
    return dp_agent.plist_installed(home) and dp_agent.disabled(ctl)


def agent_word(ctl: Launchctl, home: Path) -> str:
    """The agent as the listing names it: `on`, `off`, `absent` or `unknown`."""
    try:
        if _switched_off(ctl, home):
            return OFF
    except LaunchdError:
        return "unknown"
    words = {AgentState.LOADED: "on", AgentState.ABSENT: "absent"}
    return words.get(dp_agent.state(ctl), "unknown")


def _kickstart(ctl: Launchctl) -> None:
    """Ask launchd to run the loaded agent now.

    :raises LaunchdError: launchctl could not run, did not finish (`LaunchdTimeout`), or
        refused.
    """
    argv = launchd_agent.kickstart_argv(ctl.uid, dp_agent.LABEL)
    try:
        done = ctl.run(argv, launchd_agent.LAUNCHCTL_TIMEOUT_S)
    except subprocess.TimeoutExpired as exc:
        raise LaunchdTimeout(
            f"launchctl kickstart did not finish within {exc.timeout:g} s"
        ) from exc
    except OSError as exc:
        raise LaunchdError(f"launchctl kickstart could not run: {exc}") from exc
    if done.returncode != 0:
        raise LaunchdError(f"launchctl kickstart failed (exit {done.returncode})")


def start(ctl: Launchctl, home: Path, install: Callable[[], None]) -> str:
    """Start a pull: `started`, `running` when one already is, or `off` when switched off.

    A missing agent is installed, and loading it runs it. A running one is left alone even
    when its plist is gone, since an install unloads it first and would kill its pull. For
    the same reason a loaded agent whose state is not known is never installed over: with
    its plist there it is asked to run, which stops nothing, and without it this refuses.

    :raises LaunchdError: launchd gave no usable answer, or refused the start; `install`'s
        own errors pass through.
    """
    if _switched_off(ctl, home):
        return OFF
    reading = launchd_agent.print_service(ctl, dp_agent.LABEL)
    if reading.state is AgentState.UNKNOWN:
        raise LaunchdError(f"launchd did not answer: {reading.why}")
    busy = _busy(reading)
    if busy:
        return RUNNING
    if reading.state is AgentState.ABSENT or not dp_agent.plist_installed(home):
        if busy is None:
            raise LaunchdError("launchd did not say whether the agent is running")
        install()
        return STARTED
    _kickstart(ctl)
    return STARTED

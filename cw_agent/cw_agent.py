"""launchd's two answers about an agent, as crashkeep, crashsieve and devicepull read them.

A status command asks launchd whether the agent is switched off (`read_switch`) and whether
it is loaded (`read_state`). A busy Mac can leave either unanswered, which says nothing about
the agent, so a read that ran out of time comes back as a `late` line, apart from the
problems, and a command whose late lines are all that is wrong exits 75. A read launchd
refused is a problem, which the commands print under a heading of its own. The runner's own timeout signal tells the two apart,
never the text of a message.

Each read has its own bound, `CALL_TIMEOUT_S`, so one hung call never takes the time of the
next, and every other check still runs after both.

An agent launchd does not hold while its switch read was late is neither broken nor off as
far as anyone knows, and neither is one whose state read was late too. `may_be_off` is that
one judgment for all three: while it holds, a caller must not call the agent missing, nor
hold against it an old or absent run, which being off would explain.

Entry point assumptions: imported only, with `launchd_agent`'s folder on `sys.path`, as each
command's bounded library lookup puts it there.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

import launchd_agent
from launchd_agent import AgentState, Launchctl, LaunchdError, LaunchdTimeout

#: The bound on each launchctl call a status command makes. Two of them must end, with 30 s
#: left for starting Python and reading files (crashkeep walks its whole archive), inside the
#: 90 s an external status monitor gives a status and the 120 s the menu-bar app does, so it is shorter than
#: launchd_agent's own 60 s.
CALL_TIMEOUT_S: Final = 30.0


@dataclass(frozen=True)
class Switch:
    """Whether the agent is switched off, and a line when launchd did not say."""

    off: bool = False
    #: The line of a read launchd refused, which needs attention.
    problems: tuple[str, ...] = ()
    #: The line of a read that ran out of time, which says nothing about the agent.
    late: tuple[str, ...] = ()


def read_switch(ctl: Launchctl, label: str, *, name: str, installed: bool) -> Switch:
    """The switch of agent `label`, called `name` in the lines.

    An unread switch is taken as on, so every other check is still judged. Off counts only
    with the agent's plist `installed`, since uninstall leaves the switch as it was; without
    one, a late answer could not have changed anything, so nothing is said about it.
    """
    bounded = launchd_agent.capped(ctl, CALL_TIMEOUT_S)
    try:
        return Switch(off=launchd_agent.is_disabled(bounded, label) and installed)
    except LaunchdTimeout:
        line = f"launchd's switch for {name} did not answer in time"
        return Switch(late=(line,) if installed else ())
    except LaunchdError as exc:
        line = f"launchd's switch for {name} cannot be read: {exc}"
        return Switch(problems=(line,))


def read_state(
    ctl: Launchctl, label: str, *, name: str
) -> tuple[AgentState | None, tuple[str, ...]]:
    """Launchd's state for agent `label`, or None and one late line when it was slow."""
    reading = launchd_agent.print_service(
        launchd_agent.capped(ctl, CALL_TIMEOUT_S), label
    )
    if reading.timed_out:
        return None, (f"launchd did not answer about {name} in time",)
    return reading.state, ()


def may_be_off(state: AgentState | None, *, switch_late: bool) -> bool:
    """Whether the agent may be switched off, as far as launchd said.

    Only a late switch read leaves that open, and a loaded agent settles it. A late state
    read (None) does not: beside a switch that answered on, the agent is on.
    """
    return switch_late and state is not AgentState.LOADED

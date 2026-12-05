"""devicepull's user LaunchAgent: the plist it needs, and installing or removing it.

The agent runs `--mode run` once a day, at the config's `daily_at`, and when it is loaded
(at install and at each login). That time is baked into the plist, so `drift` names an
installed plist whose time the config has since changed. The install and removal
sequence, and its waits on launchd's own answers, are the shared `launchd_agent`
library's; the plist is built here, as crashkeep's is.

`render_plist` stays pure: install chooses the ProgramArguments (the signed launcher's
form, through `cw_launcher`, or none) and hands them in as `AgentSpec.program`; without one
the plist is the direct form, `python` running `script`.

Importing it puts the shared libraries on `sys.path` first, through `dp_libs`, so the module
imports alone as well as from the tool or the suite.
"""

from __future__ import annotations

import plistlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

import dp_config
import dp_libs

dp_libs.install(Path(__file__).resolve())

import launchd_agent  # noqa: E402 - the shared library is findable only after dp_libs.install
import os_schedule_gen  # noqa: E402 - as above
from launchd_agent import AgentState, Launchctl  # noqa: E402 - as above

LABEL = "local.devicepull"
#: The app this agent belongs to: System Settings' Login Items lists the agent under its
#: row. Restated from that app's layout.json, which a test pins.
APP_BUNDLE_ID: Final = "local.crashwarden.menubar"
#: The agent's stdout and stderr, in the state folder.
LOG_NAME = "agent.log"
#: Code points below this are C0 control characters, refused with DEL in any plist path.
_CONTROL_LIMIT = 0x20
_DELETE = "\x7f"


@dataclass(frozen=True)
class AgentSpec:
    """Everything the plist names: the interpreter, the tool, its config and its state."""

    home: Path
    python: str
    script: Path
    config_path: Path
    state_dir: Path
    #: What `scratch_environment` answered at install; the plist's environment when set.
    scratch: Mapping[str, str] = field(default_factory=dict)
    #: The ProgramArguments install chose, the signed launcher's form; None is the
    #: direct form, `python` running `script` with `script_args`.
    program: tuple[str, ...] | None = None
    #: The daily run, the config's `daily_at`: a launchd `StartCalendarInterval`.
    daily_at: Mapping[str, int] = field(
        default_factory=lambda: dict(dp_config.DEFAULT_DAILY_AT)
    )


#: The fstab the real host hands `scratch_environment`: none, as nothing is routed here.
LIVE_FSTAB: Path | None = None


def scratch_environment(home: Path, fstab: Path | None) -> dict[str, str]:
    """The agent's extra environment at install: always empty in this layout.

    The author's source tree routes `TMPDIR` to a scratch volume named in `fstab` under
    `home`; that routing serves one machine layout and is left out here, so the plist
    carries no environment.
    """
    return {}


def script_args(config_path: Path, state_dir: Path) -> list[str]:
    """The arguments the agent runs devicepull with: `--mode run` on this config and state."""
    return ["--mode", "run", "--config", str(config_path), "--state", str(state_dir)]


def _program(spec: AgentSpec) -> list[str]:
    """The plist's ProgramArguments: the chosen program, else the direct form."""
    if spec.program is not None:
        return list(spec.program)
    return [
        spec.python,
        str(spec.script),
        *script_args(spec.config_path, spec.state_dir),
    ]


def _problem(spec: AgentSpec) -> str | None:
    """Why `spec` cannot become a plist, or None when it can."""
    if spec.program == ():
        return "the program is empty"
    launcher = [Path(spec.program[0])] if spec.program else []
    paths = [
        Path(spec.python),
        *launcher,
        spec.script,
        spec.config_path,
        spec.state_dir,
        *(Path(value) for value in spec.scratch.values()),
    ]
    for path in paths:
        if not path.is_absolute():
            return f"{path} is not absolute"
        if any(ord(c) < _CONTROL_LIMIT or c == _DELETE for c in str(path)):
            return f"{path!r} holds a control character"
    return None


def render_plist(spec: AgentSpec) -> bytes:
    """Return the agent's plist.

    :raises ValueError: a path is relative or holds a control character.
    """
    problem = _problem(spec)
    if problem is not None:
        raise ValueError(f"devicepull agent: {problem}")
    log = str(spec.state_dir / LOG_NAME)
    plist: dict[str, object] = {
        "Label": LABEL,
        "ProgramArguments": _program(spec),
        "RunAtLoad": True,
        "StartCalendarInterval": dict(spec.daily_at),
        "ProcessType": launchd_agent.PROCESS_TYPE_BACKGROUND,
        "StandardOutPath": log,
        "StandardErrorPath": log,
        **launchd_agent.associated_entry((APP_BUNDLE_ID,)),
    }
    if spec.scratch:
        plist["EnvironmentVariables"] = dict(spec.scratch)
    return plistlib.dumps(plist)


def plist_path(home: Path) -> Path:
    """Where the agent's plist lives."""
    return os_schedule_gen.launchd_plist_path(home, label=LABEL)


def plist_installed(home: Path) -> bool:
    """Whether the agent's plist is installed, which is what makes launchd's switch count.

    Uninstall removes the plist but leaves launchd's override record as it was, so an off
    switch with no plist belongs to no agent: status reports it not installed, not off.
    """
    return plist_path(home).is_file()


def disable(home: Path, ctl: Launchctl) -> None:
    """Switch the installed agent off in launchd, keeping its plist, confirmed by launchd.

    :raises launchd_agent.LaunchdError: no plist is installed, before launchctl runs, as
        `launchd_agent.enable_agent` refuses; or launchd did not confirm the switch.
    """
    if not plist_installed(home):
        raise launchd_agent.LaunchdError(
            f"{LABEL}: no installed plist at {plist_path(home)}; install it first"
        )
    launchd_agent.disable_agent(ctl, label=LABEL)


def install(spec: AgentSpec, ctl: Launchctl) -> Path:
    """Write the plist and load the agent, confirmed by launchd; return the plist's path.

    The plist is rendered before anything else, so an unsafe spec writes nothing.
    """
    plist = render_plist(spec)
    target = plist_path(spec.home)
    launchd_agent.install_agent(ctl, label=LABEL, plist_path=target, plist=plist)
    return target


def uninstall(home: Path, ctl: Launchctl) -> None:
    """Unload the agent, confirmed by launchd, and remove its plist."""
    launchd_agent.uninstall_agent(ctl, label=LABEL, plist_path=plist_path(home))


def state(ctl: Launchctl) -> AgentState:
    """Whether launchd holds the agent: loaded, absent or unknown."""
    return launchd_agent.agent_state(ctl, LABEL)


def disabled(ctl: Launchctl) -> bool:
    """Whether launchd's own override record has the agent switched off.

    :raises launchd_agent.LaunchdError: launchctl's answer could not be read.
    """
    return launchd_agent.is_disabled(ctl, LABEL)


def _clock(calendar: object) -> str | None:
    """A calendar interval as `HH:MM`, or None when it is not one of whole numbers."""
    if not isinstance(calendar, Mapping):
        return None
    hour, minute = calendar.get("Hour"), calendar.get("Minute")
    if not isinstance(hour, int) or not isinstance(minute, int):
        return None
    return f"{hour:02d}:{minute:02d}"


def drift(
    config: dp_config.Config, installed: Mapping[str, object] | None
) -> tuple[str, ...]:
    """One line when the installed plist's daily time is not the config's, else ().

    The time is baked into the plist at install, so an edit to `daily_at` takes effect
    only on a reinstall; nothing installed is not drift, since there is nothing to redo.
    """
    if installed is None:
        return ()
    calendar = installed.get("StartCalendarInterval")
    wanted = _clock(config.daily_at)
    if calendar == config.daily_at:
        return ()
    shown = _clock(calendar) or "an unreadable time"
    return (
        f"the installed agent runs daily at {shown}, the config says {wanted}; "
        "reinstall it",
    )

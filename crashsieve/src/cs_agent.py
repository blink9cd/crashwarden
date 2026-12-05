"""crashsieve's alert LaunchAgent: the plist it needs, and installing or removing it.

The agent runs `--mode alert` when crashkeep's run record changes (`WatchPaths` on its
`last.json`, which crashkeep rewrites at the end of every run), when it is loaded (at
install and at each login), and once a day, at the config's `daily_at`. launchd's
`WatchPaths` notices a change to the path it names, not to files deep inside a folder, so
watching the archive's top folder would fire only when a month begins. The store is named
explicitly, resolved at install, so the agent always reads that one file and sees a verdict once the file holds
it: for a store kept under version control, once the verdict is committed in that copy.
launchd does not pass a shell's environment on, so `XDG_CONFIG_HOME` and `XDG_STATE_HOME`,
when set at install, are baked into the plist's `EnvironmentVariables`: the agent then reads
crashkeep's config and crashsieve's own from the same folders install did. No
shared builder emits `WatchPaths`, so this module builds the plist itself, as
crashkeep's `ck_agent` does; the install and removal sequence is `launchd_agent`'s.

`render_plist` stays pure: install chooses the ProgramArguments (the signed launcher's
form, through `cw_launcher`, or none) and hands them in as `AgentSpec.program`; without one
the plist is the direct form, `python` running `script`. Either way the environment above
is the same, and the launcher passes the `XDG_` variables on to the script.

The daily time is baked in at install, so `drift` names a config whose `daily_at` the
installed plist no longer carries, and `disabled` reads whether the user switched the
agent off, which launchd records apart from the plist.

The shared libraries must already be importable: the caller installs them through
`cs_libs.install` first.
"""

from __future__ import annotations

import plistlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

import cs_config
import launchd_agent
import os_schedule_gen
from launchd_agent import AgentState, Launchctl

LABEL = "local.crashsieve.alert"
#: The app this agent belongs to: System Settings' Login Items lists the agent under its
#: row. Restated from that app's layout.json, which a test pins.
APP_BUNDLE_ID: Final = "local.crashwarden.menubar"
#: crashkeep writes its record once per run, and a crash loop runs it every 30 s at most.
THROTTLE_S = 30
#: The daily backstop when the config names no `daily_at`: the config's own default.
DAILY_AT = cs_config.DEFAULT_DAILY_AT
#: The agent's stdout and stderr, in crashsieve's state folder.
LOG_NAME = "alert-agent.log"
#: Code points below this are C0 control characters, refused with DEL in any path.
_CONTROL_LIMIT = 0x20
_DELETE = "\x7f"


@dataclass(frozen=True)
class AgentSpec:
    """Everything the plist names: interpreter, script, store, state folder, watched file."""

    home: Path
    python: str
    script: Path
    store: Path
    state_dir: Path
    watch: Path
    label: str = LABEL
    #: `XDG_CONFIG_HOME` at install, or None when it was unset.
    config_home: Path | None = None
    #: `XDG_STATE_HOME` at install, or None when it was unset.
    state_home: Path | None = None
    #: What `scratch_environment` answered at install, by variable name.
    scratch: Mapping[str, str] = field(default_factory=dict)
    #: The ProgramArguments install chose, the signed launcher's form; None is the
    #: direct form, `python` running `script` with `script_args`.
    program: tuple[str, ...] | None = None
    #: The daily run's time, as `StartCalendarInterval` takes it: the config's `daily_at`.
    daily_at: Mapping[str, int] = field(default_factory=lambda: dict(DAILY_AT))


#: The fstab the real host hands `scratch_environment`: none, as nothing is routed here.
LIVE_FSTAB: Path | None = None


def scratch_environment(home: Path, fstab: Path | None) -> dict[str, str]:
    """The agent's extra environment at install: always empty in this layout.

    The author's source tree routes `TMPDIR` to a scratch volume named in `fstab` under
    `home`; that routing serves one machine layout and is left out here, so the plist
    carries only the XDG homes.
    """
    return {}


def _environment(spec: AgentSpec) -> dict[str, str]:
    """The XDG homes set at install and `scratch_environment`'s answer, by variable name.

    Every value is a path, so `_problem` holds each one to the same absolute,
    control-character-free bar as the plist's other paths.
    """
    pairs = (
        ("XDG_CONFIG_HOME", spec.config_home),
        ("XDG_STATE_HOME", spec.state_home),
    )
    xdg = {name: str(path) for name, path in pairs if path is not None}
    return {**xdg, **spec.scratch}


def script_args(store: Path, state_dir: Path) -> list[str]:
    """The arguments the agent runs crashsieve with: `--mode alert` on this store and state."""
    return ["--mode", "alert", "--store", str(store), "--state", str(state_dir)]


def _program(spec: AgentSpec) -> list[str]:
    """The plist's ProgramArguments: the chosen program, else the direct form."""
    if spec.program is not None:
        return list(spec.program)
    return [spec.python, str(spec.script), *script_args(spec.store, spec.state_dir)]


def _problem(spec: AgentSpec) -> str | None:
    """Why `spec` cannot become a plist, or None when it can."""
    if spec.program == ():
        return "the program is empty"
    # The chosen program's executable is held to the same bar as every other path.
    launcher = [Path(spec.program[0])] if spec.program else []
    for path in (
        Path(spec.python),
        *launcher,
        spec.script,
        spec.store,
        spec.state_dir,
        spec.watch,
        *(Path(value) for value in _environment(spec).values()),
    ):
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
        raise ValueError(f"crashsieve alert agent: {problem}")
    log = str(spec.state_dir / LOG_NAME)
    plist: dict[str, object] = {
        "Label": spec.label,
        "ProgramArguments": _program(spec),
        "WatchPaths": [str(spec.watch)],
        "RunAtLoad": True,
        "StartCalendarInterval": dict(spec.daily_at),
        "ThrottleInterval": THROTTLE_S,
        "ProcessType": launchd_agent.PROCESS_TYPE_BACKGROUND,
        "StandardOutPath": log,
        "StandardErrorPath": log,
        **launchd_agent.associated_entry((APP_BUNDLE_ID,)),
    }
    environment = _environment(spec)
    if environment:
        plist["EnvironmentVariables"] = environment
    return plistlib.dumps(plist)


def plist_path(home: Path, label: str = LABEL) -> Path:
    """Where the agent's plist lives; a bad label raises ValueError."""
    return os_schedule_gen.launchd_plist_path(home, label=label)


def install(spec: AgentSpec, ctl: Launchctl, *, plist_at: Path | None = None) -> Path:
    """Write the plist and load the agent, confirmed by launchd; return the plist's path.

    The plist is rendered before anything else, so an unsafe spec writes nothing.
    """
    plist = render_plist(spec)
    target = plist_at or plist_path(spec.home, spec.label)
    launchd_agent.install_agent(ctl, label=spec.label, plist_path=target, plist=plist)
    return target


def uninstall(
    home: Path, ctl: Launchctl, *, label: str = LABEL, plist_at: Path | None = None
) -> None:
    """Unload the agent, confirmed by launchd, and remove its plist."""
    launchd_agent.uninstall_agent(
        ctl, label=label, plist_path=plist_at or plist_path(home, label)
    )


def state(ctl: Launchctl, label: str = LABEL) -> AgentState:
    """Whether launchd holds the agent: loaded, absent or unknown."""
    return launchd_agent.agent_state(ctl, label)


def switch_on(home: Path, ctl: Launchctl) -> None:
    """Enable the installed agent and load it, confirmed by launchd; its plist is untouched.

    :raises launchd_agent.LaunchdError: nothing is installed, or launchd did not confirm.
    """
    launchd_agent.enable_agent(ctl, label=LABEL, plist_path=plist_path(home))


def switch_off(home: Path, ctl: Launchctl) -> None:
    """Disable the installed agent and unload it, confirmed by launchd; its plist stays.

    A label with no plist is refused before launchctl runs, as `switch_on` refuses it:
    uninstall never clears launchd's switch, so one set on a label never installed would
    outlive everything that could explain it.

    :raises launchd_agent.LaunchdError: nothing is installed, or launchd did not confirm.
    """
    target = plist_path(home)
    if not target.is_file():
        raise launchd_agent.LaunchdError(
            f"{LABEL}: no installed plist at {target}; install it first"
        )
    launchd_agent.disable_agent(ctl, label=LABEL)


def switched_off(home: Path, ctl: Launchctl) -> bool:
    """Whether the installed agent is switched off; with no plist installed it is not.

    A switch left behind by an uninstall, which never clears it, is not an off agent: the
    plist is checked first, so that agent reads as not installed instead.

    :raises launchd_agent.LaunchdError: launchd's answer could not be read.
    """
    return plist_path(home).is_file() and disabled(ctl)


def disabled(ctl: Launchctl, label: str = LABEL) -> bool:
    """Whether the user switched the agent off, from launchd's own override record.

    :raises launchd_agent.LaunchdError: launchd's answer could not be read.
    """
    return launchd_agent.is_disabled(ctl, label)


def installed(home: Path, label: str = LABEL) -> dict[str, object] | None:
    """The installed plist, or None when the agent is not installed.

    :raises launchd_agent.LaunchdError: the installed plist is unreadable.
    """
    return launchd_agent.installed_plist(plist_path(home, label))


def _clock(calendar: object) -> str | None:
    """A `StartCalendarInterval` dict as `HH:MM`, or None when it is not one."""
    if not isinstance(calendar, dict):
        return None
    hour, minute = calendar.get("Hour"), calendar.get("Minute")
    if type(hour) is not int or type(minute) is not int:
        return None
    return f"{hour:02d}:{minute:02d}"


def drift(
    config: cs_config.SieveConfig, installed: Mapping[str, object] | None
) -> tuple[str, ...]:
    """One line when the installed agent's daily time is not the config's, else none.

    Only the calendar is compared: the watched file is crashkeep's run record, which no
    config key names. Nothing installed is no drift.
    """
    if installed is None:
        return ()
    calendar = installed.get("StartCalendarInterval")
    if calendar == config.daily_at:
        return ()
    wanted = _clock(config.daily_at)
    runs = _clock(calendar)
    if runs is None:
        return (
            f"the installed agent's daily time cannot be read, the config says {wanted}; "
            "reinstall it",
        )
    return (
        f"the installed agent runs daily at {runs}, the config says {wanted}; reinstall it",
    )

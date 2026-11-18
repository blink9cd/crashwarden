"""crashsieve's alert LaunchAgent: the plist it needs, and installing or removing it.

The agent runs `--mode alert` when crashkeep's run record changes (`WatchPaths` on its
`last.json`, which crashkeep rewrites at the end of every run), when it is loaded (at
install and at each login), and once a day. launchd's `WatchPaths` notices a change to the
path it names, not to files deep inside a folder, so watching the archive's top folder would
fire only when a month begins. The store is named explicitly, resolved
at install, so the agent always reads that one file and sees a verdict once the file holds
it: for a store kept under version control, once the verdict is committed in that copy.
launchd does not pass a shell's environment on, so `XDG_CONFIG_HOME` and `XDG_STATE_HOME`,
when set at install, are baked into the plist's `EnvironmentVariables`: the agent then reads
crashkeep's config and crashsieve's own from the same folders install did. No
shared builder emits `WatchPaths`, so this module builds the plist itself, as
crashkeep's `ck_agent` does; the install and removal sequence is `launchd_agent`'s.

The shared libraries must already be importable: the caller installs them through
`cs_libs.install` first.
"""

from __future__ import annotations

import plistlib
from dataclasses import dataclass
from pathlib import Path

import launchd_agent
import os_schedule_gen
from launchd_agent import AgentState, Launchctl

LABEL = "local.crashsieve.alert"
#: crashkeep writes its record once per run, and a crash loop runs it every 30 s at most.
THROTTLE_S = 30
#: The daily backstop, set a little after crashkeep's own daily run so it sweeps that run's
#: copies.
DAILY_AT = {"Hour": 12, "Minute": 15}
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


def _environment(spec: AgentSpec) -> dict[str, str]:
    """The XDG homes set at install, by variable name, for the plist's environment."""
    pairs = (
        ("XDG_CONFIG_HOME", spec.config_home),
        ("XDG_STATE_HOME", spec.state_home),
    )
    return {name: str(path) for name, path in pairs if path is not None}


def _problem(spec: AgentSpec) -> str | None:
    """Why `spec` cannot become a plist, or None when it can."""
    for path in (
        Path(spec.python),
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
        "ProgramArguments": [
            spec.python,
            str(spec.script),
            "--mode",
            "alert",
            "--store",
            str(spec.store),
            "--state",
            str(spec.state_dir),
        ],
        "WatchPaths": [str(spec.watch)],
        "RunAtLoad": True,
        "StartCalendarInterval": dict(DAILY_AT),
        "ThrottleInterval": THROTTLE_S,
        "ProcessType": launchd_agent.PROCESS_TYPE_BACKGROUND,
        "StandardOutPath": log,
        "StandardErrorPath": log,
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

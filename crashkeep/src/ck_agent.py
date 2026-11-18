"""crashkeep's user LaunchAgent: the plist it needs, and installing or removing it.

The agent runs `--mode run` when any watched report folder changes (`WatchPaths`), when it is
loaded (at install and at each login), and once a day. No shared plist builder emits
`WatchPaths`, so this module builds the plist itself; the install and removal sequence, and
its waits on launchd's own answers, are the shared `launchd_agent` library's.

Importing it puts the shared libraries on `sys.path` first, through `ck_libs`, so the module
imports alone as well as from the tool or the suite.
"""

from __future__ import annotations

import plistlib
from dataclasses import dataclass
from pathlib import Path

import ck_libs

ck_libs.install(Path(__file__).resolve())

import launchd_agent  # noqa: E402 - the shared library is findable only after ck_libs.install
import os_schedule_gen  # noqa: E402 - the shared library is findable only after ck_libs.install
from launchd_agent import AgentState, Launchctl  # noqa: E402 - as above

LABEL = "local.crashkeep"
#: A crash loop rewrites the folder constantly; one run per 30 s takes every report present.
THROTTLE_S = 30
#: The daily catch-up, for anything a sleeping Mac's missed trigger left behind.
DAILY_AT = {"Hour": 12, "Minute": 0}
#: The agent's stdout and stderr, in the state folder.
LOG_NAME = "agent.log"
#: Code points below this are C0 control characters, refused as in ck_config, with DEL.
_CONTROL_LIMIT = 0x20
_DELETE = "\x7f"


@dataclass(frozen=True)
class AgentSpec:
    """Everything the plist names: the interpreter, the tool, its config and state, the folders."""

    home: Path
    python: str
    script: Path
    config_path: Path
    state_dir: Path
    watch: tuple[Path, ...]
    label: str = LABEL


def _problem(spec: AgentSpec) -> str | None:
    """Why `spec` cannot become a plist, or None when it can."""
    paths = [
        Path(spec.python),
        spec.script,
        spec.config_path,
        spec.state_dir,
        *spec.watch,
    ]
    for path in paths:
        if not path.is_absolute():
            return f"{path} is not absolute"
        if any(ord(c) < _CONTROL_LIMIT or c == _DELETE for c in str(path)):
            return f"{path!r} holds a control character"
    if not spec.watch:
        return "there is no folder to watch"
    return None


def render_plist(spec: AgentSpec) -> bytes:
    """Return the agent's plist.

    :raises ValueError: a path is relative or holds a control character, or nothing is watched.
    """
    problem = _problem(spec)
    if problem is not None:
        raise ValueError(f"crashkeep agent: {problem}")
    log = str(spec.state_dir / LOG_NAME)
    return plistlib.dumps(
        {
            "Label": spec.label,
            "ProgramArguments": [
                spec.python,
                str(spec.script),
                "--mode",
                "run",
                "--config",
                str(spec.config_path),
                "--state",
                str(spec.state_dir),
            ],
            "WatchPaths": [str(p) for p in spec.watch],
            "RunAtLoad": True,
            "StartCalendarInterval": dict(DAILY_AT),
            "ThrottleInterval": THROTTLE_S,
            "ProcessType": launchd_agent.PROCESS_TYPE_BACKGROUND,
            "StandardOutPath": log,
            "StandardErrorPath": log,
        }
    )


def plist_path(home: Path, label: str = LABEL) -> Path:
    """Where the agent's plist lives; a bad label raises ValueError."""
    return os_schedule_gen.launchd_plist_path(home, label=label)


def watched_sources(sources: tuple[Path, ...]) -> tuple[Path, ...]:
    """The sources that exist as folders now; launchd cannot watch a missing one usefully."""
    return tuple(source for source in sources if source.is_dir())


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

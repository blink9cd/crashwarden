"""crashkeep's user LaunchAgent: the plist it needs, and installing or removing it.

The agent runs `--mode run` when any watched report folder changes (`WatchPaths`), when it is
loaded (at install and at each login), and once a day. No shared plist builder emits
`WatchPaths`, so this module builds the plist itself; the install and removal sequence, and
its waits on launchd's own answers, are the shared `launchd_agent` library's.

Where the machine's fstab mounts a scratch volume, install bakes its `tmp` zone
into the plist as `TMPDIR` (`scratch_environment`), so the agent's temporary files land
there; elsewhere the plist carries no environment.

`render_plist` stays pure: install chooses the ProgramArguments (the signed launcher's
form, through `cw_launcher`, or none) and hands them in as `AgentSpec.program`; without one
the plist is the direct form, `python` running `script`.

`drift` finds the config edits an installed plist has not taken, since the watch list and
the daily time are baked in at install: an edit never reinstalled would otherwise go
unnoticed. Its folder half reads `ck_installed`'s install record, not the plist, so it
reports edits only, never the world changing (a discovered folder coming or going, a
configured folder created since install). The one exception is a folder a run discovered
that the install record says the agent does not watch: install watches the last run's
discovered folders (`watch_list`), so that folder needs a reinstall to be watched, and a
line says so. A discovered folder gone since install raises nothing. The sanitizer inbox is
compared the same way as `sources`: an `inbox` the record does not name is a line. So is a
record saying the agent does not watch the shared devices folder; the device folders in it
are never compared, so adding a device needs no reinstall.

Importing it puts the shared libraries on `sys.path` first, through `ck_libs`, so the module
imports alone as well as from the tool or the suite.
"""

from __future__ import annotations

import plistlib
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Final

import ck_libs

ck_libs.install(Path(__file__).resolve())

import ck_config  # noqa: E402 - imported once the libraries it reads are on sys.path
import ck_discover  # noqa: E402 - as above
from ck_installed import InstallRecord  # noqa: E402 - as above

import launchd_agent  # noqa: E402 - the shared library is findable only after ck_libs.install
import os_schedule_gen  # noqa: E402 - the shared library is findable only after ck_libs.install
import scratch_layout  # noqa: E402 - the shared library is findable only after ck_libs.install
from launchd_agent import Launchctl  # noqa: E402 - as above

LABEL = "local.crashkeep"
#: The app this agent belongs to: System Settings' Login Items lists the agent under its
#: row. Restated from that app's layout.json, which a test pins.
APP_BUNDLE_ID: Final = "local.crashwarden.menubar"
#: A crash loop rewrites the folder constantly; one run per 30 s takes every report present.
THROTTLE_S = 30
#: The daily catch-up's time when the config names none: the config's own default.
DEFAULT_DAILY_AT = ck_config.DEFAULT_DAILY_AT
#: The agent's stdout and stderr, in the state folder.
LOG_NAME = "agent.log"
#: The inbox install creates is private: reports carry personal data.
INBOX_MODE = 0o700
#: Said of an agent installed before crashkeep watched the shared devices folder.
DEVICES_DRIFT = (
    "the installed agent does not watch the folder added devices use; reinstall it"
)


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
    #: What `scratch_environment` answered at install, by variable name; the plist's
    #: `EnvironmentVariables` when non-empty.
    scratch: Mapping[str, str] = field(default_factory=dict)
    #: The ProgramArguments install chose, the signed launcher's form; None is the
    #: direct form, `python` running `script` with `script_args`.
    program: tuple[str, ...] | None = None
    #: The daily catch-up's time, the config's `daily_at`, as `StartCalendarInterval`.
    daily_at: dict[str, int] = field(default_factory=lambda: dict(DEFAULT_DAILY_AT))


#: The fstab the real host hands `scratch_environment`: the system's.
LIVE_FSTAB: Path | None = scratch_layout.DEFAULT_FSTAB


def scratch_environment(home: Path, fstab: Path | None) -> dict[str, str]:
    """`TMPDIR` for the agent when `fstab` mounts the scratch volume under `home`, else {}.

    `fstab` is the file read; None reads nothing and routes nothing, and only the real
    host names `LIVE_FSTAB`. The answer is read once, at install, and baked into the
    plist, as `scratch_layout.launchd_environment` describes.
    """
    if fstab is None:
        return {}
    return scratch_layout.launchd_environment(home, fstab)


def script_args(config_path: Path, state_dir: Path) -> list[str]:
    """The arguments the agent runs crashkeep with: `--mode run` on this config and state."""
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


def path_problem(paths: Iterable[Path]) -> str | None:
    """Why one of `paths` cannot go into an installed agent, or None when each can."""
    for path in paths:
        if not path.is_absolute():
            return f"{path} is not absolute"
        if ck_config.has_control_character(str(path)):
            return f"{path!r} holds a control character"
    return None


def _problem(spec: AgentSpec) -> str | None:
    """Why `spec` cannot become a plist, or None when it can."""
    if spec.program == ():
        return "the program is empty"
    # The chosen program's executable is held to the same bar as every other path.
    launcher = [Path(spec.program[0])] if spec.program else []
    paths = [
        Path(spec.python),
        *launcher,
        spec.script,
        spec.config_path,
        spec.state_dir,
        *spec.watch,
        *(Path(value) for value in spec.scratch.values()),
    ]
    problem = path_problem(paths)
    if problem is not None:
        return problem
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
    plist: dict[str, object] = {
        "Label": spec.label,
        "ProgramArguments": _program(spec),
        "WatchPaths": [str(p) for p in spec.watch],
        "RunAtLoad": True,
        "StartCalendarInterval": dict(spec.daily_at),
        "ThrottleInterval": THROTTLE_S,
        # Someone may be watching for a report just copied, and macOS prunes the originals:
        # under Background a busy Mac left one run unfinished for over half an hour.
        "ProcessType": launchd_agent.PROCESS_TYPE_STANDARD,
        "StandardOutPath": log,
        "StandardErrorPath": log,
        **launchd_agent.associated_entry((APP_BUNDLE_ID,)),
    }
    # Only a non-empty environment is written, so an unrouted job inherits launchd's own.
    if spec.scratch:
        plist["EnvironmentVariables"] = dict(spec.scratch)
    return plistlib.dumps(plist)


def plist_path(home: Path, label: str = LABEL) -> Path:
    """Where the agent's plist lives; a bad label raises ValueError."""
    return os_schedule_gen.launchd_plist_path(home, label=label)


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


def watched_sources(sources: tuple[Path, ...]) -> tuple[Path, ...]:
    """The sources that exist as folders now; launchd cannot watch a missing one usefully."""
    return tuple(source for source in sources if source.is_dir())


def make_inbox(inbox: Path | None) -> None:
    """Create the inbox, private, when it is configured and missing.

    `mkdir`'s mode reaches the leaf only; an inbox that already exists keeps its mode.
    """
    if inbox is not None:
        inbox.mkdir(parents=True, exist_ok=True, mode=INBOX_MODE)


def watch_list(
    sources: tuple[Path, ...],
    recorded: tuple[str, ...],
    *,
    home: Path,
    inbox: Path | None = None,
) -> tuple[Path, ...]:
    """The folders install watches: sources, the inbox, then recorded discovered folders.

    Install creates the inbox first (`make_inbox`), so it is watched without a check.

    A recorded folder is not checked for existence: the run that recorded it held the
    agent's privacy grants, and this process may not even be allowed to look. launchd
    watches with its own rights. A name already watched, or repeated, is watched once.
    """
    watched = watched_sources(sources) + (() if inbox is None else (inbox,))
    root = home / ck_discover.APP_SUPPORT
    extra = tuple(
        path
        for path in dict.fromkeys(root / name for name in recorded)
        if path not in watched
    )
    return watched + extra


def install(spec: AgentSpec, ctl: Launchctl, *, plist_at: Path | None = None) -> Path:
    """Write the plist and load the agent, confirmed by launchd; return the plist's path.

    The plist is rendered before anything else, so an unsafe spec writes nothing. The
    interpreter and the script are named through a Homebrew formula's `opt` link when
    they sit in one, since the versioned folder is gone after an upgrade.
    """
    spec = replace(
        spec,
        python=str(launchd_agent.stable_path(Path(spec.python))),
        script=launchd_agent.stable_path(spec.script),
    )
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


def _shown_time(calendar: object) -> str | None:
    """`calendar` as `HH:MM` when it is exactly an hour and a minute, else None."""
    if not isinstance(calendar, dict) or set(calendar) != {"Hour", "Minute"}:
        return None
    hour, minute = calendar["Hour"], calendar["Minute"]
    if any(isinstance(n, bool) or not isinstance(n, int) for n in (hour, minute)):
        return None
    return f"{hour:02d}:{minute:02d}"


def _time_drift(config: ck_config.Config, calendar: object) -> str | None:
    """One line when the installed daily time is not the config's, else None."""
    if calendar == config.daily_at:
        return None
    wanted = _shown_time(config.daily_at)
    shown = _shown_time(calendar)
    if shown is None:
        return (
            f"the installed agent's daily time is unreadable, the config says {wanted}; "
            "reinstall it"
        )
    return (
        f"the installed agent runs daily at {shown}, the config says {wanted}; "
        "reinstall it"
    )


def _discovered_drift(
    record: InstallRecord | None, discovered: tuple[str, ...]
) -> str | None:
    """One line naming each folder a run `discovered` that `record` says is not watched.

    None when nothing is missing, or when there is no record or it predates `discovered`.
    """
    if record is None or record.discovered is None:
        return None
    missing = [name for name in discovered if name not in record.discovered]
    if not missing:
        return None
    return (
        f"a run discovered {len(missing)} crash folder(s) the installed agent does not "
        f"watch: {', '.join(missing)}; reinstall it"
    )


def drift(
    config: ck_config.Config,
    installed: Mapping[str, object] | None,
    *,
    record: InstallRecord | None = None,
    discovered: tuple[str, ...] = (),
) -> tuple[str, ...]:
    """One line per config edit the `installed` plist has not taken; () when none is.

    The time is compared with the plist's `StartCalendarInterval`. The folders are the
    config's own `sources` against the install `record`, exactly: the plist cannot tell an
    edit from a folder appearing, the record can. With no record (an agent installed
    before install wrote one) the folders are not compared at all. `discovered` is the
    last run record's discovered folders, never a fresh discovery; one the record's own
    `discovered` lacks is one more line (`_discovered_drift`).
    """
    if installed is None:
        return ()
    lines = []
    time = _time_drift(config, installed.get("StartCalendarInterval"))
    if time is not None:
        lines.append(time)
    sources = tuple(str(path) for path in config.sources)
    if record is not None and record.sources != sources:
        lines.append(
            "the installed agent watches other folders than the config's sources; "
            "reinstall it"
        )
    inbox = None if config.inbox is None else str(config.inbox)
    if record is not None and record.inbox != inbox:
        lines.append(
            "the installed agent's inbox is not the config's inbox; reinstall it"
        )
    if record is not None and not record.devices:
        lines.append(DEVICES_DRIFT)
    unwatched = _discovered_drift(record, discovered)
    if unwatched is not None:
        lines.append(unwatched)
    return tuple(lines)

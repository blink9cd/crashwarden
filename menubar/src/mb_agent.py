"""`install` and `uninstall`: the app's login agent, its settings, and the bundle it runs.

`install` refuses an entry script in a linked git worktree: such a checkout is often
removed once its work is done, and an agent should run from a copy that stays. It refuses an absent signing setting with how to write it, and
refuses when a file the settings must name is missing: the interpreter this command
runs under (an absolute path, kept as launched, never resolved, since resolving a
virtual environment's interpreter link would lose the environment), and crashkeep's and
crashsieve's scripts beside this tool's folder. devicepull is named whenever its script
exists: the window adds the first device, so there may be no config yet. crashsieve's
waiting list and sweep page are named in its state folder (`$XDG_STATE_HOME/crashwarden`,
else `~/.local/state/crashwarden`), as crashsieve itself finds it; a relative
`XDG_STATE_HOME` or `XDG_CONFIG_HOME` is refused, since every settings path is absolute.
The settings also name this tool's own entry script, as `menubar`, which the app runs
with `--mode disable` and `--mode enable` to switch its own login agent. A link in the
settings file's place is refused too, before anything is built. These refusals run here,
in this order, before anything is handed on.

The rest is menubar_kit's install (`mk_agent.install_app`), handed this tray's spec: it
builds, signs and verifies the bundle in a staging folder with the hardened runtime
(`mb_bundle.OPTIONS`), reads the staged bundle's designated requirement, and only then
touches the running app, swapping the bundle in and writing `settings.json`, mode 0600,
with that requirement in it, pinning the signer `status` checks the app against. A
failure after the old agent was stopped says so (`STOPPED_NOTE`). The kit then loads the
agent and confirms the app running.

The agent runs the app at load and at every login as an Interactive process, and
restarts it only after a crash or a failed exit, behind launchd's 10 s throttle: Quit
exits 0, so the app stays quit until the next login. Its PATH is `mk_agent.PATH_VALUE`, and
its `TMPDIR` is the scratch volume's `tmp` zone where the host's fstab mounts it. The
plist also carries whichever of `XDG_CONFIG_HOME` and `XDG_STATE_HOME` was set at
install, so the status commands the app runs look in the folders its settings name.

`uninstall` unloads the agent and removes its plist; the app and its settings stay.

Entry point assumptions: imported by the tool's modules, with `src/`, the kit's `src/`,
signed_app's ``src/`` and the shared libraries on `sys.path`, as `menubar.py` arranges.
"""

from __future__ import annotations

import dataclasses
import json
import os
import stat
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Final

import mb_bundle
import mb_layout
import mk_agent
import mk_bundle
import scratch_layout
from app_install import refuse_linked_worktree
from mb_layout import NamedFiles
from mk_bundle import Refused

if TYPE_CHECKING:
    from app_host import Host
    from mk_layout import Layout, Paths

__all__ = [
    "LIVE_FSTAB",
    "STOPPED_NOTE",
    "XDG_NAMES",
    "install",
    "scratch_environment",
    "uninstall",
    "xdg_environment",
]

#: The fstab the real host hands `scratch_environment`: the system's.
LIVE_FSTAB: Path | None = scratch_layout.DEFAULT_FSTAB
#: Each agent's script, relative to the folder above this tool's.
_CRASHKEEP: Final = Path("crashkeep/crashkeep.py")
_CRASHSIEVE: Final = Path("crashsieve/crashsieve.py")
_DEVICEPULL: Final = Path("devicepull/devicepull.py")
#: The XDG homes install reads, and hands on to the app's environment when set.
XDG_NAMES: Final = ("XDG_CONFIG_HOME", "XDG_STATE_HOME")
#: What a failure after the old agent was stopped adds to its ERROR line.
STOPPED_NOTE: Final = "the app is stopped until the next login or a re-run of install"


def scratch_environment(
    home: Path, fstab: Path | None
) -> dict[str, str]:  # pragma: only-on posix
    """`TMPDIR` for the agent when `fstab` mounts the scratch volume under `home`, else {}.

    `fstab` is the file read; None reads nothing and routes nothing, and only the real
    host names `LIVE_FSTAB`. The answer is read once, at install, and baked in.
    """
    if fstab is None:
        return {}
    return scratch_layout.launchd_environment(home, fstab)


def xdg_environment(
    env: Mapping[str, str],
) -> dict[str, str]:  # pragma: only-on posix
    """Each of `XDG_NAMES` set (non-empty) in `env`, by name; the rest are omitted.

    The app runs every status command with its own environment, so a home install read
    from here must reach the app too, or the tools would look in the default folders and
    disagree with the settings. `_named_files` has already refused a relative value.
    """
    return {name: env[name] for name in XDG_NAMES if env.get(name)}


def _xdg_home(env: Mapping[str, str], name: str, default: Path) -> Path:
    """`env[name]` when set, else `default`; Refused when it is set and relative."""
    value = env.get(name)
    if not value:
        return default
    if not Path(value).is_absolute():
        raise Refused(
            f"{name} ({value}) is not an absolute path; set it to one, or unset it"
        )
    return Path(value)


def _required_script(host: Host, relative: Path) -> Path:
    """The agent's script beside this tool's folder; Refused when it is missing."""
    script = host.script.parent.parent / relative
    if not script.is_file():
        raise Refused(f"no {relative.name} beside this tool's folder, at {script}")
    return script


def _named_files(host: Host, python: str, env: Mapping[str, str]) -> NamedFiles:
    """Every file the settings name; Refused when a required one is missing."""
    interpreter = Path(python)
    if not interpreter.is_absolute() or not interpreter.is_file():
        raise Refused(
            f"the interpreter this command runs under ({python or 'unnamed'}) is not an "
            "absolute path to a file; from crashwarden's folder, run install as "
            "<venv>/bin/python menubar/menubar.py --mode install, where <venv> is the "
            "virtual environment's absolute path"
        )
    crashkeep = _required_script(host, _CRASHKEEP)
    crashsieve = _required_script(host, _CRASHSIEVE)
    # Checked, not used: the settings name nothing in it, but the app is handed it.
    _xdg_home(env, "XDG_CONFIG_HOME", host.home / ".config")
    state_home = _xdg_home(env, "XDG_STATE_HOME", host.home / ".local" / "state")
    devicepull = host.script.parent.parent / _DEVICEPULL
    state = state_home / mb_layout.STATE_FOLDER
    return NamedFiles(
        python=interpreter,
        crashkeep=crashkeep,
        crashsieve=crashsieve,
        devicepull=devicepull if devicepull.is_file() else None,
        waiting_file=state / mb_layout.WAITING_NAME,
        page_file=state / mb_layout.PAGE_NAME,
        menubar=host.script,
    )


def _refuse_linked_settings(paths: Paths) -> None:
    """Refuse a link in the settings file's place, before anything is built or stopped.

    The atomic write would replace the link rather than follow it, but a planted link is
    a sign someone else arranged the folder, and status refuses to read through one too.
    """
    try:
        info = os.lstat(paths.settings_file)
    # No entry, or a folder above it that is a file: no link is there, and the later
    # steps report a folder they cannot make as their own failure.
    except (FileNotFoundError, NotADirectoryError):
        return
    if stat.S_ISLNK(info.st_mode):
        raise Refused(
            f"the settings file {paths.settings_file} is a link; remove it and run "
            "install again"
        )


def _settings_bytes(
    named: NamedFiles, requirement: str
) -> bytes:  # pragma: only-on posix
    """The settings document's bytes, pinned to the staged bundle's signer."""
    document = mb_layout.settings_document(
        dataclasses.replace(named, requirement=requirement)
    )
    return (json.dumps(document, indent=2) + "\n").encode("utf-8")


def _install_through_kit(
    host: Host,
    layout: Layout,
    named: NamedFiles,
    env: Mapping[str, str],
) -> int:  # pragma: only-on posix
    """Hand the checked spec to menubar_kit's POSIX install."""
    spec = mk_agent.AppInstall(
        settings_for=lambda requirement: _settings_bytes(named, requirement),
        environment={
            **xdg_environment(env),
            **scratch_environment(host.home, host.fstab),
        },
        stopped_note=STOPPED_NOTE,
        bundle=mb_bundle.OPTIONS,
    )
    return mk_agent.install_app(host, layout, mb_bundle.app_package(host), spec)


def install(host: Host, layout: Layout, *, python: str, env: Mapping[str, str]) -> int:
    """Refuse what only this tray knows, then install through the kit; 0 once it runs.

    `python` is the interpreter the settings name, and `env` the environment the XDG
    folders are read from.
    """
    refuse_linked_worktree(host)
    mk_bundle.read_identity(host, layout)
    named = _named_files(host, python, env)
    _refuse_linked_settings(layout.paths(host.home))
    return _install_through_kit(host, layout, named, env)  # pragma: only-on posix


def uninstall(host: Host, layout: Layout) -> None:
    """Unload the agent and remove its plist through the kit; the app and settings stay."""
    mk_agent.uninstall_app(host, layout)

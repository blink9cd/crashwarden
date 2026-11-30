"""`install` and `uninstall`: the app's login agent, its settings, and the bundle it runs.

`install` refuses an entry script in a linked git worktree: such a checkout is often
removed once its work is done, and an agent should run from a copy that stays. It refuses an absent signing setting with how to write it, and
refuses when a file the settings must name is missing: the interpreter this command
runs under (an absolute path, kept as launched, never resolved, since resolving a
virtual environment's interpreter link would lose the environment), and crashkeep's and
crashsieve's scripts beside this tool's folder. devicepull is named only when its script
and its config both exist, so a Mac without it gets no devicepull row. crashsieve's
waiting list and sweep page are named in its state folder (`$XDG_STATE_HOME/crashwarden`,
else `~/.local/state/crashwarden`), as crashsieve itself finds it; a relative
`XDG_STATE_HOME` or `XDG_CONFIG_HOME` is refused, since every settings path is absolute.
The settings also name this tool's own entry script, as `menubar`, which the app runs
with `--mode disable` and `--mode enable` to switch its own login agent. A link in the
settings file's place is refused too, before anything is built.

It then removes the work folders an install no longer running left, and builds, signs
and verifies the bundle in a staging folder inside the data folder, then reads its
designated requirement (`_pin_signer`), so a failed build leaves the running app, and its
settings, untouched. Only then does it touch the running
app: the agent's plist is written first, so a failure from here on still leaves a plist
to retry from; an agent launchd answers about unexpectedly is refused before anything is
replaced; a loaded agent is stopped with its plist kept; the bundle is swapped in (the
new and the old exchanged in one atomic step); the staging folder, now holding the old
one, is deleted, a failure to delete it being a warning since the new app is in place;
and only then is `settings.json` written, mode 0600 and atomically, the requirement in
it pinning the signer `status` checks the app against. The agent is then
loaded through `launchd_agent`, which polls `launchctl print` for absent before the
bootstrap and for loaded after it. A failure after the old agent was stopped says so
(`STOPPED_NOTE`).

Last, it polls `launchctl print` until the app's process is running, waiting
`RUNNING_WAITS_S` in turn (the last repeating) inside `RUNNING_DEADLINE_S`; an app never
seen running is exit 1, "loaded; not confirmed running", naming its last exit when the
print gives one, and its error log. The same print's launch constraint is read back: one
keyed on the executable's cdhash, as an ad-hoc signature leaves it, would not admit the
next rebuild's app, so it is one warning line naming the cure, a team identity.

The agent runs the app at load and at every login as an Interactive process, and
restarts it only after a crash or a failed exit, behind launchd's 10 s throttle: Quit
exits 0, so the app stays quit until the next login. Its PATH is `/usr/bin:/bin`, and
the plist also carries whichever of `XDG_CONFIG_HOME` and `XDG_STATE_HOME` was set at
install, so the status commands the app runs look in the folders its settings name.

`uninstall` unloads the agent and removes its plist; the app and its settings stay.

`switch_on` is `--mode enable`'s: it switches the agent on and, when the agent was
loaded but the app is not running (it switched itself off and quit), kickstarts it and
confirms it running with the same polls install uses.

The linked-worktree check, the swap and the private folders are signed_app's
(`app_install`); this module holds the order of steps and the app's own messages.

Entry point assumptions: imported by the tool's modules, with `src/`, signed_app's
``src/`` and the shared libraries on `sys.path`.
"""

from __future__ import annotations

import contextlib
import dataclasses
import json
import os
import shutil
import stat
import subprocess
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import app_bundle
import atomic_write
import launchd_agent
import mb_bundle
import mb_layout
import mb_status
from app_install import make_private, refuse_linked_worktree, swap_in, sweep_stale_work
from mb_bundle import BuildFailed, Refused
from mb_host import Host
from mb_layout import Layout, MbPaths, NamedFiles

__all__ = [
    "LIVE_FSTAB",
    "PATH_VALUE",
    "RUNNING_DEADLINE_S",
    "RUNNING_WAITS_S",
    "SETTINGS_MODE",
    "STOPPED_NOTE",
    "XDG_NAMES",
    "agent_plist",
    "install",
    "swap_in",
    "switch_on",
    "uninstall",
    "xdg_environment",
]

#: The agent's whole PATH: launchd's own is minimal, and the app runs every status
#: command by the absolute interpreter path its settings name.
PATH_VALUE: Final = "/usr/bin:/bin"
#: The settings file's mode: the user's alone, since it names paths under the home.
SETTINGS_MODE: Final = 0o600
#: A LaunchAgent plist's mode, as `launchd_agent` writes one.
PLIST_MODE: Final = 0o644
#: The fstab signed_app's real host is handed: none, as this app routes nothing to a
#: volume, and the plist carries only its PATH and the XDG homes.
LIVE_FSTAB: Path | None = None
#: Each agent's script, relative to the folder above this tool's.
_CRASHKEEP: Final = Path("crashkeep/crashkeep.py")
_CRASHSIEVE: Final = Path("crashsieve/crashsieve.py")
_DEVICEPULL: Final = Path("devicepull/devicepull.py")
#: devicepull's config, relative to the config home, as devicepull finds it.
_DEVICEPULL_CONFIG: Final = Path("crashwarden/devicepull.toml")
#: crashsieve's state folder, relative to the state home, and the two files in it.
_STATE_FOLDER: Final = "crashwarden"
_WAITING_NAME: Final = "waiting.json"
_PAGE_NAME: Final = "sweep.html"
#: The XDG homes install reads, and hands on to the app's environment when set.
XDG_NAMES: Final = ("XDG_CONFIG_HOME", "XDG_STATE_HOME")
#: What a failure after the old agent was stopped adds to its ERROR line.
STOPPED_NOTE: Final = "the app is stopped until the next login or a re-run of install"
#: How long install waits for the loaded app's process to be running.
RUNNING_DEADLINE_S: Final = 10.0
#: The waits between reads of launchctl print; the last repeats until the deadline.
RUNNING_WAITS_S: Final = (0.25, 0.5, 1.0, 2.0)
#: The warning for a launch constraint keyed on the executable's cdhash.
CDHASH_WARNING: Final = (
    "WARNING: launchd keys this agent's launch constraint on the app's cdhash, as an "
    "ad-hoc signature leaves it, so the next rebuild's app may not launch; set a team "
    "signing identity and run install again"
)


def xdg_environment(env: Mapping[str, str]) -> dict[str, str]:
    """Each of `XDG_NAMES` set (non-empty) in `env`, by name; the rest are omitted.

    The app runs every status command with its own environment, so a home install read
    from here must reach the app too, or the tools would look in the default folders and
    disagree with the settings. `_named_files` has already refused a relative value.
    """
    return {name: env[name] for name in XDG_NAMES if env.get(name)}


def agent_plist(
    layout: Layout, paths: MbPaths, environment: Mapping[str, str]
) -> bytes:
    """The agent's plist: the installed app at load, restarted only after a failure."""
    executable = mb_bundle.bundle_executable(paths.app_bundle, layout)
    return launchd_agent.build_keepalive_plist(
        label=layout.launchd_label,
        program_arguments=[str(executable)],
        working_directory=str(paths.data_dir),
        log_paths=(str(paths.out_log), str(paths.err_log)),
        path_value=PATH_VALUE,
        keep_alive=launchd_agent.RESTART_AFTER_FAILURE,
        process_type=launchd_agent.PROCESS_TYPE_INTERACTIVE,
        environment=environment,
    )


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
    config_home = _xdg_home(env, "XDG_CONFIG_HOME", host.home / ".config")
    state_home = _xdg_home(env, "XDG_STATE_HOME", host.home / ".local" / "state")
    devicepull = host.script.parent.parent / _DEVICEPULL
    set_up = devicepull.is_file() and (config_home / _DEVICEPULL_CONFIG).is_file()
    state = state_home / _STATE_FOLDER
    return NamedFiles(
        python=interpreter,
        crashkeep=crashkeep,
        crashsieve=crashsieve,
        devicepull=devicepull if set_up else None,
        waiting_file=state / _WAITING_NAME,
        page_file=state / _PAGE_NAME,
        menubar=host.script,
    )


def _refuse_linked_settings(paths: MbPaths) -> None:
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


def _stage_bundle(host: Host, layout: Layout, paths: MbPaths, identity: str) -> Path:
    """Build, sign and verify a new bundle in a fresh staging folder; return the bundle.

    The staging folder is named by this process's id, so a folder of that name is one an
    earlier run of this command left, and is replaced. A failure removes it.
    """
    staging = paths.data_dir / f".staging-{host.pid}"
    if staging.exists():
        shutil.rmtree(staging)
    make_private(staging)
    try:
        return mb_bundle.build_bundle(host, layout, staging, identity)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise


@dataclass(frozen=True)
class InstallEnv:
    """What install read from its environment: the settings' files and the XDG homes."""

    named: NamedFiles
    xdg: Mapping[str, str]


def _write_settings(paths: MbPaths, named: NamedFiles) -> None:
    """Write settings.json, mode 0600, in one step no reader sees half of."""
    document = mb_layout.settings_document(named)
    data = (json.dumps(document, indent=2) + "\n").encode("utf-8")
    atomic_write.replace_bytes(paths.settings_file, data, mode=SETTINGS_MODE)


def _swap(host: Host, paths: MbPaths, staged: Path) -> None:
    """Swap the staged bundle in, in one step, then remove the staging folder.

    After an upgrade the staging folder holds the old bundle, so removing it removes
    that too; a failure to remove it is a warning, since the new app is in place.
    """
    try:
        swap_in(staged, paths.app_bundle)
    except OSError as error:
        raise BuildFailed(
            f"could not swap the new app into {paths.app_bundle} "
            f"({type(error).__name__})"
        ) from None
    try:
        shutil.rmtree(staged.parent)
    except OSError as error:
        print(
            f"WARNING: the new app is in place, but could not remove the old app in "
            f"the staging folder {staged.parent} ({type(error).__name__}); remove it "
            "by hand",
            file=host.err,
        )


def _stop_old_agent(host: Host, layout: Layout) -> bool:
    """Stop a loaded agent, keeping its plist; refuse an agent launchd answers oddly about.

    Returns whether an agent was stopped. An unexpected answer is refused here, before
    the swap, because the swap deletes the old app and nothing after it can undo that.
    """
    label = layout.launchd_label
    state = launchd_agent.agent_state(host.launchctl, label)
    if state is launchd_agent.AgentState.UNKNOWN:
        raise launchd_agent.LaunchdError(
            f"{label}: launchctl gave an unexpected answer, so the running app was "
            "left untouched"
        )
    if state is not launchd_agent.AgentState.LOADED:
        return False
    launchd_agent.stop_agent(host.launchctl, label=label)
    return True


def _noted(message: str, stopped: bool) -> str:
    """`message`, with `STOPPED_NOTE` when an old agent was stopped before it."""
    return f"{message}; {STOPPED_NOTE}" if stopped else message


def _replace_agent(
    host: Host, layout: Layout, paths: MbPaths, staged: Path, install_env: InstallEnv
) -> None:
    """Write the plist, stop the old agent, swap, write the settings, and load the agent.

    The settings are written only once the new app is in place, so an old app is never
    left reading settings written for the new one.
    """
    # Made first: a refused folder (a planted symlink) must stop install before the old
    # agent is stopped or its app swapped out. launchd opens the logs but makes no folder.
    make_private(paths.logs_dir)
    plist = agent_plist(layout, paths, install_env.xdg)
    paths.launch_agents_dir.mkdir(parents=True, exist_ok=True)
    atomic_write.replace_bytes(paths.launch_agent_plist, plist, mode=PLIST_MODE)
    stopped = _stop_old_agent(host, layout)
    try:
        _swap(host, paths, staged)
        _write_settings(paths, install_env.named)
        launchd_agent.install_agent(
            host.launchctl,
            label=layout.launchd_label,
            plist_path=paths.launch_agent_plist,
            plist=plist,
        )
    except BuildFailed as error:
        raise BuildFailed(_noted(str(error), stopped)) from None
    except OSError as error:
        message = f"install failed: {type(error).__name__}: {error}"
        raise BuildFailed(_noted(message, stopped)) from None
    except launchd_agent.LaunchdError as error:
        raise launchd_agent.LaunchdError(_noted(str(error), stopped)) from error


def _pin_signer(host: Host, staged: Path, install_env: InstallEnv) -> InstallEnv:
    """`install_env` with the staged bundle's designated requirement in its settings.

    Read from the signed bundle before it is swapped in, so a codesign that cannot give it
    fails install with the old app still in place. status verifies the installed app
    against it, so an app re-signed by another identity shows as not matching.
    """
    requirement = app_bundle.designated_requirement(host, staged)
    named = dataclasses.replace(install_env.named, requirement=requirement)
    return dataclasses.replace(install_env, named=named)


def _install_bundle(
    host: Host, layout: Layout, paths: MbPaths, identity: str, install_env: InstallEnv
) -> None:
    """Stage the new bundle and put it in place under a loaded agent.

    A file-system failure anywhere here (a folder that cannot be made, a plist that cannot
    be written) is BuildFailed, one line naming its type, never a traceback.
    """
    try:
        make_private(paths.data_dir)
        sweep_stale_work(paths.data_dir, host.pid, host.err)
        staged = _stage_bundle(host, layout, paths, identity)
        try:
            pinned = _pin_signer(host, staged, install_env)
            _replace_agent(host, layout, paths, staged, pinned)
        finally:
            # Gone already once the swap succeeds; left when a step before it failed
            # (launchd, the swap itself) or its removal after the swap did.
            shutil.rmtree(staged.parent, ignore_errors=True)
    except OSError as error:
        raise BuildFailed(f"install failed: {type(error).__name__}: {error}") from None


def _read_print(host: Host, label: str) -> str:
    """One launchctl print of the agent; empty unless loaded."""
    return launchd_agent.print_service(host.launchctl, label).stdout


def confirm_running(host: Host, label: str) -> str:
    """Poll until the agent's process is running, or the deadline; return the last print.

    The waits escalate through `RUNNING_WAITS_S`, never one fixed sleep, so a fast start
    is seen at once and a slow one still inside `RUNNING_DEADLINE_S`.
    """
    deadline = host.clock() + RUNNING_DEADLINE_S
    attempt = 0
    while launchd_agent.print_fields(text := _read_print(host, label)).state != (
        mb_status.RUNNING
    ):
        remaining = deadline - host.clock()
        if remaining <= 0:
            return text
        wait = RUNNING_WAITS_S[min(attempt, len(RUNNING_WAITS_S) - 1)]
        host.sleep(min(wait, remaining))
        attempt += 1
    return text


def switch_on(host: Host, label: str, plist_path: Path) -> None:
    """Switch the agent on, and start the app when the agent was loaded but stopped.

    The app switches itself off with its agent left loaded, then exits 0, so
    `enable_agent` finds it loaded and skips its bootstrap, and nothing would start the
    app until the next login. An agent that was not loaded is left to the bootstrap,
    which starts the app at load. Raises LaunchdError when the switch fails, or when a
    started app is not confirmed running.
    """
    was_loaded = launchd_agent.agent_state(host.launchctl, label)
    launchd_agent.enable_agent(host.launchctl, label=label, plist_path=plist_path)
    if was_loaded is launchd_agent.AgentState.LOADED:
        _start_if_stopped(host, label)


def _start_if_stopped(host: Host, label: str) -> None:
    """Kickstart a loaded app that is not running, then confirm it runs, as install does."""
    if launchd_agent.print_fields(_read_print(host, label)).state == mb_status.RUNNING:
        return
    argv = launchd_agent.kickstart_argv(host.launchctl.uid, label)
    # The kickstart's exit, or its timeout, is not the check: the running read below is.
    with contextlib.suppress(subprocess.TimeoutExpired):
        host.launchctl.run(argv, launchd_agent.LAUNCHCTL_TIMEOUT_S)
    text = confirm_running(host, label)
    if launchd_agent.print_fields(text).state != mb_status.RUNNING:
        raise launchd_agent.LaunchdError(
            f"{label}: switched on, but the app was not confirmed running within "
            f"{RUNNING_DEADLINE_S:g} s"
        )


def install(host: Host, layout: Layout, *, python: str, env: Mapping[str, str]) -> int:
    """Install the app, its settings and its agent under `python`; 0 once the app runs.

    `env` is the environment the XDG folders are read from.
    """
    refuse_linked_worktree(host)
    identity = mb_bundle.read_identity(host, layout)
    named = _named_files(host, python, env)
    paths = layout.paths(host.home)
    _refuse_linked_settings(paths)
    install_env = InstallEnv(named=named, xdg=xdg_environment(env))
    _install_bundle(host, layout, paths, identity, install_env)
    text = confirm_running(host, layout.launchd_label)
    fields = launchd_agent.print_fields(text)
    if fields.state != mb_status.RUNNING:
        _, problem = mb_status.process_judgment(fields)
        detail = f" ({problem})" if problem is not None else ""
        print(
            f"ERROR: {layout.launchd_label} loaded; not confirmed running within "
            f"{RUNNING_DEADLINE_S:g} s{detail}; read {paths.err_log}",
            file=host.err,
        )
        return 1
    if launchd_agent.lwcr_key(text) is launchd_agent.LwcrKey.CDHASH:
        print(CDHASH_WARNING, file=host.err)
    print(
        f"installed {paths.app_bundle} and loaded it under launchd: it runs now and at "
        "each login. Quit keeps it closed until the next login.",
        file=host.out,
    )
    return 0


def uninstall(host: Host, layout: Layout) -> None:
    """Unload the agent and remove its plist; keep the app and its settings."""
    paths = layout.paths(host.home)
    launchd_agent.uninstall_agent(
        host.launchctl, label=layout.launchd_label, plist_path=paths.launch_agent_plist
    )
    print(
        f"uninstalled the agent; kept the app and its settings in {paths.data_dir}",
        file=host.out,
    )

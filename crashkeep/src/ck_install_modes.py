"""crashkeep's agent modes: install, uninstall, enable, and disable.

`install` writes the config when there is none and loads the agent; `uninstall` removes the
agent and keeps the config, the state, and every archived copy; `enable` and `disable` switch
the installed agent on and off without touching its plist.

On Windows the same four manage a Task Scheduler task instead (`ck_agent_windows`). Install
needs no archive there, since Windows' rules give one, and watches no folder.

Importing it puts the shared libraries on `sys.path` first, through `ck_libs`, so it imports
alone as well as from the entry point.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from pathlib import Path

import ck_libs

ck_libs.install(Path(__file__).resolve())

import atomic_write  # noqa: E402 - found only once ck_libs.install above has run
import ck_agent  # noqa: E402 - as above
import ck_agent_windows  # noqa: E402 - as above
import ck_config  # noqa: E402 - as above
import ck_devices  # noqa: E402 - as above
import ck_discover  # noqa: E402 - as above
import ck_discover_windows  # noqa: E402 - as above
import ck_installed  # noqa: E402 - as above
import ck_state  # noqa: E402 - as above
import ck_windows  # noqa: E402 - as above
import ck_winsetup_modes  # noqa: E402 - as above
import cw_launcher  # noqa: E402 - as above
import cw_windows  # noqa: E402 - as above
import launchd_agent  # noqa: E402 - as above
from agent_scheduler import SchedulerError  # noqa: E402 - as above
from ck_host import EXIT_OK, EXIT_USAGE, Handler, Host  # noqa: E402 - as above

CONFIG_MODE = 0o600
PRIVATE_DIR_MODE = 0o700


def _write_new_config(config_path: Path, archive: Path, host: Host) -> None:
    """Write a config naming `archive`, private, after proving it would load.

    The rendered text is parsed against the config's own folder first, so an archive the
    config would refuse (inside a source, say) leaves no file behind.
    """
    if config_path.parent.is_symlink():
        raise ck_config.ConfigError(
            f"refusing to write through symlink directory {config_path.parent}"
        )
    if config_path.is_symlink():
        raise ck_config.ConfigError(f"refusing to overwrite symlink {config_path}")
    text = ck_config.render_config(archive)
    ck_config.parse_config(
        text,
        home=host.home,
        base=config_path.parent,
        windows=ck_windows.config_rules(host.platform, host.env),
    )
    config_path.parent.mkdir(parents=True, exist_ok=True, mode=PRIVATE_DIR_MODE)
    replaced = atomic_write.replace_bytes(
        config_path,
        text.encode(),
        mode=CONFIG_MODE,
        before_rename=lambda _staging: (
            not config_path.is_symlink() and not config_path.parent.is_symlink()
        ),
    )
    if not replaced:  # pragma: no cover - TOCTOU symlink swap mid-write
        raise ck_config.ConfigError(f"refusing to overwrite symlink {config_path}")


def _install_config(
    config_path: Path, archive: Path | None, host: Host
) -> ck_config.Config:
    """Load the config, writing it first when absent; refuse a second, different archive.

    A new config needs an `archive`, but on Windows, whose own default is written into it:
    crashsieve reads the archive's place from this file.
    """
    rules = ck_windows.config_rules(host.platform, host.env)
    if not config_path.exists() and not config_path.is_symlink():
        if archive is None and rules is not None:
            archive = rules.archive
        if archive is None:
            raise ck_config.ConfigError(
                f"no config at {config_path}: give --archive <folder>"
            )
        _write_new_config(config_path, archive, host)
    config = ck_config.load_config(config_path, home=host.home, windows=rules)
    if archive is not None and archive.resolve() != config.archive.resolve():
        raise ck_config.ConfigError(
            f"{config_path} already names the archive {config.archive}; "
            "edit it there to change it"
        )
    return config


def _launcher_program(
    config_path: Path, state: Path, host: Host, ctl: launchd_agent.Launchctl
) -> tuple[str, ...] | None:
    """The signed launcher's form of the agent's program, or None for the direct form.

    :raises cw_launcher.LauncherRefused: the launcher is present but not healthy.
    """
    program = cw_launcher.launcher_program(
        host.script,
        ck_agent.script_args(config_path, state),
        # launchctl's own bounded run seam, read only once a launcher is asked.
        run=lambda argv, timeout: ctl.run(argv, timeout),
        executable=host.python,
        prefix=host.prefix,
        base_prefix=host.base_prefix,
    )
    return None if program is None else tuple(program)


def _recorded_discovered(state: Path, host: Host) -> tuple[str, ...]:
    """The last run record's discovered folders; none, with one warning, when it is unread."""
    try:
        read = ck_state.read_last_run(state)
    except OSError as exc:
        problem = f"cannot be read: {exc}"
    else:
        if not read.malformed:
            return read.record.discovered if read.record else ()
        problem = "is malformed"
    print(
        f"crashkeep: the last run record {problem}; watching configured and discovered "
        "folders only",
        file=host.err,
    )
    return ()


def _make_folders(config: ck_config.Config, state: Path) -> None:
    """Create the archive, the state folder, and the inbox, each private when missing."""
    config.archive.mkdir(parents=True, exist_ok=True, mode=PRIVATE_DIR_MODE)
    state.mkdir(parents=True, exist_ok=True, mode=PRIVATE_DIR_MODE)
    ck_agent.make_inbox(config.inbox)


def _install_task(
    config_path: Path, archive: Path | None, state: Path, host: Host
) -> int:
    """Write the config if needed, make the folders, install the hourly task, and start it.

    The task and its interpreter come first, so one that cannot be made writes nothing.
    Each run discovers folders afresh, so the search here only tells the user, now, how
    many there are and which are refused.
    """
    scheduler = host.scheduler()
    spec = ck_agent_windows.host_spec(host, config_path, state)
    config = _install_config(config_path, archive, host)
    ck_agent_windows.make_lab_folder(ck_windows.folders_from_env(host.env))
    _make_folders(config, state)
    found = ck_discover_windows.with_windows(
        config, env=host.env, home=host.home, read_keys=host.dump_keys
    )
    scheduler.install(spec)
    for line in found.source_problems:
        print(f"crashkeep: {ck_state.shown(line)}", file=host.err)
    print(
        f"crashkeep: installed {spec.name} ({scheduler.label}); it runs every hour and at "
        f"each sign-in, and reads {len(found.sources)} folder(s) as things are now",
        file=host.out,
    )
    first = cw_windows.start_first_run(
        scheduler, spec.name, otherwise="the task runs within the hour"
    )
    print(f"crashkeep: {ck_state.shown(first)}", file=host.out)
    return EXIT_OK


def _do_install(
    args: argparse.Namespace, config_path: Path, state: Path, host: Host
) -> int:
    """Write the config if needed and load the agent watching every existing source.

    On Windows, install the hourly task instead (`_install_task`).

    It also watches each folder the last run discovered, unchecked (`ck_agent.watch_list`),
    unless discovery is off, the configured inbox, and the shared devices folder, each of
    the last two created private when missing.
    The form is chosen first, so a launcher present but not healthy writes nothing. The
    install record is written only once the agent is installed, so it never names a
    configuration launchd did not take.
    """
    archive = args.archive.absolute() if args.archive is not None else None
    if host.platform == cw_windows.WINDOWS:
        return _install_task(config_path, archive, state, host)
    ctl = host.launchctl()
    program = _launcher_program(config_path, state, host, ctl)
    configured = _install_config(config_path, archive, host)
    config = ck_discover.with_discovered(configured, home=host.home)
    on = configured.discover_crashpad
    recorded = _recorded_discovered(state, host) if on else ()
    watch = ck_agent.watch_list(
        config.sources, recorded, home=host.home, inbox=configured.inbox
    )
    if not watch:
        raise ck_config.ConfigError(
            "none of the configured sources exists, so there is nothing to watch"
        )
    watch = ck_devices.watched(watch, home=host.home)
    _make_folders(config, state)
    spec = ck_agent.AgentSpec(
        home=host.home,
        python=host.python,
        script=host.script,
        config_path=config_path,
        state_dir=state,
        watch=watch,
        scratch=ck_agent.scratch_environment(host.home, host.fstab),
        program=program,
        daily_at=config.daily_at,
    )
    target = ck_agent.install(spec, ctl)
    ck_installed.write_install_record(
        state, ck_installed.record_for(configured, config.discovered_names, recorded)
    )
    print(
        f"crashkeep: installed {spec.label} ({target}), watching {len(watch)} "
        "folder(s); it runs now",
        file=host.out,
    )
    return EXIT_OK


def _uninstall_task(state: Path, host: Host) -> None:
    """Remove the hourly task alone, and name the undo script when Windows was set up."""
    host.scheduler().uninstall(ck_agent.LABEL)
    print(
        f"crashkeep: removed {ck_agent_windows.TASK_NAME}; the config, the state, and "
        "every archived copy are kept",
        file=host.out,
    )
    if (state / ck_winsetup_modes.BEFORE_NAME).exists():
        print(
            "crashkeep: Windows' own dump settings are separate: "
            f"{state / ck_winsetup_modes.UNDO_NAME} undoes them, and --mode windows-setup "
            "prints the line that runs it",
            file=host.out,
        )


def _do_uninstall(
    args: argparse.Namespace, config_path: Path, state: Path, host: Host
) -> int:
    """Remove the agent; keep the config, the state, and every archived copy."""
    if host.platform == cw_windows.WINDOWS:
        _uninstall_task(state, host)
        return EXIT_OK
    ck_agent.uninstall(host.home, host.launchctl())
    print(
        "crashkeep: removed the agent; the config, the state, and every archived copy "
        "are kept",
        file=host.out,
    )
    return EXIT_OK


def _flip(enable: bool, host: Host) -> None:
    """Switch the installed agent, confirmed by the system that runs it.

    :raises LaunchdError: launchd refused, did not confirm, or is not on this host.
    :raises SchedulerError: the same of Task Scheduler.
    """
    if host.platform == cw_windows.WINDOWS:
        cw_windows.switch(host.scheduler(), ck_agent.LABEL, enable)
        return
    ctl = host.launchctl()
    if enable:
        launchd_agent.enable_agent(
            ctl, label=ck_agent.LABEL, plist_path=ck_agent.plist_path(host.home)
        )
    else:
        ck_agent.disable(host.home, ctl)


def _do_switch(enable: bool, host: Host) -> int:
    """Switch the agent on or off without touching its plist; one outcome line on stdout.

    The outcome goes to stdout on failure too, since a client such as a menu-bar app may
    read only stdout for a failed switch; stderr keeps the tool's usual error line. The config is
    never read: a config that would not load must not block switching.
    """
    word = "on" if enable else "off"
    try:
        # Inside the try: launchd is unavailable off macOS, and that is a failed switch too.
        _flip(enable, host)
    except (launchd_agent.LaunchdError, SchedulerError) as exc:
        print(f"crashkeep: could not switch {word}: {exc}", file=host.out)
        print(f"crashkeep: {exc}", file=host.err)
        return EXIT_USAGE
    print(f"crashkeep: switched {word}", file=host.out)
    return EXIT_OK


#: The agent modes, by the name `--mode` gives each.
HANDLERS: Mapping[str, Handler] = {
    "install": _do_install,
    "uninstall": _do_uninstall,
    "enable": lambda args, config_path, state, host: _do_switch(True, host),
    "disable": lambda args, config_path, state, host: _do_switch(False, host),
}

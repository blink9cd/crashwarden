#!/usr/bin/env python3
"""crashkeep: copy macOS crash reports to an archive before the system prunes them.

Entry point. `--mode install --archive <folder>` writes the config and installs a user
LaunchAgent; the agent runs `--mode run` whenever a report folder changes, at login, and once
a day. `--mode status` judges health; `--mode uninstall` removes the agent and keeps the config,
the state, and every archived copy. `--mode disable` and `--mode enable` switch the installed
agent off and on in launchd, keeping its plist. Design: crashkeep.md.

The script puts its own `src/` folder on `sys.path`, then the shared libraries
through `ck_libs`, so it runs from any working directory with no install step.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TextIO

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE / "src"))
import ck_libs  # noqa: E402 - follows the sys.path bootstrap above

ck_libs.install(_HERE / "src" / "ck_libs.py")
import atomic_write  # noqa: E402 - follows the library bootstrap above
import ck_agent  # noqa: E402 - as above
import ck_config  # noqa: E402 - as above
import ck_discover  # noqa: E402 - as above
import ck_installed  # noqa: E402 - as above
import ck_run  # noqa: E402 - as above
import ck_state  # noqa: E402 - as above
import ck_status  # noqa: E402 - as above
import cw_launcher  # noqa: E402 - as above
import cw_status  # noqa: E402 - as above
import help_formatter  # noqa: E402 - as above
import launchd_agent  # noqa: E402 - as above
import stdio_utf8  # noqa: E402 - as above

MODES = ("run", "status", "install", "uninstall", "enable", "disable")
#: How status prints: lines for a person, or the one JSON object for a program.
FORMATS = ("table", "json")
#: The tool a JSON status report names, which a program reading it shows it under.
TOOL = "crashkeep"
EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
CONFIG_MODE = 0o600
PRIVATE_DIR_MODE = 0o700
EPILOG = (
    "Prerequisites: macOS and Python 3.12 or later. Run --mode install --archive <folder> "
    "once: it writes the config and installs a user LaunchAgent, which runs --mode run "
    "whenever a report folder changes, at login, and once a day. --mode status exits 0 when "
    "healthy or switched off, 1 when something needs attention, 2 when not installed or "
    "never run. --mode disable switches the installed agent off across logins, keeping its "
    "plist; --mode enable switches it back on. Both exit 0 when done, 2 when not."
)


@dataclass(frozen=True)
class Host:
    """The process facts a mode uses, injected so tests never touch the real host."""

    env: Mapping[str, str]
    home: Path
    launchctl: Callable[[], launchd_agent.Launchctl]
    now: Callable[[], datetime]
    python: str
    script: Path
    out: TextIO
    err: TextIO
    #: The fstab install hands `ck_agent.scratch_environment`; None reads none.
    fstab: Path | None
    #: `sys.prefix` and `sys.base_prefix`: equal outside a virtual environment, and inside
    #: one they give the launcher form its `<venv>/bin/python`.
    prefix: str
    base_prefix: str


def real_host() -> (
    Host
):  # pragma: no cover - the real process seam, replaced in every test
    """The running process's host: its environment, home, launchctl, clock and streams."""
    return Host(
        env=os.environ,
        home=Path.home(),
        launchctl=launchd_agent.real_launchctl,
        now=lambda: datetime.now().astimezone(),
        python=sys.executable,
        script=Path(__file__).resolve(),
        out=sys.stdout,
        err=sys.stderr,
        fstab=ck_agent.LIVE_FSTAB,
        prefix=sys.prefix,
        base_prefix=sys.base_prefix,
    )


def build_parser() -> argparse.ArgumentParser:
    """The command line: every argument is a named option."""
    parser = argparse.ArgumentParser(
        description="Copy macOS crash reports to an archive before the system prunes them.",
        epilog=EPILOG,
        formatter_class=help_formatter.UnsetHidingFormatter,
    )
    parser.add_argument("--mode", required=True, choices=MODES, help="what to do")
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="the config file; unset means $XDG_CONFIG_HOME/crashkeep/config.toml, "
        "else ~/.config/crashkeep/config.toml",
    )
    parser.add_argument(
        "--state",
        type=Path,
        default=None,
        help="the state folder (last run, lock); unset means $XDG_STATE_HOME/crashkeep, "
        "else ~/.local/state/crashkeep",
    )
    parser.add_argument(
        "--archive",
        type=Path,
        default=None,
        help="install only: the folder copies go to, written into a new config",
    )
    parser.add_argument(
        "--format",
        choices=FORMATS,
        default="table",
        help="status only: lines for a person, or one JSON object for a program",
    )
    return parser


def _do_run(
    args: argparse.Namespace, config_path: Path, state: Path, host: Host
) -> int:
    """Keep every real crash report once; exit 1 when any item failed."""
    config = ck_config.load_config(config_path, home=host.home)
    config = ck_discover.with_discovered(config, home=host.home)
    record = ck_run.run_once(config, state, now=host.now)
    if record is None:
        print(
            "crashkeep: another run is in progress; it or the next trigger takes these "
            "reports",
            file=host.out,
        )
        return EXIT_OK
    waiting = f", {record.waiting} waiting" if record.waiting else ""
    print(
        f"crashkeep: {record.copied} new, {record.present} already kept, "
        f"{record.skipped} skipped, {record.pruned} pruned, {record.failed} failed"
        f"{waiting}",
        file=host.out,
    )
    for line in (*record.unreadable, *record.failures):
        print(f"crashkeep: {line}", file=host.err)
    if record.unreadable_more:
        print(
            f"crashkeep: {record.unreadable_more} more source(s) could not be read",
            file=host.err,
        )
    return EXIT_FAILED if record.failed else EXIT_OK


def _write_new_config(config_path: Path, archive: Path, host: Host) -> None:
    """Write a config naming `archive`, private, after proving it would load.

    The rendered text is parsed against the config's own folder first, so an archive the
    config would refuse (inside a source, say) leaves no file behind.
    """
    text = ck_config.render_config(archive)
    ck_config.parse_config(text, home=host.home, base=config_path.parent)
    config_path.parent.mkdir(parents=True, exist_ok=True, mode=PRIVATE_DIR_MODE)
    atomic_write.replace_bytes(config_path, text.encode(), mode=CONFIG_MODE)


def _install_config(
    config_path: Path, archive: Path | None, host: Host
) -> ck_config.Config:
    """Load the config, writing it first when absent; refuse a second, different archive."""
    if not config_path.exists():
        if archive is None:
            raise ck_config.ConfigError(
                f"no config at {config_path}: give --archive <folder>"
            )
        _write_new_config(config_path, archive, host)
    config = ck_config.load_config(config_path, home=host.home)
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


def _do_install(
    args: argparse.Namespace, config_path: Path, state: Path, host: Host
) -> int:
    """Write the config if needed and load the agent watching every existing source.

    It also watches each folder the last run discovered, unchecked (`ck_agent.watch_list`),
    unless discovery is off, and the configured inbox, created private when missing.
    The form is chosen first, so a launcher present but not healthy writes nothing. The
    install record is written only once the agent is installed, so it never names a
    configuration launchd did not take.
    """
    ctl = host.launchctl()
    program = _launcher_program(config_path, state, host, ctl)
    archive = args.archive.absolute() if args.archive is not None else None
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
    config.archive.mkdir(parents=True, exist_ok=True, mode=PRIVATE_DIR_MODE)
    state.mkdir(parents=True, exist_ok=True, mode=PRIVATE_DIR_MODE)
    ck_agent.make_inbox(configured.inbox)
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


def _do_uninstall(
    args: argparse.Namespace, config_path: Path, state: Path, host: Host
) -> int:
    """Remove the agent; keep the config, the state, and every archived copy."""
    ck_agent.uninstall(host.home, host.launchctl())
    print(
        "crashkeep: removed the agent; the config, the state, and every archived copy "
        "are kept",
        file=host.out,
    )
    return EXIT_OK


def _do_switch(enable: bool, host: Host) -> int:
    """Switch the agent on or off without touching its plist; one outcome line on stdout.

    The outcome goes to stdout on failure too, since a client such as a menu-bar app may
    read only stdout for a failed switch; stderr keeps the tool's usual error line. The config is
    never read: a config that would not load must not block switching.
    """
    word = "on" if enable else "off"
    try:
        # Inside the try: launchd is unavailable off macOS, and that is a failed switch too.
        ctl = host.launchctl()
        if enable:
            launchd_agent.enable_agent(
                ctl, label=ck_agent.LABEL, plist_path=ck_agent.plist_path(host.home)
            )
        else:
            ck_agent.disable(host.home, ctl)
    except launchd_agent.LaunchdError as exc:
        print(f"crashkeep: could not switch {word}: {exc}", file=host.out)
        print(f"crashkeep: {exc}", file=host.err)
        return EXIT_USAGE
    print(f"crashkeep: switched {word}", file=host.out)
    return EXIT_OK


#: A status path's answer: its exit code, the lines it shows, unprefixed, and its notes.
_Judged = ck_status.Verdict


def _status_config(config_path: Path, host: Host) -> ck_config.Config | _Judged:
    """The config, or the answer when there is none (2) or it is invalid (1)."""
    if not config_path.exists():
        return _Judged(
            ck_status.EXIT_UNJUDGED, (f"not set up: no config at {config_path}",)
        )
    try:
        return ck_config.load_config(config_path, home=host.home)
    except ck_config.ConfigError as exc:
        return _Judged(
            ck_status.EXIT_ATTENTION, (f"the config needs attention: {exc}",)
        )


def _switched_off(ctl: launchd_agent.Launchctl) -> bool | str:
    """Whether launchd's override record has the agent off, or the line when unread.

    An unread switch is not taken for off: status goes on judging, with this line as one
    more reason needing attention, as an unknown `launchctl print` answer is.
    """
    try:
        return launchd_agent.is_disabled(ctl, ck_agent.LABEL)
    except launchd_agent.LaunchdError as exc:
        return f"launchd's switch for the agent cannot be read: {exc}"


def _install_record(state: Path) -> ck_installed.InstallRecord | str | None:
    """The install record, None when there is none, or the line when it cannot be read."""
    try:
        return ck_installed.read_install_record(state)
    except (ck_installed.RecordError, OSError) as exc:
        where = ck_installed.record_path(state)
        return f"the install record {where} cannot be read: {exc}"


def _drift(
    config: ck_config.Config, state: Path, host: Host, discovered: tuple[str, ...]
) -> tuple[str, ...]:
    """The config edits the installed agent has not taken, one line each.

    A plist or an install record that cannot be read is one line too, so status always
    answers; an unread record leaves the folders uncompared, as no record does.
    `discovered` is the last run record's, never a discovery status runs itself.
    """
    path = ck_agent.plist_path(host.home)
    try:
        installed = launchd_agent.installed_plist(path)
    except launchd_agent.LaunchdError as exc:
        return (str(exc),)  # it names the plist and why it is unreadable
    except OSError as exc:
        return (f"the installed plist {path} cannot be read: {exc}",)
    record = _install_record(state)
    if isinstance(record, str):
        return (record, *ck_agent.drift(config, installed))
    return ck_agent.drift(config, installed, record=record, discovered=discovered)


def _judge_status(config_path: Path, state: Path, host: Host) -> _Judged | None:
    """Judge health: 0 healthy, 1 needs attention, 2 not installed or never run.

    None is an installed agent switched off: launchd's switch is read before anything
    else, so a deliberate off never reads as a missing agent. An off switch with no plist
    installed (uninstall leaves the switch as it was) is judged on, so not installed.
    """
    ctl = host.launchctl()
    off = _switched_off(ctl)
    if off is True and ck_agent.plist_installed(host.home):
        return None
    unread = (off,) if isinstance(off, str) else ()
    config = _status_config(config_path, host)
    if isinstance(config, _Judged):
        return config
    try:
        read = ck_state.read_last_run(state)
    except OSError as exc:
        return _Judged(
            ck_status.EXIT_ATTENTION, (f"the last-run record cannot be read: {exc}",)
        )
    discovered = read.record.discovered if read.record else ()
    return ck_status.judge(
        ck_status.StatusFacts(
            agent=ck_agent.state(ctl),
            record=read.record,
            record_malformed=read.malformed,
            archive_bytes=ck_status.archive_bytes(config.archive),
            warn_size_mb=config.warn_size_mb,
            now=host.now(),
            attention=(*unread, *_drift(config, state, host, discovered)),
        )
    )


def _print_off(args: argparse.Namespace, host: Host) -> int:
    """Print a switched-off agent's status, `off (switched off)`, and exit 0."""
    if args.format == "json":
        print(cw_status.report_json(cw_status.off_report(TOOL)), file=host.out)
    else:
        print(f"crashkeep: {cw_status.OFF_SUMMARY}", file=host.out)
    return EXIT_OK


def _do_status(
    args: argparse.Namespace, config_path: Path, state: Path, host: Host
) -> int:
    """Print the judged status as `crashkeep: <line>` lines, then its notes, or as JSON."""
    judged = _judge_status(config_path, state, host)
    if judged is None:
        return _print_off(args, host)
    code, lines, notes = judged.code, judged.lines, judged.notes
    if args.format == "json":
        report = cw_status.report_from_lines(TOOL, code, lines, notes=notes)
        print(cw_status.report_json(report), file=host.out)
        return code
    for line in (*lines, *notes):
        print(f"crashkeep: {line}", file=host.out)
    return code


_Handler = Callable[[argparse.Namespace, Path, Path, Host], int]
_HANDLERS: Mapping[str, _Handler] = {
    "run": _do_run,
    "status": _do_status,
    "install": _do_install,
    "uninstall": _do_uninstall,
    "enable": lambda args, config_path, state, host: _do_switch(True, host),
    "disable": lambda args, config_path, state, host: _do_switch(False, host),
}


def main(argv: list[str] | None = None, host: Host | None = None) -> int:
    """Parse `argv`, run the chosen mode, and return its exit code.

    A refused config, a launchd that does not settle, or an operating-system error (an
    unwritable state folder, say) is one line on stderr and exit 2, never a traceback; so
    is a signed launcher present but not healthy, as `ERROR: <refusal>`.
    """
    host = host or real_host()
    stdio_utf8.force_utf8_streams(host.out, host.err)
    args = build_parser().parse_args(argv)
    if args.archive is not None and args.mode != "install":
        print("crashkeep: --archive is only for --mode install", file=host.err)
        return EXIT_USAGE
    if args.format != "table" and args.mode != "status":
        print("crashkeep: --format json is only for --mode status", file=host.err)
        return EXIT_USAGE
    # Made absolute once, here, so a relative --config's relative paths resolve to
    # absolute ones and every mode, the agent's plist included, sees the same folders.
    config_path = (
        args.config or ck_config.default_config_path(host.env, host.home)
    ).absolute()
    state = (args.state or ck_config.default_state_dir(host.env, host.home)).absolute()
    try:
        return _HANDLERS[args.mode](args, config_path, state, host)
    except cw_launcher.LauncherRefused as exc:
        print(f"ERROR: {exc}", file=host.err)
        return EXIT_USAGE
    except (
        ck_config.ConfigError,
        launchd_agent.LaunchdError,
        ValueError,
        OSError,
    ) as exc:
        print(f"crashkeep: {exc}", file=host.err)
        return EXIT_USAGE


if __name__ == "__main__":  # pragma: no cover - the CLI entry point
    sys.exit(main())

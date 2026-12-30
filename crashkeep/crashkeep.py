#!/usr/bin/env python3
"""crashkeep: copy macOS and Windows crash reports to an archive before the system prunes them.

Entry point. `--mode install --archive <folder>` writes the config and installs a user
LaunchAgent; the agent runs `--mode run` whenever a report folder changes, at login, and once
a day. `--mode status` judges health; `--mode uninstall` removes the agent and keeps the config,
the state, and every archived copy. `--mode disable` and `--mode enable` switch the installed
agent off and on in launchd, keeping its plist. On Windows the agent is a Task Scheduler task
that runs `--mode run` every hour and at each sign-in (`ck_agent_windows`), and install needs no
`--archive`. Design: crashkeep.md.

The script puts its own `src/` folder on `sys.path`, then the shared libraries
through `ck_libs`, so it runs from any working directory with no install step.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE / "src"))
import ck_libs  # noqa: E402 - follows the sys.path bootstrap above

ck_libs.install(_HERE / "src" / "ck_libs.py")
import ck_agent  # noqa: E402 - follows the library bootstrap above
import ck_agent_windows  # noqa: E402 - as above
import ck_config  # noqa: E402 - as above
import ck_devices  # noqa: E402 - as above
import ck_discover  # noqa: E402 - as above
import ck_discover_windows  # noqa: E402 - as above
import ck_edit  # noqa: E402 - as above
import ck_install_modes  # noqa: E402 - as above
import ck_installed  # noqa: E402 - as above
import ck_run  # noqa: E402 - as above
import ck_state  # noqa: E402 - as above
import ck_status  # noqa: E402 - as above
import ck_windows  # noqa: E402 - as above
import ck_winsetup_modes  # noqa: E402 - as above
import cw_agent  # noqa: E402 - as above
import cw_launcher  # noqa: E402 - as above
import cw_status  # noqa: E402 - as above
import cw_windows  # noqa: E402 - as above
import help_formatter  # noqa: E402 - as above
import launchd_agent  # noqa: E402 - as above
import stdio_utf8  # noqa: E402 - as above
from agent_scheduler import JobState, SchedulerError  # noqa: E402 - as above
from ck_host import EXIT_FAILED, EXIT_OK, EXIT_USAGE, Handler, Host  # noqa: E402 - as above

MODES = (
    "run",
    "status",
    "install",
    "uninstall",
    "enable",
    "disable",
    "windows-setup",
    "show-config",
    "set-config",
)
#: How status, show-config, and set-config print: lines for a person, or JSON for a program.
FORMATS = ("table", "text", "json")
#: The tool a JSON status report names, which a program reading it shows it under.
TOOL = "crashkeep"
EPILOG = (
    "Prerequisites: macOS or Windows, and Python 3.12 or later. On macOS, run --mode install "
    "--archive <folder> once: it writes the config and installs a user LaunchAgent, which "
    "runs --mode run whenever a report folder changes, at login, and once a day. On Windows, "
    "run --mode install once: it needs no --archive, and installs a Task Scheduler task, which "
    "runs --mode run every hour and at each sign-in. --mode status exits 0 when "
    "healthy or switched off, 1 when something needs attention, 2 when not installed or "
    "never run, and 75 when launchd was too slow to answer and nothing else is wrong. "
    "--mode disable switches the installed agent off across logins, keeping its plist or "
    "task; --mode enable switches it back on. Both exit 0 when done, 2 when not. "
    "--mode uninstall removes the agent, and keeps the config and every archived copy. "
    "--mode windows-setup, on Windows only, writes a script that sets Windows' own dump "
    "settings and one that undoes it, and changes nothing itself."
)


def real_host() -> Host:
    """The running process's host: its environment, home, launchctl, clock and streams.

    Nothing here asks launchd or Task Scheduler anything: a mode calls each when it needs it.
    A missing standard stream is replaced for the whole process, not only in the Host, so
    argparse's refusals and an uncaught traceback reach the log as well.
    """
    home = Path.home()
    sys.stdout, sys.stderr = cw_windows.with_log(
        sys.stdout,
        sys.stderr,
        argv=sys.argv[1:],
        default_state=ck_config.default_state_dir(os.environ, home),
    )
    return Host(
        env=os.environ,
        home=home,
        launchctl=launchd_agent.real_launchctl,
        now=lambda: datetime.now().astimezone(),
        python=sys.executable,
        script=Path(__file__).resolve(),
        out=sys.stdout,
        err=sys.stderr,
        fstab=ck_agent.LIVE_FSTAB,
        prefix=sys.prefix,
        base_prefix=sys.base_prefix,
        platform=sys.platform,
        dump_keys=ck_windows.read_dump_keys,
        account_sid=ck_winsetup_modes.account_sid,
        windows_folder=ck_winsetup_modes.windows_folder,
        scheduler=cw_windows.real_scheduler,
        awake_s=cw_windows.real_awake_s,
    )


def build_parser() -> argparse.ArgumentParser:
    """The command line: every argument is a named option."""
    parser = argparse.ArgumentParser(
        description="Copy macOS and Windows crash reports to an archive before the system "
        "prunes them.",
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
        help="install or set-config only: the folder copies go to; unset means "
        r"%%LOCALAPPDATA%%\crashwarden\archive on Windows, and macOS install needs one named",
    )
    parser.add_argument(
        "--daily-at",
        default=None,
        help='set-config only: daily run time as "HH:MM" on a 24-hour clock',
    )
    parser.add_argument(
        "--inbox",
        default=None,
        help="set-config only: sanitizer inbox folder; empty string removes the key",
    )
    parser.add_argument(
        "--sources-json",
        default=None,
        help="set-config only: JSON array of watched source folders (non-empty)",
    )
    parser.add_argument(
        "--extra-sources-json",
        default=None,
        help="set-config only: JSON array of extra source folders (may be empty)",
    )
    parser.add_argument(
        "--format",
        choices=FORMATS,
        default="table",
        help="status, show-config, or set-config only: lines for a person (table or text), "
        "or one JSON object for a program",
    )
    return parser


def _load_config(config_path: Path, host: Host) -> ck_config.Config:
    """The config, read by the host's own system's rules.

    :raises ck_config.ConfigError: it is missing or invalid.
    """
    rules = ck_windows.config_rules(host.platform, host.env)
    return ck_config.load_config(config_path, home=host.home, windows=rules)


def _with_found(config: ck_config.Config, host: Host) -> ck_config.Config:
    """`config` with the folders this run finds beyond the configured ones."""
    if host.platform == "win32":
        return ck_discover_windows.with_windows(
            config, env=host.env, home=host.home, read_keys=host.dump_keys
        )
    config = ck_discover.with_discovered(config, home=host.home)
    return ck_devices.with_devices(config, home=host.home)


def _do_run(
    args: argparse.Namespace, config_path: Path, state: Path, host: Host
) -> int:
    """Keep every real crash report once; exit 1 when any item failed."""
    config = _with_found(_load_config(config_path, host), host)
    record = ck_run.run_once(
        config,
        state,
        now=host.now,
        platform=host.platform,
        err=host.err,
        awake_s=host.awake_s,
    )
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
    # After the run, which has released its lock: the start may take half a minute to confirm.
    if record.copied and host.platform == cw_windows.WINDOWS:
        unconfirmed = ck_agent_windows.start_alert(host)
        if unconfirmed is not None:
            print(f"crashkeep: {unconfirmed}", file=host.err)
    return EXIT_FAILED if record.failed else EXIT_OK


#: A status path's answer: its exit code, the lines it shows, unprefixed, and its notes.
_Judged = ck_status.Verdict
#: How status's lines name the agent.
_AGENT = "the agent"


def _status_config(config_path: Path, host: Host) -> ck_config.Config | _Judged:
    """The config, or the answer when there is none (2) or it is invalid (1)."""
    if not config_path.exists() and not config_path.is_symlink():
        return _Judged(
            ck_status.EXIT_UNJUDGED, (f"not set up: no config at {config_path}",)
        )
    try:
        return _load_config(config_path, host)
    except ck_config.ConfigError as exc:
        return _Judged(
            ck_status.EXIT_ATTENTION,
            (f"the config needs attention: {exc}",),
            partial=True,
        )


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


def _last_run(state: Path) -> ck_state.RecordRead | _Judged:
    """The last run's record as read, or the answer (1) when it cannot be."""
    try:
        return ck_state.read_last_run(state)
    except OSError as exc:
        return _Judged(
            ck_status.EXIT_ATTENTION,
            (f"the last-run record cannot be read: {exc}",),
            partial=True,
        )


def _judge_task(config_path: Path, state: Path, host: Host) -> _Judged | None:
    """The hourly task's health on Windows, in `_judge_status`'s order; None is off.

    Task Scheduler's one answer says both whether the task is there and whether it is on.
    """
    scheduler = host.scheduler(ck_agent_windows.CALL_LIMIT_S)
    reading = scheduler.read(ck_agent.LABEL)
    if reading.state is JobState.DISABLED:
        return None
    config = _status_config(config_path, host)
    if isinstance(config, _Judged):
        return config
    read = _last_run(state)
    if isinstance(read, _Judged):
        return read
    return ck_status.judge(ck_agent_windows.status_facts(reading, read, config, host))


def _judge_status(config_path: Path, state: Path, host: Host) -> _Judged | None:
    """Judge health: 0 healthy, 1 attention, 2 not installed or never run, 75 too slow.

    None is an installed agent switched off: launchd's switch is read before anything
    else, so a deliberate off never reads as a missing agent. An off switch with no plist
    installed (uninstall leaves the switch as it was) is judged on, so not installed.
    """
    if host.platform == cw_windows.WINDOWS:
        return _judge_task(config_path, state, host)
    ctl = host.launchctl()
    switch = cw_agent.read_switch(
        ctl, ck_agent.LABEL, name=_AGENT, installed=ck_agent.plist_installed(host.home)
    )
    if switch.off:
        return None
    config = _status_config(config_path, host)
    if isinstance(config, _Judged):
        return config
    read = _last_run(state)
    if isinstance(read, _Judged):
        return read
    discovered = read.record.discovered if read.record else ()
    agent, late = cw_agent.read_state(ctl, ck_agent.LABEL, name=_AGENT)
    return ck_status.judge(
        ck_status.StatusFacts(
            agent=agent,
            record=read.record,
            record_malformed=read.malformed,
            archive_bytes=ck_status.archive_bytes(config.archive),
            warn_size_mb=config.warn_size_mb,
            now=host.now(),
            attention=_drift(config, state, host, discovered),
            unread=switch.problems,
            late=switch.late + late,
            switch_late=bool(switch.late),
        )
    )


def _do_status(
    args: argparse.Namespace, config_path: Path, state: Path, host: Host
) -> int:
    """Print the judged status as `crashkeep: <line>` lines, then its notes, or as JSON."""
    judged = _judge_status(config_path, state, host)
    if args.format == "json":
        print(ck_status.status_json(TOOL, judged, state), file=host.out)
        return EXIT_OK if judged is None else judged.code
    if judged is None:
        print(f"crashkeep: {cw_status.OFF_SUMMARY}", file=host.out)
        return EXIT_OK
    for line in ck_status.text_lines(judged):
        print(f"crashkeep: {line}", file=host.out)
    return judged.code


_HANDLERS: Mapping[str, Handler] = {
    "run": _do_run,
    "status": _do_status,
    **ck_edit.HANDLERS,
    **ck_install_modes.HANDLERS,
    **ck_winsetup_modes.HANDLERS,
}


def main(argv: list[str] | None = None, host: Host | None = None) -> int:
    """Parse `argv`, run the chosen mode, and return its exit code.

    A refused config, a launchd or Task Scheduler that does not settle, or an operating-system error (an
    unwritable state folder, say) is one line on stderr and exit 2, never a traceback; so
    is a signed launcher present but not healthy, as `ERROR: <refusal>`.
    """
    host = host or real_host()
    stdio_utf8.force_utf8_streams(host.out, host.err)
    cw_windows.keep_log_escaping(host.out, host.err)
    args = build_parser().parse_args(argv)
    option_error = ck_edit.validate_mode_options(args)
    if option_error is not None:
        print(option_error, file=host.err)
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
        SchedulerError,
        ValueError,
        OSError,
    ) as exc:
        print(f"crashkeep: {exc}", file=host.err)
        return EXIT_USAGE


if __name__ == "__main__":  # pragma: no cover - the CLI entry point
    sys.exit(main())

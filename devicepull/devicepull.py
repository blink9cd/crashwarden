#!/usr/bin/env python3
"""devicepull: copy each configured device's crash logs, flat, into a folder on this Mac.

Entry point. `--mode run` copies each configured device's crash logs by its route (devicectl
for an Apple TV, idevicecrashreport for an iPhone or iPad, which needs no Developer Mode)
and flattens them into that device's destination folder, which crashkeep can watch as a
source.
`--mode install` loads a user LaunchAgent running it daily and at login; `--mode status`
judges health; `--mode uninstall` removes the agent and keeps the config, the state, and
every pulled file; `--mode disable` and `--mode enable` switch the installed agent off and
on in launchd without touching its plist, and status reports a switched-off agent as `off`,
exit 0. `--mode set-device` switches one device on or off by its config's `enabled` line.
Design: devicepull.md.

The script puts its own `src/` folder on `sys.path`, then the shared libraries through
`dp_libs`, so it runs from any working directory with no install step.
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
import dp_libs  # noqa: E402 - follows the sys.path bootstrap above

dp_libs.install(_HERE / "src" / "dp_libs.py")
import cw_launcher  # noqa: E402 - follows the library bootstrap above
import cw_status  # noqa: E402 - as above
import dp_agent  # noqa: E402 - as above
import dp_config  # noqa: E402 - as above
import dp_devicectl  # noqa: E402 - as above
import dp_idevice  # noqa: E402 - as above
import dp_run  # noqa: E402 - as above
import dp_state  # noqa: E402 - as above
import dp_status  # noqa: E402 - as above
import dp_switch  # noqa: E402 - as above
import help_formatter  # noqa: E402 - as above
import launchd_agent  # noqa: E402 - as above
import stdio_utf8  # noqa: E402 - as above

MODES = ("run", "status", "install", "uninstall", "enable", "disable", "set-device")
#: The two words `--enabled` takes, on first: set-device refuses any other.
SWITCH_WORDS = ("true", "false")
#: How status answers: text lines for a person, or one JSON object for a program.
FORMATS = ("table", "json")
TOOL = "devicepull"
EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
PRIVATE_DIR_MODE = 0o700
EPILOG = (
    "Prerequisites: macOS and Python 3.12 or later, and each device's route: for an "
    'iPhone or iPad, route = "idevicecrashreport" needs no Developer Mode, only '
    "libimobiledevice (brew install libimobiledevice) and the device reachable over USB "
    "or Wi-Fi; for an Apple TV (or an iPhone with Developer Mode on), the default "
    "devicectl route needs Xcode (for xcrun devicectl) and the device paired with this "
    "Mac. Write the config first (devicepull.md describes it), then "
    "run --mode install once: it loads a user LaunchAgent that runs --mode run daily and at "
    "login. --mode disable and --mode enable switch that agent off and on, keeping its "
    "plist, and print one line on stdout either way (exit 0 done, 2 not); so does "
    "--mode set-device --id <id> --enabled true|false, which edits only that device's "
    "enabled line in the config. "
    "--mode status exits 0 when healthy or switched off, 1 when something needs "
    "attention, 2 when it cannot judge (no config, an unreadable install time, or no "
    "agent); "
    "--format json "
    "prints that verdict as one JSON object, and is refused for every other mode."
)


@dataclass(frozen=True)
class Host:
    """The process facts a mode uses, injected so tests never touch the real host."""

    env: Mapping[str, str]
    home: Path
    launchctl: Callable[[], launchd_agent.Launchctl]
    #: The process seam: every devicectl and idevicecrashreport call goes through it.
    runner: dp_devicectl.Runner
    #: Finds the idevicecrashreport executable, given the config's path or None.
    locate: dp_idevice.Locator
    now: Callable[[], datetime]
    python: str
    script: Path
    out: TextIO
    err: TextIO
    #: The fstab install hands `dp_agent.scratch_environment`; None reads none.
    fstab: Path | None
    #: `sys.prefix` and `sys.base_prefix`, for the launcher form's `<venv>/bin/python`.
    prefix: str
    base_prefix: str


def real_host() -> Host:
    """The running process's host: its environment, home, launchctl, devicectl and clock."""
    return Host(
        env=os.environ,
        home=Path.home(),
        launchctl=launchd_agent.real_launchctl,
        runner=dp_devicectl.real_runner,
        locate=dp_idevice.real_locator,
        now=lambda: datetime.now().astimezone(),
        python=sys.executable,
        script=Path(__file__).resolve(),
        out=sys.stdout,
        err=sys.stderr,
        fstab=dp_agent.LIVE_FSTAB,
        prefix=sys.prefix,
        base_prefix=sys.base_prefix,
    )


def build_parser() -> argparse.ArgumentParser:
    """The command line: every argument is a named option."""
    parser = argparse.ArgumentParser(
        description="Copy each configured device's crash logs, flat, into a folder.",
        epilog=EPILOG,
        formatter_class=help_formatter.UnsetHidingFormatter,
    )
    parser.add_argument("--mode", required=True, choices=MODES, help="what to do")
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="the config file; unset means $XDG_CONFIG_HOME/crashwarden/devicepull.toml, "
        "else ~/.config/crashwarden/devicepull.toml",
    )
    parser.add_argument(
        "--state",
        type=Path,
        default=None,
        help="the state folder (record, lock, agent log); unset means "
        "$XDG_STATE_HOME/devicepull, else ~/.local/state/devicepull",
    )
    parser.add_argument(
        "--format",
        choices=FORMATS,
        default="table",
        help="how --mode status answers: text lines, or one JSON object",
    )
    parser.add_argument(
        "--id",
        default=None,
        help="for --mode set-device: the device's id, as its config table names it",
    )
    parser.add_argument(
        "--enabled",
        default=None,
        # Checked by set-device, not by choices: argparse's refusal reaches only stderr.
        help="for --mode set-device: true switches the device on, false off",
    )
    return parser


def _load_checked(config_path: Path, host: Host) -> dp_config.Config:
    """The config, with every destination an existing folder, else ConfigError."""
    config = dp_config.load_config(config_path, home=host.home)
    dp_config.check_destinations(config)
    return config


def _summary(outcome: dp_run.DeviceOutcome) -> str:
    """One device's line for the run's output."""
    if outcome.kind == dp_run.SWITCHED_OFF:
        return f"{outcome.device_id}: switched off, not copied"
    if outcome.kind == dp_run.UNREACHABLE:
        return f"{outcome.device_id}: not reached: {outcome.error}"
    counts = (
        f"{outcome.added} new, {outcome.present} already there, "
        f"{outcome.skipped} skipped"
    )
    if outcome.kind == dp_run.FAILED:
        return f"{outcome.device_id}: failed ({counts}): {outcome.error}"
    return f"{outcome.device_id}: copied, {counts}"


def _do_run(config_path: Path, state: Path, host: Host) -> int:
    """Pull every device once: 0 unless something failed on this Mac (1)."""
    config = _load_checked(config_path, host)
    try:
        result = dp_run.run_once(
            config, state, runner=host.runner, now=host.now, locate=host.locate
        )
    except OSError as exc:
        print(f"devicepull: {exc}", file=host.err)
        return EXIT_FAILED
    if result is None:
        print("devicepull: another run is in progress", file=host.out)
        return EXIT_OK
    for outcome in result.outcomes:
        stream = host.err if outcome.kind == dp_run.FAILED else host.out
        print(f"devicepull: {_summary(outcome)}", file=stream)
    for line in result.warnings:
        print(f"devicepull: warning: {line}", file=host.err)
    return EXIT_FAILED if result.failed else EXIT_OK


def _launcher_program(
    config_path: Path, state: Path, host: Host, ctl: launchd_agent.Launchctl
) -> tuple[str, ...] | None:
    """The signed launcher's form of the agent's program, or None for the direct form.

    :raises cw_launcher.LauncherRefused: the launcher is present but not healthy.
    """
    program = cw_launcher.launcher_program(
        host.script,
        dp_agent.script_args(config_path, state),
        run=lambda argv, timeout: ctl.run(argv, timeout),
        executable=host.python,
        prefix=host.prefix,
        base_prefix=host.base_prefix,
    )
    return None if program is None else tuple(program)


def _do_install(config_path: Path, state: Path, host: Host) -> int:
    """Load the agent for an existing, valid config; the launcher form is chosen first."""
    ctl = host.launchctl()
    program = _launcher_program(config_path, state, host, ctl)
    config = _load_checked(config_path, host)
    state.mkdir(parents=True, exist_ok=True, mode=PRIVATE_DIR_MODE)
    # Before the agent loads, so status counts a device that never gets a run from here.
    dp_state.write_install_time(state, host.now().isoformat(timespec="seconds"))
    spec = dp_agent.AgentSpec(
        home=host.home,
        python=host.python,
        script=host.script,
        config_path=config_path,
        state_dir=state,
        scratch=dp_agent.scratch_environment(host.home, host.fstab),
        program=program,
        daily_at=config.daily_at,
    )
    target = dp_agent.install(spec, ctl)
    print(
        f"devicepull: installed {dp_agent.LABEL} ({target}); it runs now", file=host.out
    )
    return EXIT_OK


def _do_uninstall(config_path: Path, state: Path, host: Host) -> int:
    """Remove the agent; keep the config, the state, and every pulled file."""
    dp_agent.uninstall(host.home, host.launchctl())
    print(
        "devicepull: removed the agent; the config, the state, and every pulled file "
        "are kept",
        file=host.out,
    )
    return EXIT_OK


#: A status path's answer: its exit code and the lines it shows, unprefixed.
_Answer = dp_status.Verdict


def _status_config(config_path: Path, host: Host) -> dp_config.Config | _Answer:
    """The config, or the answer when there is none (2) or it is invalid (1)."""
    if not config_path.exists():
        return _Answer(
            dp_status.EXIT_UNJUDGED, (f"not set up: no config at {config_path}",)
        )
    try:
        return dp_config.load_config(config_path, home=host.home)
    except dp_config.ConfigError as exc:
        return _Answer(
            dp_status.EXIT_ATTENTION, (f"the config needs attention: {exc}",)
        )


#: launchctl (None when it cannot be had), and the attention line of an unread switch.
_Switch = tuple[launchd_agent.Launchctl | None, tuple[str, ...]]


def _status_switch(host: Host) -> tuple[bool, _Switch]:
    """Whether the agent is switched off, then launchctl and any unread-switch line.

    An unread switch, launchctl itself included, is taken as on, so every other check is
    still judged, and is one line needing attention rather than an answer hiding the rest.
    """
    ctl = None
    try:
        ctl = host.launchctl()
        return dp_agent.disabled(ctl), (ctl, ())
    except launchd_agent.LaunchdError as exc:
        return False, (ctl, (f"launchd's switch for the agent cannot be read: {exc}",))


def _status_drift(config: dp_config.Config, host: Host) -> tuple[str, ...]:
    """Where the installed plist no longer matches the config; an unreadable one, too."""
    target = dp_agent.plist_path(host.home)
    try:
        installed = launchd_agent.installed_plist(target)
    except launchd_agent.LaunchdError as exc:
        return (f"{exc}; reinstall it",)
    except OSError as exc:
        return (f"the installed plist cannot be read: {exc}",)
    return dp_agent.drift(config, installed)


def _status_answer(
    config_path: Path, state: Path, host: Host
) -> tuple[_Answer, tuple[dp_config.Device, ...]]:
    """The health answer, and the configured devices (none without a valid config).

    Off is decided first, once the config is read for its device rows: an installed agent
    switched off is `off` whatever its record or install time say, with no rows when the
    config cannot load. An off switch with no plist installed (uninstall leaves the switch
    as it was) is judged on, so not installed.
    """
    disabled, switch = _status_switch(host)
    config = _status_config(config_path, host)
    devices = () if isinstance(config, _Answer) else config.devices
    if disabled and dp_agent.plist_installed(host.home):
        return dp_status.off_verdict(), devices
    if isinstance(config, _Answer):
        return config, ()
    return _status_judged(config, state, host, switch), devices


def _status_judged(
    config: dp_config.Config, state: Path, host: Host, switch: _Switch
) -> _Answer:
    """Judge a switched-on agent: 0 healthy, 1 needs attention, 2 cannot judge.

    A switched-off device is neither judged nor listed: only switched-on ids are handed in.
    """
    record = dp_status.status_record(state)
    if isinstance(record, _Answer):
        return record
    installed = dp_status.status_install_time(state)
    if isinstance(installed, _Answer):
        return installed
    ctl, unread = switch
    return dp_status.judge(
        dp_status.StatusFacts(
            agent=dp_agent.state(ctl) if ctl else None,
            device_ids=tuple(device.id for device in config.devices if device.enabled),
            record=record,
            stale_days=config.stale_days,
            now=host.now(),
            bad_destinations=dp_config.bad_destinations(config),
            installed=installed,
            agent_problems=unread + _status_drift(config, host),
        )
    )


def _do_status(config_path: Path, state: Path, host: Host, form: str) -> int:
    """Print the status answer in `form` (text lines or one JSON object); its code."""
    answer, devices = _status_answer(config_path, state, host)
    if form == "json":
        report = dp_status.status_report(TOOL, answer, devices, state)
        print(cw_status.report_json(report), file=host.out)
    else:
        for line in dp_status.text_lines(answer):
            print(f"devicepull: {line}", file=host.out)
    return answer.code


def _do_switch(enable: bool, host: Host) -> int:
    """Switch the agent on or off in launchd, keeping its plist; one stdout line either way.

    A client program may read only stdout, so a refusal is told there as well as on stderr.
    """
    word = "on" if enable else "off"
    try:
        ctl = host.launchctl()
        if enable:
            launchd_agent.enable_agent(
                ctl, label=dp_agent.LABEL, plist_path=dp_agent.plist_path(host.home)
            )
        else:
            dp_agent.disable(host.home, ctl)
    except launchd_agent.LaunchdError as exc:
        print(f"devicepull: could not switch {word}: {exc}", file=host.out)
        print(f"devicepull: {exc}", file=host.err)
        return EXIT_USAGE
    print(f"devicepull: switched {word}", file=host.out)
    return EXIT_OK


def _refuse_switch(reason: str, host: Host) -> int:
    """Report a refused set-device on stdout, which a client program reads, and stderr."""
    print(f"set-device: {reason}", file=host.out)
    print(f"devicepull: {reason}", file=host.err)
    return EXIT_USAGE


def _do_set_device(
    config_path: Path, device_id: str | None, word: str | None, host: Host
) -> int:
    """Switch one device in the config, in place: `<id>: on|off`, exit 0; else exit 2.

    Only the device's `enabled` line changes, and nothing is written unless the edited
    text parses with the device reading back as asked; the file is read back once more
    after the write, with the normal loader.
    """
    if device_id is None or word is None:
        return _refuse_switch("needs --id and --enabled", host)
    if word not in SWITCH_WORDS:
        return _refuse_switch("--enabled takes true or false", host)
    enabled = word == SWITCH_WORDS[0]
    reason = dp_switch.switch_device(config_path, device_id, enabled, home=host.home)
    if reason is not None:
        return _refuse_switch(reason, host)
    print(f"{device_id}: {'on' if enabled else 'off'}", file=host.out)
    return EXIT_OK


_Handler = Callable[[Path, Path, Host], int]
_HANDLERS: Mapping[str, _Handler] = {
    "run": _do_run,
    "install": _do_install,
    "uninstall": _do_uninstall,
    "enable": lambda _config_path, _state, host: _do_switch(True, host),
    "disable": lambda _config_path, _state, host: _do_switch(False, host),
}


def main(argv: list[str] | None = None, host: Host | None = None) -> int:
    """Parse `argv`, run the chosen mode, and return its exit code.

    A refused config, a launchd that does not settle, or an operating-system error outside
    a run is one line on stderr and exit 2, never a traceback; so is a signed launcher
    present but not healthy, as `ERROR: <refusal>`. `--format json` with any mode but
    status is refused the same way, before the mode does anything.
    """
    host = host or real_host()
    stdio_utf8.force_utf8_streams(host.out, host.err)
    args = build_parser().parse_args(argv)
    # Made absolute once, here, so every mode, the agent's plist included, sees one path.
    config_path = (
        args.config or dp_config.default_config_path(host.env, host.home)
    ).absolute()
    state = (args.state or dp_config.default_state_dir(host.env, host.home)).absolute()
    if args.format != "table" and args.mode != "status":
        print(
            f"devicepull: --format {args.format} is for --mode status only",
            file=host.err,
        )
        return EXIT_USAGE
    if args.mode == "set-device":
        return _do_set_device(config_path, args.id, args.enabled, host)
    if args.id is not None or args.enabled is not None:
        print(
            "devicepull: --id and --enabled are for --mode set-device only",
            file=host.err,
        )
        return EXIT_USAGE
    try:
        if args.mode == "status":
            # The format reaches status here, at its one call site, not through a global.
            return _do_status(config_path, state, host, args.format)
        return _HANDLERS[args.mode](config_path, state, host)
    except cw_launcher.LauncherRefused as exc:
        print(f"ERROR: {exc}", file=host.err)
        return EXIT_USAGE
    except (
        dp_config.ConfigError,
        launchd_agent.LaunchdError,
        ValueError,
        OSError,
    ) as exc:
        print(f"devicepull: {exc}", file=host.err)
        return EXIT_USAGE


if __name__ == "__main__":  # pragma: no cover - the CLI entry point
    sys.exit(main())

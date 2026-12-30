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
The device modes (`dp_manage`: add, rename, remove, pull now, list) need no hand edit.
Design: devicepull.md.

The script puts its own `src/` folder on `sys.path`, then the shared libraries through
`dp_libs`, so it runs from any working directory with no install step.
"""

from __future__ import annotations

import argparse
import dataclasses
import io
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
import cw_agent  # noqa: E402 - as above
import cw_launcher  # noqa: E402 - follows the library bootstrap above
import dp_added  # noqa: E402 - as above
import dp_agent  # noqa: E402 - as above
import dp_config  # noqa: E402 - as above
import dp_config_cli  # noqa: E402 - as above
import dp_devicectl  # noqa: E402 - as above
import dp_idevice  # noqa: E402 - as above
import dp_manage  # noqa: E402 - as above
import dp_options  # noqa: E402 - as above
import dp_run  # noqa: E402 - as above
import dp_setup  # noqa: E402 - as above
import dp_snooze_cli  # noqa: E402 - as above
import dp_snooze_view  # noqa: E402 - as above
import dp_state  # noqa: E402 - as above
import dp_status  # noqa: E402 - as above
import dp_switch_cli  # noqa: E402 - as above
import help_formatter  # noqa: E402 - as above
import launchd_agent  # noqa: E402 - as above
import stdio_utf8  # noqa: E402 - as above

TOOL = "devicepull"
EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
PRIVATE_DIR_MODE = 0o700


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
        epilog=dp_options.EPILOG,
        formatter_class=help_formatter.UnsetHidingFormatter,
    )
    dp_options.add_options(parser)
    return parser


def _load_checked(config_path: Path, host: Host) -> dp_config.Config:
    """The config, with every destination an existing folder, else ConfigError."""
    config = dp_config.load_config(config_path, home=host.home)
    dp_config.check_destinations(config)
    return config


def _do_run(config_path: Path, state: Path, host: Host) -> int:
    """Pull every device once: 0 unless something failed on this Mac (1)."""
    # A bad destination is that device's own failure, so it is not checked for all here.
    config = dp_config.load_config(config_path, home=host.home)
    try:
        result = dp_run.run_once(
            config,
            state,
            runner=host.runner,
            now=host.now,
            locate=host.locate,
            home=host.home,
        )
    except OSError as exc:
        print(f"devicepull: {exc}", file=host.err)
        return EXIT_FAILED
    if result is None:
        print("devicepull: another run is in progress", file=host.out)
        return EXIT_OK
    for outcome in result.outcomes:
        stream = host.err if outcome.kind == dp_run.FAILED else host.out
        print(f"devicepull: {dp_run.outcome_line(outcome)}", file=stream)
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
    """`--mode install`: load the agent once the config and every destination check out."""
    return _install(config_path, state, host, _load_checked)


def _install(
    config_path: Path,
    state: Path,
    host: Host,
    load: Callable[[Path, Host], dp_config.Config],
) -> int:
    """Load the agent for the config `load` accepts; the launcher form is chosen first."""
    ctl = host.launchctl()
    program = _launcher_program(config_path, state, host, ctl)
    config = load(config_path, host)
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


def _install_quietly(config_path: Path, state: Path, host: Host) -> None:
    """Install, printing nothing: its line would break the one JSON object a program reads.

    Destinations are not checked: one device's missing folder must not stop the rest being
    pulled, and the run it starts records that device's own failure.

    :raises launchd_agent.LaunchdError: as install does, an unhealthy launcher included.
    """
    try:
        _install(
            config_path,
            state,
            dataclasses.replace(host, out=io.StringIO()),
            lambda path, seen: dp_config.load_config(path, home=seen.home),
        )
    except cw_launcher.LauncherRefused as exc:
        raise launchd_agent.LaunchdError(str(exc)) from exc


def _desk(config_path: Path, state: Path, host: Host) -> dp_manage.Desk:
    """What the device modes use of `host`."""
    return dp_manage.Desk(
        config_path=config_path,
        state=state,
        home=host.home,
        path_env=host.env.get("PATH"),
        runner=host.runner,
        locate=host.locate,
        launchctl=host.launchctl,
        install=lambda: _install_quietly(config_path, state, host),
        now=host.now,
        out=host.out,
        err=host.err,
    )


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
    if not config_path.exists() and not config_path.is_symlink():
        return _Answer(
            dp_status.EXIT_UNJUDGED,
            (f"not set up: no config at {config_path}",),
            rows=(dp_status.SETUP_NONE,),
        )
    try:
        return dp_config.load_config(config_path, home=host.home)
    except dp_config.ConfigError as exc:
        line = f"the config needs attention: {exc}"
        return _Answer(dp_status.EXIT_ATTENTION, (line,), partial=True)


#: How status's lines name the agent.
_AGENT = "the agent"


def _status_switch(
    host: Host,
) -> tuple[launchd_agent.Launchctl | None, cw_agent.Switch]:
    """launchctl, None when it cannot be had, and the agent's switch as it answered.

    An unread switch, launchctl itself included, is taken as on, so every other check is
    still judged, and is one line rather than an answer hiding the rest.
    """
    try:
        ctl = host.launchctl()
    except launchd_agent.LaunchdError as exc:
        line = f"launchd's switch for the agent cannot be read: {exc}"
        return None, cw_agent.Switch(problems=(line,))
    installed = dp_agent.plist_installed(host.home)
    return ctl, cw_agent.read_switch(
        ctl, dp_agent.LABEL, name=_AGENT, installed=installed
    )


def _status_drift(config: dp_config.Config, host: Host) -> tuple[str, ...]:
    """Where the installed plist no longer matches the config; an unreadable one, too."""
    target = dp_agent.plist_path(host.home)
    try:
        installed = launchd_agent.installed_plist(target)
    except launchd_agent.LaunchdError as exc:
        return (f"{exc}; reinstall it",)
    return dp_agent.drift(config, installed)


def _status_answer(
    config_path: Path, state: Path, host: Host
) -> tuple[_Answer, tuple[dp_config.Device, ...]]:
    """The health answer, and the configured devices (none without a valid config).

    Off is decided first, once the config is read for its device rows: an installed agent
    switched off is `off` whatever its record or install time say, with no rows when the
    config cannot load; nothing set up says so there too. An off switch with no plist
    installed (uninstall leaves the switch as it was) is judged on, so not installed.
    """
    ctl, switch = _status_switch(host)
    config = _status_config(config_path, host)
    devices = () if isinstance(config, _Answer) else config.devices
    if switch.off:
        judged = config if isinstance(config, _Answer) else None
        if judged is None and not devices:
            judged = dp_status.no_devices_verdict()
        return dp_status.off_verdict(judged.rows if judged else ()), devices
    if isinstance(config, _Answer):
        return config, ()
    if not devices:
        return dp_status.no_devices_verdict(), ()
    return _status_judged(config, state, host, ctl, switch), devices


def _status_judged(
    config: dp_config.Config,
    state: Path,
    host: Host,
    ctl: launchd_agent.Launchctl | None,
    switch: cw_agent.Switch,
) -> _Answer:
    """Judge a switched-on agent: 0 healthy, 1 attention, 2 cannot judge, 75 too slow.

    A switched-off device is neither judged nor listed: only switched-on ids are handed in.
    """
    record = dp_status.status_record(state)
    if isinstance(record, _Answer):
        return record
    installed = dp_status.status_install_time(state)
    if isinstance(installed, _Answer):
        return installed
    agent: launchd_agent.AgentState | None = None
    late: tuple[str, ...] = ()
    if ctl is not None:
        agent, late = cw_agent.read_state(ctl, dp_agent.LABEL, name=_AGENT)
    snoozed = dp_snooze_view.snooze_view(config.devices, state)
    return dp_status.judge(
        dp_status.StatusFacts(
            agent=agent,
            device_ids=tuple(device.id for device in config.devices if device.enabled),
            record=record,
            stale_days=config.stale_days,
            now=host.now(),
            bad_destinations=dp_config.bad_destinations(config),
            installed=installed,
            agent_problems=_status_drift(config, host),
            unread=switch.problems,
            late=switch.late + late,
            switch_late=bool(switch.late),
            snoozes=snoozed.snoozes,
            snooze_problem=snoozed.problem,
            labels=snoozed.labels,
            added=dp_added.read_added(state),
        )
    )


def _do_status(config_path: Path, state: Path, host: Host, form: str) -> int:
    """Print the status answer in `form` (text lines or one JSON object); its code."""
    answer, devices = _status_answer(config_path, state, host)
    if form == "json":
        print(dp_status.status_json(TOOL, answer, devices, state), file=host.out)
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


_Handler = Callable[[Path, Path, Host], int]
_HANDLERS: Mapping[str, _Handler] = {
    "run": _do_run,
    "install": _do_install,
    "uninstall": _do_uninstall,
    "enable": lambda _config_path, _state, host: _do_switch(True, host),
    "disable": lambda _config_path, _state, host: _do_switch(False, host),
}


def main(argv: list[str] | None = None, host: Host | None = None) -> int:
    """Parse `argv`, run the chosen mode, and return its exit code."""
    host = host or real_host()
    stdio_utf8.force_utf8_streams(host.out, host.err)
    args = build_parser().parse_args(argv)
    # Made absolute once, here, so every mode, the agent's plist included, sees one path.
    config_path = (
        args.config or dp_config.default_config_path(host.env, host.home)
    ).absolute()
    state = (args.state or dp_config.default_state_dir(host.env, host.home)).absolute()
    bad = dp_options.check_mode_options(args, host.err)
    if bad is not None:
        return bad
    if args.mode == "set-device":
        place = dp_switch_cli.Place(config_path, state, host.home)
        return dp_switch_cli.set_device(
            place, args.id, args.enabled, host.out, host.err
        )
    if args.mode in dp_snooze_cli.MODES:
        return dp_snooze_cli.handle(
            dp_snooze_cli.SnoozeRequest(args.mode, args.id, args.days),
            dp_snooze_cli.Place(
                config_path, state, host.home, host.now(), host.out, host.err
            ),
        )
    if args.mode in dp_config_cli.MODES:
        return dp_config_cli.handle(
            args.mode,
            dp_config_cli.Place(config_path, state, host.home, host.out, host.err),
            daily_at=args.daily_at,
            form=args.format,
        )
    if args.mode in dp_manage.MODES:
        return dp_manage.handle(
            args.mode,
            _desk(config_path, state, host),
            device_id=args.id,
            name=args.name,
            form=args.format,
        )
    try:
        if args.mode == "status":
            # The format reaches status here, at its one call site, not through a global.
            return _do_status(config_path, state, host, args.format)
        if args.mode in ("init", "doctor"):
            return dp_setup.handle_cli(
                args,
                config_path,
                state=state,
                home=host.home,
                env=host.env,
                runner=host.runner,
                locate=host.locate,
                out=host.out,
            )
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

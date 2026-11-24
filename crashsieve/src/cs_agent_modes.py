"""crashsieve's agent modes: install, uninstall, status, enable and disable of the alert agent.

`install` loads `local.crashsieve.alert` with the store named explicitly, resolved now, so
the agent keeps reading the same file. Install it from a copy of crashsieve that stays where
it is: the agent bakes in this script's resolved path and the interpreter that ran it, as
crashkeep's does. `XDG_CONFIG_HOME` and `XDG_STATE_HOME`, when set, go into the agent's
environment, since launchd does not pass a shell's on. It refuses before loading anything
when the store is missing or invalid, when crashkeep is not configured, or when crashkeep's
run record is not in crashkeep's default state folder, since the agent watches that file.
It creates the state folder privately first, so launchd can open the agent's log there.
Before that it chooses the agent's form, through the signed launcher where this tree holds
a healthy one, so a launcher present but not healthy refuses with nothing written.
Install bakes in the config's `daily_at`.
`status` exits 0 healthy, 1 attention, 2 cannot judge, as crashkeep's does; an agent the
user switched off is `off`, exit 0, before anything else is asked (but whether its plist is
installed: without one it is not installed, whatever switch launchd kept), and an installed daily
time the config no longer names needs attention. With `--format json` it prints that same
verdict as one `cw_status` JSON object instead, for a client such as a menu-bar app,
whose `exit_code` is always the process's exit. `enable` and `disable` flip launchd's own
switch for the installed agent and leave its plist in place, each refusing when no plist
is installed; each prints its outcome as one stdout
line, success or not, for a client that reads only stdout, and exits 0 done, 2 could not.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from pathlib import Path

import cs_agent
import cs_alert_gather
import cs_alert_record
import cs_alert_status
import cs_config
import cs_store
import cw_launcher
import cw_status
from cs_alert_modes import EXIT_OK, Handler, say, state_dir
from cs_host import Host, UsageError
from launchd_agent import Launchctl, LaunchdError

INSTALL = "install"
UNINSTALL = "uninstall"
STATUS = "status"
ENABLE = "enable"
DISABLE = "disable"
MODES = (INSTALL, UNINSTALL, STATUS, ENABLE, DISABLE)
#: A switch launchd did not confirm exits as every other refused mode does.
EXIT_COULD_NOT = 2
#: The `--format` value that asks for JSON, and the modes that can print it.
JSON = "json"
JSON_MODES = ("sweep", STATUS)
#: The tool name a JSON status report carries.
TOOL = "crashsieve"
#: The sentence crashsieve's --help epilog gives the agent modes.
EPILOG = (
    "--mode install --store <store> loads the alert agent; --mode status exits 0 "
    "healthy or switched off, 1 attention, 2 not installed or never run. --mode enable "
    "and --mode disable switch the alert agent on and off, keeping its plist: exit 0 "
    "done, 2 could not."
)


def _install_store(args: argparse.Namespace, config: cs_config.SieveConfig) -> Path:
    """The store the agent will read, absolute, proven to exist and to load.

    :raises UsageError: no store named, or none at that path.
    :raises cs_store.StoreError: the store is invalid.
    """
    chosen = args.store or config.store
    if chosen is None:
        raise UsageError("install needs --store, or a store in the config")
    path = Path(chosen).absolute()
    if not path.is_file():
        raise UsageError(f"no store at {path}")
    cs_store.load_store(path)
    return path


def _xdg_home(env: Mapping[str, str], name: str) -> Path | None:
    """The XDG home `name` names, or None when unset or empty, as cs_config reads it."""
    value = env.get(name)
    return Path(value) if value else None


def _launcher_program(
    store: Path, state: Path, host: Host, ctl: Launchctl
) -> tuple[str, ...] | None:
    """The signed launcher's form of the agent's program, or None for the direct form.

    :raises cw_launcher.LauncherRefused: the launcher is present but not healthy.
    """
    program = cw_launcher.launcher_program(
        host.script,
        cs_agent.script_args(store, state),
        # launchctl's own bounded run seam, read only once a launcher is asked.
        run=lambda argv, timeout: ctl.run(argv, timeout),
        executable=host.python,
        prefix=host.prefix,
        base_prefix=host.base_prefix,
    )
    return None if program is None else tuple(program)


def _do_install(
    args: argparse.Namespace, config: cs_config.SieveConfig, host: Host
) -> int:
    """Load the alert agent, watching crashkeep's run record; it runs once at load."""
    store = _install_store(args, config)
    if cs_config.crashkeep_archive(host.env, host.home) is None:
        raise UsageError(
            "crashkeep is not set up here: install it first, since the agent watches "
            "its run record"
        )
    watch = cs_config.crashkeep_last_run(host.env, host.home)
    if not watch.is_file():
        # The agent watches crashkeep's default state folder; a crashkeep installed with
        # another --state, or not yet run, would leave it watching a file that never changes.
        raise UsageError(
            f"crashkeep's run record {watch} does not exist: install crashkeep with its "
            "default state folder (under the same XDG_STATE_HOME) and let it run once"
        )
    state = state_dir(args, host)
    ctl = host.launchctl()
    program = _launcher_program(store, state, host, ctl)
    # launchd opens the agent's log in this folder, and fails the job if it is absent.
    state.mkdir(parents=True, exist_ok=True, mode=cs_alert_record.STATE_DIR_MODE)
    spec = cs_agent.AgentSpec(
        home=host.home,
        python=host.python,
        script=host.script,
        store=store,
        state_dir=state,
        watch=watch,
        config_home=_xdg_home(host.env, "XDG_CONFIG_HOME"),
        state_home=_xdg_home(host.env, "XDG_STATE_HOME"),
        scratch=cs_agent.scratch_environment(host.home, host.fstab),
        program=program,
        daily_at=config.daily_at,
    )
    try:
        target = cs_agent.install(spec, ctl)
    except ValueError as exc:
        raise UsageError(str(exc)) from exc
    say(
        f"installed {spec.label} ({target}), watching crashkeep's run record; "
        "it runs now",
        host.out,
    )
    return EXIT_OK


def _do_uninstall(
    _args: argparse.Namespace, _config: cs_config.SieveConfig, host: Host
) -> int:
    """Remove the agent; keep the alert record."""
    cs_agent.uninstall(host.home, host.launchctl())
    say("removed the alert agent; the alert record is kept", host.out)
    return EXIT_OK


def check_format(args: argparse.Namespace) -> None:
    """Refuse `--format json` for every mode but sweep and status, session-check included.

    :raises UsageError: JSON asked of a mode that prints none.
    """
    if args.format == JSON and args.mode not in JSON_MODES:
        raise UsageError(f"--format json is for sweep and status, not {args.mode}")


def _judge(
    args: argparse.Namespace, config: cs_config.SieveConfig, host: Host
) -> cs_alert_status.Verdict:
    """The agent's verdict, gathered as the sweep page's alert row gathers it."""
    state = state_dir(args, host)
    return cs_alert_gather.agent_verdict(
        ctl=host.launchctl(),
        home=host.home,
        config=config,
        now=host.now,
        read=lambda: cs_alert_record.read_alert_record(state),
    )


def _report(verdict: cs_alert_status.Verdict) -> cw_status.StatusReport:
    """The verdict as the JSON status report: the off report when switched off."""
    if verdict.off:
        return cw_status.off_report(TOOL)
    return cw_status.report_from_lines(TOOL, verdict.code, verdict.lines)


def _do_status(
    args: argparse.Namespace, config: cs_config.SieveConfig, host: Host
) -> int:
    """Judge the alert agent: 0 healthy or off, 1 attention, 2 not installed or never run.

    The text form prints each line of the verdict; `--format json` prints the one JSON
    object instead, whose exit code is the one returned here.
    """
    return _print_verdict(args, _judge(args, config, host), host)


def _switched_off(host: Host) -> bool:
    """Whether the agent reads switched off; a host or switch that cannot answer is on.

    Taken as on, the caller goes on to report the broken config it was handed, the one
    fact it already holds, rather than a launchd failure in its place.
    """
    try:
        return cs_alert_gather.switch_state(host.launchctl(), host.home)[0]
    except LaunchdError:
        return False


def _print_verdict(
    args: argparse.Namespace, verdict: cs_alert_status.Verdict, host: Host
) -> int:
    """Print `verdict` in the form `--format` asks for, and return its exit code."""
    if args.format == JSON:
        report = _report(verdict)
        host.out.write(cw_status.report_json(report) + "\n")
        return report.exit_code
    for line in verdict.lines:
        say(line, host.out)
    return verdict.code


def switch(args: argparse.Namespace, host: Host) -> int:
    """`--mode enable` or `--mode disable`: flip the agent's switch, keeping its plist.

    Dispatched before the config is read, since a switch needs none and a broken config
    must not block switching the agent off. Exit 0 done, 2 could not. The outcome is one
    stdout line either way, since a client such as a menu-bar app may show only stdout for
    a failed switch; a failure is on stderr too, as every other refusal is.
    """
    enable = args.mode == ENABLE
    word = "on" if enable else "off"
    try:
        # Inside the try: a host with no launchd refuses here, and says so on stdout too.
        ctl = host.launchctl()
        if enable:
            cs_agent.switch_on(host.home, ctl)
        else:
            cs_agent.switch_off(host.home, ctl)
    except LaunchdError as exc:
        say(f"could not switch {word}: {exc}", host.out)
        say(str(exc), host.err)
        return EXIT_COULD_NOT
    say(f"switched {word}", host.out)
    return EXIT_OK


def refused_config(
    args: argparse.Namespace, exc: cs_config.ConfigError, host: Host
) -> int | None:
    """For status, print off or a cannot-judge JSON report naming `exc`; else None.

    A switched-off agent is off whatever its config, in either form, exit 0, as crashkeep
    and devicepull decide it: the switch is read here, before the broken config is
    reported, and a status whose config loads reads it first in `_judge`, so either way
    one `print-disabled` comes before anything the config decides. A client such as a
    menu-bar app reads only the JSON object, so a broken config must still print one; every
    other mode, and text status of an agent switched on, reports it on stderr, exit 2.
    """
    if args.mode != STATUS:
        return None
    if _switched_off(host):
        return _print_verdict(args, cs_alert_status.OFF, host)
    if args.format != JSON:
        return None
    report = cw_status.report_from_lines(
        TOOL, cs_alert_status.EXIT_UNJUDGED, (f"the config cannot be used: {exc}",)
    )
    host.out.write(cw_status.report_json(report) + "\n")
    return report.exit_code


#: The modes `switch` runs, before any config is read.
SWITCH_MODES = (ENABLE, DISABLE)

HANDLERS: Mapping[str, Handler] = {
    INSTALL: _do_install,
    UNINSTALL: _do_uninstall,
    STATUS: _do_status,
}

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
`status` exits 0 healthy, 1 attention, 2 cannot judge, and 75 when launchd was too slow to
answer and nothing else is wrong, as crashkeep's does; an agent the
user switched off is `off`, exit 0, before anything else is asked (but whether its plist is
installed: without one it is not installed, whatever switch launchd kept), and an installed daily
time the config no longer names needs attention. With `--format json` it prints that same
verdict as one `cw_status` JSON object instead, for a client such as a menu-bar app,
whose `exit_code` is always the process's exit. `enable` and `disable` flip launchd's own
switch for the installed agent and leave its plist in place, each refusing when no plist
is installed; each prints its outcome as one stdout
line, success or not, for a client that reads only stdout, and exits 0 done, 2 could not.

On Windows the same five modes manage a Task Scheduler task instead (`cs_agent_windows`).
Nothing watches a file there: crashkeep starts the task after a run that kept something,
and it runs once at install and once a day by itself, so install asks for no run record.
"""

from __future__ import annotations

import argparse
import dataclasses
from collections.abc import Mapping
from pathlib import Path

import cs_agent
import cs_agent_windows
import cs_alert_gather
import cs_alert_record
import cs_alert_status
import cs_awake
import cs_config
import cs_store
import cw_launcher
import cw_status
import cw_windows
from agent_scheduler import JobState, SchedulerError
from cs_alert_modes import EXIT_OK, Handler, say, state_dir
from cs_host import WINDOWS, Host, UsageError
from launchd_agent import Launchctl, LaunchdError

INSTALL = "install"
UNINSTALL = "uninstall"
STATUS = "status"
ENABLE = "enable"
DISABLE = "disable"
MODES = (INSTALL, UNINSTALL, STATUS, ENABLE, DISABLE)
#: A switch launchd did not confirm exits as every other refused mode does.
EXIT_COULD_NOT = 2
#: The `--format` values and the modes that accept them.
JSON = "json"
TEXT = "text"
JSON_MODES = (
    "sweep",
    STATUS,
    "plugins",
    "init",
    "doctor",
    "show-config",
    "set-config",
)
TEXT_MODES = ("plugins", "show-config", "set-config")
#: The tool name a JSON status report carries.
TOOL = "crashsieve"
#: Install's refusals where crashkeep has no usable config: what the agent needs of it is not
#: the same on Windows, where nothing watches a file.
_NO_CRASHKEEP = "crashkeep is not set up here: install it first, since the agent watches its run record"
_NO_CRASHKEEP_WINDOWS = (
    "crashkeep is not set up here: run crashkeep.py --mode install first, since the alert "
    "task reads the archive it keeps"
)
#: The sentence crashsieve's --help epilog gives the agent modes.
EPILOG = (
    "--mode install --store <store> loads the alert agent; --mode status exits 0 "
    "healthy or switched off, 1 attention, 2 not installed or never run, 75 launchd too "
    "slow to answer and nothing else wrong. --mode enable "
    "and --mode disable switch the alert agent on and off, keeping its plist: exit 0 "
    "done, 2 could not. On Windows the agent is a Task Scheduler task."
)


#: The label of a JSON row carrying a note, as devicepull's.
NOTE_LABEL = "note"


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
    """The XDG home `name` names when set and absolute, else None."""
    value = env.get(name)
    return Path(value) if value and Path(value).is_absolute() else None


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


_CRASHKEEP_TASK_ABSENT = (
    "crashkeep is configured but not installed, so nothing new is collected until "
    "crashkeep.py --mode install is run"
)


def _do_install(
    args: argparse.Namespace, config: cs_config.SieveConfig, host: Host
) -> int:
    """Load the alert agent, watching crashkeep's run record; it runs once at load.

    On Windows, install the daily task instead, which watches nothing, and start it once
    (`cs_agent_windows.install`).
    """
    store = _install_store(args, config)
    on_windows = host.platform == WINDOWS
    if cs_config.crashkeep_archive(host.env, host.home, host.platform) is None:
        raise UsageError(_NO_CRASHKEEP_WINDOWS if on_windows else _NO_CRASHKEEP)
    if on_windows:
        state = state_dir(args, host)
        say(cs_agent_windows.install(host, store, state, config), host.out)
        # Its config alone lets this install go on, so a missing task has to be said.
        crashkeep = host.scheduler().read(cs_awake.CRASHKEEP_LABEL)
        if crashkeep.state is JobState.ABSENT:
            say(_CRASHKEEP_TASK_ABSENT, host.out)
        say(cs_agent_windows.start_first_run(host, config), host.out)
        return EXIT_OK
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
    if host.platform == WINDOWS:
        host.scheduler().uninstall(cs_agent.LABEL)
    else:
        cs_agent.uninstall(host.home, host.launchctl())
    say("removed the alert agent; the alert record is kept", host.out)
    return EXIT_OK


def check_format(args: argparse.Namespace) -> None:
    """Refuse `--format json` and `--format text` on modes that do not support them.

    :raises UsageError: a format asked of a mode that does not support it.
    """
    if args.format == JSON and args.mode not in JSON_MODES:
        raise UsageError(
            "--format json is for sweep, status, plugins, init, doctor, show-config, "
            f"and set-config, not {args.mode}"
        )
    if args.format == TEXT and args.mode not in TEXT_MODES:
        raise UsageError(
            f"--format text is for plugins, show-config, and set-config, not {args.mode}"
        )


def _judge(
    args: argparse.Namespace, config: cs_config.SieveConfig, host: Host
) -> cs_alert_status.Verdict:
    """The agent's verdict, gathered as the sweep page's alert row gathers it."""
    state = state_dir(args, host)
    return cs_alert_gather.host_verdict(
        host, config, lambda: cs_alert_record.read_alert_record(state)
    )


def _report(verdict: cs_alert_status.Verdict) -> cw_status.StatusReport:
    """The verdict as the JSON status report: the off report when switched off."""
    if verdict.off:
        return cw_status.off_report(TOOL)
    lines = (*verdict.lines, *verdict.unread)
    report = cw_status.report_from_lines(TOOL, verdict.code, lines, late=verdict.late)
    notes = tuple((NOTE_LABEL, note) for note in verdict.notes)
    return dataclasses.replace(report, rows=report.rows + notes)


def status_json(verdict: cs_alert_status.Verdict) -> str:
    """The verdict as the one JSON object, each problem with its cause."""
    return cw_status.marked_json(
        _report(verdict), verdict.marks, partial=verdict.partial
    )


def _do_status(
    args: argparse.Namespace, config: cs_config.SieveConfig, host: Host
) -> int:
    """Judge the alert agent: 0 healthy or off, 1 attention, 2 not installed, 75 slow.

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
        return cs_alert_gather.switched_off(host)
    except (LaunchdError, SchedulerError):
        return False


def _print_verdict(
    args: argparse.Namespace, verdict: cs_alert_status.Verdict, host: Host
) -> int:
    """Print `verdict` in the form `--format` asks for, and return its exit code."""
    if args.format == JSON:
        host.out.write(status_json(verdict) + "\n")
        return _report(verdict).exit_code
    for line in cw_status.text_lines(
        verdict.lines, unread=verdict.unread, late=verdict.late, notes=verdict.notes
    ):
        say(line, host.out)
    return verdict.code


def _flip(host: Host, enable: bool) -> None:
    """Switch the installed agent on or off, confirmed by the system that runs it.

    :raises LaunchdError: launchd refused, did not confirm, or is not on this host.
    :raises SchedulerError: the same of Task Scheduler.
    """
    if host.platform == WINDOWS:
        cw_windows.switch(host.scheduler(), cs_agent.LABEL, enable)
        return
    ctl = host.launchctl()
    if enable:
        cs_agent.switch_on(host.home, ctl)
    else:
        cs_agent.switch_off(host.home, ctl)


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
        _flip(host, enable)
    except (LaunchdError, SchedulerError) as exc:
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
    line = f"the config cannot be used: {exc}"
    unjudged = cs_alert_status.Verdict(
        cs_alert_status.EXIT_UNJUDGED, (line,), partial=True
    )
    return _print_verdict(args, unjudged, host)


#: The modes `switch` runs, before any config is read.
SWITCH_MODES = (ENABLE, DISABLE)

HANDLERS: Mapping[str, Handler] = {
    INSTALL: _do_install,
    UNINSTALL: _do_uninstall,
    STATUS: _do_status,
}

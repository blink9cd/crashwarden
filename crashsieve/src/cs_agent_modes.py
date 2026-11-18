"""crashsieve's agent modes: install, uninstall and status of the alert LaunchAgent.

`install` loads `local.crashsieve.alert` with the store named explicitly, resolved now, so
the agent keeps reading the same file. Install it from a copy of crashsieve that stays where
it is: the agent bakes in this script's resolved path and the interpreter that ran it, as
crashkeep's does. `XDG_CONFIG_HOME` and `XDG_STATE_HOME`, when set, go into the agent's
environment, since launchd does not pass a shell's on. It refuses before loading anything
when the store is missing or invalid, when crashkeep is not configured, or when crashkeep's
run record is not in crashkeep's default state folder, since the agent watches that file.
It creates the state folder privately first, so launchd can open the agent's log there.
`status` exits 0 healthy, 1 attention, 2 cannot judge, as crashkeep's does.
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from pathlib import Path

import cs_agent
import cs_alert_record
import cs_alert_status
import cs_config
import cs_store
from cs_alert_modes import EXIT_OK, Handler, say, state_dir
from cs_host import Host, UsageError

INSTALL = "install"
UNINSTALL = "uninstall"
STATUS = "status"
MODES = (INSTALL, UNINSTALL, STATUS)
#: The sentence crashsieve's --help epilog gives the agent modes.
EPILOG = (
    "--mode install --store <store> loads the alert agent; --mode status exits 0 "
    "healthy, 1 attention, 2 not installed or never run."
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
    )
    try:
        target = cs_agent.install(spec, host.launchctl())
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


def _do_status(
    args: argparse.Namespace, _config: cs_config.SieveConfig, host: Host
) -> int:
    """Judge the alert agent: 0 healthy, 1 needs attention, 2 not installed or never run."""
    try:
        read = cs_alert_record.read_alert_record(state_dir(args, host))
    except OSError as exc:
        say(f"the alert record cannot be read: {exc}", host.out)
        return cs_alert_status.EXIT_ATTENTION
    verdict = cs_alert_status.judge(
        cs_alert_status.StatusFacts(
            agent=cs_agent.state(host.launchctl()), read=read, now=host.now()
        )
    )
    for line in verdict.lines:
        say(line, host.out)
    return verdict.code


HANDLERS: Mapping[str, Handler] = {
    INSTALL: _do_install,
    UNINSTALL: _do_uninstall,
    STATUS: _do_status,
}

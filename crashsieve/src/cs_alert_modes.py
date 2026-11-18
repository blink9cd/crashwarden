"""crashsieve's `alert` and `session-check` modes: thin handlers over cs_alert_run and cs_alert.

`alert` runs one alert run against the store and crashkeep's archive (or `--path`); it exits
0 when it announced or had nothing new, 1 when alerting is not working. `session-check`
prints one line naming every unrecorded signature and every open lead grown past its mark
in the alert record, or nothing, and always exits 0. It reads the alert
record every time, for the lead marks; a missing or refused record has no marks, so no lead
is named until an alert run sets them. It is silent where crashkeep is not configured and
no `--path` is given, and where no store is known (no `--store`, no config `store`, and no
alert run has recorded the one it read). It runs before crashsieve's config is loaded, so a
refused config is its one `could not run` line rather than crashsieve's exit 2.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping
from datetime import timedelta
from pathlib import Path
from typing import TextIO

import cs_alert
import cs_alert_record
import cs_alert_run
import cs_config
import cs_store
import cs_sweep
import stdio_utf8
from cs_alert_record import AlertRecord
from cs_host import Host, UsageError

ALERT = "alert"
SESSION_CHECK = "session-check"
MODES = (ALERT, SESSION_CHECK)
EXIT_OK = 0
EXIT_ATTENTION = 1
_SESSION_ERRORS = (UsageError, cs_config.ConfigError, cs_store.StoreError, OSError)

Handler = Callable[[argparse.Namespace, cs_config.SieveConfig, Host], int]


def say(line: str, stream: TextIO) -> None:
    """Print one `crashsieve:` line, escaped so no field can make it raise."""
    stdio_utf8.print_escaped(f"crashsieve: {line}", stream)


def add_options(parser: argparse.ArgumentParser) -> None:
    """The option the alert modes add: crashsieve's state folder."""
    parser.add_argument(
        "--state",
        type=Path,
        help="alert, session-check, install, status: crashsieve's state folder (the alert "
        "record and its lock); unset means $XDG_STATE_HOME/crashwarden, else ~/.local/state/crashwarden",
    )


def state_dir(args: argparse.Namespace, host: Host) -> Path:
    """`--state`, else the default state folder, made absolute."""
    return (args.state or cs_config.default_state_dir(host.env, host.home)).absolute()


def _archive(args: argparse.Namespace, host: Host) -> tuple[Path, ...] | None:
    """`--path`, else crashkeep's archive, else None when crashkeep names none."""
    if args.path:
        return tuple(path.absolute() for path in args.path)
    archive = cs_config.crashkeep_archive(host.env, host.home)
    return None if archive is None else (archive,)


def _window(args: argparse.Namespace) -> timedelta:
    """The burst window `--window-minutes` names."""
    return timedelta(minutes=args.window_minutes)


def _do_alert(
    args: argparse.Namespace, config: cs_config.SieveConfig, host: Host
) -> int:
    """Run one alert run and report it in one line."""
    store = args.store or config.store
    if store is None:
        raise UsageError("alert needs --store, or a store in the config")
    request = cs_alert_run.AlertRequest(
        archive=_archive(args, host),
        store=store.absolute(),
        state=state_dir(args, host),
        window=_window(args),
    )
    outcome = cs_alert_run.run_alert(request, now=host.now, notify=host.notify)
    if outcome.busy:
        say("another alert run is in progress; the next trigger runs again", host.out)
        return EXIT_OK
    if outcome.problem:
        say(f"alerting needs attention: {outcome.problem}", host.err)
        return EXIT_ATTENTION
    if outcome.message:
        say(
            f"announced {len(outcome.findings)} finding(s): {outcome.message}",
            host.out,
        )
    else:
        say("nothing new to announce", host.out)
    return EXIT_OK


def _session_store(
    args: argparse.Namespace, host: Host, record: AlertRecord
) -> Path | None:
    """`--store`, else the config's store, else the store the last alert run read."""
    config = cs_config.load_sieve_config(
        args.config or cs_config.default_config_path(host.env, host.home),
        home=host.home,
        required=args.config is not None,
    )
    chosen = args.store or config.store
    if chosen is not None:
        return Path(chosen)
    return Path(record.store) if record.store else None


def _session_line(args: argparse.Namespace, host: Host) -> str | None:
    """The session line, None when there is nothing to sweep or compare against.

    :raises UsageError: the archive or the store is named but missing.
    :raises ConfigError: crashsieve's config cannot be loaded.
    :raises StoreError: the store cannot be read or parsed.
    :raises OSError: the alert record exists but cannot be read.
    """
    archive = _archive(args, host)
    if archive is None:
        return None
    # Read every time: its lead marks decide which open leads have grown.
    record = cs_alert_record.read_alert_record(state_dir(args, host)).record
    store_path = _session_store(args, host, record)
    if store_path is None:
        return None
    missing = [path for path in archive if not path.exists()]
    if missing:
        raise UsageError(f"the archive {missing[0]} is missing")
    if not store_path.is_file():
        raise UsageError(f"the store {store_path} is missing")
    result = cs_sweep.sweep(list(archive), since=None, window=_window(args))
    return cs_alert.session_line(result, cs_store.load_store(store_path), record)


def session_check(args: argparse.Namespace, host: Host) -> int:
    """Print the session line, or nothing, or one `could not run` line; always exit 0."""
    try:
        line = _session_line(args, host)
    except _SESSION_ERRORS as exc:
        say(f"session check could not run: {exc}", host.out)
        return EXIT_OK
    if line is not None:
        stdio_utf8.print_escaped(line, host.out)
    return EXIT_OK


HANDLERS: Mapping[str, Handler] = {ALERT: _do_alert}

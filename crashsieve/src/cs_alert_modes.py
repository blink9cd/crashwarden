"""crashsieve's `alert` and `session-check` modes: thin handlers over cs_alert_run and cs_alert.

`alert` runs one alert run against the store and crashkeep's archive (or `--path`), and
rewrites the sweep page in the state folder after its notification step, whether or not
it notified; it exits 0 when it announced or had nothing new, 1 when alerting is not
working or the page was not written. `session-check` prints one line naming every
unrecorded signature, every open lead in the store, and every open lead grown past its
mark in the alert record, or nothing, and always exits 0. It reads the alert record every
time, for the lead marks; a missing or refused record has no marks, so no lead is named
as grown until an alert run sets them.
It is silent where crashkeep is not configured and no `--path` is given, and where no
store is known (no `--store`, no config `store`, and no alert run has recorded the one it
read). It runs before crashsieve's config is loaded, so a refused config is its one
`could not run` line rather than crashsieve's exit 2. On Windows it adds one line when
crashkeep's hourly task has stopped keeping crashes (`cs_awake`).
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping, Sequence
from datetime import timedelta
from pathlib import Path
from typing import TextIO

import cs_alert
import cs_alert_record
import cs_alert_run
import cs_awake
import cs_bucketing
import cs_buckets
import cs_config
import cs_store
import cs_sweep
import stdio_utf8
from cs_alert_record import AlertRecord
from cs_host import Host, UsageError
from cs_page_build import alert_page_writer

ALERT = "alert"
SESSION_CHECK = "session-check"
MODES = (ALERT, SESSION_CHECK)
EXIT_OK = 0
EXIT_ATTENTION = 1
_SESSION_ERRORS = (
    UsageError,
    cs_config.ConfigError,
    cs_store.StoreError,
    cs_buckets.BucketsError,
    OSError,
)

Handler = Callable[[argparse.Namespace, cs_config.SieveConfig, Host], int]


def say(line: str, stream: TextIO) -> None:
    """Print one `crashsieve:` line, escaped so no field can make it raise."""
    stdio_utf8.print_escaped(f"crashsieve: {line}", stream)


def add_options(parser: argparse.ArgumentParser) -> None:
    """The option the alert modes add: crashsieve's state folder."""
    parser.add_argument(
        "--state",
        type=Path,
        help="alert, session-check, page, record, install, status: crashsieve's state "
        "folder (the alert record, its lock, and the default page with its waiting.json); "
        "unset means $XDG_STATE_HOME/crashwarden, else ~/.local/state/crashwarden",
    )


def state_dir(args: argparse.Namespace, host: Host) -> Path:
    """`--state`, else the default state folder, made absolute."""
    return (args.state or cs_config.default_state_dir(host.env, host.home)).absolute()


def archive_paths(args: argparse.Namespace, host: Host) -> tuple[Path, ...] | None:
    """`--path`, else crashkeep's archive, else None when crashkeep names none."""
    if args.path:
        return tuple(path.absolute() for path in args.path)
    archive = cs_config.crashkeep_archive(host.env, host.home, host.platform)
    return None if archive is None else (archive,)


def window(args: argparse.Namespace) -> timedelta:
    """The burst window `--window-minutes` names."""
    return timedelta(minutes=args.window_minutes)


def require_inputs(archive: Sequence[Path], store: Path | None) -> None:
    """Refuse an archive path or a named store that is missing.

    :raises UsageError: an archive path does not exist, or `store` is not a file.
    """
    missing = [path for path in archive if not path.exists()]
    if missing:
        # The path may be one the person named with --path, not an archive.
        raise UsageError(f"{missing[0]} does not exist")
    if store is not None and not store.is_file():
        raise UsageError(f"the store {store} is missing")


def _do_alert(
    args: argparse.Namespace, config: cs_config.SieveConfig, host: Host
) -> int:
    """Run one alert run and report it in one line."""
    store = args.store or config.store
    if store is None:
        raise UsageError("alert needs --store, or a store in the config")
    archive = archive_paths(args, host)
    state = state_dir(args, host)
    store = store.absolute()
    request = cs_alert_run.AlertRequest(
        archive=archive,
        store=store,
        state=state,
        window=window(args),
        # Read inside the run, so a refused rules file is recorded and notified as a
        # refused store is, never an exit 2 that leaves status nothing to read.
        buckets=config.buckets,
        # Read inside the run too, so a refused leads file is recorded, never an exit 2.
        leads=config.leads,
    )
    # crashsieve's folder is the Host script's, as `--mode page` finds it.
    page = alert_page_writer(
        host,
        host.script.parent,
        state,
        () if archive is None else tuple(str(path) for path in archive),
        config,
        store,
    )
    notify_state = host.notify_state
    notify_fn: cs_alert_run.Notify
    if notify_state is not None:

        def _notify_with_state(title: str, message: str) -> bool:
            return notify_state(title, message, state)

        notify_fn = _notify_with_state
    else:
        notify_fn = host.notify
    outcome = cs_alert_run.run_alert(request, now=host.now, notify=notify_fn, page=page)
    if outcome.busy:
        say(
            "another alert run is in progress, so this one did nothing; the agent's "
            "next trigger runs again",
            host.out,
        )
        return EXIT_OK
    # A run whose page failed after the notification still announced; one whose
    # notification was not shown announced nothing.
    if outcome.message and outcome.problem != cs_alert_run.NOTIFY_FAILED:
        say(
            f"announced {len(outcome.findings)} finding(s): {outcome.message}",
            host.out,
        )
    if outcome.problem:
        for problem in (outcome.problem, *outcome.also):
            say(f"alerting needs attention: {problem}", host.err)
        return EXIT_ATTENTION
    if not outcome.message:
        say("nothing new to announce", host.out)
    return EXIT_OK


def _session_config(args: argparse.Namespace, host: Host) -> cs_config.SieveConfig:
    """The config `--config` names, else the default one, read only if it exists."""
    return cs_config.load_sieve_config(
        args.config or cs_config.default_config_path(host.env, host.home),
        home=host.home,
        required=args.config is not None,
    )


def _session_store(
    args: argparse.Namespace, config: cs_config.SieveConfig, record: AlertRecord
) -> Path | None:
    """`--store`, else the config's store, else the store the last alert run read."""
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
    archive = archive_paths(args, host)
    if archive is None:
        return None
    # Read every time: its lead marks decide which open leads have grown.
    record = cs_alert_record.read_alert_record(state_dir(args, host)).record
    config = _session_config(args, host)
    store_path = _session_store(args, config, record)
    if store_path is None:
        return None
    require_inputs(archive, store_path)
    result = cs_sweep.sweep(
        list(archive),
        since=None,
        window=window(args),
        rules=cs_bucketing.rules_for(config),
    )
    return cs_alert.session_line(result, cs_store.load_store(store_path), record)


def session_check(args: argparse.Namespace, host: Host) -> int:
    """Print the session line, or nothing, or one `could not run` line; always exit 0.

    A stopped crashkeep has its own line after it, whatever became of the first: it is why
    there may be nothing new to name. That check failing in any way is a line too.
    """
    try:
        line = _session_line(args, host)
    except _SESSION_ERRORS as exc:
        say(f"session check could not run: {exc}", host.out)
    else:
        if line is not None:
            stdio_utf8.print_escaped(line, host.out)
    try:
        stopped = cs_awake.stopped_line(host)
    # Every error stops here: this check must never stop a session from opening. Only its
    # type is shown, since its message can hold a path.
    except Exception as exc:
        stopped = (
            f"could not check whether crashkeep has stopped ({type(exc).__name__})"
        )
    if stopped is not None:
        say(stopped, host.out)
    return EXIT_OK


HANDLERS: Mapping[str, Handler] = {ALERT: _do_alert}

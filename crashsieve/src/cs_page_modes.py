"""crashsieve's `page` and `icon` modes: write the sweep page, or crashsieve's icon.

It sweeps `--path`, else crashkeep's archive, triages the reports by the store (none named
means an empty one) and the alert record, and writes one static page, then the waiting list
(`cs_waiting`) beside it. A `--to` target is checked first (`cs_page_write.check_target`),
and the waiting list beside either target too; the default page is made in the state
folder, created private as the alert record's is. Errors are raised for `main` to print as
one line and exit 2.

The alert run writes the same default page and waiting list while it holds the state
folder's `alert.lock`, so `page` on the default target holds that lock too, from the sweep
through both writes: the two never interleave, and the waiting list is never newer than
the page beside it. When an alert run holds it, `page` waits up to `LOCK_WAIT_S` for it,
then refuses, writing nothing. A `--to` page is one the alert never writes, so it takes no
lock.

`refresh_after_record` is `page` on the default target, run by `record` once it has written
the store the alert agent reads, so a verdict recorded by hand clears the waiting list at
once; it sweeps crashkeep's archive only, and its failures are one line, never the
record's exit code.

crashsieve's own folder, which locates the sibling agents whose health the page shows, is
the folder of the Host's script: `crashsieve.py` resolves that from its own `__file__`, so
it never depends on the working directory.

`icon` writes `cs_page_mark.tile_svg()`, the mark on a rounded teal square, to `--out`,
through a staging file beside it and one rename, readable by everyone since the result is
committed (`icon/tile.svg`).

``cs_libs.install`` must run before this module is imported.
"""

from __future__ import annotations

import argparse
import contextlib
import time
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Final

import atomic_write
import cs_bucketing
import cs_buckets
import cs_config
import cs_store
import cs_sweep
import run_lock
from launchd_agent import LaunchdError
from cs_alert_modes import (
    Handler,
    archive_paths,
    require_inputs,
    say,
    state_dir,
    window,
)
from cs_alert_record import (
    LOCK_NAME,
    READ_MALFORMED,
    STATE_DIR_MODE,
    RecordRead,
    read_alert_record,
)
from cs_host import Host, UsageError
from cs_page_build import build_page, page_problem
from cs_page_mark import tile_svg
from cs_page_write import check_default, check_target, default_page, write_page
from cs_waiting import check_waiting_target, waiting_path, write_waiting

PAGE: Final = "page"
ICON: Final = "icon"
MODES: Final = (PAGE, ICON)
EXIT_OK: Final = 0
#: The icon is a committed file, so it is written readable by everyone.
ICON_FILE_MODE: Final = 0o644
#: How long `page` waits for an alert run to let go of the lock. An alert run's longest
#: part is the page's two sibling statuses, up to 10 s each, so a minute outlasts one.
LOCK_WAIT_S: Final = 60.0
#: How often a waiting `page` tries the lock again.
_LOCK_POLL_S: Final = 0.25
#: `page`'s ordinary refusals: `record`'s rebuild reports these by their message alone.
_RECORD_REFUSALS: Final = (
    UsageError,
    cs_store.StoreError,
    cs_config.ConfigError,
    cs_buckets.BucketsError,
    OSError,
    LaunchdError,
)


def _target(args: argparse.Namespace, state: Path) -> Path:
    """`--to`, checked, else the default page in `state`, checked and then made private.

    The waiting list beside either is checked too, before anything is made.

    :raises PageTargetError: `--to` names a target the page must not be written to, the
        state folder is in a git work tree, or the waiting list beside the page must not
        be replaced.
    """
    if args.to is not None:
        target: Path = args.to.absolute()
        check_target(target)
        check_waiting_target(waiting_path(target))
        return target
    page = default_page(state)
    check_default(page)
    check_waiting_target(waiting_path(page))
    state.mkdir(parents=True, exist_ok=True, mode=STATE_DIR_MODE)
    return page


@contextlib.contextmanager
def _alert_lock(state: Path) -> Iterator[None]:
    """Hold the alert run's lock in `state`, waiting up to `LOCK_WAIT_S` for it.

    :raises UsageError: an alert run still holds it when the wait ends.
    """
    deadline = time.monotonic() + LOCK_WAIT_S
    while True:
        lock = run_lock.acquire(state / LOCK_NAME, private=True)
        if lock is not None:
            break
        if time.monotonic() >= deadline:
            raise UsageError("an alert run is writing the page; try again when it ends")
        time.sleep(_LOCK_POLL_S)
    with lock:
        yield


def _page_lock(
    args: argparse.Namespace, state: Path
) -> contextlib.AbstractContextManager[None]:
    """The alert's lock for the default page; no lock for a `--to` page."""
    return contextlib.nullcontext() if args.to is not None else _alert_lock(state)


def _do_page(
    args: argparse.Namespace, config: cs_config.SieveConfig, host: Host
) -> int:
    """Build the sweep page and its waiting list, write both, then name where they went.

    Every cheap refusal (no archive, a missing archive or store, a refused `--to` or
    waiting list) comes before the sweep, and with `--to` each target is checked once more
    just before its swap. The page is written first, so the list is never the newer.

    :raises UsageError: no archive, or a missing archive path or named store.
    :raises PageTargetError: `--to` names a target the page must not be written to, or
        the waiting list beside the page must not be replaced.
    :raises StoreError: the store cannot be read or parsed.
    :raises OSError: a report, the record or the page cannot be read or written.
    """
    archive = archive_paths(args, host)
    if archive is None:
        raise UsageError("page needs --path, or crashkeep's archive")
    store_path = args.store or config.store
    require_inputs(archive, store_path)
    state = state_dir(args, host)
    target = _target(args, state)
    store = (
        cs_store.Store(()) if store_path is None else cs_store.load_store(store_path)
    )
    with _page_lock(args, state):
        _build_and_write(args, config, host, target, archive, store, store_path)
    return EXIT_OK


def _build_and_write(
    args: argparse.Namespace,
    config: cs_config.SieveConfig,
    host: Host,
    target: Path,
    archive: tuple[Path, ...],
    store: cs_store.Store,
    store_path: Path | None,
) -> None:
    """Sweep, build the page and its waiting list, and write both, the page first."""
    state = state_dir(args, host)
    result = cs_sweep.sweep(
        list(archive),
        since=None,
        window=window(args),
        rules=cs_bucketing.rules_for(config),
    )
    built = build_page(
        result,
        store,
        read_alert_record(state),
        host=host,
        here=host.script.parent,
        archive=tuple(str(path) for path in archive),
        config=config,
        store_path=None if store_path is None else store_path.absolute(),
    )
    recheck = args.to is not None
    write_page(target, built.page, recheck=recheck)
    say(f"page written: {target}", host.out)
    waiting = waiting_path(target)
    write_waiting(waiting, built.waiting, recheck=recheck)
    say(f"waiting list written: {waiting}", host.out)


def refresh_after_record(
    args: argparse.Namespace,
    config: cs_config.SieveConfig,
    host: Host,
    store_path: Path,
) -> None:
    """Rebuild the default page and its waiting list after `record` wrote `store_path`.

    Only when `store_path` is the store the alert agent reads: the one its last run
    recorded, else (with no record at all) the one the config names; a refused record
    leaves the page alone, since it may hide an agent installed with another store. A page
    built from any other store (a copy of the store in another checkout, say) would show
    its verdicts in the live state folder as if they were the agent's, so it prints one
    line and leaves the page alone. With neither naming a store, that line says how to name one. The live page
    sweeps crashkeep's archive, so `--path` (a subset, or other reports) also leaves it
    alone, as does a config naming no archive. The rebuild is `page` on the default
    target, `--to` ignored, so it waits for and holds the alert lock exactly as `page`
    does. The store is already written, so a failure here is one `crashsieve:` line on
    stderr, never the record's exit code; `page`'s own refusals keep only their message.
    """
    try:
        skip = _skip_reason(args, config, host, store_path)
        if skip is not None:
            say(f"page left as it was: {skip}", host.out)
            return
        _do_page(argparse.Namespace(**{**vars(args), "to": None}), config, host)
    # Every error stops here, not only the expected ones: the verdict is recorded, so
    # exit 2 or a traceback would report a failed record. Unexpected ones keep their type.
    except Exception as exc:
        problem = page_problem(exc, expected=_RECORD_REFUSALS)
        say(f"recorded, but {problem}; run --mode page", host.err)


def _skip_reason(
    args: argparse.Namespace,
    config: cs_config.SieveConfig,
    host: Host,
    store_path: Path,
) -> str | None:
    """Why `record` leaves the live page alone, or None to rebuild it.

    :raises OSError: the alert record exists but cannot be read.
    :raises RuntimeError: a store path is a symlink loop (Python 3.12's `resolve`).
    """
    if args.path:
        return "the live page is built from crashkeep's archive, not --path"
    read = read_alert_record(state_dir(args, host))
    if read.state == READ_MALFORMED:
        return (
            "the alert record is refused, so the store the alert agent reads is "
            "unknown; the next alert run rebuilds it"
        )
    agents = _agent_store(read, config)
    if agents is None:
        return (
            f"the config names no store; set its store to {store_path} so record "
            "refreshes the page, or run --mode page"
        )
    if store_path.resolve() != agents.resolve():
        return f"{store_path} is not the store the alert agent reads"
    if archive_paths(args, host) is None:
        return "crashkeep's config names no archive to build it from"
    return None


def _agent_store(read: RecordRead, config: cs_config.SieveConfig) -> Path | None:
    """The store the alert agent's last run read, else the config's, else None.

    The agent's store is fixed at install (`--store`, else the config's then), so the
    record of its last run is the authority; the config stands in before its first run,
    when there is no record at all. A refused record never reaches here: it may hide an
    agent installed with another `--store` (`_skip_reason` leaves the page alone).
    """
    recorded = read.record.store
    if recorded:
        return Path(recorded)
    return config.store


def _do_icon(
    args: argparse.Namespace, config: cs_config.SieveConfig, host: Host
) -> int:
    """Write crashsieve's icon to `--out` in one step, then name where it went.

    :raises UsageError: no `--out`, or its folder does not exist.
    :raises OSError: the file cannot be written.
    """
    del config  # the tile is drawn from constants alone
    if args.out is None:
        raise UsageError("icon needs --out")
    out: Path = args.out
    if not out.parent.is_dir():
        raise UsageError(f"--out's folder {out.parent} does not exist; create it first")
    atomic_write.replace_bytes(out, tile_svg().encode("utf-8"), mode=ICON_FILE_MODE)
    say(f"icon written: {out}", host.out)
    return EXIT_OK


HANDLERS: Final[Mapping[str, Handler]] = {PAGE: _do_page, ICON: _do_icon}

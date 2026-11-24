"""crashsieve's `page` and `icon` modes: write the sweep page, or the mark's teal tile.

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

crashsieve's own folder, which locates the sibling agents whose health the page shows, is
the folder of the Host's script: `crashsieve.py` resolves that from its own `__file__`, so
it never depends on the working directory.

`icon` writes `cs_page_mark.tile_svg()` to `--out`, through a staging file beside it and
one rename, readable by everyone since the result is committed (`icon/tile.svg`).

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
import cs_config
import cs_store
import cs_sweep
import run_lock
from cs_alert_modes import (
    Handler,
    archive_paths,
    require_inputs,
    say,
    state_dir,
    window,
)
from cs_alert_record import LOCK_NAME, STATE_DIR_MODE, read_alert_record
from cs_host import Host, UsageError
from cs_page_build import build_page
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
    result = cs_sweep.sweep(list(archive), since=None, window=window(args))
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


def _do_icon(
    args: argparse.Namespace, config: cs_config.SieveConfig, host: Host
) -> int:
    """Write the teal tile to `--out` in one step, then name where it went.

    :raises UsageError: no `--out`, or its folder does not exist.
    :raises OSError: the file cannot be written.
    """
    del config  # the tile is drawn from constants alone
    if args.out is None:
        raise UsageError("icon needs --out")
    out: Path = args.out
    if not out.parent.is_dir():
        raise UsageError("--out's folder does not exist")
    atomic_write.replace_bytes(out, tile_svg().encode("utf-8"), mode=ICON_FILE_MODE)
    say(f"icon written: {out}", host.out)
    return EXIT_OK


HANDLERS: Final[Mapping[str, Handler]] = {PAGE: _do_page, ICON: _do_icon}

"""The sweep page built from a sweep, the store and the alert record, and the alert's writer.

`build_page` joins the page model to the agents' health rows and renders them, and builds
the waiting list (`cs_waiting`) from the same model at the same instant. The alert run
writes both through `alert_page_writer`'s closure, the page first, so the list is never
newer than the page; it reports a failed write of either as one problem string rather than
raising, whatever the error, so a page that cannot be written never stops an alert.
This module must not import `cs_alert_modes`, so that module can import this one.

``cs_libs.install`` must run before this module is imported.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Final, NamedTuple

import launchd_agent
from cs_alert_gather import host_verdict
from cs_alert_record import READ_OK, STATE_DIR_MODE, AlertRecord, RecordRead
from cs_config import SieveConfig
from cs_host import Host
from cs_page_health import (
    Health,
    alert_health,
    real_run,
    sibling_health,
    sibling_scripts,
)
from cs_page_model import build_model
from cs_page_text import STATUS_CAP, clip
from cs_page_cap import render_page
from cs_page_write import check_default, default_page, write_page
from cs_presence import Presence, load_presence
from cs_store import Store
from cs_sweep import Sweep
from cs_tray import check_tray_target, tray_document, tray_path, write_tray
from cs_waiting import (
    check_waiting_target,
    waiting_document,
    waiting_path,
    write_waiting,
)
from cw_status import steady_error

#: Builds and writes the page for one alert run: "" when written, else the problem.
PageWriter = Callable[[Sweep, Store, AlertRecord], str]
#: The store path a page names when it was built with no store.
NO_STORE: Final = ""
#: The prefix of every problem the alert's writer reports.
PAGE_FAILED: Final = "page not written"
#: Errors whose own message says enough; any other is named by its type as well.
_EXPECTED_ERRORS: Final = (OSError, launchd_agent.LaunchdError)


class BuiltPage(NamedTuple):
    """The sweep page, its waiting list, and its tray file, from one model at one instant."""

    page: str
    waiting: str
    tray: str


def page_health(
    host: Host, here: Path, read: RecordRead, config: SieveConfig
) -> tuple[Health, ...]:
    """The health rows: crashkeep's, then the alert agent's, then devicepull's where it runs.

    `here` is crashsieve's own folder, which locates the siblings' scripts beside it. The
    alert row is gathered as `--mode status` gathers it (the agent's switch, the record as
    read, the drift from `config`), so the two never disagree.
    """
    keep, *others = (
        sibling_health(name, script, python=host.python, run=real_run)
        for name, script in sibling_scripts(here, host.platform)
    )
    verdict = host_verdict(
        host,
        config,
        lambda: read,
        # A page is no place to wait out a slow scheduler: the row then reads as waiting,
        # or, on Windows, as needing attention.
        limit_s=launchd_agent.SESSION_CALL_TIMEOUT_S,
    )
    return (keep, alert_health(verdict), *others)


def build_page(
    result: Sweep,
    store: Store,
    read: RecordRead,
    *,
    host: Host,
    here: Path,
    archive: Sequence[str],
    config: SieveConfig,
    store_path: Path | None,
    presence: Presence | None = None,
) -> BuiltPage:
    """The page and waiting list for `result`, triaged by `store` and `read`, at now.

    `config` is crashsieve's, against which the alert row judges the installed agent.
    `store_path` is the file `store` was read from, absolute, None for none: the record
    command names it, so it works with no config naming a store.
    """
    built = host.now()
    loaded = load_presence(host.env, host.home) if presence is None else presence
    model = build_model(
        result,
        store,
        read.record,
        built=built,
        archive=archive,
        store_path=NO_STORE if store_path is None else str(store_path),
        presence=loaded,
    )
    health = page_health(host, here, read, config)
    return BuiltPage(
        render_page(model, health),
        waiting_document(model, built=built),
        tray_document(model, health, built=built),
    )


def page_problem(
    exc: Exception, expected: tuple[type[Exception], ...] = _EXPECTED_ERRORS
) -> str:
    """The problem text for `exc`: its message, with its type unless it was `expected`.

    For the alert's writer, PageTargetError is an OSError, and LaunchdError comes from the
    alert row's launchd; `record`'s rebuild also expects `page`'s own refusals. Anything
    else is a defect, so its type is named to find it. Only the first line is kept,
    clipped to a status line, so the problem is one line in status and on the page, and
    its size cannot be what pushes the alert record past its bound. A staging file's random
    name is dropped first, so the same failure reads the same after every run.
    """
    if isinstance(exc, expected):
        problem = f"{PAGE_FAILED}: {exc}"
    else:
        problem = f"{PAGE_FAILED}: {type(exc).__name__}: {exc}"
    # Never empty, since it opens with PAGE_FAILED, so it has a first line.
    return clip(steady_error(problem.splitlines()[0]), STATUS_CAP)


def alert_page_writer(
    host: Host,
    here: Path,
    state: Path,
    archive: Sequence[str],
    config: SieveConfig,
    store_path: Path,
) -> PageWriter:
    """A writer that builds the default page and its waiting list in `state` per run.

    The record it is handed is the one the run is about to write, so health reads it as
    read. `store_path` is the store the run reads, absolute, which the record command
    names.
    """

    def write(result: Sweep, store: Store, record: AlertRecord) -> str:
        page = default_page(state)
        try:
            check_default(page)
            check_waiting_target(waiting_path(page))
            check_tray_target(tray_path(page))
            state.mkdir(parents=True, exist_ok=True, mode=STATE_DIR_MODE)
            read = RecordRead(record, READ_OK)
            built = build_page(
                result,
                store,
                read,
                host=host,
                here=here,
                archive=archive,
                config=config,
                store_path=store_path,
            )
            write_page(page, built.page)
            write_waiting(waiting_path(page), built.waiting)
            write_tray(tray_path(page), built.tray, recheck=True)
        # Every error stops here, not only the expected ones: one escaping after the
        # notification would leave the record unwritten, so every later run would show
        # the same notification again, while as a problem it still shows in status.
        except Exception as exc:
            return page_problem(exc)
        return ""

    return write

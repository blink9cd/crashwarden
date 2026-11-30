"""One alert run: take the lock, check the inputs, sweep, decide, notify, record.

The run holds `run_lock` on the state folder's `alert.lock` for its whole length; a run
that finds it held returns at once without touching the record, and the next trigger runs
again. The store must exist as a file, because `load_store` reads
a missing file as an empty store, which would make every signature new. A store, archive
or bucket rules file that cannot be used announces nothing: the record keeps why, for
`--mode status`, and one notification says alerting is not working, at most once a day. A
notification that is not shown leaves the record's announced sets as they were, so the
next run tries again. A failed run on a missing or refused record sets the record's
`reset_pending`, so the run that finally notifies still says the record was reset. A run whose record would grow past
the size its reader accepts announces nothing and records that as its problem. A run that
sweeps and can record writes the sweep page through its page writer, if it has one, after
any notification and before the record; a page that cannot be written becomes the record's
problem when the run has none of its own and the record still fits with it, and sends no
failure notification. A run that cannot record (a held lock, a store or archive problem, a
full record, refused rules) leaves the page as it was.

Two texts per problem: `detail`, which may name a path and goes only to the record, stderr
and status; and `reason`, a fixed phrase that is all the notification carries.

The shared libraries must already be importable: the caller installs them through
`cs_libs.install` first.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path

import cs_alert
import cs_alert_record
import cs_buckets
import cs_notify
import cs_store
import cs_sweep
import run_lock
from cs_alert_record import RecordRead
from cs_buckets import Rules
from cs_page_build import PageWriter

Notify = Callable[[str, str], bool]
REASON_STORE_MISSING = "the store is missing"
REASON_STORE_INVALID = "the store cannot be read"
REASON_ARCHIVE_MISSING = "the archive is missing"
REASON_RULES_INVALID = "the bucket rules cannot be read"
REASON_RECORD_FULL = "the alert record is full"
NOTIFY_FAILED = "the last notification could not be shown; the next run tries again"


@dataclass(frozen=True)
class Problem:
    """Why a run cannot alert: `detail` for the record, `reason` for the notification."""

    detail: str
    reason: str


@dataclass(frozen=True)
class AlertRequest:
    """What one run reads: the archive (None when crashkeep names none), store and state.

    `buckets` names the bucket rules file the sweep tags signatures with; None means no
    rules. It is read inside the run, so a refused file is the run's recorded problem.
    """

    archive: tuple[Path, ...] | None
    store: Path
    state: Path
    window: timedelta
    buckets: Path | None = None


@dataclass(frozen=True)
class AlertOutcome:
    """What a run did: stepped aside, announced, or found a problem."""

    busy: bool = False
    findings: tuple[cs_notify.Finding, ...] = ()
    message: str = ""
    problem: str = ""


def _store(path: Path) -> cs_store.Store | Problem:
    """The store at `path`, or why it cannot be used."""
    if not path.is_file():
        return Problem(f"the store {path} is missing", REASON_STORE_MISSING)
    try:
        return cs_store.load_store(path)
    except cs_store.StoreError as exc:
        return Problem(f"the store {path} cannot be used: {exc}", REASON_STORE_INVALID)


def _archive(archive: tuple[Path, ...] | None) -> tuple[Path, ...] | Problem:
    """The archive's paths, or why there is no archive to sweep."""
    if archive is None:
        return Problem("crashkeep's config names no archive", REASON_ARCHIVE_MISSING)
    missing = [path for path in archive if not path.exists()]
    if missing:
        return Problem(f"the archive {missing[0]} is missing", REASON_ARCHIVE_MISSING)
    return archive


def _rules(path: Path | None) -> Rules | Problem:
    """The bucket rules at `path` (none for None, or for no file there), or why not."""
    try:
        return cs_buckets.load_buckets(path)
    except cs_buckets.BucketsError as exc:
        return Problem(
            f"the bucket rules {path} cannot be used: {exc}", REASON_RULES_INVALID
        )


def _pending(read: RecordRead) -> bool:
    """True while no notification has yet said that this record was reset."""
    return read.fresh or read.record.reset_pending


def _fail(
    state: Path,
    read: RecordRead,
    problem: Problem,
    *,
    now: Callable[[], datetime],
    notify: Notify,
) -> AlertOutcome:
    """Record why alerting cannot work, notifying about it at most once a day."""
    record = read.record
    moment = now()
    today = moment.date().isoformat()
    notified = record.failure_notified
    if notified != today and notify(
        cs_notify.TITLE, cs_notify.failure_message(problem.reason)
    ):
        notified = today
    cs_alert_record.write_alert_record(
        state,
        replace(
            record,
            finished=moment.isoformat(timespec="seconds"),
            problem=problem.detail,
            failure_notified=notified,
            reset_pending=_pending(read),
        ),
    )
    return AlertOutcome(problem=problem.detail)


def _settle(
    request: AlertRequest,
    result: cs_sweep.Sweep,
    store: cs_store.Store,
    chosen: cs_alert_record.AlertRecord,
    page: PageWriter | None,
) -> str:
    """Write the page for `chosen`, then the record once; the run's problem.

    The page is written after the notification, so its failure can never cost one. Its
    problem becomes the record's only when the run found none of its own, and only when
    the record still fits with it: `chosen` was checked to fit without it, and a record
    that could not be written would cost what the run announced. Either way the page
    problem is still the run's, so `alert` reports it.
    """
    problem = "" if page is None else page(result, store, chosen)
    if not problem or chosen.problem:
        cs_alert_record.write_alert_record(request.state, chosen)
        return chosen.problem
    noted = replace(chosen, problem=problem)
    fitting = noted if cs_alert_record.fits(noted) else chosen
    cs_alert_record.write_alert_record(request.state, fitting)
    return problem


def _announce(
    request: AlertRequest,
    paths: Sequence[Path],
    store: cs_store.Store,
    read: RecordRead,
    rules: Rules,
    *,
    now: Callable[[], datetime],
    notify: Notify,
    page: PageWriter | None,
) -> AlertOutcome:
    """Sweep, decide, notify once for every finding, write the page, record what was shown."""
    result = cs_sweep.sweep(paths, since=None, window=request.window, rules=rules)
    decision = cs_alert.decide(result, store, read.record)
    finished = now().isoformat(timespec="seconds")
    # Whatever was pending is now either announced or, with no findings, nothing to say.
    done = replace(decision.record, finished=finished, problem="", reset_pending=False)
    if not cs_alert_record.fits(done):
        # Checked before notifying: findings shown but not recorded would be shown again
        # on every run.
        full = Problem(
            f"the alert record would pass its {cs_alert_record.MAX_RECORD_BYTES}-byte "
            "bound, so nothing new is announced",
            REASON_RECORD_FULL,
        )
        return _fail(request.state, read, full, now=now, notify=notify)
    if not decision.findings:
        problem = _settle(request, result, store, done, page)
        return AlertOutcome(problem=problem)
    message = cs_notify.alert_message(decision.findings, fresh=_pending(read))
    if notify(cs_notify.TITLE, message):
        chosen = done
    else:
        # Not shown: keep the record as it was read, so the next run announces these again.
        chosen = replace(
            read.record,
            finished=finished,
            problem=NOTIFY_FAILED,
            reset_pending=_pending(read),
        )
    problem = _settle(request, result, store, chosen, page)
    return AlertOutcome(findings=decision.findings, message=message, problem=problem)


def run_alert(
    request: AlertRequest,
    *,
    now: Callable[[], datetime],
    notify: Notify,
    page: PageWriter | None = None,
) -> AlertOutcome:
    """Run once under the lock; `busy` when another run holds it.

    `page`, when given, writes the sweep page after any notification; a run that fails
    before its sweep writes none.

    :raises OSError: the state folder or an existing record cannot be read or written.
    """
    lock = run_lock.acquire(request.state / cs_alert_record.LOCK_NAME, private=True)
    if lock is None:
        return AlertOutcome(busy=True)
    with lock:
        read = cs_alert_record.read_alert_record(request.state)
        # The store this run reads, kept so the session line can find it later.
        read = replace(read, record=replace(read.record, store=str(request.store)))
        store = _store(request.store)
        if isinstance(store, Problem):
            return _fail(request.state, read, store, now=now, notify=notify)
        paths = _archive(request.archive)
        if isinstance(paths, Problem):
            return _fail(request.state, read, paths, now=now, notify=notify)
        rules = _rules(request.buckets)
        if isinstance(rules, Problem):
            return _fail(request.state, read, rules, now=now, notify=notify)
        return _announce(
            request, paths, store, read, rules, now=now, notify=notify, page=page
        )

"""Tests for cs_alert_run: one alert run's lock, input checks, notification and record.

Reports, stores and state are invented in temporary folders; the notifier is a fake.
"""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest import mock

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_alert  # noqa: E402 - needs the library path installed above
import cs_alert_record  # noqa: E402 - as above
import cs_alert_run  # noqa: E402 - as above
import cs_notify  # noqa: E402 - as above
import cs_page_build  # noqa: E402 - as above
import cs_store  # noqa: E402 - as above
import cs_sweep  # noqa: E402 - as above
import run_lock  # noqa: E402 - as above
from _cs_alert_fixtures import (  # noqa: E402 - as above
    FakeNotifier,
    entry,
    signature_ids,
    sweep_folder,
    write_burst,
    write_store,
)

NOW = datetime(2021, 3, 6, 7, 8, 9, tzinfo=timezone.utc)


class RunAlertTest(unittest.TestCase):
    """run_alert against a temporary archive, store and state folder."""

    def setUp(self) -> None:
        """Invent the burst layout, an empty store and a state folder path."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.reports = self.root / "reports"
        write_burst(self.reports)
        self.store = self.root / "signatures.toml"
        write_store(self.store)
        self.state = self.root / "state"
        self.notifier = FakeNotifier()
        self.now = NOW

    def run_alert(
        self, archive: tuple[Path, ...] | None = None
    ) -> cs_alert_run.AlertOutcome:
        """One run over `archive` (the invented reports by default)."""
        request = cs_alert_run.AlertRequest(
            archive=(self.reports,) if archive is None else archive,
            store=self.store,
            state=self.state,
            window=timedelta(minutes=10),
        )
        return cs_alert_run.run_alert(
            request, now=lambda: self.now, notify=self.notifier
        )

    def record(self) -> cs_alert_record.RecordRead:
        """The record as the next run would read it."""
        return cs_alert_record.read_alert_record(self.state)

    def test_a_first_run_announces_once_and_a_second_is_quiet(self) -> None:
        first = self.run_alert()
        self.assertEqual(len(first.findings), 3)
        self.assertEqual(len(self.notifier.shown), 1)
        title, message = self.notifier.shown[0]
        self.assertEqual(title, cs_notify.TITLE)
        self.assertTrue(message.startswith(cs_notify.FRESH_NOTE))
        second = self.run_alert()
        self.assertEqual((second.findings, second.message), ((), ""))
        self.assertEqual(len(self.notifier.shown), 1)

    def test_the_record_names_the_store_and_the_finish_time(self) -> None:
        self.run_alert()
        read = self.record()
        self.assertEqual(read.record.store, str(self.store))
        self.assertEqual(read.record.finished, "2021-03-06T07:08:09+00:00")
        self.assertEqual(read.record.problem, "")

    def test_no_notification_names_a_path(self) -> None:
        self.run_alert()
        for _, message in self.notifier.shown:
            self.assertNotIn(str(self.root), message)
            self.assertNotIn("/", message)

    def test_a_failed_notification_leaves_the_findings_for_the_next_run(self) -> None:
        self.notifier.ok = False
        failed = self.run_alert()
        self.assertEqual(failed.problem, cs_alert_run.NOTIFY_FAILED)
        read = self.record()
        self.assertEqual(read.record.signatures, frozenset())
        self.assertEqual(read.record.problem, cs_alert_run.NOTIFY_FAILED)
        self.notifier.ok = True
        retried = self.run_alert()
        self.assertEqual(len(retried.findings), 3)
        self.assertEqual(self.record().record.problem, "")

    def test_a_fresh_record_still_says_so_after_a_failed_notification(self) -> None:
        self.notifier.ok = False
        self.run_alert()
        self.run_alert()
        self.assertTrue(self.record().record.reset_pending)
        self.notifier.ok = True
        retried = self.run_alert()
        self.assertTrue(retried.message.startswith(cs_notify.FRESH_NOTE))
        self.assertFalse(self.record().record.reset_pending)
        self.run_alert()
        self.assertEqual(len(self.notifier.shown), 3)

    def test_a_fresh_record_still_says_so_after_a_missing_store(self) -> None:
        self.store.unlink()
        self.run_alert()
        self.assertTrue(self.record().record.reset_pending)
        write_store(self.store)
        announced = self.run_alert()
        self.assertTrue(announced.message.startswith(cs_notify.FRESH_NOTE))
        self.assertFalse(self.record().record.reset_pending)
        self.run_alert()
        self.assertEqual(len(self.notifier.shown), 2)

    def test_a_failure_on_a_usable_record_sets_no_reset(self) -> None:
        self.run_alert()
        self.store.unlink()
        self.run_alert()
        self.assertFalse(self.record().record.reset_pending)

    def test_a_quiet_run_clears_a_pending_reset(self) -> None:
        self.store.unlink()
        self.run_alert()
        write_store(self.store)
        self.run_alert((self.root / "state",))
        self.assertFalse(self.record().record.reset_pending)

    def test_a_missing_store_announces_nothing_and_notifies_once_a_day(self) -> None:
        self.store.unlink()
        outcome = self.run_alert()
        self.assertIn(str(self.store), outcome.problem)
        self.assertEqual(
            self.notifier.shown,
            [
                (
                    cs_notify.TITLE,
                    cs_notify.failure_message(cs_alert_run.REASON_STORE_MISSING),
                )
            ],
        )
        self.run_alert()
        self.assertEqual(len(self.notifier.shown), 1)
        self.now = NOW + timedelta(days=1)
        self.run_alert()
        self.assertEqual(len(self.notifier.shown), 2)
        self.assertEqual(self.record().record.failure_notified, "2021-03-07")

    def test_a_failure_notification_not_shown_is_tried_again_the_same_day(
        self,
    ) -> None:
        self.store.unlink()
        self.notifier.ok = False
        self.run_alert()
        self.assertEqual(self.record().record.failure_notified, "")
        self.run_alert()
        self.assertEqual(len(self.notifier.shown), 2)

    def test_a_record_that_would_outgrow_its_read_bound_announces_nothing(
        self,
    ) -> None:
        # Enough announced IDs to pass the bound: written, the record could not be read
        # back, and every later run would start fresh and announce everything again.
        real = cs_alert.decide
        many = frozenset(f"{n:012x}" for n in range(80_000))

        def decide(*args: Any, **kwargs: Any) -> cs_alert.Decision:
            decision = real(*args, **kwargs)
            grown = replace(decision.record, signatures=many)
            return replace(decision, record=grown)

        with mock.patch.object(cs_alert, "decide", decide):
            outcome = self.run_alert()
        self.assertIn("alert record", outcome.problem)
        self.assertEqual(
            self.notifier.shown,
            [
                (
                    cs_notify.TITLE,
                    cs_notify.failure_message(cs_alert_run.REASON_RECORD_FULL),
                )
            ],
        )
        read = self.record()
        self.assertEqual(read.state, cs_alert_record.READ_OK)
        self.assertEqual(read.record.signatures, frozenset())
        self.assertEqual(read.record.problem, outcome.problem)

    def test_an_invalid_store_names_the_store(self) -> None:
        self.store.write_text("[[entry]\n", encoding="utf-8", newline="\n")
        outcome = self.run_alert()
        self.assertIn("cannot be used", outcome.problem)
        self.assertIn(cs_alert_run.REASON_STORE_INVALID, self.notifier.shown[0][1])

    def test_a_store_nested_too_deeply_is_recorded_as_a_problem(self) -> None:
        deep = "entry = " + "[" * 5000 + "]" * 5000
        self.store.write_text(deep, encoding="utf-8", newline="\n")
        outcome = self.run_alert()
        self.assertIn("nested too deeply", outcome.problem)
        self.assertIn("nested too deeply", self.record().record.problem)

    def test_a_missing_archive_names_the_archive(self) -> None:
        outcome = self.run_alert((self.root / "gone",))
        self.assertIn(str(self.root / "gone"), outcome.problem)
        self.assertIn(cs_alert_run.REASON_ARCHIVE_MISSING, self.notifier.shown[0][1])

    def test_no_archive_configured_is_a_problem(self) -> None:
        request = cs_alert_run.AlertRequest(
            archive=None,
            store=self.store,
            state=self.state,
            window=timedelta(minutes=10),
        )
        outcome = cs_alert_run.run_alert(request, now=lambda: NOW, notify=self.notifier)
        self.assertEqual(outcome.problem, "crashkeep's config names no archive")

    def test_a_held_lock_returns_at_once_and_touches_nothing(self) -> None:
        lock = run_lock.acquire(
            self.state / cs_alert_record.LOCK_NAME, private=cs_alert_record.PRIVATE_LOCK
        )
        assert lock is not None
        with lock:
            outcome = self.run_alert()
        self.assertTrue(outcome.busy)
        self.assertEqual(self.notifier.shown, [])
        self.assertFalse((self.state / cs_alert_record.RECORD_NAME).exists())

    def test_a_corrupt_record_is_said_in_the_notification(self) -> None:
        self.run_alert()
        (self.state / cs_alert_record.RECORD_NAME).write_bytes(b"garbage")
        self.run_alert()
        self.assertEqual(len(self.notifier.shown), 2)
        self.assertTrue(self.notifier.shown[1][1].startswith(cs_notify.FRESH_NOTE))

    def test_a_signature_recorded_in_the_store_leaves_the_record(self) -> None:
        self.run_alert()
        first = signature_ids(sweep_folder(self.reports))[0]
        write_store(self.store, entry("known", "ours", [first]))
        self.run_alert()
        self.assertNotIn(first, self.record().record.signatures)


class FakePage:
    """A page writer that records each call and answers `problem` ("" means written).

    It also records how many notifications `notifier` had shown at each call, which pins
    the page to after the notification.
    """

    def __init__(self, notifier: FakeNotifier, problem: str = "") -> None:
        """Answer `problem` to every call, watching `notifier`."""
        self.notifier = notifier
        self.problem = problem
        self.calls: list[
            tuple[cs_sweep.Sweep, cs_store.Store, cs_alert_record.AlertRecord]
        ] = []
        self.shown_at_call: list[int] = []

    def __call__(
        self,
        result: cs_sweep.Sweep,
        store: cs_store.Store,
        record: cs_alert_record.AlertRecord,
    ) -> str:
        """Record the call and answer."""
        self.calls.append((result, store, record))
        self.shown_at_call.append(len(self.notifier.shown))
        return self.problem


_PAGE_PROBLEM = f"{cs_page_build.PAGE_FAILED}: an invented refusal"
#: The digits in one signature ID.
_SIGNATURE_DIGITS = 12


class RunAlertPageTest(unittest.TestCase):
    """run_alert with a page writer: one call per sweep, after the notification."""

    def setUp(self) -> None:
        """Invent the burst layout, an empty store and a state folder path."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.reports = self.root / "reports"
        write_burst(self.reports)
        self.store = self.root / "signatures.toml"
        write_store(self.store)
        self.state = self.root / "state"
        self.notifier = FakeNotifier()
        self.now = NOW

    def record(self) -> cs_alert_record.RecordRead:
        """The record as the next run would read it."""
        return cs_alert_record.read_alert_record(self.state)

    def run_with(
        self, page: FakePage, archive: Path | None = None
    ) -> cs_alert_run.AlertOutcome:
        """One run over `archive` (the invented reports by default), writing through `page`."""
        request = cs_alert_run.AlertRequest(
            archive=(self.reports if archive is None else archive,),
            store=self.store,
            state=self.state,
            window=timedelta(minutes=10),
        )
        return cs_alert_run.run_alert(
            request, now=lambda: self.now, notify=self.notifier, page=page
        )

    def assert_one_call(self, page: FakePage, folder: Path) -> None:
        """`page` was called once, with the sweep of `folder`, the store and the record."""
        self.assertEqual(len(page.calls), 1)
        result, store, record = page.calls[0]
        swept = cs_sweep.sweep([folder], since=None, window=timedelta(minutes=10))
        self.assertEqual(result, swept)
        self.assertEqual(store, cs_store.load_store(self.store))
        on_disk = self.record().record
        self.assertEqual(record, replace(on_disk, problem=record.problem))

    def test_a_quiet_run_writes_the_page_with_its_record(self) -> None:
        empty = self.root / "empty"
        empty.mkdir()
        page = FakePage(self.notifier)
        outcome = self.run_with(page, empty)
        self.assertEqual(outcome, cs_alert_run.AlertOutcome())
        self.assert_one_call(page, empty)
        self.assertEqual(page.calls[0][2], self.record().record)

    def test_a_quiet_run_records_a_page_problem(self) -> None:
        empty = self.root / "empty"
        empty.mkdir()
        page = FakePage(self.notifier, _PAGE_PROBLEM)
        outcome = self.run_with(page, empty)
        self.assertEqual(outcome.problem, _PAGE_PROBLEM)
        self.assert_one_call(page, empty)
        self.assertEqual(page.calls[0][2].problem, "")
        self.assertEqual(self.record().record.problem, _PAGE_PROBLEM)
        self.assertEqual(self.notifier.shown, [])

    def test_a_notified_run_writes_the_page_with_its_record(self) -> None:
        page = FakePage(self.notifier)
        outcome = self.run_with(page)
        self.assertEqual((len(outcome.findings), outcome.problem), (3, ""))
        self.assert_one_call(page, self.reports)
        self.assertEqual(page.calls[0][2], self.record().record)
        self.assertEqual(len(page.calls[0][2].signatures), 2)

    def test_a_page_problem_never_costs_the_notification(self) -> None:
        page = FakePage(self.notifier, _PAGE_PROBLEM)
        outcome = self.run_with(page)
        self.assertEqual(page.shown_at_call, [1])
        self.assertEqual(len(self.notifier.shown), 1)
        self.assertEqual(len(outcome.findings), 3)
        self.assertEqual(outcome.problem, _PAGE_PROBLEM)
        self.assert_one_call(page, self.reports)
        read = self.record().record
        self.assertEqual(read.problem, _PAGE_PROBLEM)
        # Announced, so the next run does not announce these again.
        self.assertEqual(len(read.signatures), 2)
        self.run_with(FakePage(self.notifier))
        self.assertEqual(len(self.notifier.shown), 1)

    def test_a_failed_notification_writes_the_page_with_its_record(self) -> None:
        self.notifier.ok = False
        page = FakePage(self.notifier)
        outcome = self.run_with(page)
        self.assertEqual(outcome.problem, cs_alert_run.NOTIFY_FAILED)
        self.assert_one_call(page, self.reports)
        self.assertEqual(page.calls[0][2], self.record().record)

    def test_a_failed_notification_keeps_its_own_problem(self) -> None:
        self.notifier.ok = False
        page = FakePage(self.notifier, _PAGE_PROBLEM)
        outcome = self.run_with(page)
        self.assertEqual(outcome.problem, cs_alert_run.NOTIFY_FAILED)
        self.assert_one_call(page, self.reports)
        self.assertEqual(self.record().record.problem, cs_alert_run.NOTIFY_FAILED)
        # A page problem sends no failure notification: only the one attempt was made.
        self.assertEqual(len(self.notifier.shown), 1)

    def test_the_reason_prefix_is_owned_by_the_page_writer(self) -> None:
        self.assertEqual(cs_page_build.PAGE_FAILED, "page not written")
        self.assertFalse(hasattr(cs_alert_run, "PAGE_FAILED"))

    def test_a_page_problem_never_costs_a_nearly_full_record(self) -> None:
        empty = self.root / "empty"
        empty.mkdir()
        real = cs_alert.decide

        def decide(*args: Any, **kwargs: Any) -> cs_alert.Decision:
            decision = real(*args, **kwargs)
            return replace(decision, record=_nearly_full(decision.record, self.now))

        page = FakePage(self.notifier, _PAGE_PROBLEM)
        with mock.patch.object(cs_alert, "decide", decide):
            outcome = self.run_with(page, empty)
        read = self.record()
        self.assertEqual(read.state, cs_alert_record.READ_OK)
        # Written without the page problem, which would have pushed it past its bound.
        self.assertEqual(read.record.problem, "")
        self.assertGreater(len(read.record.signatures), 0)
        # The run still reports the page problem, so `alert` says it and exits 1.
        self.assertEqual(outcome.problem, _PAGE_PROBLEM)

    def test_a_missing_store_writes_no_page(self) -> None:
        self.store.unlink()
        page = FakePage(self.notifier)
        outcome = self.run_with(page)
        self.assertIn(str(self.store), outcome.problem)
        self.assertEqual(page.calls, [])

    def test_a_missing_archive_writes_no_page(self) -> None:
        page = FakePage(self.notifier)
        outcome = self.run_with(page, self.root / "gone")
        self.assertIn(str(self.root / "gone"), outcome.problem)
        self.assertEqual(page.calls, [])

    def test_a_record_too_big_writes_no_page(self) -> None:
        real = cs_alert.decide
        many = frozenset(f"{n:012x}" for n in range(80_000))

        def decide(*args: Any, **kwargs: Any) -> cs_alert.Decision:
            decision = real(*args, **kwargs)
            return replace(decision, record=replace(decision.record, signatures=many))

        page = FakePage(self.notifier)
        with mock.patch.object(cs_alert, "decide", decide):
            self.run_with(page)
        self.assertEqual(page.calls, [])


def _nearly_full(
    record: cs_alert_record.AlertRecord, now: datetime
) -> cs_alert_record.AlertRecord:
    """*record* padded with signatures until it fits, but not with a page problem too.

    The run sets the finish time and clears the problem after deciding, so the search
    measures the record as the run will write it.
    """
    finished = now.isoformat(timespec="seconds")

    def padded(count: int) -> cs_alert_record.AlertRecord:
        extra = frozenset(f"{n:012x}" for n in range(count))
        return replace(record, signatures=record.signatures | extra)

    def fits(count: int) -> bool:
        written = replace(
            padded(count), finished=finished, problem="", reset_pending=False
        )
        return cs_alert_record.fits(written)

    # Each signature takes at least its twelve digits, so this many cannot fit.
    low, high = 0, cs_alert_record.MAX_RECORD_BYTES // _SIGNATURE_DIGITS
    while low < high:
        middle = (low + high + 1) // 2
        low, high = (middle, high) if fits(middle) else (low, middle - 1)
    full = replace(
        padded(low), finished=finished, problem=_PAGE_PROBLEM, reset_pending=False
    )
    if cs_alert_record.fits(full):
        raise AssertionError("the padded record must not fit with the page problem")
    return padded(low)


if __name__ == "__main__":
    unittest.main()

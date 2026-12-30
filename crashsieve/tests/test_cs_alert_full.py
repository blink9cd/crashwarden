"""A full alert record still announces: bounded, counted, and never the same ones hourly.

The record's bound is patched small, so a few hundred invented signatures fill it; the
arithmetic is the same at the real bound, which one test uses. The notifier is a fake.
"""

from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_alert_record  # noqa: E402 - needs the library path installed above
import cs_alert_run  # noqa: E402 - as above
import cs_notify  # noqa: E402 - as above
import cs_sweep  # noqa: E402 - as above
from _cs_alert_fixtures import FakeNotifier, entry, write_store  # noqa: E402 - as above
from _cs_dump_fixtures import windows_dump  # noqa: E402 - as above
from cs_alert_record import AlertRecord, LeadMark  # noqa: E402 - as above
from cs_buckets import WILD  # noqa: E402 - as above
from cs_dump_row import row_from_dump  # noqa: E402 - as above
from cs_group import Burst, signature_id  # noqa: E402 - as above
from cs_minidump import parse_minidump  # noqa: E402 - as above
from cs_row import Row  # noqa: E402 - as above

NOW = datetime(2021, 3, 6, 7, 8, 9, tzinfo=timezone.utc)
_BOUND = 4000
_BASE = row_from_dump("x.dmp", parse_minidump(windows_dump()))


def _row(number: int) -> Row:
    """An invented dump row with its own signature."""
    return replace(
        _BASE, file=f"{number}.dmp", process="lab.exe", frames=(f"m:+0x{number:x}",)
    )


class FullRecordTest(unittest.TestCase):
    """run_alert over an invented sweep, with the record's bound patched small."""

    def setUp(self) -> None:
        """An empty archive and store, a fake notifier, and nothing swept yet."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.archive = self.root / "archive"
        self.archive.mkdir()
        self.store = self.root / "signatures.toml"
        write_store(self.store)
        self.state = self.root / "state"
        self.notifier = FakeNotifier()
        self.now = NOW
        self.rows: list[Row] = []
        self.bursts: list[Burst] = []
        self.bound(_BOUND)

    def bound(self, size: int) -> None:
        """Set the record's bound for the rest of the test."""
        patch = mock.patch.object(cs_alert_record, "MAX_RECORD_BYTES", size)
        patch.start()
        self.addCleanup(patch.stop)

    def run_alert(self, *numbers: range) -> cs_alert_run.AlertOutcome:
        """One run over the invented rows `numbers` name, in order."""
        if numbers:
            self.rows = [_row(n) for group in numbers for n in group]
        buckets = {signature_id(row): WILD for row in self.rows}
        swept = cs_sweep.Sweep(
            tuple(self.rows), (), tuple(self.bursts), (), buckets, ()
        )
        request = cs_alert_run.AlertRequest(
            archive=(self.archive,),
            store=self.store,
            state=self.state,
            window=timedelta(minutes=10),
        )
        with mock.patch.object(cs_sweep, "sweep", return_value=swept):
            outcome = cs_alert_run.run_alert(
                request, now=lambda: self.now, notify=self.notifier
            )
        path = self.state / cs_alert_record.RECORD_NAME
        self.assertLessEqual(path.stat().st_size, cs_alert_record.MAX_RECORD_BYTES)
        self.assertEqual(
            cs_alert_record.read_alert_record(self.state).state, cs_alert_record.READ_OK
        )
        return outcome

    def record(self) -> AlertRecord:
        """The record as the next run would read it."""
        return cs_alert_record.read_alert_record(self.state).record

    def test_a_full_record_still_announces_and_says_what_to_do(self) -> None:
        outcome = self.run_alert(range(300))
        ((_, message),) = self.notifier.shown
        self.assertTrue(message.startswith(cs_notify.FULL_NOTE))
        self.assertIn("; and 297 more. Look: ", message)
        self.assertLessEqual(len(message), cs_notify.MESSAGE_LIMIT)
        self.assertIn("the alert record is full", outcome.problem)
        self.assertEqual(self.record().problem, outcome.problem)
        self.assertIn("delete", outcome.problem)

    def test_the_same_ones_are_quiet_until_the_next_day(self) -> None:
        self.run_alert(range(1000))
        held = len(self.record().signatures)
        self.assertGreater(held, 0)
        self.assertLess(held, 1000)
        for hours in (1, 2):
            self.now = NOW + timedelta(hours=hours)
            outcome = self.run_alert()
            self.assertEqual((outcome.findings, outcome.message), ((), ""))
            self.assertIn("the alert record is full", outcome.problem)
        self.assertEqual(len(self.notifier.shown), 1)
        self.now = NOW + timedelta(days=1)
        # Only those the record could not hold come round again.
        self.assertEqual(len(self.run_alert().findings), 1000 - held)

    def test_a_new_signature_the_same_day_is_never_hidden(self) -> None:
        for present in (300, 1000):
            with self.subTest(present=present):
                self.run_alert(range(present))
                before = len(self.notifier.shown)
                outcome = self.run_alert(range(present + 1))
                self.assertEqual(len(self.notifier.shown), before + 1)
                new = signature_id(_row(present))
                self.assertIn(new, {finding.key for finding in outcome.findings})
                self.assertEqual(self.run_alert().findings, ())

    def test_while_the_ids_still_fit_packed_only_the_new_one_is_announced(self) -> None:
        self.run_alert(range(300))
        self.assertFalse(cs_alert_record.fits(self.record()))
        outcome = self.run_alert(range(301))
        self.assertEqual([f.key for f in outcome.findings], [signature_id(_row(300))])
        self.assertTrue(self.notifier.shown[1][1].startswith(cs_notify.FULL_NOTE))

    def test_signatures_whose_dumps_are_gone_make_room_first(self) -> None:
        self.run_alert(range(100))
        self.assertTrue(cs_alert_record.fits(self.record()))
        outcome = self.run_alert(range(100, 220))
        self.assertEqual((len(outcome.findings), outcome.problem), (120, ""))
        kept = {signature_id(_row(n)) for n in range(100, 220)}
        self.assertEqual(self.record().signatures, kept)
        self.assertNotIn(cs_notify.FULL_NOTE, self.notifier.shown[1][1])

    def test_a_gone_signature_is_kept_while_there_is_room(self) -> None:
        self.run_alert(range(10))
        self.run_alert(range(10, 20))
        self.assertEqual(len(self.record().signatures), 20)

    def test_a_judged_signature_makes_room(self) -> None:
        self.run_alert(range(300))
        known = [signature_id(_row(n)) for n in range(250)]
        write_store(self.store, entry("known", "ours", known))
        outcome = self.run_alert()
        self.assertEqual((outcome.problem, outcome.findings), ("", ()))
        self.assertEqual(len(self.record().signatures), 50)

    def test_bursts_are_held_and_gone_ones_dropped_too(self) -> None:
        def burst(number: int) -> Burst:
            signatures = (signature_id(_row(0)), signature_id(_row(1)))
            return Burst(f"{number:012x}", "lab", "b", "", "", (), signatures)

        self.bursts = [burst(n) for n in range(300)]
        self.assertEqual(len(self.run_alert(range(2)).findings), 302)
        self.assertEqual(len(self.record().bursts), 300)
        self.assertEqual(self.run_alert().findings, ())
        self.bursts = [burst(7)]
        self.assertEqual(self.run_alert().problem, "")
        self.assertEqual(self.record().bursts, {f"{7:012x}"})

    def test_a_notification_not_shown_is_tried_again(self) -> None:
        self.notifier.ok = False
        failed = self.run_alert(range(1000))
        self.assertEqual(failed.problem, cs_alert_run.NOTIFY_FAILED)
        self.assertEqual(self.record().signatures, frozenset())
        self.notifier.ok = True
        self.assertEqual(len(self.run_alert().findings), 1000)

    def test_an_open_lead_still_grows_beside_ones_already_announced(self) -> None:
        lead = signature_id(_row(0))
        write_store(self.store, entry("lead", "open-lead", [lead]))
        self.run_alert(range(1000))
        self.rows.append(replace(_row(0), file="again.dmp"))
        outcome = self.run_alert()
        self.assertEqual([f.key for f in outcome.findings], [lead])

    def test_a_store_too_big_for_any_record_is_a_failure(self) -> None:
        # Open leads come from the user's own store, never a dump, and are not dropped.
        self.run_alert(range(10))
        leads = {f"{n:012x}": 1 for n in range(200)}
        marks = {key: LeadMark(1, key) for key in leads}
        real = cs_alert_run.cs_alert.decide

        def decide(*args: object, **kwargs: object) -> object:
            decision = real(*args, **kwargs)  # type: ignore[arg-type]
            grown = replace(decision.record, leads=leads, lead_marks=marks)
            return replace(decision, record=grown)

        with mock.patch.object(cs_alert_run.cs_alert, "decide", decide):
            outcome = self.run_alert(range(11))
        self.assertIn("open leads", outcome.problem)
        self.assertEqual(
            self.notifier.shown[-1][1],
            cs_notify.failure_message(cs_alert_run.REASON_RECORD_FULL),
        )

    def test_the_reviews_flood_at_the_real_bound(self) -> None:
        self.bound(1024 * 1024)
        self.run_alert(range(55_000))
        outcome = self.run_alert(range(55_001))
        self.assertEqual(
            [f.key for f in outcome.findings], [signature_id(_row(55_000))]
        )
        self.assertTrue(self.notifier.shown[1][1].startswith(cs_notify.FULL_NOTE))


if __name__ == "__main__":
    unittest.main()

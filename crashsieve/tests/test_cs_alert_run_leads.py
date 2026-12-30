"""Tests for cs_alert_run with a sourcewarden leads file: a match is named, a refusal recorded.

Reports, stores, leads and state are invented in temporary folders; the notifier is a fake.
The invented burst's first signature has `sample_unref` among its top frames.
"""

from __future__ import annotations

import json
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
import cs_store  # noqa: E402 - as above
import cs_sweep  # noqa: E402 - as above
from _cs_alert_fixtures import (  # noqa: E402 - as above
    FakeNotifier,
    write_burst,
    write_store,
)
from cs_notify import NEW  # noqa: E402 - as above
from cs_page_build import PageWriter  # noqa: E402 - as above

NOW = datetime(2021, 3, 6, 7, 8, 9, tzinfo=timezone.utc)
LEAD_ID = "0123456789abcdef"
PHRASE = 'may match sourcewarden lead "sample_unref"'
PAGE_PROBLEM = "page not written: invented"
#: The burst's notification as crashsieve showed it before sourcewarden leads existed.
MESSAGE_BEFORE_LEADS = (
    "New alert record: everything new is listed once. "
    "new: samplecrash EXC_BAD_ACCESS (6af7910a9b63); "
    "new: samplecrash EXC_BAD_ACCESS (9b2f0baf9931); "
    "possible memory corruption in samplecrash, 2 signatures (bur\u2026. "
    "Look: crashsieve.py --mode sweep"
)


def leads_file(function: str = "sample_unref(int) const") -> str:
    """An invented leads file holding one lead in `function`."""
    lead = {"id": LEAD_ID, "function": function, "state": "believed"}
    return json.dumps(
        {"format": 2, "kind": "sourcewarden.leads", "generated": "", "leads": [lead]}
    )


class LeadsRunTest(unittest.TestCase):
    """run_alert with a `leads` path, over the invented burst."""

    def setUp(self) -> None:
        """Invent the burst, an empty store, a leads path and a state folder path."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.reports = self.root / "reports"
        write_burst(self.reports)
        self.store = self.root / "signatures.toml"
        write_store(self.store)
        self.leads = self.root / "leads.json"
        self.state = self.root / "state"
        self.notifier = FakeNotifier()
        self.page_problem = ""
        self.pages_written = 0

    def page(self) -> PageWriter:
        """A page writer that writes nothing and answers this test's page problem."""

        def write(
            result: cs_sweep.Sweep,
            store: cs_store.Store,
            record: cs_alert_record.AlertRecord,
        ) -> str:
            del result, store, record
            self.pages_written += 1
            return self.page_problem

        return write

    def run_alert(self, leads: Path | None) -> cs_alert_run.AlertOutcome:
        """One run over the invented reports, with `leads` as the leads file."""
        request = cs_alert_run.AlertRequest(
            archive=(self.reports,),
            store=self.store,
            state=self.state,
            window=timedelta(minutes=10),
            leads=leads,
        )
        return cs_alert_run.run_alert(
            request, now=lambda: NOW, notify=self.notifier, page=self.page()
        )

    def problem(self) -> str:
        """The problem the record keeps, as `--mode status` reads it."""
        return cs_alert_record.read_alert_record(self.state).record.problem

    def test_a_matching_new_signature_names_the_lead(self) -> None:
        self.leads.write_text(leads_file(), encoding="utf-8", newline="\n")
        outcome = self.run_alert(self.leads)
        self.assertEqual(outcome.problem, "")
        marked = [f for f in outcome.findings if f.sourcewarden_lead]
        self.assertEqual(
            [(f.kind, f.sourcewarden_lead) for f in marked], [(NEW, "sample_unref")]
        )
        ((_, message),) = self.notifier.shown
        self.assertIn(PHRASE, message)
        self.assertNotIn("confirm", message)

    def test_no_leads_file_is_the_message_as_before(self) -> None:
        before = self.run_alert(None)
        self.assertEqual(before.message, MESSAGE_BEFORE_LEADS)
        self.assertEqual(self.notifier.shown, [("crashsieve", MESSAGE_BEFORE_LEADS)])
        self.assertTrue(all(not f.sourcewarden_lead for f in before.findings))
        self.assertEqual((before.problem, before.also), ("", ()))

    def test_a_missing_leads_file_is_recorded_and_the_alert_still_runs(self) -> None:
        outcome = self.run_alert(self.leads)
        self.assertEqual(len(outcome.findings), 3)
        self.assertIn(f"the sourcewarden leads file {self.leads}", outcome.problem)
        self.assertEqual(self.problem(), outcome.problem)
        # One notification, the findings' own; never a failure notification.
        ((_, message),) = self.notifier.shown
        self.assertNotIn("Alerts are not working", message)

    def test_a_refused_leads_file_with_nothing_new_is_still_recorded(self) -> None:
        self.run_alert(None)
        self.leads.write_text("[]", encoding="utf-8", newline="\n")
        outcome = self.run_alert(self.leads)
        self.assertEqual(outcome.findings, ())
        self.assertIn("cannot be used", outcome.problem)
        self.assertEqual(self.problem(), outcome.problem)
        self.assertEqual(len(self.notifier.shown), 1)

    def test_a_fixed_leads_file_clears_the_problem(self) -> None:
        self.run_alert(self.leads)
        self.leads.write_text(leads_file(), encoding="utf-8", newline="\n")
        self.assertEqual(self.run_alert(self.leads).problem, "")
        self.assertEqual(self.problem(), "")

    def test_the_runs_own_problem_outranks_the_leads_problem(self) -> None:
        self.notifier.ok = False
        outcome = self.run_alert(self.leads)
        self.assertEqual(outcome.problem, cs_alert_run.NOTIFY_FAILED)
        self.assertEqual(self.problem(), cs_alert_run.NOTIFY_FAILED)

    def test_the_page_problem_outranks_the_leads_problem_and_both_are_reported(
        self,
    ) -> None:
        self.page_problem = PAGE_PROBLEM
        outcome = self.run_alert(self.leads)
        self.assertEqual(self.pages_written, 1)
        self.assertEqual(outcome.problem, PAGE_PROBLEM)
        self.assertEqual(len(outcome.also), 1)
        self.assertIn("the sourcewarden leads file", outcome.also[0])
        self.assertEqual(self.problem(), PAGE_PROBLEM)

    def test_with_nothing_new_both_problems_are_still_reported(self) -> None:
        self.run_alert(None)
        self.page_problem = PAGE_PROBLEM
        outcome = self.run_alert(self.leads)
        self.assertEqual(outcome.findings, ())
        self.assertEqual(outcome.problem, PAGE_PROBLEM)
        self.assertIn("is missing", outcome.also[0])
        self.assertEqual(self.problem(), PAGE_PROBLEM)

    def test_a_page_problem_that_would_not_fit_leaves_the_leads_problem(self) -> None:
        self.page_problem = PAGE_PROBLEM
        real_fits = cs_alert_record.fits

        def fits_without_the_page(record: cs_alert_record.AlertRecord) -> bool:
            return record.problem != PAGE_PROBLEM and real_fits(record)

        with mock.patch.object(cs_alert_record, "fits", fits_without_the_page):
            outcome = self.run_alert(self.leads)
        self.assertEqual(outcome.problem, PAGE_PROBLEM)
        self.assertIn("the sourcewarden leads file", self.problem())

    def test_the_runs_own_problem_outranks_both_and_both_are_reported(
        self,
    ) -> None:
        self.notifier.ok = False
        self.page_problem = PAGE_PROBLEM
        outcome = self.run_alert(self.leads)
        self.assertEqual(outcome.problem, cs_alert_run.NOTIFY_FAILED)
        self.assertEqual(len(outcome.also), 2)
        self.assertEqual(outcome.also[0], PAGE_PROBLEM)
        self.assertIn("the sourcewarden leads file", outcome.also[1])
        self.assertEqual(self.problem(), cs_alert_run.NOTIFY_FAILED)

    def test_a_page_problem_behind_a_failed_notification_is_still_reported(
        self,
    ) -> None:
        self.notifier.ok = False
        self.page_problem = PAGE_PROBLEM
        outcome = self.run_alert(None)
        self.assertEqual(outcome.problem, cs_alert_run.NOTIFY_FAILED)
        self.assertEqual(outcome.also, (PAGE_PROBLEM,))
        # The record keeps the run's own problem; the page's never displaces it.
        self.assertEqual(self.problem(), cs_alert_run.NOTIFY_FAILED)

    def test_a_leads_problem_that_would_not_fit_is_still_reported(self) -> None:
        real_fits = cs_alert_record.fits

        def fits_without_a_problem(record: cs_alert_record.AlertRecord) -> bool:
            return not record.problem and real_fits(record)

        with mock.patch.object(cs_alert_record, "fits", fits_without_a_problem):
            outcome = self.run_alert(self.leads)
        self.assertIn("sourcewarden leads", outcome.problem)
        self.assertEqual(self.problem(), "")

    def test_with_leads_problem_keeps_a_record_that_has_one(self) -> None:
        record = replace(cs_alert_record.AlertRecord(), problem="own")
        self.assertIs(cs_alert_run._with_leads_problem(record, "other"), record)
        self.assertIs(cs_alert_run._with_leads_problem(record, ""), record)


if __name__ == "__main__":
    unittest.main()

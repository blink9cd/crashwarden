"""Tests for cs_alert_run with a bucket rules file: a refused one fails like a refused store.

Reports, stores, rules and state are invented in temporary folders; the notifier is a fake.
"""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_alert_record  # noqa: E402 - needs the library path installed above
import cs_alert_run  # noqa: E402 - as above
import cs_notify  # noqa: E402 - as above
import cs_store  # noqa: E402 - as above
import cs_sweep  # noqa: E402 - as above
from _cs_alert_fixtures import (  # noqa: E402 - as above
    FakeNotifier,
    write_burst,
    write_store,
)
from cs_buckets import Rules  # noqa: E402 - as above
from cs_page_build import PageWriter  # noqa: E402 - as above

NOW = datetime(2021, 3, 6, 7, 8, 9, tzinfo=timezone.utc)
#: A rules file whose one rule names a bucket that is not text.
REFUSED_RULES = "[[rule]]\nbucket = 1\n"
#: A rules file that puts every invented report in a quiet bucket.
GOOD_RULES = '[[rule]]\nbucket = "lab"\ndisplay = "quiet"\nprocess = "*"\n'


class RulesRunTest(unittest.TestCase):
    """run_alert with a `buckets` path, over the invented burst."""

    def setUp(self) -> None:
        """Invent the burst, an empty store, a rules path and a state folder path."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.reports = self.root / "reports"
        write_burst(self.reports)
        self.store = self.root / "signatures.toml"
        write_store(self.store)
        self.rules = self.root / "buckets.toml"
        self.state = self.root / "state"
        self.notifier = FakeNotifier()
        self.pages: list[cs_sweep.Sweep] = []

    def page(self) -> PageWriter:
        """A page writer that keeps each sweep it is handed and writes nothing."""

        def write(
            result: cs_sweep.Sweep,
            store: cs_store.Store,
            record: cs_alert_record.AlertRecord,
        ) -> str:
            del store, record
            self.pages.append(result)
            return ""

        return write

    def run_alert(self, buckets: Path | None) -> cs_alert_run.AlertOutcome:
        """One run over the invented reports, with `buckets` as the rules file."""
        request = cs_alert_run.AlertRequest(
            archive=(self.reports,),
            store=self.store,
            state=self.state,
            window=timedelta(minutes=10),
            buckets=buckets,
        )
        return cs_alert_run.run_alert(
            request, now=lambda: NOW, notify=self.notifier, page=self.page()
        )

    def problem(self) -> str:
        """The problem the record keeps, as `--mode status` reads it."""
        return cs_alert_record.read_alert_record(self.state).record.problem

    def test_a_refused_rules_file_is_recorded_and_notified_once(self) -> None:
        self.rules.write_text(REFUSED_RULES, encoding="utf-8", newline="\n")
        outcome = self.run_alert(self.rules)
        self.assertIn(f"the bucket rules {self.rules} cannot be used", outcome.problem)
        self.assertIn("`bucket` must be", outcome.problem)
        self.assertEqual(self.problem(), outcome.problem)
        self.assertEqual(outcome.findings, ())
        self.assertEqual(
            self.notifier.shown,
            [
                (
                    cs_notify.TITLE,
                    cs_notify.failure_message(cs_alert_run.REASON_RULES_INVALID),
                )
            ],
        )
        # No page: a run that fails before its sweep writes none.
        self.assertEqual(self.pages, [])
        self.run_alert(self.rules)
        self.assertEqual(len(self.notifier.shown), 1)

    def test_a_rules_path_that_is_a_folder_is_a_problem_too(self) -> None:
        self.rules.mkdir()
        outcome = self.run_alert(self.rules)
        self.assertIn(f"the bucket rules {self.rules} cannot be used", outcome.problem)
        self.assertEqual(self.problem(), outcome.problem)

    def test_a_fixed_rules_file_lets_the_next_run_announce(self) -> None:
        self.rules.write_text(REFUSED_RULES, encoding="utf-8", newline="\n")
        self.run_alert(self.rules)
        self.rules.write_text(GOOD_RULES, encoding="utf-8", newline="\n")
        outcome = self.run_alert(self.rules)
        self.assertEqual(outcome.problem, "")
        self.assertEqual(self.problem(), "")
        (result,) = self.pages
        self.assertEqual({b.name for b in result.buckets.values()}, {"lab"})

    def test_no_rules_file_sweeps_with_no_rules(self) -> None:
        outcome = self.run_alert(None)
        self.assertEqual((len(outcome.findings), outcome.problem), (3, ""))
        (result,) = self.pages
        self.assertEqual(dict(result.buckets), {})

    def test_rules_reads_the_file_or_says_why_not(self) -> None:
        self.assertEqual(cs_alert_run._rules(None), Rules())
        self.rules.write_text(REFUSED_RULES, encoding="utf-8", newline="\n")
        refused = cs_alert_run._rules(self.rules)
        assert isinstance(refused, cs_alert_run.Problem)
        self.assertEqual(refused.reason, cs_alert_run.REASON_RULES_INVALID)
        self.assertNotIn("/", refused.reason)


if __name__ == "__main__":
    unittest.main()

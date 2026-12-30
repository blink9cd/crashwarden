"""Tests for the session line's awaiting-a-decision part.

An open lead is a possible finding nobody has ruled on yet, so the session line names it at
every session start until its entry takes another verdict, not only
when its report count grows past its mark.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_alert  # noqa: E402 - needs the library path installed above
from _cs_alert_fixtures import (  # noqa: E402 - as above
    entry,
    signature_ids,
    store_of,
    sweep_folder,
    write_burst,
)
from cs_alert_record import AlertRecord  # noqa: E402 - as above
from cs_store import Entry  # noqa: E402 - as above

_DECIDED = ("candidate", "filed", "ours", "not-worth-reporting", "fixed-upstream")


class AwaitingDecisionTest(unittest.TestCase):
    """Every open lead stays on the session line; every other verdict takes it off."""

    def setUp(self) -> None:
        """Invent the burst layout: two signatures, swept, with the marks seeded."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        reports = Path(tmp.name) / "reports"
        write_burst(reports)
        self.result = sweep_folder(reports)
        self.first, self.second = signature_ids(self.result)

    def line(self, *entries: Entry) -> str | None:
        """The session line for `entries`, with the lead marks seeded silently first."""
        store = store_of(*entries)
        seeded = cs_alert.decide(self.result, store, AlertRecord()).record
        return cs_alert.session_line(self.result, store, seeded)

    def test_an_ungrown_open_lead_is_named_every_session(self) -> None:
        line = self.line(
            entry("lead-one", cs_alert.OPEN_LEAD, [self.first]),
            entry("known", "ours", [self.second]),
        )
        self.assertEqual(line, "crashsieve: 1 lead awaiting a decision: lead-one")

    def test_two_open_leads_are_plural_and_in_store_order(self) -> None:
        line = self.line(
            entry("zeta-lead", cs_alert.OPEN_LEAD, [self.first]),
            entry("alpha-lead", cs_alert.OPEN_LEAD, [self.second]),
        )
        self.assertEqual(
            line, "crashsieve: 2 leads awaiting a decision: zeta-lead, alpha-lead"
        )

    def test_an_open_lead_with_no_report_in_the_sweep_is_still_named(self) -> None:
        line = self.line(
            entry("known", "ours", [self.first, self.second]),
            entry("quiet-lead", cs_alert.OPEN_LEAD, ["0123456789ab"]),
        )
        self.assertEqual(line, "crashsieve: 1 lead awaiting a decision: quiet-lead")

    def test_every_other_verdict_is_a_decision(self) -> None:
        for verdict in _DECIDED:
            with self.subTest(verdict=verdict):
                line = self.line(entry("ruled", verdict, [self.first, self.second]))
                self.assertIsNone(line)

    def test_it_follows_the_unrecorded_part(self) -> None:
        line = self.line(entry("lead-one", cs_alert.OPEN_LEAD, [self.first]))
        self.assertEqual(
            line,
            f"crashsieve: 1 unrecorded signature: samplecrash ({self.second}); "
            "1 lead awaiting a decision: lead-one",
        )


if __name__ == "__main__":
    unittest.main()

"""Tests for cs_alert: what an alert run announces, and the record it leaves.

Reports, stores and records are invented, in temporary folders.
"""

from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_alert  # noqa: E402 - needs the library path installed above
import cs_notify  # noqa: E402 - as above
from _cs_alert_fixtures import (  # noqa: E402 - as above
    T3,
    entry,
    signature_ids,
    store_of,
    sweep_folder,
    write_burst,
)
from _cs_dump_fixtures import dump_bytes  # noqa: E402 - as above
from _cs_fixtures import report_bytes, write_report  # noqa: E402 - as above
from cs_alert_record import AlertRecord, LeadMark  # noqa: E402 - as above
from cs_minidump import SIMULATED_CODE  # noqa: E402 - as above
from cs_notify import BURST, LEAD, NEW  # noqa: E402 - as above


class DecideTest(unittest.TestCase):
    """decide over the three-report burst layout."""

    def setUp(self) -> None:
        """Invent the burst layout and learn its two signatures and its burst."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.reports = Path(tmp.name) / "reports"
        write_burst(self.reports)
        self.result = sweep_folder(self.reports)
        self.first, self.second = signature_ids(self.result)
        (self.burst,) = self.result.bursts

    def kinds(self, decision: cs_alert.Decision) -> list[tuple[str, str]]:
        """Each finding as (kind, key)."""
        return [(f.kind, f.key) for f in decision.findings]

    def test_a_first_run_announces_each_new_signature_and_the_burst(self) -> None:
        decision = cs_alert.decide(self.result, store_of(), AlertRecord())
        self.assertEqual(
            self.kinds(decision),
            [(NEW, self.first), (NEW, self.second), (BURST, self.burst.id)],
        )
        self.assertEqual(decision.record.signatures, {self.first, self.second})
        self.assertEqual(decision.record.bursts, {self.burst.id})
        first = decision.findings[0]
        self.assertEqual(
            (first.process, first.exception, first.count),
            ("samplecrash", "EXC_BAD_ACCESS", 2),
        )

    def test_a_second_run_over_the_same_reports_is_quiet(self) -> None:
        first = cs_alert.decide(self.result, store_of(), AlertRecord())
        second = cs_alert.decide(self.result, store_of(), first.record)
        self.assertEqual(second.findings, ())
        self.assertEqual(second.record, first.record)

    def test_a_burst_is_announced_even_when_its_signatures_are_known(self) -> None:
        store = store_of(entry("known", "filed", [self.first, self.second]))
        decision = cs_alert.decide(self.result, store, AlertRecord())
        self.assertEqual(self.kinds(decision), [(BURST, self.burst.id)])

    def test_a_new_report_of_a_known_non_lead_signature_is_quiet(self) -> None:
        store = store_of(entry("known", "ours", [self.first]))
        record = cs_alert.decide(self.result, store, AlertRecord()).record
        write_report(self.reports, "d.ips", report_bytes(time=T3))
        decision = cs_alert.decide(sweep_folder(self.reports), store, record)
        self.assertEqual(decision.findings, ())

    def test_an_open_lead_is_recorded_silently_the_first_time(self) -> None:
        store = store_of(entry("lead", cs_alert.OPEN_LEAD, [self.first]))
        decision = cs_alert.decide(self.result, store, AlertRecord())
        self.assertNotIn(self.first, [f.key for f in decision.findings])
        self.assertEqual(decision.record.leads, {self.first: 2})

    def test_an_open_lead_is_announced_each_time_its_count_grows(self) -> None:
        store = store_of(entry("lead", cs_alert.OPEN_LEAD, [self.first]))
        record = cs_alert.decide(self.result, store, AlertRecord()).record
        write_report(self.reports, "d.ips", report_bytes(time=T3))
        grown = cs_alert.decide(sweep_folder(self.reports), store, record)
        self.assertEqual(self.kinds(grown), [(LEAD, self.first)])
        self.assertEqual(grown.findings[0].count, 3)
        self.assertEqual(grown.record.leads, {self.first: 3})
        again = cs_alert.decide(sweep_folder(self.reports), store, grown.record)
        self.assertEqual(again.findings, ())

    def test_a_lead_no_longer_open_is_dropped_from_the_record(self) -> None:
        record = AlertRecord(leads={self.first: 2, "0123456789ab": 1})
        store = store_of(entry("lead", "filed", [self.first]))
        decision = cs_alert.decide(self.result, store, record)
        self.assertEqual(decision.record.leads, {})

    def test_a_signature_the_store_learns_is_dropped_and_returns_if_unlearned(
        self,
    ) -> None:
        record = cs_alert.decide(self.result, store_of(), AlertRecord()).record
        store = store_of(entry("known", "ours", [self.first]))
        learned = cs_alert.decide(self.result, store, record)
        self.assertEqual(learned.findings, ())
        self.assertEqual(learned.record.signatures, {self.second})
        unlearned = cs_alert.decide(self.result, store_of(), learned.record)
        self.assertEqual(self.kinds(unlearned), [(NEW, self.first)])

    def test_an_announced_signature_absent_from_this_sweep_is_kept(self) -> None:
        record = AlertRecord(signatures=frozenset({"0123456789ab"}))
        decision = cs_alert.decide(self.result, store_of(), record)
        self.assertIn("0123456789ab", decision.record.signatures)

    def test_a_burst_of_one_signature_is_not_announced(self) -> None:
        (self.reports / "c.ips").unlink()
        decision = cs_alert.decide(
            sweep_folder(self.reports), store_of(), AlertRecord()
        )
        self.assertEqual(self.kinds(decision), [(NEW, self.first)])

    def test_a_simulated_dump_alone_is_no_new_finding(self) -> None:
        dumps = self.reports.parent / "dumps"
        write_report(dumps, "sim.dmp", dump_bytes(code=SIMULATED_CODE))
        result = sweep_folder(dumps)
        self.assertEqual(len(result.simulated), 1)
        decision = cs_alert.decide(result, store_of(), AlertRecord())
        self.assertEqual(decision.findings, ())
        self.assertEqual(decision.record.signatures, frozenset())

    def test_the_records_other_fields_are_carried_unchanged(self) -> None:
        record = AlertRecord(
            store="/opt/s.toml",
            finished="2021-03-04T05:06:07+00:00",
            problem="x",
            failure_notified="2021-03-04",
        )
        out = cs_alert.decide(self.result, store_of(), record).record
        self.assertEqual(
            (out.store, out.finished, out.problem, out.failure_notified),
            ("/opt/s.toml", "2021-03-04T05:06:07+00:00", "x", "2021-03-04"),
        )

    def test_the_message_for_a_real_sweep_names_no_path(self) -> None:
        decision = cs_alert.decide(self.result, store_of(), AlertRecord())
        message = cs_notify.alert_message(decision.findings, fresh=True)
        self.assertNotIn(str(self.reports), message)
        self.assertNotIn(".ips", message)
        self.assertNotIn("/", message)


class SessionLineTest(unittest.TestCase):
    """unrecorded and session_line's unrecorded part."""

    def setUp(self) -> None:
        """Invent the burst layout."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.reports = Path(tmp.name) / "reports"
        write_burst(self.reports)
        self.result = sweep_folder(self.reports)
        self.first, self.second = signature_ids(self.result)

    def test_every_unrecorded_signature_is_named_with_its_process(self) -> None:
        self.assertEqual(
            cs_alert.session_line(self.result, store_of(), AlertRecord()),
            f"crashsieve: 2 unrecorded signatures: samplecrash ({self.first}), "
            f"samplecrash ({self.second})",
        )

    def test_one_unrecorded_signature_is_singular(self) -> None:
        store = store_of(entry("known", "ours", [self.first]))
        self.assertEqual(
            cs_alert.session_line(self.result, store, AlertRecord()),
            f"crashsieve: 1 unrecorded signature: samplecrash ({self.second})",
        )

    def test_nothing_unrecorded_is_no_line(self) -> None:
        store = store_of(entry("known", "ours", [self.first, self.second]))
        self.assertIsNone(cs_alert.session_line(self.result, store, AlertRecord()))

    def test_an_unsafe_process_name_is_spelled_out(self) -> None:
        write_report(self.reports, "e.ips", report_bytes("bad\nname", time=T3))
        line = cs_alert.session_line(
            sweep_folder(self.reports), store_of(), AlertRecord()
        )
        assert line is not None
        self.assertNotIn("\n", line)
        self.assertIn("bad\\x0aname", line)

    def test_unrecorded_pairs_follow_first_seen_order(self) -> None:
        pairs = cs_alert.unrecorded(self.result, store_of())
        self.assertEqual(
            pairs, [(self.first, "samplecrash"), (self.second, "samplecrash")]
        )


class LeadMarkTest(unittest.TestCase):
    """The lead marks decide keeps, grown_leads, and session_line's grown-lead part."""

    def setUp(self) -> None:
        """Invent the burst layout, with the first signature an open lead."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.reports = Path(tmp.name) / "reports"
        write_burst(self.reports)
        self.result = sweep_folder(self.reports)
        self.first, self.second = signature_ids(self.result)
        self.lead = entry("lead", cs_alert.OPEN_LEAD, [self.first])
        self.store = store_of(self.lead, entry("known", "ours", [self.second]))
        self.seeded = cs_alert.decide(self.result, self.store, AlertRecord()).record

    def grow(self) -> None:
        """Write one more report of the first signature, days after the others."""
        write_report(self.reports, "d.ips", report_bytes(time=T3))

    awaiting = "crashsieve: " + "1 lead awaiting a decision: lead"

    def grown_part(self, now: int, then: int) -> str:
        """The grown-lead part naming the first signature at `now` and `then` reports."""
        return (
            f"1 open lead grown: samplecrash ({self.first}) {now} reports, "
            f"{then} at its last update"
        )

    def test_entry_fingerprint_is_twelve_hex_and_follows_the_summary(self) -> None:
        fingerprint = cs_alert.entry_fingerprint(self.lead)
        self.assertRegex(fingerprint, r"\A[0-9a-f]{12}\Z")
        changed = replace(self.lead, summary="an invented update")
        self.assertNotEqual(cs_alert.entry_fingerprint(changed), fingerprint)
        relabeled = replace(self.lead, label="an invented new label")
        self.assertEqual(cs_alert.entry_fingerprint(relabeled), fingerprint)

    def test_a_first_sight_sets_the_mark_and_lists_no_growth(self) -> None:
        mark = LeadMark(2, cs_alert.entry_fingerprint(self.lead))
        self.assertEqual(self.seeded.lead_marks, {self.first: mark})
        self.assertEqual(cs_alert.grown_leads(self.result, self.store, self.seeded), [])
        self.assertEqual(
            cs_alert.session_line(self.result, self.store, self.seeded), self.awaiting
        )

    def test_one_more_report_lists_the_lead_until_its_entry_changes(self) -> None:
        self.grow()
        grown = sweep_folder(self.reports)
        self.assertEqual(
            cs_alert.grown_leads(grown, self.store, self.seeded),
            [(self.first, "samplecrash", 3, 2)],
        )
        kept = cs_alert.decide(grown, self.store, self.seeded).record
        self.assertEqual(kept.lead_marks, self.seeded.lead_marks)
        self.assertEqual(
            cs_alert.session_line(grown, self.store, kept),
            self.awaiting + "; " + self.grown_part(3, 2),
        )

    def test_changing_the_entrys_summary_resets_the_mark(self) -> None:
        self.grow()
        grown = sweep_folder(self.reports)
        updated = replace(self.lead, summary="an invented update")
        store = store_of(updated, entry("known", "ours", [self.second]))
        reset = cs_alert.decide(grown, store, self.seeded).record
        self.assertEqual(
            reset.lead_marks,
            {self.first: LeadMark(3, cs_alert.entry_fingerprint(updated))},
        )
        self.assertEqual(cs_alert.session_line(grown, store, reset), self.awaiting)

    def test_a_mark_whose_fingerprint_no_longer_matches_is_not_listed(self) -> None:
        self.grow()
        updated = replace(self.lead, summary="an invented update")
        store = store_of(updated, entry("known", "ours", [self.second]))
        grown = sweep_folder(self.reports)
        self.assertEqual(cs_alert.grown_leads(grown, store, self.seeded), [])

    def test_a_lead_no_longer_open_is_dropped_from_the_marks(self) -> None:
        store = store_of(entry("lead", "filed", [self.first, self.second]))
        decision = cs_alert.decide(self.result, store, self.seeded)
        self.assertEqual(decision.record.lead_marks, {})

    def test_an_open_leads_mark_absent_from_this_sweep_is_kept(self) -> None:
        absent = "0123456789ab"
        lead = entry("lead", cs_alert.OPEN_LEAD, [self.first, absent])
        mark = LeadMark(4, cs_alert.entry_fingerprint(lead))
        record = AlertRecord(lead_marks={absent: mark})
        decision = cs_alert.decide(self.result, store_of(lead), record)
        self.assertEqual(decision.record.lead_marks[absent], mark)

    def test_both_kinds_give_both_parts(self) -> None:
        self.grow()
        store = store_of(self.lead)
        line = cs_alert.session_line(sweep_folder(self.reports), store, self.seeded)
        self.assertEqual(
            line,
            f"crashsieve: 1 unrecorded signature: samplecrash ({self.second}); "
            "1 lead awaiting a decision: lead; " + self.grown_part(3, 2),
        )

    def test_two_grown_leads_are_plural(self) -> None:
        lead = entry("lead", cs_alert.OPEN_LEAD, [self.first, self.second])
        fingerprint = cs_alert.entry_fingerprint(lead)
        record = AlertRecord(
            lead_marks={
                self.first: LeadMark(1, fingerprint),
                self.second: LeadMark(0, fingerprint),
            }
        )
        self.assertEqual(
            cs_alert.session_line(self.result, store_of(lead), record),
            "crashsieve: 1 lead awaiting a decision: lead; "
            f"2 open leads grown: samplecrash ({self.first}) 2 reports, "
            f"1 at its last update, samplecrash ({self.second}) 1 reports, "
            "0 at its last update",
        )

    def test_an_unsafe_process_name_in_a_grown_lead_is_spelled_out(self) -> None:
        write_report(self.reports, "e.ips", report_bytes("bad\nname", time=T3))
        result = sweep_folder(self.reports)
        odd = signature_ids(result)[-1]
        lead = entry("lead", cs_alert.OPEN_LEAD, [self.first, self.second, odd])
        record = AlertRecord(
            lead_marks={odd: LeadMark(0, cs_alert.entry_fingerprint(lead))}
        )
        line = cs_alert.session_line(result, store_of(lead), record)
        assert line is not None
        self.assertNotIn("\n", line)
        self.assertIn("bad\\x0aname", line)

    def test_the_records_mark_changes_the_line(self) -> None:
        # Same sweep, same store: only the mark differs, and only the lowered mark adds
        # the grown part, so the line is read from the record as well as the store.
        lowered = replace(
            self.seeded,
            lead_marks={self.first: LeadMark(1, cs_alert.entry_fingerprint(self.lead))},
        )
        self.assertEqual(
            cs_alert.session_line(self.result, self.store, self.seeded), self.awaiting
        )
        self.assertEqual(
            cs_alert.session_line(self.result, self.store, lowered),
            self.awaiting + "; " + self.grown_part(2, 1),
        )


if __name__ == "__main__":
    unittest.main()

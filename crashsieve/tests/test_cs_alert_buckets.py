"""Tests for cs_alert with bucket rules: only headline buckets are announced or listed.

The archive is the invented one from `_cs_bucket_fixtures`, plus one report an invented
agent is responsible for: a wild signature, a fuzz one (claimed), a lab one, an agent
one, and a build one (silent). Stores and records are invented.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_alert  # noqa: E402 - needs the library path installed above
import cs_group  # noqa: E402 - as above
import cs_notify  # noqa: E402 - as above
import cs_sweep  # noqa: E402 - as above
from _cs_alert_fixtures import entry, store_of  # noqa: E402 - as above
from _cs_bucket_fixtures import (  # noqa: E402 - as above
    LAB_FRAMES,
    RULES,
    T3,
    write_archive,
)
from _cs_fixtures import report_bytes, write_report  # noqa: E402 - as above
from cs_alert_record import AlertRecord  # noqa: E402 - as above
from cs_buckets import Rules  # noqa: E402 - as above
from cs_notify import BURST, LEAD, NEW, Finding  # noqa: E402 - as above

AGENT_FRAMES = (("libsample.dylib", "sample_agent"),)
OTHER_LAB_FRAMES = (("libsample.dylib", "sample_read"),)
#: A burst's reports, a minute apart and hours from every report in the shared archive.
B0 = "2021-03-05 08:00:00.0000 +0000"
B1 = "2021-03-05 08:01:00.0000 +0000"
B2 = "2021-03-05 08:02:00.0000 +0000"


def new_findings(decision: cs_alert.Decision) -> list[Finding]:
    """The decision's new-signature findings; the archive's T3 burst is not one."""
    return [f for f in decision.findings if f.kind == NEW]


class _BucketCase(unittest.TestCase):
    """The invented archive, swept with and without the fixture rules."""

    def setUp(self) -> None:
        """Write the archive, with one agent report added."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        write_archive(self.root)

    def add_agent(self) -> None:
        """Add one report whose responsible process puts it in the agent bucket."""
        report = report_bytes(
            "agentproc",
            time=T3,
            frames=AGENT_FRAMES,
            responsible="ExampleAgent",
            pid=505,
        )
        write_report(self.root / "2021-03", "f.ips", report)

    def sweep(self, rules: Rules) -> cs_sweep.Sweep:
        """Sweep the archive with `rules`."""
        return cs_sweep.sweep([self.root], since=None, rules=rules)

    def sig(self, result: cs_sweep.Sweep, name: str) -> str:
        """The signature ID of the report file `name`."""
        (found,) = [r for r in result.rows if Path(r.file).name == name]
        return cs_group.signature_id(found)


class NoRulesTest(_BucketCase):
    """With no rules, the line and the findings are exactly as before buckets."""

    def test_the_session_line_lists_every_unrecorded_signature(self) -> None:
        result = self.sweep(Rules())
        a, c, d, e = (self.sig(result, n) for n in ("a.ips", "c.ips", "d.ips", "e.ips"))
        self.assertEqual(
            cs_alert.session_line(result, store_of(), AlertRecord()),
            f"crashsieve: 4 unrecorded signatures: samplecrash ({a}), "
            f"lab_reader ({c}), claimedproc ({d}), probe_one ({e})",
        )
        self.assertEqual(cs_alert.waiting_quiet(result, store_of()), (0, 0))

    def test_every_new_signature_is_a_plain_new_finding(self) -> None:
        result = self.sweep(Rules())
        decision = cs_alert.decide(result, store_of(), AlertRecord())
        self.assertEqual(
            [(f.kind, f.process, f.bucket) for f in new_findings(decision)],
            [
                (NEW, "samplecrash", ""),
                (NEW, "lab_reader", ""),
                (NEW, "claimedproc", ""),
                (NEW, "probe_one", ""),
            ],
        )
        message = cs_notify.alert_message(decision.findings, fresh=False)
        self.assertTrue(message.startswith("new: samplecrash EXC_BAD_ACCESS ("))


class SessionLineBucketsTest(_BucketCase):
    """session_line, unrecorded and waiting_quiet with the fixture rules."""

    def test_fuzz_comes_first_then_wild_then_the_quiet_count(self) -> None:
        result = self.sweep(RULES)
        a, d = self.sig(result, "a.ips"), self.sig(result, "d.ips")
        self.assertEqual(
            cs_alert.session_line(result, store_of(), AlertRecord()),
            f"crashsieve: 1 unrecorded fuzz signature: claimedproc ({d}); "
            f"1 unrecorded signature: samplecrash ({a}); "
            "1 lab report waiting (1 signature); sweep --bucket lab",
        )

    def test_two_quiet_buckets_are_named_together(self) -> None:
        self.add_agent()
        result = self.sweep(RULES)
        line = cs_alert.session_line(result, store_of(), AlertRecord())
        assert line is not None
        self.assertTrue(
            line.endswith(
                "; 2 agent and lab reports waiting (2 signatures); sweep --bucket agent"
            ),
            line,
        )
        self.assertEqual(cs_alert.waiting_quiet(result, store_of()), (2, 2))

    def test_a_silent_signature_is_counted_nowhere(self) -> None:
        result = self.sweep(RULES)
        line = cs_alert.session_line(result, store_of(), AlertRecord())
        assert line is not None
        self.assertNotIn("probe_one", line)
        self.assertNotIn("build", line)
        self.assertNotIn(
            self.sig(result, "e.ips"),
            [s for s, _ in cs_alert.unrecorded(result, store_of())],
        )

    def test_unrecorded_holds_only_headline_signatures(self) -> None:
        result = self.sweep(RULES)
        self.assertEqual(
            cs_alert.unrecorded(result, store_of()),
            [
                (self.sig(result, "a.ips"), "samplecrash"),
                (self.sig(result, "d.ips"), "claimedproc"),
            ],
        )

    def test_known_quiet_signatures_are_not_waiting(self) -> None:
        result = self.sweep(RULES)
        store = store_of(entry("known", "ours", [self.sig(result, "c.ips")]))
        self.assertEqual(cs_alert.waiting_quiet(result, store), (0, 0))
        line = cs_alert.session_line(result, store, AlertRecord())
        assert line is not None
        self.assertNotIn("waiting", line)

    def test_only_quiet_signatures_give_the_quiet_part_alone(self) -> None:
        result = self.sweep(RULES)
        known = [self.sig(result, n) for n in ("a.ips", "d.ips")]
        line = cs_alert.session_line(
            result, store_of(entry("known", "ours", known)), AlertRecord()
        )
        self.assertEqual(
            line, "crashsieve: 1 lab report waiting (1 signature); sweep --bucket lab"
        )

    def test_the_hint_names_the_quiet_bucket_with_the_most_reports(self) -> None:
        self.add_agent()
        late = report_bytes("lab_reader", time=B0, frames=LAB_FRAMES, pid=606)
        write_report(self.root / "2021-03", "g.ips", late)
        result = self.sweep(RULES)
        line = cs_alert.session_line(result, store_of(), AlertRecord())
        assert line is not None
        self.assertTrue(
            line.endswith(
                "; 3 agent and lab reports waiting (2 signatures); sweep --bucket lab"
            ),
            line,
        )

    def test_names_join_with_and_then_commas(self) -> None:
        self.assertEqual(cs_alert.joined_names(["lab"]), "lab")
        self.assertEqual(cs_alert.joined_names(["agent", "lab"]), "agent and lab")
        self.assertEqual(
            cs_alert.joined_names(["agent", "lab", "x"]), "agent, lab, and x"
        )


class DecideBucketsTest(_BucketCase):
    """decide with the fixture rules: findings for headline buckets only."""

    def test_only_headline_signatures_are_new_findings_fuzz_first(self) -> None:
        self.add_agent()
        result = self.sweep(RULES)
        decision = cs_alert.decide(result, store_of(), AlertRecord())
        self.assertEqual(
            [(f.kind, f.process, f.bucket) for f in new_findings(decision)],
            [(NEW, "claimedproc", "fuzz"), (NEW, "samplecrash", "")],
        )

    def test_the_record_keeps_every_unknown_signature_quiet_ones_too(self) -> None:
        self.add_agent()
        result = self.sweep(RULES)
        decision = cs_alert.decide(result, store_of(), AlertRecord())
        everything = {cs_group.signature_id(row) for row in result.rows}
        self.assertEqual(decision.record.signatures, everything)

    def test_a_quiet_signature_moved_to_headline_is_not_announced_again(self) -> None:
        quiet = self.sweep(RULES)
        record = cs_alert.decide(quiet, store_of(), AlertRecord()).record
        later = cs_alert.decide(self.sweep(Rules()), store_of(), record)
        self.assertEqual(later.findings, ())

    def test_a_known_open_lead_in_a_quiet_bucket_still_grows(self) -> None:
        result = self.sweep(RULES)
        lab = self.sig(result, "c.ips")
        store = store_of(entry("lead", cs_alert.OPEN_LEAD, [lab]))
        record = AlertRecord(leads={lab: 0})
        decision = cs_alert.decide(result, store, record)
        self.assertIn(
            (LEAD, lab, ""), [(f.kind, f.key, f.bucket) for f in decision.findings]
        )

    def test_the_notification_names_the_fuzz_bucket(self) -> None:
        result = self.sweep(RULES)
        decision = cs_alert.decide(result, store_of(), AlertRecord())
        d = self.sig(result, "d.ips")
        message = cs_notify.alert_message(decision.findings, fresh=False)
        self.assertTrue(
            message.startswith(
                f"new fuzz crash: claimedproc EXC_BAD_ACCESS ({d}); new: "
            ),
            message,
        )


class BurstBucketsTest(unittest.TestCase):
    """A suspect burst is announced only while it holds a headline signature."""

    def setUp(self) -> None:
        """An empty archive; each test writes its own burst."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.month = Path(tmp.name) / "2021-03"

    def add_lab_pair(self) -> None:
        """Two lab reports with different frames, a minute apart: a lab-only burst."""
        write_report(
            self.month, "l1.ips", report_bytes("lab_reader", time=B0, frames=LAB_FRAMES)
        )
        write_report(
            self.month,
            "l2.ips",
            report_bytes("lab_reader", time=B1, frames=OTHER_LAB_FRAMES),
        )

    def add_wild(self, time: str) -> None:
        """One wild report at `time`, from the same build as the lab reports."""
        write_report(self.month, "w.ips", report_bytes(time=time))

    def bursts(self, rules: Rules, record: AlertRecord) -> cs_alert.Decision:
        """Decide on the archive swept with `rules`, against `record`."""
        result = cs_sweep.sweep([self.month.parent], since=None, rules=rules)
        return cs_alert.decide(result, store_of(), record)

    def burst_findings(self, decision: cs_alert.Decision) -> list[Finding]:
        """The decision's burst findings."""
        return [f for f in decision.findings if f.kind == BURST]

    def test_a_lab_only_burst_is_not_announced_or_recorded(self) -> None:
        self.add_lab_pair()
        decision = self.bursts(RULES, AlertRecord())
        self.assertEqual(self.burst_findings(decision), [])
        self.assertEqual(decision.record.bursts, frozenset())

    def test_a_mixed_lab_and_wild_burst_is_announced(self) -> None:
        self.add_lab_pair()
        self.add_wild(B2)
        decision = self.bursts(RULES, AlertRecord())
        (burst,) = self.burst_findings(decision)
        self.assertEqual((burst.process, burst.count), ("lab_reader", 3))

    def test_without_rules_the_lab_only_burst_is_announced(self) -> None:
        self.add_lab_pair()
        decision = self.bursts(Rules(), AlertRecord())
        self.assertEqual(len(self.burst_findings(decision)), 1)

    def test_a_wild_report_joining_a_quiet_burst_announces_it_then(self) -> None:
        self.add_lab_pair()
        first = self.bursts(RULES, AlertRecord())
        self.add_wild(B2)
        later = self.bursts(RULES, first.record)
        (burst,) = self.burst_findings(later)
        self.assertEqual(burst.process, "lab_reader")
        self.assertIn(burst.key, later.record.bursts)


class FindingTextTest(unittest.TestCase):
    """finding_text with and without a bucket name."""

    def test_a_bucketed_new_finding_is_prefixed_with_its_bucket(self) -> None:
        finding = Finding(NEW, "0123456789ab", "proc", "EXC_CRASH", 1, "fuzz")
        self.assertEqual(
            cs_notify.finding_text(finding),
            "new fuzz crash: proc EXC_CRASH (0123456789ab)",
        )

    def test_a_finding_without_a_bucket_reads_as_before(self) -> None:
        finding = Finding(NEW, "0123456789ab", "proc", "EXC_CRASH", 1)
        self.assertEqual(finding.bucket, "")
        self.assertEqual(
            cs_notify.finding_text(finding), "new: proc EXC_CRASH (0123456789ab)"
        )


if __name__ == "__main__":
    unittest.main()

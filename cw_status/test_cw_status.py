#!/usr/bin/env python3
"""Tests for cw_status: the status report and the one JSON object it prints as.

Every case builds its report from invented rows and reasons; nothing reads a tool's state.

Entry point assumptions: standalone, or discovered by the folder's gate. The insert below
reaches the subject beside this file, never the working directory.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

import cw_status  # noqa: E402 - import follows the sys.path bootstrap above
from cw_status import Reason, StatusReport  # noqa: E402 - as above

# The deterministic profile, loaded before the first @given: a reproducible example
# sequence, and no wall-clock deadline for a loaded machine to trip.
settings.register_profile(
    "deterministic",
    derandomize=True,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile("deterministic")

#: The JSON object's keys, in the order every tool prints them.
KEYS = ["format", "tool", "exit_code", "verdict", "summary", "rows", "reasons"]
ATTENTION = Reason(cw_status.NEEDS_ATTENTION, "SampleApp has a new signature")
UNJUDGED = Reason(cw_status.CANNOT_JUDGE, "the sampletool state is unreadable")


def _report(*reasons: Reason) -> StatusReport:
    """A sampletool report with one row and `reasons`."""
    return StatusReport("sampletool", (("agent", "loaded"),), reasons)


class ConstantsTest(unittest.TestCase):
    """The values every tool and every program reading the JSON agree on."""

    def test_the_agreed_values(self) -> None:
        self.assertEqual(cw_status.JSON_FORMAT, 1)
        self.assertEqual(cw_status.NEEDS_ATTENTION, "needs attention")
        self.assertEqual(cw_status.CANNOT_JUDGE, "cannot judge")
        self.assertEqual(
            (
                cw_status.EXIT_HEALTHY,
                cw_status.EXIT_ATTENTION,
                cw_status.EXIT_CANNOT_JUDGE,
            ),
            (0, 1, 2),
        )


class ReasonTest(unittest.TestCase):
    """A reason's kind is one of the two the JSON names."""

    def test_both_kinds_are_accepted(self) -> None:
        for kind in (cw_status.NEEDS_ATTENTION, cw_status.CANNOT_JUDGE):
            with self.subTest(kind=kind):
                self.assertEqual(Reason(kind, "text").kind, kind)

    def test_any_other_kind_raises(self) -> None:
        for kind in ("healthy", "NEEDS ATTENTION", ""):
            with self.subTest(kind=kind), self.assertRaisesRegex(ValueError, "kind"):
                Reason(kind, "text")


class ExitCodeTest(unittest.TestCase):
    """The exit code follows the worst reason."""

    def test_each_reason_mix(self) -> None:
        cases = [
            ((), 0),
            ((ATTENTION,), 1),
            ((ATTENTION, ATTENTION), 1),
            ((UNJUDGED,), 2),
            ((ATTENTION, UNJUDGED), 2),
            ((UNJUDGED, ATTENTION), 2),
        ]
        for reasons, code in cases:
            with self.subTest(reasons=reasons):
                self.assertEqual(_report(*reasons).exit_code, code)


class ReportJsonTest(unittest.TestCase):
    """`report_json`: the report as one line of ASCII JSON."""

    def test_a_healthy_report(self) -> None:
        made = json.loads(cw_status.report_json(_report()))
        self.assertEqual(list(made), KEYS)
        self.assertEqual(
            made,
            {
                "format": 1,
                "tool": "sampletool",
                "exit_code": 0,
                "verdict": "healthy",
                "summary": "healthy",
                "rows": [["agent", "loaded"]],
                "reasons": [],
            },
        )

    def test_the_worst_reason_sets_the_verdict_and_the_first_the_summary(
        self,
    ) -> None:
        made = json.loads(cw_status.report_json(_report(ATTENTION, UNJUDGED)))
        self.assertEqual(list(made), KEYS)
        self.assertEqual(made["exit_code"], 2)
        self.assertEqual(made["verdict"], "cannot judge")
        self.assertEqual(made["summary"], ATTENTION.text)
        self.assertEqual(
            made["reasons"],
            [
                {"kind": "needs attention", "text": ATTENTION.text},
                {"kind": "cannot judge", "text": UNJUDGED.text},
            ],
        )

    def test_needs_attention_is_the_verdict_of_attention_alone(self) -> None:
        made = json.loads(cw_status.report_json(_report(ATTENTION)))
        self.assertEqual(made["verdict"], "needs attention")

    def test_one_ascii_line_for_non_ascii_text(self) -> None:
        text = "caf\u00e9 r\u00e9sum\u00e9\nsecond line \U0001f600"
        report = StatusReport("sampletool", (("note", text),), ())
        made = cw_status.report_json(report)
        self.assertNotIn("\n", made)
        self.assertTrue(made.isascii())
        self.assertEqual(json.loads(made)["rows"], [["note", text]])


class ReportFromLinesTest(unittest.TestCase):
    """`report_from_lines`: a tool's text verdict as a report."""

    def test_code_zero_gives_the_lines_as_status_rows(self) -> None:
        report = cw_status.report_from_lines("sampletool", 0, ["agent loaded", "ok"])
        self.assertEqual(report.tool, "sampletool")
        self.assertEqual(report.rows, (("status", "agent loaded"), ("status", "ok")))
        self.assertEqual(report.reasons, ())
        self.assertEqual(report.exit_code, 0)

    def test_code_one_gives_each_line_as_needs_attention(self) -> None:
        report = cw_status.report_from_lines("sampletool", 1, ["first", "second"])
        self.assertEqual(report.rows, ())
        self.assertEqual(
            report.reasons,
            (Reason("needs attention", "first"), Reason("needs attention", "second")),
        )
        self.assertEqual(report.exit_code, 1)

    def test_code_two_gives_each_line_as_cannot_judge(self) -> None:
        report = cw_status.report_from_lines("sampletool", 2, ["unreadable"])
        self.assertEqual(report.reasons, (Reason("cannot judge", "unreadable"),))
        self.assertEqual(report.exit_code, 2)

    def test_a_failing_code_with_no_lines_still_keeps_its_code(self) -> None:
        # A reader trusts exit_code; a reason must carry the tool's code.
        for code in (1, 2):
            with self.subTest(code=code):
                report = cw_status.report_from_lines("sampletool", code, [])
                self.assertEqual(report.exit_code, code)
                self.assertEqual(len(report.reasons), 1)
                self.assertIn(f"exit {code}", report.reasons[0].text)

    def test_a_code_outside_zero_to_two_raises(self) -> None:
        for code in (-1, 3, 127):
            with self.subTest(code=code), self.assertRaisesRegex(ValueError, "code"):
                cw_status.report_from_lines("sampletool", code, ["line"])

    def test_a_note_is_a_discovery_row_beside_the_reasons(self) -> None:
        note = "discovered 1 crash folders; listed every folder"
        report = cw_status.report_from_lines("crashkeep", 1, ["late"], notes=(note,))
        self.assertEqual(report.reasons, (Reason("needs attention", "late"),))
        self.assertEqual(report.rows, (("discovery", note),))
        self.assertEqual("discovery", cw_status.NOTE_LABEL)

    def test_a_note_follows_the_status_rows(self) -> None:
        report = cw_status.report_from_lines("crashkeep", 0, ["ok"], notes=("n",))
        self.assertEqual(report.rows, (("status", "ok"), ("discovery", "n")))
        self.assertEqual(report.exit_code, 0)

    def test_no_notes_is_byte_identical_to_before(self) -> None:
        self.assertEqual(
            cw_status.report_json(cw_status.report_from_lines("t", 0, ["ok"])),
            '{"format": 1, "tool": "t", "exit_code": 0, "verdict": "healthy", '
            '"summary": "healthy", "rows": [["status", "ok"]], "reasons": []}',
        )
        self.assertEqual(
            cw_status.report_json(cw_status.report_from_lines("t", 1, ["late"])),
            '{"format": 1, "tool": "t", "exit_code": 1, "verdict": "needs attention", '
            '"summary": "late", "rows": [], '
            '"reasons": [{"kind": "needs attention", "text": "late"}]}',
        )

    @given(
        st.lists(st.text()),
        st.integers(min_value=0, max_value=2),
        st.lists(st.text(), max_size=3),
    )
    def test_fuzz_report_from_lines(
        self, lines: list[str], code: int, notes: list[str]
    ) -> None:
        """Any lines, code and notes round-trip through one line of JSON with that code."""
        made = cw_status.report_json(
            cw_status.report_from_lines("sampletool", code, lines, notes=notes)
        )
        loaded_notes = [
            row[1] for row in json.loads(made)["rows"] if row[0] == "discovery"
        ]
        self.assertEqual(loaded_notes, notes)
        self.assertNotIn("\n", made)
        self.assertTrue(made.isascii())
        loaded = json.loads(made)
        self.assertEqual(list(loaded), KEYS)
        self.assertEqual(loaded["exit_code"], code)


class OffReportTest(unittest.TestCase):
    """The report of an agent the user switched off: exit 0, verdict off."""

    def test_the_agreed_off_values(self) -> None:
        self.assertEqual(
            ("off", "off (switched off)"),
            (cw_status.OFF_VERDICT, cw_status.OFF_SUMMARY),
        )

    def test_off_report_exits_zero_with_the_off_verdict(self) -> None:
        report = cw_status.off_report("crashkeep")
        self.assertEqual(0, report.exit_code)
        self.assertEqual("off", report.verdict)
        wire = json.loads(cw_status.report_json(report))
        self.assertEqual(
            ("off", "off (switched off)", 0),
            (wire["verdict"], wire["summary"], wire["exit_code"]),
        )
        self.assertEqual(list(wire), KEYS)

    def test_off_report_keeps_its_rows(self) -> None:
        rows = (("device a", "off devicectl"),)
        wire = json.loads(
            cw_status.report_json(cw_status.off_report("devicepull", rows))
        )
        self.assertEqual([["device a", "off devicectl"]], wire["rows"])

    def test_off_with_reasons_is_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "off report"):
            cw_status.StatusReport(
                "t", (), (cw_status.Reason(cw_status.CANNOT_JUDGE, "x"),), off=True
            )

    def test_a_plain_report_still_reads_healthy(self) -> None:
        self.assertEqual("healthy", cw_status.StatusReport("t", (), ()).verdict)

    def test_each_plain_verdict_is_its_exit_codes_word(self) -> None:
        cases = (
            ((), "healthy"),
            ((Reason(cw_status.NEEDS_ATTENTION, "a"),), "needs attention"),
            ((Reason(cw_status.CANNOT_JUDGE, "c"),), "cannot judge"),
        )
        for reasons, verdict in cases:
            with self.subTest(verdict=verdict):
                self.assertEqual(verdict, _report(*reasons).verdict)


if __name__ == "__main__":
    unittest.main()

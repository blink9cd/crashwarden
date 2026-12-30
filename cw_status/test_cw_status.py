#!/usr/bin/env python3
"""Tests for cw_status: a tool's text verdict as the shared status report.

The report itself is `status_report`'s, tested there; the cases here hold the parts of it the
crashwarden commands and their readers rely on. Every case builds its report from invented
rows and reasons; nothing reads a tool's state.

Entry point assumptions: standalone, or discovered by the folder's gate. The insert below
reaches the subject beside this file, never the working directory.
"""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from typing import Any

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

_HERE = Path(__file__).resolve().parent
# The library sits under `utilities/` in the source tree and flat at the root in the
# published layout, so each folder above this one is looked in both ways.
sys.path[:0] = [
    str(folder)
    for base in _HERE.parents[:3]
    for name in ("status_report", "atomic_write")
    for folder in (base / "utilities" / name, base / name)
    if folder.is_dir()
]
sys.path.insert(0, str(_HERE))

import atomic_write  # noqa: E402 - import follows the sys.path bootstrap above
import cw_status  # noqa: E402 - import follows the sys.path bootstrap above
import status_report  # noqa: E402 - as above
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
LATE = Reason(cw_status.CANNOT_JUDGE, "launchd was slow", timed_out=True)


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
        self.assertEqual(cw_status.EXIT_TIMED_OUT, 75)

    def test_the_report_is_the_shared_one_and_not_a_copy(self) -> None:
        for name in ("Reason", "StatusReport", "report_json", "off_report"):
            with self.subTest(name=name):
                self.assertIs(getattr(cw_status, name), getattr(status_report, name))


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
            ((LATE,), 75),
            ((LATE, ATTENTION), 1),
            ((LATE, UNJUDGED), 2),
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

    def test_the_worst_reason_sets_the_verdict_and_the_summary(self) -> None:
        made = json.loads(cw_status.report_json(_report(ATTENTION, UNJUDGED)))
        self.assertEqual(list(made), KEYS)
        self.assertEqual(made["exit_code"], 2)
        self.assertEqual(made["verdict"], "cannot judge")
        self.assertEqual(made["summary"], UNJUDGED.text)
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
        for code in (1, 2, 75):
            with self.subTest(code=code):
                report = cw_status.report_from_lines("sampletool", code, [])
                self.assertEqual(report.exit_code, code)
                self.assertEqual(len(report.reasons), 1)
                self.assertIn(f"exit {code}", report.reasons[0].text)

    def test_late_reads_alone_are_a_timeout(self) -> None:
        report = cw_status.report_from_lines("sampletool", 75, [], late=["slow"])
        self.assertEqual(
            report.reasons, (Reason("cannot judge", "slow", timed_out=True),)
        )
        self.assertEqual(report.exit_code, 75)

    def test_a_late_read_beside_a_problem_changes_neither_code_nor_summary(
        self,
    ) -> None:
        for code in (1, 2):
            with self.subTest(code=code):
                report = cw_status.report_from_lines("t", code, ["bad"], late=["slow"])
                made = json.loads(cw_status.report_json(report))
                self.assertEqual((made["exit_code"], made["summary"]), (code, "bad"))
                self.assertEqual(len(made["reasons"]), 2)

    def test_a_healthy_code_with_a_late_read_is_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "late"):
            cw_status.report_from_lines("sampletool", 0, ["ok"], late=["slow"])

    def test_any_other_code_raises(self) -> None:
        for code in (-1, 3, 74, 127):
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
        st.sampled_from((0, 1, 2, 75)),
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


class MarkedJsonTest(unittest.TestCase):
    """`marked_json`: the same object, with what a tray needs to keep a seen problem quiet."""

    def marked(self, report: StatusReport, **options: Any) -> dict[str, Any]:
        """`report` printed marked, parsed back."""
        parsed: dict[str, Any] = json.loads(cw_status.marked_json(report, **options))
        return parsed

    def test_it_only_adds_to_the_plain_object(self) -> None:
        plain = json.loads(cw_status.report_json(_report(ATTENTION)))
        made = self.marked(_report(ATTENTION))
        self.assertEqual(made["reasons"][0].pop("cause"), ATTENTION.text)
        self.assertEqual(made, plain)

    def test_a_healthy_or_off_report_is_the_plain_object(self) -> None:
        for report in (_report(), cw_status.off_report("sampletool")):
            with self.subTest(verdict=report.verdict):
                self.assertEqual(
                    cw_status.marked_json(report), cw_status.report_json(report)
                )

    def test_a_mark_gives_the_cause_and_the_snooze(self) -> None:
        marks = {
            ATTENTION.text: cw_status.Mark("a new signature", snooze="AAAA1234"),
            "a line not printed": cw_status.Mark("unused"),
        }
        made = self.marked(_report(ATTENTION, UNJUDGED), marks=marks)
        self.assertEqual(made["reasons"][0]["cause"], "a new signature")
        self.assertEqual(made["reasons"][0]["snooze"], "AAAA1234")
        self.assertEqual(made["reasons"][1]["cause"], UNJUDGED.text)
        self.assertNotIn("snooze", made["reasons"][1])
        self.assertNotIn("partial", made)

    def test_a_late_reason_has_no_cause_and_makes_the_answer_partial(self) -> None:
        made = self.marked(_report(ATTENTION, LATE))
        self.assertTrue(made["reasons"][1]["late"])
        self.assertNotIn("cause", made["reasons"][1])
        self.assertNotIn("late", made["reasons"][0])
        self.assertIs(made["partial"], True)

    def test_a_mark_with_several_causes_lists_each(self) -> None:
        marks = {ATTENTION.text: cw_status.Mark("both", causes=("one", "two"))}
        made = self.marked(_report(ATTENTION, UNJUDGED), marks=marks)
        self.assertEqual(made["reasons"][0]["causes"], ["one", "two"])
        # A reader too old for the list still finds one cause for the whole reason.
        self.assertEqual(made["reasons"][0]["cause"], "both")
        self.assertNotIn("causes", made["reasons"][1])

    def test_a_tray_is_told_where_to_reinstall_and_never_a_command(self) -> None:
        for said, shown in (
            (
                "the plist moved; reinstall it",
                "the plist moved; open Setup in Crashwarden to reinstall it",
            ),
            (
                "no install time; run --mode install again to start the clock",
                "no install time; open Setup in Crashwarden to reinstall it",
            ),
            ("it says to reinstall it, twice", "it says to reinstall it, twice"),
        ):
            with self.subTest(said=said):
                report = cw_status.report_from_lines("t", 1, (said,))
                made = self.marked(report)
                self.assertEqual(made["reasons"][0]["text"], shown)
                self.assertEqual(made["summary"], shown)
                # The cause is the tool's own line, so the wording never makes a new one.
                self.assertEqual(made["reasons"][0]["cause"], said)

    def test_a_caller_can_say_its_answer_is_partial(self) -> None:
        self.assertIs(self.marked(_report(ATTENTION), partial=True)["partial"], True)

    def test_the_devices_out_of_reach_are_named_only_when_there_are_any(self) -> None:
        made = self.marked(_report(), unreachable=("d1",))
        self.assertEqual(made["unreachable"], ["d1"])
        self.assertNotIn("unreachable", self.marked(_report()))

    def test_a_steady_error_drops_only_a_staging_names_random_part(self) -> None:
        words = "PermissionError: [Errno 13] Permission denied: '/a/{}'"
        one = words.format(".sample.ips.0123456789abcdef.partial")
        two = words.format(".sample.ips.fedcba9876543210.partial")
        self.assertEqual(cw_status.steady_error(one), cw_status.steady_error(two))
        other = words.format(".other.ips.0123456789abcdef.partial")
        self.assertNotEqual(cw_status.steady_error(one), cw_status.steady_error(other))
        plain = words.format("0123456789abcdef.ips")
        self.assertEqual(cw_status.steady_error(plain), plain)

    def test_the_staging_name_is_atomic_writes_own(self) -> None:
        name = atomic_write.staging_name("sample.ips", "0123456789abcdef")
        self.assertNotIn("0123456789abcdef", cw_status.steady_error(name))
        self.assertEqual(atomic_write._STAGING_NAME_BYTES * 2, 16)


class TextLinesTest(unittest.TestCase):
    """`text_lines`: what is no reason stands under a heading, so no reader takes it for one."""

    def test_late_reads_and_notes_follow_under_their_headings(self) -> None:
        self.assertEqual(
            cw_status.text_lines(
                ("a fault",), late=("a late read",), notes=("a note",)
            ),
            ("a fault", "Ran out of time:", "a late read", "Notes:", "a note"),
        )

    def test_a_failed_read_stands_under_its_own_heading_before_the_late_ones(
        self,
    ) -> None:
        self.assertEqual(
            cw_status.text_lines(("a fault",), unread=("refused",), late=("slow",)),
            ("a fault", "Could not read:", "refused", "Ran out of time:", "slow"),
        )

    def test_a_failed_read_alone_is_led_by_a_reason(self) -> None:
        # The status fails for it, so a reader must find a line that says why.
        lines = cw_status.text_lines((), unread=("refused",))
        self.assertEqual(lines, (cw_status.UNREAD_ONLY, "Could not read:", "refused"))
        printed = "".join(f"t: {line}\n" for line in lines)
        self.assertEqual(cw_status.headline(printed), f"t: {cw_status.UNREAD_ONLY}")
        self.assertEqual(cw_status.headline("t: Could not read:\nt: x\n"), "t: x")

    def test_a_heading_with_nothing_under_it_is_not_printed(self) -> None:
        self.assertEqual(cw_status.text_lines(("a fault",)), ("a fault",))

    def test_a_line_that_sums_up_several_is_printed_as_one_for_each(self) -> None:
        # A reader of the text knows a failure by its line, and has nothing else.
        marks = {
            "2 faults, first: a": cw_status.Mark("both", lines=("fault a", "fault b")),
            "plain": cw_status.Mark("its cause"),
        }
        self.assertEqual(
            cw_status.text_lines(
                ("2 faults, first: a", "plain", "bare"), marks=marks, notes=("n",)
            ),
            ("fault a", "fault b", "plain", "bare", "Notes:", "n"),
        )

    def test_the_headline_passes_over_a_leading_heading(self) -> None:
        late = "t: Ran out of time:\nt: a late read\n"
        self.assertEqual(cw_status.headline(late), "t: a late read")
        self.assertEqual(cw_status.headline("Ran out of time:\nraw\n"), "raw")
        self.assertEqual(cw_status.headline("t: a fault\nt: more\n"), "t: a fault")
        self.assertEqual(
            cw_status.headline("t: error mentioning Notes:\nt: second\n"),
            "t: error mentioning Notes:",
        )
        self.assertEqual(cw_status.headline(""), "")
        self.assertEqual(cw_status.headline("t: Notes:\n"), "")


if __name__ == "__main__":
    unittest.main()

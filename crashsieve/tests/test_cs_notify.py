"""Tests for cs_notify: the alert text, its folding and bounds, and the osascript argv.

The process runner is always a fake, so no test shows a notification.
"""

from __future__ import annotations

import subprocess
import unittest
from collections.abc import Sequence
from pathlib import Path

import cs_libs

# cs_notify imports stdio_utf8 and bounded_run, which only cs_libs puts on sys.path.
cs_libs.install(Path(cs_libs.__file__))

import cs_notify  # noqa: E402 - needs the library path installed above
from cs_notify import BURST, LEAD, NEW, Finding  # noqa: E402 - as above

SIG = "0123456789ab"
BURST_ID = "fedcba987654"
NEW_ONE = Finding(NEW, SIG, "samplecrash", "EXC_BAD_ACCESS", 1)
A_BURST = Finding(BURST, BURST_ID, "samplecrash", "", 2)
A_LEAD = Finding(LEAD, SIG, "othertool", "EXC_CRASH", 3)


class FakeRun:
    """A run seam that records each argv and answers with a fixed exit code or error."""

    def __init__(self, code: int = 0, error: Exception | None = None) -> None:
        """Answer `code`, or raise `error` when one is given."""
        self.code, self.error = code, error
        self.calls: list[list[str]] = []

    def __call__(self, argv: Sequence[str], timeout: float) -> int:
        """Record `argv`; raise or answer."""
        self.calls.append(list(argv))
        if self.error is not None:
            raise self.error
        return self.code


class TextTest(unittest.TestCase):
    """finding_text, look_command, bounded, alert_message and failure_message."""

    def test_each_kind_reads_as_its_own_line(self) -> None:
        self.assertEqual(
            cs_notify.finding_text(NEW_ONE),
            f"new: samplecrash EXC_BAD_ACCESS ({SIG})",
        )
        self.assertEqual(
            cs_notify.finding_text(A_BURST),
            f"possible memory corruption in samplecrash, 2 signatures (burst {BURST_ID})",
        )
        self.assertEqual(
            cs_notify.finding_text(A_LEAD),
            f"open lead seen again: othertool EXC_CRASH ({SIG}), 3 reports",
        )

    def test_report_fields_are_spelled_safe(self) -> None:
        text = cs_notify.finding_text(
            Finding(NEW, SIG, "evil\nname\x1b[31m", "EXC\ud800", 1)
        )
        for unsafe in ("\n", "\x1b", "\ud800"):
            self.assertNotIn(unsafe, text)

    def test_one_finding_names_its_own_sweep_and_several_the_whole_one(self) -> None:
        sweep = "crashsieve.py --mode sweep"
        self.assertEqual(
            cs_notify.look_command([NEW_ONE]), f"{sweep} --signature {SIG}"
        )
        self.assertEqual(cs_notify.look_command([A_LEAD]), f"{sweep} --signature {SIG}")
        self.assertEqual(
            cs_notify.look_command([A_BURST]), f"{sweep} --burst {BURST_ID}"
        )
        self.assertEqual(cs_notify.look_command([NEW_ONE, A_BURST]), sweep)

    def test_bounded_cuts_only_past_the_limit(self) -> None:
        self.assertEqual(cs_notify.bounded("abcd", 4), "abcd")
        self.assertEqual(cs_notify.bounded("abcde", 4), "abc" + cs_notify.ELLIPSIS)

    def test_one_finding_is_one_line_and_its_command(self) -> None:
        self.assertEqual(
            cs_notify.alert_message([NEW_ONE], fresh=False),
            f"new: samplecrash EXC_BAD_ACCESS ({SIG}). "
            f"Look: crashsieve.py --mode sweep --signature {SIG}",
        )

    def test_several_findings_fold_into_the_first_few_and_a_count(self) -> None:
        message = cs_notify.alert_message(
            [NEW_ONE, A_LEAD, A_BURST, NEW_ONE], fresh=False
        )
        self.assertIn("; and 1 more. Look: crashsieve.py --mode sweep", message)
        self.assertEqual(message.count("new: "), 1)

    def test_a_fresh_record_says_so_first(self) -> None:
        message = cs_notify.alert_message([NEW_ONE], fresh=True)
        self.assertTrue(message.startswith(cs_notify.FRESH_NOTE + " "))

    def test_a_long_name_is_cut_but_the_command_is_kept(self) -> None:
        long = Finding(NEW, SIG, "p" * 500, "EXC_BAD_ACCESS", 1)
        message = cs_notify.alert_message([long], fresh=True)
        self.assertLessEqual(len(message), cs_notify.MESSAGE_LIMIT)
        self.assertIn(cs_notify.ELLIPSIS, message)
        self.assertTrue(message.endswith(f"--signature {SIG}"))

    def test_a_sourcewarden_lead_is_named_as_a_possible_match(self) -> None:
        matched = Finding(
            NEW, SIG, "samplecrash", "EXC_BAD_ACCESS", 1, sourcewarden_lead="ns::f"
        )
        self.assertEqual(
            cs_notify.alert_message([matched], fresh=False),
            f"new: samplecrash EXC_BAD_ACCESS ({SIG}), may match sourcewarden lead "
            f"ns::f. Look: crashsieve.py --mode sweep --signature {SIG}",
        )
        bucketed = Finding(NEW, SIG, "p", "E", 1, "fuzz", sourcewarden_lead="g")
        self.assertEqual(
            cs_notify.finding_text(bucketed),
            f"new fuzz crash: p E ({SIG}), may match sourcewarden lead g",
        )

    def test_a_long_sourcewarden_function_is_shortened_and_spelled_safe(self) -> None:
        name = "a\x1b" + "b" * 300
        text = cs_notify.finding_text(
            Finding(NEW, SIG, "p", "E", 1, sourcewarden_lead=name)
        )
        self.assertNotIn("\x1b", text)
        phrase = text.split("may match sourcewarden lead ", 1)[1]
        self.assertEqual(len(phrase), cs_notify.SOURCEWARDEN_LEAD_SHOWN)
        self.assertTrue(phrase.endswith(cs_notify.ELLIPSIS))
        message = cs_notify.alert_message(
            [Finding(NEW, SIG, "p" * 300, "E", 1, sourcewarden_lead=name)], fresh=True
        )
        self.assertLessEqual(len(message), cs_notify.MESSAGE_LIMIT)
        self.assertTrue(message.endswith(f"--signature {SIG}"))

    def test_the_failure_message_names_the_reason_and_the_status_mode(self) -> None:
        self.assertEqual(
            cs_notify.failure_message("the store is missing"),
            "Alerts are not working: the store is missing. "
            "Run crashsieve.py --mode status.",
        )


class NotifyTest(unittest.TestCase):
    """notify hands osascript the text as argv items, and reports what it answered."""

    def test_the_text_travels_as_argv_items_after_end_of_options(self) -> None:
        run = FakeRun()
        self.assertTrue(cs_notify.notify("t", 'a "quoted" -x', run=run))
        (argv,) = run.calls
        self.assertEqual(argv[0], cs_notify.OSASCRIPT)
        self.assertEqual(argv[-3:], ["--", "t", 'a "quoted" -x'])

    def test_a_refusal_or_an_error_is_false(self) -> None:
        for run in (
            FakeRun(code=1),
            FakeRun(error=OSError("no osascript")),
            FakeRun(error=subprocess.TimeoutExpired(cs_notify.OSASCRIPT, 1.0)),
        ):
            with self.subTest(run=run.code):
                self.assertFalse(cs_notify.notify("t", "m", run=run))


if __name__ == "__main__":
    unittest.main()

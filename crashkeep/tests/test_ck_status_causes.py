"""Tests for the causes status gives a tray: the same while one failure lasts, else new.

A tray keeps an acknowledged problem quiet by its cause, so each kind of problem owes two
checks, on the lines crashkeep really writes: the same failure read again, later, or after
another run keeps its cause, and a different failure never shares it.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import ck_state
import ck_status
from ck_state import RunRecord
from ck_status import StatusFacts, Verdict, judge
from launchd_agent import AgentState

FINISHED = datetime(2021, 3, 4, 5, 6, 7, tzinfo=timezone.utc)
MB = 1024 * 1024
WARN_MB = 500
DENIED = (
    "/x/a.ips: PermissionError: [Errno 13] Permission denied: '/y/.a.ips.{}.partial'"
)


def record(finished: datetime = FINISHED, **changes: object) -> RunRecord:
    """A clean run's record that finished at `finished`, with `changes`."""
    made = RunRecord(finished.isoformat(), 1, 2, 3, 0, (), ())
    return replace(made, **changes)  # type: ignore[arg-type]  # each a field of the record


def facts(run: RunRecord | None, **changes: object) -> StatusFacts:
    """Facts an hour after FINISHED with `run` as the last run, and `changes`."""
    made = StatusFacts(
        agent=AgentState.LOADED,
        record=run,
        archive_bytes=MB,
        warn_size_mb=WARN_MB,
        now=FINISHED + timedelta(hours=1),
    )
    return replace(made, **changes)  # type: ignore[arg-type]  # each a field of the facts


def causes(judged: Verdict) -> list[str]:
    """Each reason's cause, as the JSON a tray reads gives it."""
    with tempfile.TemporaryDirectory() as state:
        made = json.loads(ck_status.status_json("crashkeep", judged, Path(state)))
    return [reason["cause"] for reason in made["reasons"]]


def failed_causes(run: RunRecord) -> set[str]:
    """Each cause a tray acknowledges `run`'s failed copies by."""
    with tempfile.TemporaryDirectory() as state:
        text = ck_status.status_json("crashkeep", judge(facts(run)), Path(state))
    (reason,) = json.loads(text)["reasons"]
    return set(reason["causes"])


def is_partial(judged: Verdict) -> bool:
    """Whether the JSON a tray reads says the answer is partial."""
    with tempfile.TemporaryDirectory() as state:
        made = json.loads(ck_status.status_json("crashkeep", judged, Path(state)))
    return made.get("partial", False) is True


class SameFailureTest(unittest.TestCase):
    """What changes by itself is in no cause."""

    def test_the_next_run_failing_the_same_way_keeps_the_cause(self) -> None:
        def failing(finished: datetime, token: str) -> RunRecord:
            line = DENIED.format(token)
            return record(finished, failed=1, failures=(line,))

        first = judge(facts(failing(FINISHED, "0123456789abcdef")))
        later = judge(
            facts(failing(FINISHED + timedelta(minutes=30), "fedcba9876543210"))
        )
        # The line names the failure and not the run, for a reader that has only the text.
        self.assertEqual(first.lines, later.lines)
        self.assertNotIn(FINISHED.isoformat(), first.lines[0])
        self.assertEqual(causes(first), causes(later))

    def test_failures_listed_in_another_order_keep_the_cause(self) -> None:
        one = judge(facts(record(failed=2, failures=("/x: a", "/y: b"))))
        two = judge(facts(record(failed=2, failures=("/y: b", "/x: a"))))
        self.assertEqual(causes(one), causes(two))

    def test_a_run_long_overdue_keeps_the_cause(self) -> None:
        week, fortnight = (
            judge(facts(record(), now=FINISHED + timedelta(days=days)))
            for days in (7, 14)
        )
        self.assertEqual(causes(week), causes(fortnight))
        self.assertNotIn("ago", causes(week)[0])

    def test_an_archive_growing_inside_one_step_keeps_the_cause(self) -> None:
        over = judge(facts(record(), archive_bytes=WARN_MB * MB + 1))
        most = judge(facts(record(), archive_bytes=2 * WARN_MB * MB - 1))
        self.assertNotEqual(over.lines, most.lines)
        self.assertEqual(causes(over), causes(most))
        self.assertEqual(causes(over), ["the archive passed 500 MB"])


class FailedCopiesTest(unittest.TestCase):
    """One line for every failed copy, and a cause for each."""

    def test_one_clearing_never_brings_the_rest_back(self) -> None:
        two = failed_causes(record(failed=2, failures=("/x: a", "/y: b")))
        self.assertEqual(len(two), 2)
        for line in ("/x: a", "/y: b"):
            with self.subTest(left=line):
                left = failed_causes(record(failed=1, failures=(line,)))
                self.assertEqual(len(left), 1)
                self.assertLess(left, two)

    def test_another_failed_report_is_new(self) -> None:
        seen = failed_causes(record(failed=1, failures=("/x: a",)))
        for run in (
            record(failed=2, failures=("/x: a", "/y: b")),
            record(failed=1, failures=("/y: b",)),
            record(failed=1, failures=("/x: denied",)),
            record(failed=2, failures=("/x: a",)),
            record(failed=1),
        ):
            with self.subTest(run=run):
                self.assertTrue(failed_causes(run) - seen)

    def test_those_past_the_ones_kept_share_one_cause(self) -> None:
        kept = tuple(f"/{n}: a" for n in range(ck_state.MAX_FAILURES_KEPT))
        most = failed_causes(record(failed=len(kept), failures=kept))
        over = failed_causes(record(failed=len(kept) + 7, failures=kept))
        (rest,) = over - most
        self.assertIn("7 more", rest)
        more = failed_causes(record(failed=len(kept) + 8, failures=kept))
        self.assertTrue(more - over)

    def test_the_text_has_a_line_for_each_and_one_for_the_rest(self) -> None:
        # Watchpost knows a failure by its line, so a second must not stand behind a first.
        def text(failed: int, *failures: str) -> tuple[str, ...]:
            run = record(failed=failed, failures=failures)
            return ck_status.text_lines(judge(facts(run)))

        self.assertEqual(text(1, "/x: a"), ("failed to keep a report: /x: a",))
        self.assertEqual(
            text(2, "/y: b", "/x: a"),
            ("failed to keep a report: /x: a", "failed to keep a report: /y: b"),
        )
        most = ck_state.MAX_FAILURES_KEPT
        many = text(most + 7, *(f"/{n}: a" for n in range(most)))
        self.assertEqual(len(many), most + 1)
        self.assertEqual(
            many[-1], "failed to keep 7 more report(s), with no detail kept"
        )
        self.assertEqual(text(2), ("failed to keep 2 report(s), with no detail kept",))

    def test_two_failures_with_the_same_words_are_still_two(self) -> None:
        one = failed_causes(record(failed=1, failures=("/x: a",)))
        two = failed_causes(record(failed=2, failures=("/x: a", "/x: a")))
        self.assertTrue(two - one)

    def test_the_line_is_still_one_sentence(self) -> None:
        judged = judge(facts(record(failed=2, failures=("/y: b", "/x: a"))))
        self.assertEqual(judged.lines, ("failed to keep 2 report(s), first: /x: a",))


class NewFailureTest(unittest.TestCase):
    """What a person has not seen has a cause of its own."""

    def test_a_long_failures_end_still_tells(self) -> None:
        head = "/x/" + "a" * 300
        one = judge(facts(record(failed=1, failures=(f"{head}: one",))))
        two = judge(facts(record(failed=1, failures=(f"{head}: two",))))
        self.assertNotEqual(causes(one), causes(two))

    def test_the_archive_passing_the_next_step_is_new(self) -> None:
        sizes = (WARN_MB * MB + 1, 2 * WARN_MB * MB, 3 * WARN_MB * MB)
        steps = [
            causes(judge(facts(record(), archive_bytes=size)))[0] for size in sizes
        ]
        self.assertEqual(
            steps, [f"the archive passed {n} MB" for n in (500, 1000, 1500)]
        )

    def test_a_second_overdue_stretch_is_new(self) -> None:
        now = FINISHED + timedelta(days=30)
        one = judge(facts(record(), now=now))
        two = judge(facts(record(FINISHED + timedelta(days=9)), now=now))
        self.assertNotEqual(causes(one), causes(two))

    def test_each_reason_has_its_own_cause(self) -> None:
        run = record(failed=1, failures=("/x: a",), unreadable=("/src: denied",))
        judged = judge(
            facts(run, archive_bytes=WARN_MB * MB + 1, attention=("reinstall it",))
        )
        found = causes(judged)
        self.assertEqual(len(found), 4)
        self.assertEqual(len(set(found)), 4)


class PartialTest(unittest.TestCase):
    """An answer that stopped early says so, so nothing it leaves out reads as mended."""

    def test_a_whole_answer_is_not_partial(self) -> None:
        self.assertFalse(is_partial(judge(facts(record(failed=1)))))

    def test_a_malformed_record_judges_no_run(self) -> None:
        self.assertTrue(is_partial(judge(facts(None, record_malformed=True))))

    def test_an_absent_agent_ends_the_judging(self) -> None:
        self.assertTrue(is_partial(judge(facts(record(), agent=AgentState.ABSENT))))

    def test_no_run_yet_ends_the_judging(self) -> None:
        self.assertTrue(is_partial(judge(facts(None))))


class SpelledCauseTest(unittest.TestCase):
    """A mark is found by the line as printed, a control character spelled out."""

    def test_a_marked_line_with_a_control_character_keeps_its_mark(self) -> None:
        judged = judge(facts(record(failed=1, failures=("/x\\x1b: a",))))
        self.assertNotIn(FINISHED.isoformat(), causes(judged)[0])
        self.assertEqual(ck_state.shown(judged.lines[0]), judged.lines[0])

    def test_a_raw_control_character_never_reaches_the_text(self) -> None:
        judged = judge(facts(record(failed=1, failures=("/x\x1b: a",))))
        self.assertEqual(
            ck_status.text_lines(judged), ("failed to keep a report: /x\\x1b: a",)
        )


if __name__ == "__main__":
    unittest.main()

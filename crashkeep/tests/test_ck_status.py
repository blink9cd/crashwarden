"""Tests for ck_status: facts judged into exit 0, 1 or 2, and the archive's size."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

import ck_status
from ck_state import RunRecord
from ck_status import EXIT_ATTENTION, EXIT_HEALTHY, EXIT_UNJUDGED, StatusFacts, judge
from launchd_agent import AgentState

FINISHED = datetime(2021, 3, 4, 5, 6, 7, tzinfo=timezone.utc)
GOOD = RunRecord(FINISHED.isoformat(), 1, 2, 3, 0, (), ())
#: An hour after GOOD finished: a fresh record.
NOW = FINISHED + timedelta(hours=1)
MB = 1024 * 1024
WARN_MB = 500
#: Checked off Windows only, where `os.geteuid` exists; mypy narrows on the platform test.
_IS_ROOT = sys.platform != "win32" and os.geteuid() == 0
#: A mode of 0 denies nothing to root, and Windows ignores a directory's POSIX mode.
_MODE_DENIES_NOTHING = _IS_ROOT or sys.platform == "win32"
#: Creating a symlink on Windows needs a privilege a test cannot assume.
_NO_SYMLINKS = sys.platform == "win32"


def facts(
    agent: AgentState = AgentState.LOADED,
    record: RunRecord | None = GOOD,
    size: int = MB,
    now: datetime = NOW,
    *,
    malformed: bool = False,
) -> StatusFacts:
    """Healthy facts, with any one of them changed."""
    return StatusFacts(
        agent=agent,
        record=record,
        archive_bytes=size,
        warn_size_mb=WARN_MB,
        now=now,
        record_malformed=malformed,
    )


def finished_at(finished: str) -> RunRecord:
    """A good record that finished at `finished`."""
    return RunRecord(finished, 1, 2, 3, 0, (), ())


class JudgeTest(unittest.TestCase):
    """judge over each status fact it decides.

    The agent's state, a missing record, failed copies, unreadable sources, and the
    archive's size. The record's age is StaleRecordTest's; a missing or invalid config and
    an unreadable record are decided before judge runs, in test_ck_cli.
    """

    def test_healthy_names_the_last_run_and_the_archive_size(self) -> None:
        """A healthy verdict is one line naming the last run and the archive's size."""
        verdict = judge(facts())
        self.assertEqual(verdict.code, EXIT_HEALTHY)
        self.assertEqual(len(verdict.lines), 1)
        self.assertIn("2021-03-04T05:06:07", verdict.lines[0])
        self.assertIn("1.0 MB", verdict.lines[0])

    def test_not_installed_and_never_run_are_unjudged(self) -> None:
        """An absent agent, or no record, exits 2 with one line saying which."""
        absent = judge(facts(agent=AgentState.ABSENT))
        never = judge(facts(record=None))
        self.assertEqual(absent.code, EXIT_UNJUDGED)
        self.assertEqual(never.code, EXIT_UNJUDGED)
        self.assertIn("not installed", absent.lines[0])
        self.assertIn("no recorded run", never.lines[0])

    def test_a_malformed_record_needs_attention_not_never_run(self) -> None:
        """A record that is there but cannot be parsed is exit 1 with a reason line."""
        verdict = judge(facts(record=None, malformed=True))
        self.assertEqual(verdict.code, EXIT_ATTENTION)
        self.assertEqual(len(verdict.lines), 1)
        self.assertIn("malformed", verdict.lines[0])

    def test_each_problem_needs_attention_with_one_line_each(self) -> None:
        """Failed copies, each unreadable source and the size are one line apiece."""
        bad = RunRecord(
            GOOD.finished,
            0,
            0,
            0,
            2,
            ("/x: Permission denied", "/z: gone"),
            ("/y: boom",),
        )
        verdict = judge(facts(record=bad, size=600 * MB))
        self.assertEqual(verdict.code, EXIT_ATTENTION)
        self.assertEqual(len(verdict.lines), 4)
        self.assertIn("/y: boom", verdict.lines[0])
        self.assertIn("/x: Permission denied", verdict.lines[1])
        self.assertIn("/z: gone", verdict.lines[2])
        self.assertIn("600.0 MB", verdict.lines[3])

    def test_lines_from_an_earlier_record_cannot_print_raw_escapes(self) -> None:
        """A record written before failure lines were spelled out is spelled out here."""
        bad = RunRecord(
            "2021\x1b[2J", 0, 0, 0, 1, ("/x\x1b]0;t\x07: gone",), ("/y\nforged",)
        )
        verdict = judge(facts(record=bad))
        self.assertEqual(verdict.code, EXIT_ATTENTION)
        for line in verdict.lines:
            self.assertNotIn("\x1b", line)
            self.assertNotIn("\n", line)
            self.assertNotIn("\x07", line)
        self.assertTrue(any("/y\\x0aforged" in line for line in verdict.lines))

    def test_a_finish_time_is_spelled_out(self) -> None:
        verdict = judge(facts(record=replace(GOOD, finished=GOOD.finished + "\x1b")))
        self.assertNotIn("\x1b", "".join(verdict.lines))

    def test_a_failure_count_without_detail_still_needs_attention(self) -> None:
        """A record whose failure lines were not kept still reports the failed count."""
        verdict = judge(facts(record=RunRecord(GOOD.finished, 0, 0, 0, 3, (), ())))
        self.assertEqual(verdict.code, EXIT_ATTENTION)
        self.assertIn("3 report(s)", verdict.lines[0])
        self.assertIn("no detail kept", verdict.lines[0])

    def test_an_unknown_agent_state_needs_attention(self) -> None:
        """launchd's answer being unknown is a reason of its own."""
        verdict = judge(facts(agent=AgentState.UNKNOWN))
        self.assertEqual(verdict.code, EXIT_ATTENTION)
        self.assertEqual(len(verdict.lines), 1)

    def test_an_archive_exactly_at_the_warning_is_still_healthy(self) -> None:
        """The warning fires over warn_size_mb, compared in whole bytes, not at it."""
        self.assertEqual(judge(facts(size=WARN_MB * MB)).code, EXIT_HEALTHY)
        self.assertEqual(judge(facts(size=WARN_MB * MB + 1)).code, EXIT_ATTENTION)

    def test_one_byte_over_does_not_read_as_at_the_warning(self) -> None:
        """The size is rounded up, so an archive just over the warning reads as over it."""
        verdict = judge(facts(size=WARN_MB * MB + 1))
        self.assertIn("500.1 MB, over the 500 MB warning", verdict.lines[0])


class StaleRecordTest(unittest.TestCase):
    """A record that stops being renewed means the runs are failing before they record."""

    def test_a_record_older_than_the_bound_needs_attention(self) -> None:
        """Past STALE_AFTER the record is one line of attention, naming when it finished."""
        late = FINISHED + ck_status.STALE_AFTER + timedelta(seconds=1)
        verdict = judge(facts(now=late))
        self.assertEqual(verdict.code, EXIT_ATTENTION)
        self.assertEqual(len(verdict.lines), 1)
        self.assertIn("no run has recorded since", verdict.lines[0])
        self.assertIn(GOOD.finished, verdict.lines[0])

    def test_a_fresh_record_is_healthy(self) -> None:
        """An hour-old record is healthy."""
        self.assertEqual(judge(facts()).code, EXIT_HEALTHY)

    def test_a_record_just_under_the_bound_is_healthy(self) -> None:
        """One second short of STALE_AFTER is still fresh."""
        late = FINISHED + ck_status.STALE_AFTER - timedelta(seconds=1)
        self.assertEqual(judge(facts(now=late)).code, EXIT_HEALTHY)

    def test_the_bound_is_three_days(self) -> None:
        """Daily and at-login runs, with room for a Mac asleep over a weekend."""
        self.assertEqual(ck_status.STALE_AFTER, timedelta(days=3))

    def test_an_unparsable_finished_needs_attention(self) -> None:
        """A finished time that is not ISO 8601 cannot show the record is fresh."""
        verdict = judge(facts(record=finished_at("garbage")))
        self.assertEqual(verdict.code, EXIT_ATTENTION)
        self.assertEqual(len(verdict.lines), 1)
        self.assertIn("garbage", verdict.lines[0])

    def test_a_finished_without_an_offset_needs_attention(self) -> None:
        """A run always records its UTC offset; a time without one is not ours."""
        naive = FINISHED.replace(tzinfo=None).isoformat()
        verdict = judge(facts(record=finished_at(naive)))
        self.assertEqual(verdict.code, EXIT_ATTENTION)
        self.assertIn("cannot be read as a time", verdict.lines[0])

    def test_another_offset_is_compared_as_the_same_instant(self) -> None:
        """The age is an instant's difference, whatever offset each side carries."""
        east = FINISHED.astimezone(timezone(timedelta(hours=9))).isoformat()
        self.assertEqual(judge(facts(record=finished_at(east))).code, EXIT_HEALTHY)


class ArchiveBytesTest(unittest.TestCase):
    """archive_bytes over a temporary archive."""

    def setUp(self) -> None:
        """A temporary folder holding the archive."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.archive = self.root / "archive"
        (self.archive / "m").mkdir(parents=True)
        (self.archive / "m" / "a").write_bytes(b"12345")
        (self.archive / "b").write_bytes(b"12")

    def test_sums_every_file_and_a_missing_archive_is_zero(self) -> None:
        """Every regular file counts, nested or not; no archive yet is 0 bytes."""
        self.assertEqual(ck_status.archive_bytes(self.archive), 7)
        self.assertEqual(ck_status.archive_bytes(self.root / "missing"), 0)

    @unittest.skipIf(_NO_SYMLINKS, "symlinks need a privilege on Windows")
    def test_symlinks_are_not_followed_out_of_the_archive(self) -> None:
        """A link to a file or a folder outside the archive adds nothing."""
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "big").write_bytes(b"x" * 1000)
        (self.archive / "to-dir").symlink_to(outside, target_is_directory=True)
        (self.archive / "to-file").symlink_to(outside / "big")
        self.assertEqual(ck_status.archive_bytes(self.archive), 7)

    @unittest.skipIf(_MODE_DENIES_NOTHING, "a mode of 0 denies nothing here")
    def test_an_unreadable_subfolder_is_skipped_not_raised(self) -> None:
        """A subfolder that cannot be listed counts as nothing; the rest is summed."""
        sealed = self.archive / "m"
        os.chmod(sealed, 0)
        self.addCleanup(os.chmod, sealed, 0o700)
        self.assertEqual(ck_status.archive_bytes(self.archive), 2)

    def test_a_file_vanishing_mid_walk_counts_as_nothing(self) -> None:
        """A file listed by the walk but gone before its stat is 0 bytes, not an error."""
        self.assertEqual(ck_status.file_bytes(self.root / "vanished"), 0)
        self.assertEqual(ck_status.file_bytes(self.archive / "b"), 2)

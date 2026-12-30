#!/usr/bin/env python3
"""Tests for cw_windows: the scheduler seam, the awake clock, and the log for missing streams.

The process runner is replaced wherever Task Scheduler is asked, so no test reads or changes a
real task; the awake clock's one real read changes nothing.

Entry point assumptions: standalone, or discovered by the folder's gate.
"""

from __future__ import annotations

import io
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TextIO
from unittest import mock

_HERE = Path(__file__).resolve().parent
_LIBRARIES = ("agent_scheduler", "bounded_run", "schtasks_agent", "stdio_utf8")
# The libraries sit under `utilities/` in the source tree and flat at the root in the
# published layout, so each folder above this one is looked in both ways.
sys.path[:0] = [
    str(folder)
    for base in _HERE.parents[:3]
    for name in _LIBRARIES
    for folder in (base / "utilities" / name, base / name)
    if folder.is_dir()
]
sys.path.insert(0, str(_HERE))

import cw_windows  # noqa: E402 - import follows the sys.path bootstrap above
import schtasks_agent  # noqa: E402 - as above
import stdio_utf8  # noqa: E402 - as above
from agent_scheduler import JobReading, JobSpec, JobState, SchedulerError  # noqa: E402 - as above

LABEL = "local.sampletool"


class FakeScheduler:
    """A Scheduler holding one task in a given state."""

    label = "Task Scheduler task"

    def __init__(self, state: JobState) -> None:
        """Hold the task in `state`."""
        self.state = state
        #: Raised by a start; None lets it succeed.
        self.error: Exception | None = None

    def install(self, spec: JobSpec) -> None:
        """Never called here."""
        raise AssertionError(spec)

    def uninstall(self, name: str) -> None:
        """Never called here."""
        raise AssertionError(name)

    def read(self, name: str) -> JobReading:
        """The task's state, for the one label these tests use."""
        assert name == LABEL
        return JobReading(self.state, None, "")

    def set_enabled(self, name: str, enabled: bool) -> None:
        """Switch the task."""
        self.state = JobState.INSTALLED if enabled else JobState.DISABLED

    def start(self, name: str) -> None:
        """Raise what the test says, or do nothing."""
        assert name == LABEL
        if self.error is not None:
            raise self.error


class SchedulerTest(unittest.TestCase):
    """The handle's bound, down to the process runner, and what is asked of a task."""

    def test_the_callers_limit_reaches_the_runner(self) -> None:
        done = subprocess.CompletedProcess([], 0, '"t","N/A","Ready"\n', "")
        own = schtasks_agent.SCHTASKS_TIMEOUT_S
        for limit, expected in ((None, own), (own + 1, own), (own / 3, own / 3)):
            with (
                self.subTest(limit=limit),
                mock.patch.object(sys, "platform", "win32"),
                mock.patch.object(cw_windows, "run_bounded", return_value=done) as run,
            ):
                reading = cw_windows.real_scheduler(limit).read(LABEL)
                self.assertIs(reading.state, JobState.INSTALLED)
                self.assertEqual(run.call_args.kwargs["timeout"], expected)
                self.assertTrue(run.call_args.kwargs["hide_window"])

    def test_is_on_takes_an_unknown_answer_by_the_tasks_own_file(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            home = Path(folder)
            path = cw_windows.task_file(home, LABEL)
            self.assertEqual(
                path, home / "AppData" / "Local" / "LocalAgents" / f"{LABEL}.xml"
            )
            for state, without, beside_file in (
                (JobState.INSTALLED, True, True),
                (JobState.DISABLED, False, False),
                (JobState.ABSENT, False, False),
                (JobState.UNKNOWN, False, True),
            ):
                with self.subTest(state=state):
                    scheduler = FakeScheduler(state)
                    path.unlink(missing_ok=True)
                    self.assertIs(cw_windows.is_on(scheduler, home, LABEL), without)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(b"")
                    self.assertIs(cw_windows.is_on(scheduler, home, LABEL), beside_file)

    def test_the_default_archive_is_below_the_local_application_data(self) -> None:
        self.assertEqual(
            cw_windows.default_archive(Path("local")),
            Path("local", "crashwarden", "archive"),
        )

    def test_switch_needs_an_installed_task(self) -> None:
        scheduler = FakeScheduler(JobState.INSTALLED)
        cw_windows.switch(scheduler, LABEL, False)
        self.assertIs(scheduler.state, JobState.DISABLED)
        cw_windows.switch(scheduler, LABEL, True)
        self.assertIs(scheduler.state, JobState.INSTALLED)
        with self.assertRaisesRegex(SchedulerError, "no installed task; install it"):
            cw_windows.switch(FakeScheduler(JobState.ABSENT), LABEL, True)

    def test_start_first_run_says_why_it_was_not_confirmed(self) -> None:
        scheduler = FakeScheduler(JobState.INSTALLED)
        self.assertEqual(
            cw_windows.start_first_run(scheduler, LABEL, otherwise="later"),
            "the first run has started",
        )
        for error in (SchedulerError("not seen"), OSError("not seen")):
            scheduler.error = error
            self.assertEqual(
                cw_windows.start_first_run(scheduler, LABEL, otherwise="later"),
                "the first run could not be confirmed as started (not seen); later",
            )


class AwakeTest(unittest.TestCase):
    """The awake clock and the values recorded from it."""

    def test_the_difference_or_the_new_boots_own_time(self) -> None:
        cases = ((500, 200, 300), (200, 200, 0), (199, 200, 199), (0, 200, 0))
        for current, recorded, expected in cases:
            with self.subTest(current=current):
                self.assertEqual(cw_windows.awake_since(current, recorded), expected)

    def test_only_text_naming_a_time_with_its_offset_is_one(self) -> None:
        for text in ("2021-03-04T05:06:07+00:00", "2021-03-04T05:06:07-05:00"):
            with self.subTest(text=text):
                got = cw_windows.aware_time(text)
                assert got is not None
                self.assertEqual(got.isoformat(), text)
        for bad in ("2021-03-04T05:06:07", "2021-03-04", "", "x", "\ud800", 7, None):
            with self.subTest(bad=bad):
                self.assertIsNone(cw_windows.aware_time(bad))

    def test_old_by_the_clock_needs_three_days_and_an_hour_of_this_boot(self) -> None:
        now = datetime(2021, 3, 10, tzinfo=timezone.utc)
        days, second = timedelta(days=3), timedelta(seconds=1)
        hour = 3600
        for ago, awake, expected in (
            (days + second, hour + 1, True),
            (days, hour + 1, False),
            (days + second, hour, False),
            (timedelta(days=7), 0, False),
            (-timedelta(days=7), 90 * hour, False),
        ):
            with self.subTest(ago=ago, awake=awake):
                self.assertIs(
                    cw_windows.stopped_by_clock(now - ago, now=now, awake_s=awake),
                    expected,
                )

    def test_only_a_whole_count_no_longer_than_any_uptime_is_usable(self) -> None:
        ten_years = 10 * 365 * 24 * 3600
        for value in (0, 7, ten_years):
            with self.subTest(value=value):
                self.assertEqual(cw_windows.usable_awake_s(value), value)
        for bad in (ten_years + 1, -1, True, 1.5, "7", None):
            with self.subTest(value=bad):
                self.assertIsNone(cw_windows.usable_awake_s(bad))

    def test_the_real_value_exists_only_on_windows(self) -> None:
        value = cw_windows.real_awake_s()
        if sys.platform == "win32":
            assert value is not None
            self.assertGreater(value, 0)
        else:
            self.assertIsNone(value)


class WithLogTest(unittest.TestCase):
    """with_log, over a temporary state folder."""

    def setUp(self) -> None:
        """Make the temporary folder the default state folder sits in."""
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.default = self.root / "tool"
        self.log = self.default / "agent.log"

    def with_log(
        self, out: TextIO | None, err: TextIO | None, *argv: str
    ) -> tuple[TextIO, TextIO]:
        """The streams for `argv`, each opened log closed when the test ends."""
        streams = cw_windows.with_log(out, err, argv=argv, default_state=self.default)
        for stream in streams:
            self.addCleanup(stream.close)
        return streams

    def test_streams_that_exist_are_kept_and_nothing_is_written(self) -> None:
        out, err = io.StringIO(), io.StringIO()
        got = self.with_log(out, err)
        self.assertIs(got[0], out)
        self.assertIs(got[1], err)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_both_missing_share_the_default_folders_log_line_by_line(self) -> None:
        out, err = self.with_log(None, None)
        out.write("said\n")
        err.write("warned \udc80\n")
        # Read while still open: a run that is killed must leave what it said.
        self.assertEqual(self.log.read_bytes(), b"said\nwarned \\udc80\n")

    def test_one_missing_leaves_the_other(self) -> None:
        kept = io.StringIO()
        self.assertIs(self.with_log(kept, None)[0], kept)
        self.assertIs(self.with_log(None, kept)[1], kept)

    def test_the_named_state_folder_holds_the_log_in_either_spelling(self) -> None:
        for index, spell in enumerate(
            (lambda p: ("--state", str(p)), lambda p: (f"--state={p}",))
        ):
            with self.subTest(index=index):
                state = self.root / f"named-{index}"
                self.with_log(None, None, "--mode", "run", *spell(state))
                self.assertTrue((state / "agent.log").is_file())

    def test_a_state_option_with_no_value_uses_the_default(self) -> None:
        self.with_log(None, None, "--state")
        self.assertTrue(self.log.is_file())

    def test_state_option_stops_at_double_dash_and_ignores_flag_values(self) -> None:
        other = self.root / "ignored"
        self.with_log(None, None, "--", "--state", str(other))
        self.assertTrue(self.log.is_file())
        self.assertFalse(other.exists())
        self.with_log(None, None, "--state", "--mode", "run")
        self.assertFalse((self.root / "--mode").exists())

    def test_a_symlink_log_or_fstat_error_falls_back_and_closes_handle(self) -> None:
        self.default.mkdir()
        target = self.root / "target.log"
        target.write_bytes(b"")
        with mock.patch.object(Path, "is_symlink", return_value=True):
            out, _err = self.with_log(None, None)
            self.assertEqual(out.name, os.devnull)
        with mock.patch.object(os, "fstat", side_effect=OSError("boom")):
            out2, _err2 = self.with_log(None, None)
            self.assertEqual(out2.name, os.devnull)

    def test_a_log_past_its_bound_starts_afresh(self) -> None:
        self.default.mkdir()
        bound = cw_windows.MAX_LOG_BYTES
        for size, kept in ((bound, bound), (bound + 1, 0)):
            with self.subTest(size=size):
                self.log.write_bytes(b"x" * size)
                self.with_log(None, None)[0].write("new\n")
                self.assertEqual(self.log.stat().st_size, kept + len("new\n"))

    def test_a_restarted_log_keeps_an_overlapping_runs_lines(self) -> None:
        self.default.mkdir()
        self.log.write_bytes(b"x" * (cw_windows.MAX_LOG_BYTES + 1))
        first, _ = self.with_log(None, None)
        first.write("one\n")
        second, _ = self.with_log(None, None)
        second.write("two\n")
        first.write("three\n")
        self.assertEqual(self.log.read_bytes(), b"one\ntwo\nthree\n")

    def test_a_log_that_cannot_be_opened_does_not_stop_the_run(self) -> None:
        self.default.write_bytes(b"")
        out, _err = self.with_log(None, None)
        self.assertEqual(out.name, os.devnull)
        out.write("lost \udc80\n")

    def test_the_log_gets_its_escaping_back_after_the_streams_are_forced(self) -> None:
        kept = io.TextIOWrapper(io.BytesIO(), encoding="ascii")
        out, _err = self.with_log(None, kept)
        stdio_utf8.force_utf8_streams(out, kept)
        cw_windows.keep_log_escaping(out, kept)
        out.write("said \udc80\n")
        self.assertEqual(self.log.read_bytes(), b"said \\udc80\n")
        # A stream that was not missing is still forced, and still strict.
        self.assertEqual((kept.encoding, kept.errors), ("utf-8", "strict"))


if __name__ == "__main__":
    unittest.main()

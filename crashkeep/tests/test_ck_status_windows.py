"""Tests for `--mode status` on Windows: the task, its awake time, and Windows' own settings."""

from __future__ import annotations

import dataclasses
import json
import unittest
from datetime import timedelta
from unittest import mock

import ck_agent  # noqa: F401 - puts the shared libraries on sys.path, so it comes first
import ck_state
from _ck_cli_case import NOW
from _ck_task_case import CRASHKEEP, TaskCase
from _ck_fixtures import NEEDS_SYMLINKS
from _ck_windows_case import NO_JUNCTIONS, plant_junction, scan_spy
from _ck_winsetup_case import lab_key, parent_key, unread_key
from agent_scheduler import JobState

HOUR = 3600


class StatusCase(TaskCase):
    """An installed task, a config, and one good run; no tests."""

    def setUp(self) -> None:
        """Run once, 1000 seconds into this boot."""
        super().setUp()
        self.set_config()
        self.plant()
        self.tasks.states[CRASHKEEP] = JobState.INSTALLED
        self.assertEqual(0, self.main("--mode", "run"), self.err.getvalue())
        self.printed()
        self.tasks.limits.clear()

    def status(self) -> tuple[int, list[str]]:
        """Status's exit code and its lines, without the tool's name."""
        code = self.main("--mode", "status")
        self.assertEqual("", self.err.getvalue())
        return code, [
            line.removeprefix("crashkeep: ") for line in self.printed().splitlines()
        ]

    def rewrite(self, **changes: object) -> None:
        """Replace parts of the recorded run."""
        path = self.state / ck_state.LAST_RUN_NAME
        path.write_bytes(
            json.dumps({**json.loads(path.read_bytes()), **changes}).encode()
        )


class TaskStatusTest(StatusCase):
    """The task itself."""

    def test_an_installed_task_with_a_good_run_is_healthy(self) -> None:
        code, lines = self.status()
        self.assertEqual(0, code, lines)
        self.assertIn("healthy: last run", lines[0])

    def test_task_scheduler_is_asked_once_and_never_for_long(self) -> None:
        self.status()
        self.assertEqual([10.0], self.tasks.limits)

    def test_a_missing_task_is_named_as_the_hourly_task(self) -> None:
        self.tasks.states.clear()
        code, lines = self.status()
        self.assertEqual((2, ["the hourly task is not installed"]), (code, lines))

    def test_a_switched_off_task_is_off_whatever_the_config(self) -> None:
        self.tasks.states[CRASHKEEP] = JobState.DISABLED
        self.set_config("nonsense = 1\n")
        self.assertEqual((0, ["off (switched off)"]), self.status())

    def test_an_unknown_answer_needs_attention_beside_the_other_checks(self) -> None:
        self.tasks.states[CRASHKEEP] = JobState.UNKNOWN
        self.rewrite(failed=1, failures=["a.dmp: boom"])
        code, lines = self.status()
        self.assertEqual(1, code)
        self.assertIn("a.dmp: boom", lines[0])
        self.assertEqual(
            [
                "Could not read:",
                "Task Scheduler's answer about the hourly task is unknown: exit 1: "
                "ERROR: Access is denied.",
            ],
            [line.strip() for line in lines[1:3]],
        )

    def test_no_config_and_no_run_are_unjudged(self) -> None:
        (self.state / ck_state.LAST_RUN_NAME).unlink()
        self.assertEqual((2, ["no recorded run yet"]), self.status())
        self.config.unlink()
        code, lines = self.status()
        self.assertEqual(2, code)
        self.assertIn("not set up", lines[0])

    def test_an_unreadable_record_needs_attention(self) -> None:
        path = self.state / ck_state.LAST_RUN_NAME
        path.unlink()
        path.mkdir()
        code, lines = self.status()
        self.assertEqual(1, code)
        self.assertIn("the last-run record cannot be read", lines[0])

    def test_waiting_dumps_are_named_apart_from_waiting_inbox_reports(self) -> None:
        for waiting, dumps, wanted in (
            (3, 2, " new, 1 waiting in the inbox, 2 dump(s) waiting, archive"),
            (2, 2, " new, 2 dump(s) waiting, archive"),
            (2, 0, " new, 2 waiting in the inbox, archive"),
        ):
            with self.subTest(waiting=waiting, dumps=dumps):
                self.rewrite(waiting=waiting, waiting_dumps=dumps)
                self.assertIn(wanted, self.status()[1][0])


class AwakeTest(StatusCase):
    """How long the PC has been awake since the last run."""

    def test_past_three_hours_awake_needs_attention(self) -> None:
        for now, wanted in ((1000 + 3 * HOUR, 0), (1001 + 3 * HOUR, 1)):
            with self.subTest(now=now):
                self.awake = now
                code, lines = self.status()
                self.assertEqual(wanted, code, lines)
        self.assertEqual(
            [
                "the hourly task has not finished a run in 3 hours awake: runs may be "
                "failing before they record"
            ],
            lines,
        )

    def test_after_a_restart_only_the_new_boots_time_counts(self) -> None:
        self.rewrite(awake_s=90 * HOUR)
        for now, wanted in ((HOUR, 0), (4 * HOUR, 1)):
            with self.subTest(now=now):
                self.awake = now
                self.assertEqual(wanted, self.status()[0])

    def later(self, ago: timedelta) -> None:
        """Move the clock to `ago` after the recorded run."""
        self.host = dataclasses.replace(self.host, now=lambda: NOW + ago)

    def test_over_three_days_old_an_hour_into_a_boot_needs_attention(self) -> None:
        # Recorded 2.9 hours into its boot, so this boot's 5 undercount as 2.1.
        self.rewrite(awake_s=10_440)
        self.awake = 5 * HOUR
        self.assertEqual(0, self.status()[0])
        self.later(timedelta(days=4))
        self.assertEqual(
            (
                1,
                [
                    f"no run has recorded since {NOW.isoformat()}, over 3 days ago: runs "
                    "may be failing before they record"
                ],
            ),
            self.status(),
        )

    def test_both_edges_of_the_clock_rule(self) -> None:
        days, second = timedelta(days=3), timedelta(seconds=1)
        # Unknown too: a record without the count is held to this boot's hour all the same.
        for recorded in (90 * HOUR, None):
            self.rewrite(awake_s=recorded)
            for ago, awake, wanted in (
                (days + second, HOUR + 1, 1),
                (days, HOUR + 1, 0),
                (days + second, HOUR, 0),
                (timedelta(days=7), 60, 0),
                (-timedelta(days=7), HOUR + 1, 0),
                # A boot that stays short is never held against it.
                (timedelta(days=300), 50 * 60, 0),
            ):
                with self.subTest(recorded=recorded, ago=ago, awake=awake):
                    self.later(ago)
                    self.awake = awake
                    code, lines = self.status()
                    self.assertEqual(wanted, code, lines)

    def test_days_asleep_in_one_boot_leave_an_hour_for_the_next_run(self) -> None:
        self.rewrite(awake_s=90 * HOUR)
        self.later(timedelta(days=4))
        for since, wanted in ((60, 0), (HOUR, 0), (HOUR + 1, 1)):
            with self.subTest(since=since):
                self.awake = 90 * HOUR + since
                code, lines = self.status()
                self.assertEqual(wanted, code, lines)

    def test_past_both_limits_the_awake_line_is_the_one(self) -> None:
        self.later(timedelta(days=4))
        self.awake = 1000 + 4 * HOUR
        _, lines = self.status()
        self.assertEqual(1, len(lines))
        self.assertIn("in 4 hours awake", lines[0])

    def test_an_unreadable_finish_time_is_a_fault_however_short_the_boot(self) -> None:
        self.rewrite(finished="soon")
        self.awake = 60
        code, lines = self.status()
        self.assertEqual(1, code)
        self.assertIn("'soon' cannot be read as a time", lines[0])

    def test_days_asleep_or_off_are_not_held_against_it(self) -> None:
        self.host = dataclasses.replace(self.host, now=lambda: NOW + timedelta(days=9))
        self.assertEqual(0, self.status()[0])

    def test_with_a_count_unknown_the_records_age_decides(self) -> None:
        later = NOW + timedelta(days=9)
        for recorded, awake in ((None, 9 * HOUR), (10**12, 9 * HOUR), (1000, None)):
            with self.subTest(recorded=recorded, awake=awake):
                self.rewrite(awake_s=recorded)
                self.awake = awake
                self.host = dataclasses.replace(self.host, now=lambda: NOW)
                self.assertEqual(0, self.status()[0])
                self.host = dataclasses.replace(self.host, now=lambda: later)
                self.assertIn("no run has recorded since", self.status()[1][0])


class SetupStatusTest(StatusCase):
    """Windows' own settings, by `ck_winsetup.setup_problems`."""

    def test_each_missing_setting_is_named(self) -> None:
        self.set_config('lab_programs = ["lab_one.exe", "lab_two.exe"]\n')
        self.set_keys(parent_key(2), lab_key("lab_one.exe"))
        self.services[2].rmdir()
        code, lines = self.status()
        self.assertEqual(1, code)
        self.assertEqual("Windows' LocalDumps DumpType is 2, not 1", lines[0])
        self.assertEqual("lab_two.exe has no key for full dumps", lines[1])
        self.assertEqual(f"{self.services[2]} does not exist", lines[2])
        self.assertIn("windows-setup", lines[3])

    def test_a_folder_that_refuses_is_named_and_no_file_is_opened(self) -> None:
        for folder in self.services:
            self.plant("service.dmp", folder)
        with scan_spy() as seen:
            self.assertEqual(0, self.status()[0])
        below = [p for p in seen if p.is_relative_to(self.windows)]
        self.assertEqual(sorted((*self.services, *self.kernels)), sorted(below))
        with mock.patch("os.scandir", side_effect=PermissionError(13, "denied")):
            lines = self.status()[1]
        self.assertIn(f"{self.services[0]} cannot be read by this account", lines)

    def test_a_missing_registry_key_is_a_line(self) -> None:
        self.set_keys()
        code, lines = self.status()
        self.assertEqual(1, code)
        self.assertIn("LocalDumps key is missing", lines[0])

    def test_an_unreadable_registry_is_a_line_and_the_folders_are_still_checked(
        self,
    ) -> None:
        self.set_config('lab_programs = ["lab_one.exe"]\n')
        refused = mock.Mock(side_effect=PermissionError(13, "Access is denied"))
        self.host = dataclasses.replace(self.host, dump_keys=refused)
        line = "the LocalDumps registry key cannot be read: Access is denied"
        self.assertEqual((1, [line]), self.status())
        self.services[0].rmdir()
        _, lines = self.status()
        self.assertEqual(f"{self.services[0]} does not exist", lines[0])
        # What the registry holds is unknown, so nothing is said to be missing from it.
        self.assertNotIn("no key", "\n".join(lines))
        self.assertIn(line, lines)

    def test_one_program_s_unreadable_key_is_a_line(self) -> None:
        self.set_keys(parent_key(), unread_key("vendor.exe"))
        code, lines = self.status()
        self.assertEqual(1, code)
        self.assertIn("vendor.exe cannot be read: invented", lines[0])


class LastRunSourcesTest(StatusCase):
    """What the last run could not read, beside what this account can read now."""

    REFUSED = "Access is denied"

    def refuse_at_the_last_run(self, *lines: str) -> None:
        """Have the recorded run name `lines`, else each service folder, as unreadable."""
        named = lines or tuple(f"{path}: {self.REFUSED}" for path in self.services)
        self.rewrite(unreadable=list(named))

    def test_a_folder_still_refused_is_named_once(self) -> None:
        self.refuse_at_the_last_run()
        with mock.patch("os.scandir", side_effect=PermissionError(13, self.REFUSED)):
            code, lines = self.status()
        self.assertEqual(1, code)
        for folder in (*self.services, *self.kernels):
            named = [line for line in lines if line.startswith(str(folder))]
            self.assertEqual([f"{folder} cannot be read by this account"], named)
        self.assertEqual(len(self.services) + len(self.kernels) + 1, len(lines), lines)

    def test_a_folder_gone_since_is_named_once(self) -> None:
        self.refuse_at_the_last_run(f"{self.services[1]}: {self.REFUSED}")
        self.services[1].rmdir()
        _, lines = self.status()
        self.assertEqual(f"{self.services[1]} does not exist", lines[0])
        self.assertNotIn(self.REFUSED, "\n".join(lines))

    def test_a_folder_fixed_since_is_the_last_runs_line_with_its_time(self) -> None:
        self.refuse_at_the_last_run()
        self.assertEqual(
            (
                1,
                [
                    f"the last run ({NOW.isoformat()}) could not read a source: "
                    f"{folder}: {self.REFUSED}; this account can read it now"
                    for folder in self.services
                ],
            ),
            self.status(),
        )

    def test_a_folder_refused_run_after_run_keeps_one_cause(self) -> None:
        found = []
        for finished in (NOW, NOW - timedelta(minutes=5)):
            self.refuse_at_the_last_run()
            self.rewrite(finished=finished.isoformat(), unreadable_more=1)
            self.main("--mode", "status", "--format", "json")
            reasons = json.loads(self.printed())["reasons"]
            found.append([reason["cause"] for reason in reasons])
        self.assertEqual(found[0], found[1])
        self.assertEqual(len(self.services) + 1, len(set(found[0])))

    def test_another_spelling_of_the_windows_folder_is_the_same_folder(self) -> None:
        line = f"{str(self.services[0]).upper()}: {self.REFUSED}"
        self.refuse_at_the_last_run(line)
        self.assertIn("this account can read it now", self.status()[1][0])

    @unittest.skipIf(NO_JUNCTIONS, NEEDS_SYMLINKS)
    def test_a_link_on_the_way_is_not_said_to_read_now(self) -> None:
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        self.services[0].rmdir()
        plant_junction(self.services[0], elsewhere)
        line = f"{self.services[0]}: {self.services[0]} is a link"
        self.refuse_at_the_last_run(line)
        head = f"the last run ({NOW.isoformat()}) could not read a source"
        self.assertEqual([f"{head}: {line}"], self.status()[1])

    def test_any_other_line_is_the_last_runs_too_and_looks_nowhere(self) -> None:
        elsewhere = self.home / "elsewhere"
        elsewhere.mkdir()
        line = f"{elsewhere}: {self.REFUSED}"
        self.refuse_at_the_last_run(line)
        self.rewrite(unreadable_more=7)
        head = f"the last run ({NOW.isoformat()}) could not read"
        with scan_spy() as seen:
            _, lines = self.status()
        self.assertEqual(
            [f"{head} a source: {line}", f"{head} 7 more source(s)"], lines
        )
        # The record is a file any program may have written, so no path in it is opened.
        self.assertNotIn(elsewhere, seen)


if __name__ == "__main__":
    unittest.main()

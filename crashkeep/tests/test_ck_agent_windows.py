"""Tests for the hourly task on Windows: install, uninstall, the switches, and the alert's start."""

from __future__ import annotations

import dataclasses
import unittest
from pathlib import Path
from unittest import mock

import ck_agent  # puts the shared libraries on sys.path, so it comes first
import ck_agent_windows
import ck_config
import ck_discover
import ck_installed
import ck_open_windows
import ck_state
import cw_devices
import run_lock
import schtasks_agent
from _ck_cli_case import SCRIPT
from _ck_fixtures import at, write_file
from _ck_task_case import ALERT, CRASHKEEP, PYTHONW, TaskCase, not_confirmed
from _ck_windows_case import NO_JUNCTIONS, key, plant_junction
from _ck_fixtures import NEEDS_SYMLINKS
from agent_scheduler import JobSpec, JobState, SchedulerError
from os_schedule_gen import HourlySchedule


def _spec(**changes: Path) -> JobSpec:
    """The job for invented paths, `changes` replacing some."""
    paths = {
        "script": Path(at("/cw/crashkeep.py")),
        "config_path": Path(at("/conf/config.toml")),
        "state": Path(at("/state")),
        **changes,
    }
    return ck_agent_windows.job_spec(pythonw=PYTHONW, **paths)


class JobSpecTest(unittest.TestCase):
    """The task crashkeep asks for."""

    def test_it_runs_hourly_and_at_sign_in_under_pythonw(self) -> None:
        spec = _spec()
        self.assertEqual("local.crashkeep", spec.name)
        self.assertEqual(PYTHONW, spec.program)
        self.assertEqual(
            (
                at("/cw/crashkeep.py"),
                *("--mode", "run"),
                *("--config", at("/conf/config.toml")),
                *("--state", at("/state")),
            ),
            spec.arguments,
        )
        self.assertIsInstance(spec.schedule, HourlySchedule)
        self.assertTrue(spec.at_login)
        self.assertFalse(spec.keep_running)
        self.assertEqual("PT30M", spec.execution_limit)
        self.assertEqual({}, dict(spec.environment))

    def test_a_relative_path_or_a_control_character_is_refused(self) -> None:
        for changes, message in (
            ({"state": Path("state")}, "is not absolute"),
            ({"config_path": Path(at("/a\nb"))}, "holds a control character"),
        ):
            with (
                self.subTest(message=message),
                self.assertRaisesRegex(ValueError, f"crashkeep task: .*{message}"),
            ):
                _spec(**changes)


class InstallTest(TaskCase):
    """--mode install and --mode uninstall."""

    def install(self, *extra: str) -> int:
        """Run install."""
        return self.main("--mode", "install", *extra)

    def test_with_no_config_and_no_archive_it_uses_the_defaults(self) -> None:
        # macOS's own discovery and devices folder have no place here; the second refuses
        # to run on Windows at all.
        refusal = AssertionError("macOS only")
        with (
            mock.patch.object(ck_discover, "with_discovered", side_effect=refusal),
            mock.patch.object(cw_devices, "ensure_root", side_effect=refusal),
        ):
            self.assertEqual(0, self.install(), self.err.getvalue())
        self.assertEqual("", self.err.getvalue())
        self.assertEqual({CRASHKEEP: JobState.INSTALLED}, self.tasks.states)
        [spec] = self.tasks.specs
        self.assertEqual(
            (str(SCRIPT), *ck_agent.script_args(self.config, self.state)),
            spec.arguments,
        )
        for folder in (self.archive, self.state, self.dumps / "lab"):
            self.assertTrue(folder.is_dir(), folder)
        # Named outright: crashsieve reads the archive from this file, by its own code.
        rules = ck_config.WindowsRules((self.dumps,), Path("none"), (), ())
        config = ck_config.load_config(self.config, home=self.home, windows=rules)
        self.assertEqual(self.archive, config.archive)
        self.assertEqual(
            "crashkeep: installed local.crashkeep (Task Scheduler task); it runs every "
            "hour and at each sign-in, and reads 8 folder(s) as things are now\n"
            "crashkeep: the first run has started\n",
            self.printed(),
        )
        # Nothing is baked in but the paths, so there is nothing for status to compare.
        self.assertFalse(ck_installed.record_path(self.state).exists())
        self.assertEqual([CRASHKEEP], self.tasks.started)

    def test_a_first_run_not_seen_starting_is_a_line_and_still_exit_0(self) -> None:
        for error in (not_confirmed(), OSError("no such program"), ValueError("odd")):
            with (
                self.subTest(error=error),
                mock.patch.object(self.tasks, "start", side_effect=error),
            ):
                self.assertEqual(0, self.install(), self.err.getvalue())
                self.assertEqual(
                    "crashkeep: the first run could not be confirmed as started "
                    f"({error}); the task runs within the hour",
                    self.printed().splitlines()[1],
                )
        self.assertEqual({CRASHKEEP: JobState.INSTALLED}, self.tasks.states)

    def test_that_line_spells_out_control_characters(self) -> None:
        error = SchedulerError("ERROR: \x1b[2Jrefused")
        with mock.patch.object(self.tasks, "start", side_effect=error):
            self.assertEqual(0, self.install(), self.err.getvalue())
        self.assertIn(r"(ERROR: \x1b[2Jrefused)", self.printed())

    def test_it_counts_what_windows_discovery_finds_and_says_what_it_refused(
        self,
    ) -> None:
        (self.local / "Vendor" / "App" / "Crashpad" / "reports").mkdir(parents=True)
        self.set_keys(key(None, None), key(r"\\server\dumps", "vendor.exe"))
        self.assertEqual(0, self.install(), self.err.getvalue())
        self.assertIn("reads 9 folder(s)", self.printed())
        self.assertIn(
            "crashkeep: the LocalDumps folder for vendor.exe is not read",
            self.err.getvalue(),
        )

    def test_a_refused_folders_control_characters_are_spelled_out(self) -> None:
        # Any program can write its own key, so its text is not to be trusted.
        self.set_keys(key(None, None), key("\\\\server\\d\x1b[2J", "vendor\x07.exe"))
        self.assertEqual(0, self.install(), self.err.getvalue())
        said = self.err.getvalue()
        self.assertNotRegex(said, r"[\x00-\x09\x0b-\x1f]")
        self.assertIn(r"for vendor\x07.exe is not read: \\server\d\x1b[2J", said)

    def test_an_archive_in_the_profile_may_be_named(self) -> None:
        chosen = self.home / "kept"
        self.assertEqual(0, self.install("--archive", str(chosen)), self.err.getvalue())
        self.assertTrue(chosen.is_dir())
        self.assertFalse(self.archive.exists())
        self.assertEqual(0, self.install(), self.err.getvalue())

    def test_a_refused_archive_installs_and_writes_nothing(self) -> None:
        self.assertEqual(2, self.install("--archive", str(self.root / "outside")))
        self.assertIn("is outside the home folder", self.err.getvalue())
        self.assertFalse(self.config.exists())
        self.assertEqual([], self.tasks.specs)

    def test_a_configured_inbox_is_made(self) -> None:
        self.set_config('inbox = "~/inbox"\n')
        self.assertEqual(0, self.install(), self.err.getvalue())
        self.assertTrue((self.home / "inbox").is_dir())

    @unittest.skipIf(NO_JUNCTIONS, NEEDS_SYMLINKS)
    def test_a_link_where_the_lab_folder_goes_is_refused(self) -> None:
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        for link in (self.dumps / "lab", self.dumps):
            with self.subTest(link=link.name):
                plant_junction(link, elsewhere)
                self.assertEqual(2, self.install())
                self.assertIn("a link is never followed", self.err.getvalue())
                self.assertEqual([], self.tasks.specs)
                self.assertEqual([], list(elsewhere.iterdir()))
                link.rmdir() if link.is_dir() and not link.is_symlink() else link.unlink()
                if link != self.dumps:
                    self.dumps.rmdir()

    def test_no_pythonw_is_refused_before_anything_is_written(self) -> None:
        missing = schtasks_agent.SchtasksError("no pythonw.exe beside the interpreter")
        with mock.patch.object(schtasks_agent, "pythonw_beside", side_effect=missing):
            self.assertEqual(2, self.install())
        self.assertIn("crashkeep: no pythonw.exe beside", self.err.getvalue())
        self.assertFalse(self.config.exists())

    def test_a_scheduler_that_refuses_is_one_line_and_exit_2(self) -> None:
        self.tasks.error = SchedulerError("ERROR: refused")
        for mode in ("install", "uninstall"):
            with self.subTest(mode=mode):
                self.assertEqual(2, self.main("--mode", mode))
                self.assertIn("crashkeep: ERROR: refused", self.err.getvalue())

    def test_uninstall_removes_the_task_alone(self) -> None:
        self.assertEqual(0, self.install(), self.err.getvalue())
        self.printed()
        self.assertEqual(0, self.main("--mode", "uninstall"), self.err.getvalue())
        self.assertEqual({}, self.tasks.states)
        self.assertTrue(self.config.exists() and self.archive.is_dir())
        self.assertEqual(
            "crashkeep: removed the hourly task; the config, the state, and every "
            "archived copy are kept\n",
            self.printed(),
        )

    def test_uninstall_names_the_undo_script_once_windows_was_set_up(self) -> None:
        write_file(self.state, "windows-setup.json", b"{}")
        self.assertEqual(0, self.main("--mode", "uninstall"), self.err.getvalue())
        line = self.printed().splitlines()[1]
        self.assertIn(str(self.state / "windows-setup-undo.ps1"), line)
        self.assertIn("--mode windows-setup", line)


class SwitchTest(TaskCase):
    """--mode enable and --mode disable."""

    def test_each_switch_is_confirmed_and_printed(self) -> None:
        self.tasks.states[CRASHKEEP] = JobState.INSTALLED
        for mode, word, state in (
            ("disable", "off", JobState.DISABLED),
            ("enable", "on", JobState.INSTALLED),
        ):
            with self.subTest(mode=mode):
                self.assertEqual(0, self.main("--mode", mode), self.err.getvalue())
                self.assertIs(state, self.tasks.states[CRASHKEEP])
                self.assertEqual(f"crashkeep: switched {word}\n", self.printed())

    def test_with_no_task_or_a_refusal_neither_could(self) -> None:
        self.assertEqual(2, self.main("--mode", "enable"))
        self.assertIn("could not switch on: ", self.printed())
        self.tasks.states[CRASHKEEP] = JobState.INSTALLED
        self.tasks.error = SchedulerError("ERROR: refused")
        self.assertEqual(2, self.main("--mode", "disable"))
        self.assertEqual(
            "crashkeep: could not switch off: ERROR: refused\n", self.printed()
        )
        self.assertIn("crashkeep: ERROR: refused", self.err.getvalue())


class AlertStartTest(TaskCase):
    """What a run does about crashsieve's alert task."""

    def setUp(self) -> None:
        """A config, one dump to keep, and the alert task installed."""
        super().setUp()
        self.set_config()
        self.plant()
        self.tasks.states[ALERT] = JobState.INSTALLED

    def test_a_run_that_kept_something_starts_it_once_with_the_lock_released(
        self,
    ) -> None:
        real = self.tasks.start
        free = []

        def start(name: str) -> None:
            lock = run_lock.acquire(self.state / ck_state.LOCK_NAME)
            free.append(lock is not None)
            if lock is not None:
                lock.release()
            real(name)

        with mock.patch.object(self.tasks, "start", start):
            self.assertEqual(0, self.main("--mode", "run"), self.err.getvalue())
        self.assertEqual([True], free)
        self.assertEqual([ALERT], self.tasks.started)
        self.assertEqual("", self.err.getvalue())
        # No call may take the scheduler library's own half minute.
        self.assertEqual([10.0], self.tasks.limits)
        # Nothing new, nothing to announce.
        self.assertEqual(0, self.main("--mode", "run"))
        self.assertEqual([ALERT], self.tasks.started)

    def test_a_start_that_fails_is_a_line_and_never_the_exit_code(self) -> None:
        for number, error in enumerate(
            (not_confirmed(), OSError("no such program"), RuntimeError("anything"))
        ):
            with self.subTest(error=error):
                self.plant(f"{number}.dmp")
                self.tasks.error = error
                self.assertEqual(0, self.main("--mode", "run"))
                self.assertIn(
                    f"the start of {ALERT} could not be confirmed: {error}",
                    self.err.getvalue(),
                )

    def test_a_failed_starts_control_characters_are_spelled_out(self) -> None:
        self.tasks.error = SchedulerError("ERROR: \x1b[2Jrefused")
        self.assertEqual(0, self.main("--mode", "run"))
        self.assertIn(r"could not be confirmed: ERROR: \x1b[2J", self.err.getvalue())

    def test_a_failed_run_that_kept_something_still_starts_it_and_exits_1(
        self,
    ) -> None:
        refused = self.plant("refused.dmp")
        real = ck_open_windows.open_settled

        def refuse_one(path: Path) -> int:
            if path == refused:
                raise PermissionError(13, "Access is denied")
            return real(path)

        with mock.patch.object(ck_open_windows, "open_settled", refuse_one):
            self.assertEqual(1, self.main("--mode", "run"))
        self.assertEqual([ALERT], self.tasks.started)

    def test_an_absent_or_switched_off_alert_is_not_started(self) -> None:
        for number, state in enumerate((JobState.ABSENT, JobState.DISABLED)):
            with self.subTest(state=state):
                self.plant(f"{number}.dmp")
                self.tasks.states[ALERT] = state
                self.assertEqual(0, self.main("--mode", "run"), self.err.getvalue())
        self.assertEqual([], self.tasks.started)
        self.assertEqual("", self.err.getvalue())

    def test_another_system_never_asks_for_a_scheduler(self) -> None:
        self.write_config()
        write_file(self.src, "a.dmp", b"invented minidump")
        self.host = dataclasses.replace(self.host, platform="darwin")
        self.assertEqual(0, self.main("--mode", "run"), self.err.getvalue())
        self.assertIn("1 new", self.printed())
        self.assertEqual([], self.tasks.limits)


if __name__ == "__main__":
    unittest.main()

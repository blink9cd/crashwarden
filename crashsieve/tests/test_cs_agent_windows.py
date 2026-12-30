"""Tests for the alert agent on Windows, through crashsieve.main and a scripted schtasks.

They run on any system: the platform is a Host field, `pythonw.exe` is an invented path,
and nothing here registers a real task, reads a real one, or shows a notification.
"""

from __future__ import annotations

import dataclasses
import json
import unittest
from collections.abc import Mapping
from pathlib import Path
from unittest import mock

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_agent_windows  # noqa: E402 - needs the library path installed above
import cs_alert_record  # noqa: E402 - as above
import cw_windows  # noqa: E402 - as above
import schtasks_agent  # noqa: E402 - as above
from _cs_alert_fixtures import write_store  # noqa: E402 - as above
from _cs_dump_fixtures import windows_dump  # noqa: E402 - as above
from agent_scheduler import JobSpec  # noqa: E402 - as above
from _cs_windows_case import PYTHONW, WindowsCase  # noqa: E402 - as above
from os_schedule_gen import DailySchedule  # noqa: E402 - as above

_ABS = Path("/").resolve()
SPEC_PATHS = {
    "script": _ABS / "cw" / "crashsieve.py",
    "store": _ABS / "triage" / "signatures.toml",
    "state": _ABS / "state",
}
NOON = {"Hour": 12, "Minute": 15}


def _spec(paths: Mapping[str, Path], pinned: tuple[str, ...] = ()) -> JobSpec:
    """The job for `paths`, daily at 12:15."""
    return cs_agent_windows.job_spec(
        pythonw=PYTHONW,
        script=paths["script"],
        store=paths["store"],
        state=paths["state"],
        daily_at=NOON,
        pinned=pinned,
    )


class JobSpecTest(unittest.TestCase):
    """The task crashsieve asks for."""

    def test_it_runs_alert_daily_under_pythonw_with_no_environment(self) -> None:
        spec = _spec(SPEC_PATHS)
        self.assertEqual(spec.name, "local.crashsieve.alert")
        self.assertEqual(spec.program, PYTHONW)
        self.assertEqual(
            spec.arguments,
            (
                str(SPEC_PATHS["script"]),
                "--mode",
                "alert",
                "--store",
                str(SPEC_PATHS["store"]),
                "--state",
                str(SPEC_PATHS["state"]),
            ),
        )
        self.assertEqual(spec.schedule, DailySchedule(12, 15))
        self.assertFalse(spec.at_login)
        self.assertFalse(spec.keep_running)
        self.assertEqual(spec.execution_limit, "PT30M")
        self.assertEqual(dict(spec.environment), {})

    def test_a_relative_path_or_a_control_character_is_refused(self) -> None:
        cases: tuple[tuple[dict[str, Path], tuple[str, ...], str], ...] = (
            ({"store": Path("signatures.toml")}, (), "is not absolute"),
            ({"state": _ABS / "a\nb"}, (), "holds a control character"),
            ({}, ("--path", "archive"), "archive is not absolute"),
        )
        for changes, pinned, message in cases:
            with self.subTest(message=message):
                with self.assertRaisesRegex(ValueError, message):
                    _spec({**SPEC_PATHS, **changes}, pinned)


class InstallTest(WindowsCase):
    """--mode install and --mode uninstall."""

    def setUp(self) -> None:
        """Hold crashkeep's task, as on a PC where it was installed first."""
        super().setUp()
        self.use(crashkeep="Ready")

    def test_without_crashkeeps_task_it_says_nothing_is_collected_yet(self) -> None:
        self.use()
        write_store(self.store)
        self.configure_crashkeep()
        self.assertEqual(self.install(), 0, self.err.getvalue())
        self.assertEqual(
            self.printed().splitlines()[1:],
            [
                "crashsieve: crashkeep is configured but not installed, so nothing new is "
                "collected until crashkeep.py --mode install is run",
                "crashsieve: the first run has started",
            ],
        )

    def test_the_installed_line_is_out_before_the_first_run_is_waited_for(self) -> None:
        write_store(self.store)
        self.configure_crashkeep()
        with (
            mock.patch.object(
                cw_windows, "start_first_run", side_effect=KeyboardInterrupt
            ),
            self.assertRaises(KeyboardInterrupt),
        ):
            self.install()
        self.assertIn("installed local.crashsieve.alert", self.printed())

    def test_install_registers_the_daily_task_and_says_so(self) -> None:
        write_store(self.store)
        self.configure_crashkeep()
        self.write_config('daily_at = "06:30"\n')
        self.assertEqual(self.install(), 0, self.err.getvalue())
        self.assertEqual(
            self.tasks.status,
            {
                "\\LocalAgents\\local.crashkeep": "Ready",
                "\\LocalAgents\\local.crashsieve.alert": "Running",
            },
        )
        self.assertEqual(
            self.printed(),
            "crashsieve: installed local.crashsieve.alert (Task Scheduler task), daily "
            "at 06:30; crashkeep also starts it after a run that kept something\n"
            "crashsieve: the first run has started\n",
        )
        xml = self.installed_xml()
        self.assertIn("T06:30:00</StartBoundary>", xml)
        self.assertIn(f"<Command>{PYTHONW}</Command>", xml)
        self.assertIn(str(self.state), xml)
        self.assertNotIn("<LogonTrigger>", xml)

    def test_a_first_run_not_seen_starting_is_a_line_and_still_exit_0(self) -> None:
        write_store(self.store)
        self.configure_crashkeep()
        self.write_config('daily_at = "06:30"\n')
        for short, fail, why in (
            (True, (), "never read"),
            (False, ("/Run",), "ERROR: refused"),
        ):
            with self.subTest(why=why):
                self.tasks.short_runs, self.tasks.fail = short, fail
                self.assertEqual(self.install(), 0, self.err.getvalue())
                line = self.printed().splitlines()[1]
                self.assertIn(
                    "crashsieve: the first run could not be confirmed as started (",
                    line,
                )
                self.assertIn(why, line)
                self.assertTrue(line.endswith("; the task runs daily at 06:30"), line)

    def test_a_config_home_the_task_would_not_see_goes_on_its_command_line(
        self,
    ) -> None:
        write_store(self.store)
        self.configure_crashkeep()
        self.assertEqual(self.install(), 0, self.err.getvalue())
        # No crashsieve config yet, and `--config` may not name a missing file.
        self.assertNotIn("--config", self.installed_xml())
        self.assertIn("--path", self.installed_xml())
        config = self.write_config("")
        self.assertEqual(self.install(), 0, self.err.getvalue())
        self.assertIn(str(config), self.installed_xml())

    def test_without_a_config_home_nothing_is_pinned(self) -> None:
        write_store(self.store)
        self.configure_crashkeep(self.home / ".config")
        self.host = dataclasses.replace(self.host, env={})
        self.assertEqual(self.install(), 0, self.err.getvalue())
        self.assertNotIn("--path", self.installed_xml())
        self.assertNotIn("--config", self.installed_xml())

    def test_install_without_crashkeep_is_refused(self) -> None:
        write_store(self.store)
        self.assertEqual(self.install(), 2)
        # Nothing on Windows watches a run record, so the reason names what is true there.
        self.assertEqual(
            self.err.getvalue(),
            "crashsieve: crashkeep is not set up here: run crashkeep.py --mode install "
            "first, since the alert task reads the archive it keeps\n",
        )
        self.assertEqual(self.tasks.verbs, [])

    def test_a_crashkeep_config_naming_no_archive_means_its_default(self) -> None:
        write_store(self.store)
        path = self.xdg / "crashkeep" / "config.toml"
        path.parent.mkdir(parents=True)
        path.write_text(
            'lab_programs = ["sample.exe"]\n', encoding="utf-8", newline="\n"
        )
        local = self.home / "AppData" / "Local"
        self.host = dataclasses.replace(
            self.host, env={**self.host.env, "LOCALAPPDATA": str(local)}
        )
        archive = local / "crashwarden" / "archive"
        archive.mkdir(parents=True)
        self.assertEqual(self.install(), 0, self.err.getvalue())
        self.assertIn(str(archive), self.installed_xml())
        self.printed()
        # The session line reads it too, and doctor finds it.
        (archive / "a.dmp").write_bytes(windows_dump())
        args = ("--mode", "session-check", "--store", str(self.store))
        self.assertEqual(self.main(*args), 0)
        self.assertIn("1 unrecorded signature", self.printed())
        self.main("--mode", "doctor", "--store", str(self.store))
        self.assertIn(f"archive folder ready at {archive}", self.printed())

    def test_a_missing_pythonw_is_a_usage_error(self) -> None:
        write_store(self.store)
        self.configure_crashkeep()
        missing = schtasks_agent.SchtasksError("no pythonw.exe beside the interpreter")
        with mock.patch.object(schtasks_agent, "pythonw_beside", side_effect=missing):
            self.assertEqual(self.install(), 2)
        self.assertIn("no pythonw.exe beside", self.err.getvalue())
        self.assertEqual(self.tasks.verbs, [])

    def test_a_relative_config_home_is_ignored_and_relative_archive_is_refused(
        self,
    ) -> None:
        self.assertEqual(
            cs_agent_windows._pinned({"XDG_CONFIG_HOME": "relative"}, self.home), ()
        )
        write_store(self.store)
        self.host = dataclasses.replace(
            self.host,
            env={**self.host.env, "XDG_CONFIG_HOME": str(self.root / "xdg")},
        )
        with mock.patch.object(
            cs_agent_windows.cs_config,
            "crashkeep_archive",
            return_value=Path("relative-archive"),
        ):
            self.assertEqual(self.install(), 2)
        self.assertIn("relative-archive is not absolute", self.err.getvalue())

    def test_task_scheduler_refusing_is_exit_2(self) -> None:
        write_store(self.store)
        self.configure_crashkeep()
        self.tasks.fail = ("/Create",)
        self.assertEqual(self.install(), 2)
        self.assertIn("/Create exited 1: ERROR: refused", self.err.getvalue())

    def test_uninstall_removes_the_task_and_keeps_the_record(self) -> None:
        self.use(alert="Ready")
        self.write_record()
        self.assertEqual(self.main("--mode", "uninstall"), 0, self.err.getvalue())
        self.assertEqual(self.tasks.status, {})
        self.assertTrue((self.state / cs_alert_record.RECORD_NAME).exists())
        self.assertIn("the alert record is kept", self.printed())


class SwitchTest(WindowsCase):
    """--mode enable and --mode disable."""

    def test_each_switch_is_confirmed_and_printed(self) -> None:
        self.use(alert="Ready")
        for mode, word, status in (
            ("disable", "off", "Disabled"),
            ("enable", "on", "Ready"),
        ):
            with self.subTest(mode=mode):
                self.assertEqual(self.main("--mode", mode), 0)
                self.assertEqual(set(self.tasks.status.values()), {status})
                self.assertEqual(self.printed(), f"crashsieve: switched {word}\n")

    def test_with_no_task_each_could_not(self) -> None:
        for mode in ("disable", "enable"):
            with self.subTest(mode=mode):
                self.assertEqual(self.main("--mode", mode), 2)
                self.assertIn("no installed task; install it first", self.printed())
        self.assertNotIn("/Change", self.tasks.verbs)

    def test_a_refused_switch_is_exit_2_on_both_streams(self) -> None:
        self.use(alert="Ready")
        self.tasks.fail = ("/Change",)
        self.assertEqual(self.main("--mode", "disable"), 2)
        self.assertIn("could not switch off: ", self.printed())
        self.assertIn("ERROR: refused", self.err.getvalue())


class StatusTest(WindowsCase):
    """--mode status."""

    def install_task(self, daily_at: str = "12:15") -> None:
        """Install the task at `daily_at`, then forget the config that said so."""
        write_store(self.store)
        self.configure_crashkeep()
        config = self.write_config(f'daily_at = "{daily_at}"\n')
        self.assertEqual(self.install(), 0, self.err.getvalue())
        config.unlink()
        self.printed()

    def test_an_installed_task_with_a_good_run_is_healthy(self) -> None:
        self.install_task()
        self.write_record()
        self.assertEqual(self.main("--mode", "status"), 0)
        self.assertIn("crashsieve: healthy: last run", self.printed())

    def test_an_absent_task_cannot_be_judged(self) -> None:
        self.write_record()
        self.assertEqual(self.main("--mode", "status"), 2)
        self.assertEqual(
            self.printed(), "crashsieve: the alert agent is not installed\n"
        )

    def test_a_task_that_never_ran_cannot_be_judged(self) -> None:
        self.install_task()
        self.assertEqual(self.main("--mode", "status"), 2)
        self.assertEqual(self.printed(), "crashsieve: no recorded alert run yet\n")

    def test_a_disabled_task_is_off_whatever_the_config(self) -> None:
        self.use(alert="Disabled")
        self.assertEqual(self.main("--mode", "status"), 0)
        self.assertEqual(self.printed(), "crashsieve: off (switched off)\n")
        self.write_config("nonsense = 1\n")
        self.assertEqual(self.main("--mode", "status", "--format", "json"), 0)
        self.assertEqual(json.loads(self.printed())["verdict"], "off")

    def test_a_changed_daily_time_is_drift(self) -> None:
        self.install_task("06:30")
        self.write_record()
        self.assertEqual(self.main("--mode", "status"), 1)
        self.assertEqual(
            self.printed(),
            "crashsieve: the installed agent runs daily at 06:30, the config says "
            "12:15; reinstall it\n",
        )

    def test_a_task_file_with_no_time_or_none_at_all_is_drift(self) -> None:
        self.install_task()
        self.write_record()
        path = next((self.home / "AppData").rglob("*.xml"))
        for content in ("<Task/>".encode("utf-16"), b"\x00", None):
            with self.subTest(content=content):
                path.unlink() if content is None else path.write_bytes(content)
                self.assertEqual(self.main("--mode", "status"), 1)
                self.assertIn("daily time cannot be read", self.printed())

    def test_an_unknown_answer_needs_attention_beside_the_other_checks(self) -> None:
        self.install_task()
        self.write_record(problem="an invented problem")
        self.tasks.query_error = "ERROR: Access is denied.\n"
        self.assertEqual(self.main("--mode", "status"), 1)
        lines = self.printed().splitlines()
        self.assertIn("an invented problem", lines[0])
        self.assertEqual(lines[1], "crashsieve: Could not read:")
        self.assertIn(
            "Task Scheduler's answer about the alert agent is unknown: "
            "exit 1: ERROR: Access is denied.",
            lines[2],
        )

    def test_an_unreadable_record_needs_attention(self) -> None:
        self.use(alert="Ready")
        (self.state / cs_alert_record.RECORD_NAME).mkdir(parents=True)
        self.assertEqual(self.main("--mode", "status"), 1)
        self.assertIn("the alert record cannot be read", self.printed())

    def test_an_unreadable_record_keeps_the_unknown_answer_beside_it(self) -> None:
        self.tasks.query_error = "ERROR: Access is denied.\n"
        (self.state / cs_alert_record.RECORD_NAME).mkdir(parents=True)
        self.assertEqual(self.main("--mode", "status"), 1)
        lines = self.printed().splitlines()
        self.assertEqual(len(lines), 3)
        self.assertIn("the alert record cannot be read", lines[0])
        self.assertIn("alert agent is unknown: exit 1", lines[2])

    def test_status_waits_the_librarys_own_bound(self) -> None:
        self.use(alert="Ready")
        self.main("--mode", "status")
        self.assertEqual(self.tasks.timeouts, [schtasks_agent.SCHTASKS_TIMEOUT_S])


if __name__ == "__main__":
    unittest.main()

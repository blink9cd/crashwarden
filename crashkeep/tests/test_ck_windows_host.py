"""Tests for what a Windows run gets from the real host, and what it leaves for others.

That is the process's own seams, the log for missing streams, and the run record's `awake_s`.
"""

from __future__ import annotations

import dataclasses
import json
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

import ck_agent  # noqa: F401 - puts the shared libraries on sys.path, so it comes first
import atomic_write
import ck_config
import ck_copy
import ck_state
import ck_stream
import cw_windows
from _ck_cli_case import NOW, SCRIPT, crashkeep
from _ck_task_case import TaskCase
from agent_scheduler import JobState
from bounded_run import run_bounded

#: Runs the script named first as `pythonw.exe` would: with no standard streams.
_AS_PYTHONW = (
    "import runpy, sys; sys.argv = sys.argv[1:]; sys.stdout = sys.stderr = None; "
    "runpy.run_path(sys.argv[0], run_name='__main__')"
)
_RUN_TIMEOUT_S = 120


class RealHostTest(unittest.TestCase):
    """The seams the Windows task needs, through crashkeep's own `real_host`."""

    def test_it_reads_this_systems_name_clock_and_scheduler(self) -> None:
        with mock.patch.object(sys, "platform", "invented"):
            self.assertEqual("invented", crashkeep.real_host().platform)
        host = crashkeep.real_host()
        self.assertIs(cw_windows.real_awake_s, host.awake_s)
        self.assertIs(cw_windows.real_scheduler, host.scheduler)
        self.assertIs(sys.stdout, host.out)
        self.assertIs(sys.stderr, host.err)


class LogTest(TaskCase):
    """A run with no standard streams."""

    def test_a_missing_stream_is_the_state_folders_log_for_the_whole_process(
        self,
    ) -> None:
        env = {"XDG_STATE_HOME": str(self.root / "xdg")}
        with (
            mock.patch.dict(os.environ, env),
            mock.patch.object(sys, "argv", ["crashkeep.py"]),
            mock.patch.object(sys, "stdout", None),
            mock.patch.object(sys, "stderr", None),
        ):
            host = crashkeep.real_host()
            self.addCleanup(host.out.close)
            self.assertIs(sys.stdout, host.out)
            self.assertIs(sys.stderr, host.err)
        host.err.write("said\n")
        log = self.root / "xdg" / "crashkeep" / "agent.log"
        self.assertEqual(b"said\n", log.read_bytes())

    def test_a_lone_surrogate_never_raises_on_the_log(self) -> None:
        out, err = cw_windows.with_log(None, None, argv=(), default_state=self.state)
        self.addCleanup(out.close)
        self.host = dataclasses.replace(self.host, out=out, err=err)
        self.assertEqual(2, self.main("--mode", "status"))
        self.host.err.write("said \udc80\n")
        log = (self.state / "agent.log").read_bytes()
        self.assertTrue(log.endswith(b"said \\udc80\n"), log)

    def test_a_refusal_and_its_usage_reach_the_log(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / "state"
            env = {
                **os.environ,
                "XDG_CONFIG_HOME": str(Path(folder) / "config"),
                "XDG_STATE_HOME": str(Path(folder) / "state-home"),
            }
            # Neither reaches a crash folder or a scheduler: both are refused first.
            for mode in ("run", "nonsense"):
                done = run_bounded(
                    [
                        *(sys.executable, "-c", _AS_PYTHONW, str(SCRIPT)),
                        *("--mode", mode, "--state", str(state)),
                    ],
                    env=env,
                    timeout=_RUN_TIMEOUT_S,
                )
                self.assertEqual((2, ""), (done.returncode, done.stdout))
            log = (state / "agent.log").read_text("utf-8")
        self.assertIn("crashkeep: no config at", log)
        self.assertIn("invalid choice: 'nonsense'", log)


class RunRecordTest(TaskCase):
    """What a Windows run records for status and for crashsieve."""

    def record(self) -> dict[str, object]:
        """The record one run writes, as the file holds it."""
        self.assertIn(self.main("--mode", "run"), (0, 1), self.err.getvalue())
        found = json.loads((self.state / ck_state.LAST_RUN_NAME).read_bytes())
        assert isinstance(found, dict)
        return found

    def test_the_awake_time_is_recorded_when_it_is_known_and_real(self) -> None:
        self.set_config()
        ten_years = 10 * 365 * 24 * 3600
        for awake, wanted in ((7, 7), (0, 0), (None, None), (ten_years + 1, None)):
            with self.subTest(awake=awake):
                self.awake = awake
                record = self.record()
                self.assertEqual(wanted, record.get("awake_s"))
                self.assertEqual(wanted is not None, "awake_s" in record)

    def test_a_cleanup_problem_goes_to_the_hosts_own_stream(self) -> None:
        self.set_config()
        name = atomic_write.staging_name("a.dmp", "0123456789abcdef")
        self.plant(name, self.archive / "2021-03")
        refused = PermissionError(13, "in use")
        with mock.patch.object(Path, "unlink", side_effect=refused):
            self.record()
        self.assertIn(f"crashkeep: 2021-03/{name}, left by", self.err.getvalue())

    def test_the_awake_time_is_the_runs_end_not_its_start(self) -> None:
        self.set_config()
        self.plant()
        real = ck_stream.archive_stream

        def slow(*args: object, **kwargs: object) -> ck_copy.ItemResult:
            self.awake = 5000
            return real(*args, **kwargs)  # type: ignore[arg-type]  # handed on as given

        with mock.patch.object(ck_stream, "archive_stream", slow):
            self.assertEqual(5000, self.record()["awake_s"])

    def test_waiting_dumps_are_counted_apart_from_waiting_inbox_reports(self) -> None:
        self.set_config('inbox = "~/inbox"\n')
        moment = NOW.timestamp()
        self.plant()
        os.utime(self.dumps / "a.dmp", (moment, moment))
        self.assertEqual((1, 1), self._waiting())
        inbox = self.home / "inbox"
        inbox.mkdir()
        (inbox / "x.sanitizer").write_bytes(b"==1==ERROR: AddressSanitizer: invented\n")
        os.utime(inbox / "x.sanitizer", (moment, moment))
        self.assertEqual((2, 1), self._waiting())

    def _waiting(self) -> tuple[object, object]:
        """One run's `waiting` and `waiting_dumps`."""
        record = self.record()
        return record["waiting"], record["waiting_dumps"]

    def test_the_lab_folder_alone_has_the_larger_cap(self) -> None:
        vendor = self.local / "Vendor" / "CrashDumps" / "lab"
        self.set_config(
            f"sources = [{json.dumps(str(self.dumps / 'LAB'))}, "
            f"{json.dumps(str(vendor))}]\n"
        )
        # Windows finds a folder by its name in any case; other hosts need it as it is.
        self.plant("full.dmp", self.dumps / "LAB")
        self.plant("vendor.dmp", vendor)
        with mock.patch.object(ck_copy, "MAX_REPORT_BYTES", 5):
            record = self.record()
        # The other one, over the limit, holds no crash to make an excerpt of.
        self.assertEqual(
            (1, 1, 0), (record["copied"], record["no_excerpt"], record["failed"])
        )
        self.assertIn("vendor.dmp: ", self.err.getvalue())

    def test_a_config_with_no_windows_rules_has_no_lab_folder(self) -> None:
        text = f"archive = {json.dumps(str(self.archive))}\n"
        config = ck_config.parse_config(text, home=self.home, base=self.root)
        self.assertIsNone(config.lab_folder)


class HelpTest(TaskCase):
    """What the tool says of itself covers both systems."""

    def test_help_describes_both_systems(self) -> None:
        text = " ".join(crashkeep.build_parser().format_help().split())
        for words in (
            "macOS",
            "Windows",
            "LaunchAgent",
            "Task Scheduler",
            "every hour",
            r"%LOCALAPPDATA%\crashwarden\archive",
        ):
            with self.subTest(words=words):
                self.assertIn(words, text)

    def test_a_missing_config_names_the_windows_install(self) -> None:
        self.assertEqual(2, self.main("--mode", "run"))
        self.assertIn("run --mode install first", self.err.getvalue())

    def test_a_days_old_record_still_reads(self) -> None:
        """A record from before `awake_s` is judged by its finish time."""
        self.set_config()
        self.awake = 2 * 3600
        self.tasks.states["local.crashkeep"] = JobState.INSTALLED
        self.write_record(finished=NOW - timedelta(days=4))
        self.assertEqual(1, self.main("--mode", "status"))
        self.assertIn("no run has recorded since", self.printed())


if __name__ == "__main__":
    unittest.main()

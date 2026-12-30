"""Tests for cs_awake: when the session line says crashkeep's Windows task has stopped."""

from __future__ import annotations

import dataclasses
import json
import os
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import _cs_fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import cs_agent  # noqa: E402 - needs the library path installed above
import cs_awake  # noqa: E402 - as above
import cw_windows  # noqa: E402 - as above
import launchd_agent  # noqa: E402 - as above
from _cs_cli_harness import NOW, CliCase  # noqa: E402 - as above
from _cs_schtasks_fixture import ScriptedSchtasks  # noqa: E402 - as above
from agent_scheduler import JobSpec  # noqa: E402 - as above
from os_schedule_gen import HourlySchedule  # noqa: E402 - as above
from hypothesis import given  # noqa: E402 - as above
from hypothesis import strategies as st  # noqa: E402 - as above

HOUR = 3600
DAYS_4 = timedelta(days=4)


def ran(ago: timedelta, **more: int) -> dict[str, object]:
    """crashkeep's record of a run that finished `ago` before now."""
    return {"finished": (NOW - ago).isoformat(), **more}


class RecordedTest(unittest.TestCase):
    """What crashkeep's record says, read as untrusted."""

    def test_only_a_whole_number_of_seconds_counts(self) -> None:
        self.assertEqual(cs_awake.recorded_run(b'{"awake_s": 7}').awake_s, 7)
        for data in (
            b"{}",
            b"[]",
            b"not json",
            b"\xff",
            b"[" * 100_000,
            b'{"awake_s": true}',
            b'{"awake_s": -1}',
            b'{"awake_s": 1.5}',
            b'{"awake_s": "7"}',
            b'{"awake_s": null}',
        ):
            with self.subTest(data=data[:20]):
                self.assertEqual(
                    cs_awake.recorded_run(data), cs_awake.RecordedRun(None, None)
                )

    def test_only_a_time_with_its_offset_counts(self) -> None:
        self.assertEqual(
            cs_awake.recorded_run(b'{"finished": "2021-03-04T05:06:07-05:00"}'),
            cs_awake.RecordedRun(
                None, datetime(2021, 3, 4, 10, 6, 7, tzinfo=timezone.utc)
            ),
        )
        for value in (b'"2021-03-04T05:06:07"', b'"soon"', b'"\\ud800"', b"7", b"null"):
            with self.subTest(value=value):
                run = cs_awake.recorded_run(b'{"awake_s": 7, "finished": %b}' % value)
                self.assertEqual(run, cs_awake.RecordedRun(7, None))

    def test_a_count_past_any_real_uptime_is_unknown(self) -> None:
        ten_years = 10 * 365 * 24 * HOUR
        for value, expected in ((ten_years, ten_years), (ten_years + 1, None)):
            with self.subTest(value=value):
                self.assertEqual(
                    cs_awake.recorded_run(b'{"awake_s": %d}' % value).awake_s, expected
                )

    @given(
        st.binary()
        | st.builds(
            lambda awake, finished: json.dumps(
                {"awake_s": awake, "finished": finished}
            ).encode(),
            st.integers() | st.none(),
            st.text()
            | st.from_regex(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d([+-]\d\d:\d\d)?")
            | st.datetimes(timezones=st.timezones()).map(datetime.isoformat)
            | st.integers(),
        )
    )
    def test_fuzz_recorded_run(self, data: bytes) -> None:
        run = cs_awake.recorded_run(data)
        self.assertTrue(
            run.awake_s is None or 0 <= run.awake_s <= cw_windows.MAX_AWAKE_S
        )
        if run.finished is not None:
            # Whatever the text was, it can be compared, and it prints as a plain time.
            self.assertIsInstance(NOW - run.finished, timedelta)
            self.assertRegex(run.finished.isoformat(), r"\A[0-9T:.+-]+\Z")


class StoppedLineTest(CliCase):
    """--mode session-check with crashkeep's record of a given age."""

    def check(
        self,
        *,
        record: object = None,
        awake: int | None = None,
        platform: str = "win32",
        **tasks: str,
    ) -> str:
        """Session-check's stdout, `record` being crashkeep's and `tasks` installed."""
        path = self.state_home / "crashkeep" / "last.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        if record is not None:
            path.write_bytes(json.dumps(record).encode())
        self.schtasks = ScriptedSchtasks(self.home, **tasks)
        self.host = dataclasses.replace(
            self.host,
            platform=platform,
            scheduler=self.schtasks.scheduler,
            awake_s=lambda: awake,
        )
        self.out.seek(0)
        self.out.truncate()
        self.assertEqual(self.main("--mode", "session-check"), 0)
        self.assertEqual(self.err.getvalue(), "")
        return self.out.getvalue()

    def test_past_three_hours_awake_it_is_one_line(self) -> None:
        got = self.check(
            record={"awake_s": 100}, awake=100 + 5 * HOUR, crashkeep="Ready"
        )
        self.assertEqual(
            got,
            "crashsieve: crashkeep has not finished a run in 5 hours awake, so new "
            "crashes may not be kept; run crashkeep.py --mode status\n",
        )

    def test_the_edge_is_three_hours(self) -> None:
        record = {"awake_s": 100}
        edge = 100 + 3 * HOUR
        self.assertEqual(self.check(record=record, awake=edge, crashkeep="Ready"), "")
        # Below the bound Task Scheduler is not even asked.
        self.assertEqual(self.schtasks.verbs, [])
        self.assertIn(
            "in 3 hours awake",
            self.check(record=record, awake=edge + 1, crashkeep="Ready"),
        )

    def test_after_a_restart_only_the_new_boots_time_counts(self) -> None:
        record = {"awake_s": 90 * HOUR}
        self.assertEqual(self.check(record=record, awake=HOUR, crashkeep="Ready"), "")
        self.assertIn(
            "in 4 hours awake",
            self.check(record=record, awake=4 * HOUR, crashkeep="Ready"),
        )

    def test_over_three_days_old_an_hour_into_a_boot_is_one_line(self) -> None:
        # Recorded 2.9 hours into its boot, so this boot's 5 undercount as 2.1.
        got = self.check(
            record=ran(DAYS_4, awake_s=10_440), awake=5 * HOUR, crashkeep="Ready"
        )
        self.assertEqual(
            got,
            "crashsieve: crashkeep has not finished a run since "
            "2021-03-02T07:08:09+00:00, over 3 days ago, so new crashes may not be "
            "kept; run crashkeep.py --mode status\n",
        )

    def test_both_edges_of_the_clock_rule(self) -> None:
        days, second = timedelta(days=3), timedelta(seconds=1)
        for ago, awake, said in (
            (days + second, HOUR + 1, True),
            (days, HOUR + 1, False),
            (days + second, HOUR, False),
            (timedelta(days=7), 60, False),
            (-timedelta(days=7), HOUR + 1, False),
        ):
            with self.subTest(ago=ago, awake=awake):
                got = self.check(
                    record=ran(ago, awake_s=90 * HOUR), awake=awake, crashkeep="Ready"
                )
                self.assertEqual("over 3 days ago" in got, said, got)
                self.assertEqual(bool(self.schtasks.verbs), said)

    def test_days_asleep_in_one_boot_leave_an_hour_for_the_next_run(self) -> None:
        record = ran(DAYS_4, awake_s=90 * HOUR)
        for since, said in ((60, False), (HOUR, False), (HOUR + 1, True)):
            with self.subTest(since=since):
                got = self.check(
                    record=record, awake=90 * HOUR + since, crashkeep="Ready"
                )
                self.assertEqual("over 3 days ago" in got, said, got)

    def test_a_boot_that_stays_short_is_never_named(self) -> None:
        for days in (4, 30, 300):
            with self.subTest(days=days):
                record = ran(timedelta(days=days), awake_s=2 * HOUR)
                self.assertEqual(
                    self.check(record=record, awake=50 * 60, crashkeep="Ready"), ""
                )

    def test_the_clock_rule_needs_no_recorded_awake_time(self) -> None:
        got = self.check(record=ran(DAYS_4), awake=2 * HOUR, crashkeep="Ready")
        self.assertIn("over 3 days ago", got)

    def test_an_unusable_finish_time_leaves_the_awake_rule_alone(self) -> None:
        for finished in ("soon", "2021-01-01T00:00:00", 7, None):
            record = {"awake_s": 0, "finished": finished}
            with self.subTest(finished=finished):
                self.assertEqual(
                    self.check(record=record, awake=2 * HOUR, crashkeep="Ready"), ""
                )
                self.assertIn(
                    "in 4 hours awake",
                    self.check(record=record, awake=4 * HOUR, crashkeep="Ready"),
                )

    def test_past_both_limits_the_awake_line_is_the_one(self) -> None:
        got = self.check(
            record=ran(DAYS_4, awake_s=0), awake=4 * HOUR, crashkeep="Ready"
        )
        self.assertEqual(got.count("\n"), 1)
        self.assertIn("in 4 hours awake", got)

    def test_it_is_quiet_where_it_cannot_know(self) -> None:
        late = 9 * HOUR
        self.assertEqual(self.check(awake=late, crashkeep="Ready"), "")
        self.assertEqual(
            self.check(record={"copied": 0}, awake=late, crashkeep="Ready"), ""
        )
        record = {"awake_s": 0}
        self.assertEqual(self.check(record=record, crashkeep="Ready"), "")
        self.assertEqual(self.check(record=ran(DAYS_4), crashkeep="Ready"), "")
        self.assertEqual(
            self.check(record=record, awake=late, platform="darwin", crashkeep="Ready"),
            "",
        )

    def install_file(self, ago: timedelta, state: Path | None = None) -> Path:
        """The task file crashkeep's install left `ago`, its runs recording in `state`."""
        crashkeeps = state or self.state_home / "crashkeep"
        spec = JobSpec(
            name="local.crashkeep",
            program="C:\\Py\\pythonw.exe",
            arguments=("crashkeep.py", "--mode", "run", "--state", str(crashkeeps)),
            description="an invented task",
            schedule=HourlySchedule(0),
            at_login=False,
        )
        ScriptedSchtasks(self.home).scheduler().install(spec)
        path = cw_windows.task_file(self.home, "local.crashkeep")
        when = (NOW - ago).timestamp()
        os.utime(path, (when, when))
        return path

    def test_a_crashkeep_that_never_finished_a_run_is_one_line(self) -> None:
        for name in ("plain", "with space & more"):
            with self.subTest(state_home=name):
                self.state_home = self.root / name
                self.host = dataclasses.replace(
                    self.host,
                    env={**self.host.env, "XDG_STATE_HOME": str(self.state_home)},
                )
                self.install_file(timedelta(hours=4))
                self.assertEqual(
                    self.check(awake=2 * HOUR, crashkeep="Ready"),
                    "crashsieve: crashkeep has never finished a run, so new crashes may "
                    "not be kept; run crashkeep.py --mode status\n",
                )
                self.assertEqual(
                    self.schtasks.timeouts, [launchd_agent.SESSION_CALL_TIMEOUT_S]
                )

    def test_both_edges_of_a_run_never_finished(self) -> None:
        three, second = timedelta(hours=3), timedelta(seconds=1)
        for ago, awake, said in (
            (three + second, HOUR + 1, True),
            (three, HOUR + 1, False),
            (three + second, HOUR, False),
            (three + second, None, False),
            (-three, HOUR + 1, False),
        ):
            with self.subTest(ago=ago, awake=awake):
                self.install_file(ago)
                got = self.check(awake=awake, crashkeep="Ready")
                self.assertEqual("never finished a run" in got, said, got)
                self.assertEqual(bool(self.schtasks.verbs), said)

    def test_never_finished_is_quiet_where_it_cannot_know(self) -> None:
        awake = 9 * HOUR
        old = timedelta(days=1)
        path = self.install_file(old)
        self.assertEqual(self.check(awake=awake), "")
        self.assertEqual(self.check(awake=awake, crashkeep="Disabled"), "")
        self.assertEqual(
            self.check(awake=awake, platform="darwin", crashkeep="Ready"), ""
        )
        # A record that is there and cannot be read is not a run never finished.
        record = self.state_home / "crashkeep" / "last.json"
        record.mkdir(parents=True)
        self.assertEqual(self.check(awake=awake, crashkeep="Ready"), "")
        record.rmdir()
        # Runs told to record elsewhere may well have finished.
        for state in (self.root / "elsewhere", self.state_home / "crashkeep-2"):
            self.install_file(old, state)
            self.assertEqual(self.check(awake=awake, crashkeep="Ready"), "")
        for content in (b"\x00", None):
            path.unlink() if content is None else path.write_bytes(content)
            if content is not None:
                os.utime(path, (0, 0))
            self.assertEqual(self.check(awake=awake, crashkeep="Ready"), "")

    def test_it_is_quiet_when_crashkeep_is_absent_or_switched_off(self) -> None:
        record = {"awake_s": 0}
        late = 9 * HOUR
        self.assertEqual(self.check(record=record, awake=late), "")
        self.assertEqual(
            self.check(record=record, awake=late, crashkeep="Disabled"), ""
        )

    def test_an_unknown_answer_counts_only_with_the_tasks_own_file(self) -> None:
        record = {"awake_s": 0}
        late = 9 * HOUR
        # As a non-English Windows words an absent task: neither answer is known.
        self.assertEqual(self.check(record=record, awake=late, crashkeep="Odd"), "")
        folder = self.home / "AppData" / "Local" / "LocalAgents"
        folder.mkdir(parents=True)
        (folder / f"{cs_agent.LABEL}.xml").write_bytes(b"")
        self.assertEqual(self.check(record=record, awake=late, crashkeep="Odd"), "")
        (folder / "local.crashkeep.xml").write_bytes(b"")
        self.assertIn(
            "in 9 hours awake",
            self.check(record=record, awake=late, crashkeep="Odd"),
        )

    def test_a_record_past_any_real_uptime_is_not_a_restart(self) -> None:
        self.assertEqual(
            self.check(record={"awake_s": 10**12}, awake=9 * HOUR, crashkeep="Ready"),
            "",
        )

    def test_task_scheduler_is_asked_within_the_session_limit(self) -> None:
        self.check(record={"awake_s": 0}, awake=9 * HOUR, crashkeep="Ready")
        self.assertEqual(self.schtasks.timeouts, [launchd_agent.SESSION_CALL_TIMEOUT_S])

    def test_whatever_the_stopped_check_raises_is_one_line_and_exit_0(self) -> None:
        for error in (RuntimeError("at C:/planted"), PermissionError("C:/planted")):
            with self.subTest(error=type(error).__name__):
                with mock.patch.object(cs_awake, "stopped_line", side_effect=error):
                    self.assertEqual(
                        self.check(),
                        "crashsieve: could not check whether crashkeep has stopped "
                        f"({type(error).__name__})\n",
                    )

    def test_a_check_that_could_not_run_still_says_it(self) -> None:
        self.write_config("nonsense = 1\n")
        config = self.xdg / "crashkeep" / "config.toml"
        config.parent.mkdir(parents=True)
        config.write_text(
            f'archive = "{self.reports.as_posix()}"\n', encoding="utf-8", newline="\n"
        )
        lines = self.check(
            record={"awake_s": 0}, awake=9 * HOUR, crashkeep="Ready"
        ).splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn("session check could not run", lines[0])
        self.assertIn("in 9 hours awake", lines[1])


if __name__ == "__main__":
    unittest.main()

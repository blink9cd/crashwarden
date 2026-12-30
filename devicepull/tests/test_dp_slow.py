"""Tests for devicepull's status when launchd is slow: a late answer is not a broken agent.

launchctl is scripted with a clock that a hung call advances by its own bound, so the time a
status could take is read off that clock and no case waits or reaches the real launchd.
"""

from __future__ import annotations

import json
import subprocess
import unittest
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path
from unittest import mock

import dp_agent  # puts the shared libraries on sys.path, so it comes first

import dp_pull
import dp_state
from _dp_cli_case import NOW, REAL_CAPPED, CliCase
from _dp_launchctl import ScriptedLaunchctl

import launchd_agent  # findable only once dp_agent is imported

SWITCH_LATE = "launchd's switch for the agent did not answer in time"
STATE_LATE = "launchd did not answer about the agent in time"
ALL = ("print", "print-disabled")
JUST_NOW = NOW.isoformat(timespec="seconds")
LONG_AGO = (NOW - timedelta(days=30)).isoformat(timespec="seconds")


class HungLaunchctl(ScriptedLaunchctl):
    """ScriptedLaunchctl whose verbs named in `hang` use their whole bound and time out."""

    def __init__(self, *, hang: Sequence[str], loaded: bool = True) -> None:
        super().__init__(dp_agent.LABEL, loaded=loaded)
        self.hang = hang

    def run(
        self, argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """Hang for the whole bound on a named verb, else answer as launchd would."""
        if argv[1] in self.hang:
            self.now += timeout
            raise subprocess.TimeoutExpired(list(argv), timeout)
        return super().run(argv, timeout)


def copied(when: str, *, failure: str | None = None) -> dp_state.DeviceRecord:
    """A device last copied, and last tried, at `when`."""
    return dp_state.DeviceRecord(
        first_attempt=when,
        last_attempt=when,
        last_success=when,
        files_added=0,
        error=None,
        failure=failure,
    )


class SlowStatusTest(CliCase):
    """`--mode status` with launchctl hanging on some or all of its calls."""

    def setUp(self) -> None:
        """An installed agent matching its config, and the library's own `capped`."""
        super().setUp()
        real = mock.patch.object(launchd_agent, "capped", REAL_CAPPED)
        real.start()
        self.addCleanup(real.stop)
        no_drift = mock.patch.object(dp_agent, "drift", return_value=())
        no_drift.start()
        self.addCleanup(no_drift.stop)
        self.write_config()
        self.install_agent_plist(
            b'<?xml version="1.0"?><plist version="1.0"><dict/></plist>'
        )

    def status(self, script: ScriptedLaunchctl) -> tuple[int, dict[str, object]]:
        """Status in both forms: they must agree on the code, and the JSON is returned."""
        self.script_launchd(script)
        self.out.seek(0), self.out.truncate()
        text = self.main("--mode", "status")
        self.out.seek(0), self.out.truncate()
        code = self.main("--mode", "status", "--format", "json")
        self.assertEqual(text, code)
        made = json.loads(self.out.getvalue())
        self.assertEqual(made["exit_code"], code)
        return code, made

    def test_each_late_read_alone_is_a_timeout(self) -> None:
        self.write_record(copied(JUST_NOW))
        for hang, summary in (
            (("print-disabled",), SWITCH_LATE),
            (("print",), STATE_LATE),
            (ALL, SWITCH_LATE),
        ):
            with self.subTest(hang=hang):
                code, made = self.status(HungLaunchctl(hang=hang))
                self.assertEqual((code, made["summary"]), (75, summary))

    def test_the_text_names_each_late_read(self) -> None:
        self.write_record(copied(JUST_NOW))
        self.script_launchd(HungLaunchctl(hang=ALL))
        self.assertEqual(self.main("--mode", "status"), 75)
        self.assertEqual(
            self.out.getvalue(),
            "devicepull: Ran out of time:\n"
            f"devicepull: {SWITCH_LATE}\ndevicepull: {STATE_LATE}\n",
        )

    def test_a_failed_copy_wins_while_every_call_hangs(self) -> None:
        self.write_record(copied(LONG_AGO, failure=dp_state.FAILURE_LOCAL))
        script = HungLaunchctl(hang=ALL)
        code, made = self.status(script)
        self.assertEqual(code, 1)
        self.assertIn("failed on this Mac", str(made["summary"]))
        # Two runs of status, each inside the 90 s its shortest caller gives it.
        self.assertLessEqual(script.now / 2, 60)

    def test_an_agent_that_may_be_off_owes_no_copy_while_every_call_hangs(self) -> None:
        # Switched off, it would copy nothing, and nothing here says it is on.
        for record in (None, copied(LONG_AGO)):
            with self.subTest(record=record):
                if record is not None:
                    self.write_record(record)
                code, made = self.status(HungLaunchctl(hang=ALL))
                self.assertEqual((code, made["summary"]), (75, SWITCH_LATE))

    def test_a_switch_that_answered_on_still_owes_a_copy(self) -> None:
        self.write_record(copied(LONG_AGO))
        code, made = self.status(HungLaunchctl(hang=("print",)))
        self.assertEqual(code, 1)
        self.assertIn("no successful copy since", str(made["summary"]))

    def test_an_absent_agent_with_a_late_switch_may_be_off(self) -> None:
        # Switched off, it would be unloaded and copy nothing: neither is a fault.
        absent = HungLaunchctl(hang=("print-disabled",), loaded=False)
        for record in (None, copied(JUST_NOW), copied(LONG_AGO)):
            with self.subTest(record=record):
                if record is not None:
                    self.write_record(record)
                code, made = self.status(absent)
                self.assertEqual((code, made["summary"]), (75, SWITCH_LATE))

    def test_an_absent_agent_with_a_late_switch_still_shows_a_real_failure(
        self,
    ) -> None:
        self.write_record(copied(LONG_AGO, failure=dp_state.FAILURE_LOCAL))
        absent = HungLaunchctl(hang=("print-disabled",), loaded=False)
        code, made = self.status(absent)
        self.assertEqual(code, 1)
        self.assertIn("failed on this Mac", str(made["summary"]))

    def test_an_absent_agent_with_no_plist_is_not_installed(self) -> None:
        dp_agent.plist_path(self.home).unlink()
        absent = HungLaunchctl(hang=("print-disabled",), loaded=False)
        code, made = self.status(absent)
        self.assertEqual(
            (code, made["summary"]), (2, "the launchd agent is not installed")
        )


class SlowStartTest(unittest.TestCase):
    """A start launchd is slow to take."""

    def test_the_start_gets_launchds_own_bound(self) -> None:
        script = HungLaunchctl(hang=("kickstart",))
        with (
            mock.patch.object(dp_agent, "plist_installed", return_value=True),
            self.assertRaises(launchd_agent.LaunchdTimeout),
        ):
            dp_pull.start(script.ctl(), Path("/invented"), lambda: None)
        self.assertEqual(script.now, launchd_agent.LAUNCHCTL_TIMEOUT_S)


if __name__ == "__main__":
    unittest.main()

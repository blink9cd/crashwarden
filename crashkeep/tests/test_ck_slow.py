"""Tests for crashkeep's status when launchd is slow: a late answer is not a broken agent.

launchctl is scripted with a clock that a hung call advances by its own bound, so the time a
status could take is read off that clock and no case waits or reaches the real launchd.
"""

from __future__ import annotations

import json
import subprocess
import unittest
from collections.abc import Sequence
from unittest import mock

import ck_agent
import ck_status
import launchd_agent
from _ck_cli_case import NOW, REAL_CAPPED
from _ck_fixtures import write_file
from test_ck_switch import UID, ScriptedLaunchctl, SwitchCase

#: What a hung call to each verb leaves in the output.
SWITCH_LATE = "launchd's switch for the agent did not answer in time"
STATE_LATE = "launchd did not answer about the agent in time"
ALL = ("print", "print-disabled")
#: A finish time long past `STALE_AFTER` at the fixture's clock.
LONG_AGO = NOW - 2 * ck_status.STALE_AFTER


class HungLaunchctl(ScriptedLaunchctl):
    """ScriptedLaunchctl whose verbs named in `hang` use their whole bound and time out."""

    def __init__(
        self, *, hang: Sequence[str], refuse: Sequence[str] = (), loaded: bool = True
    ) -> None:
        super().__init__(disabled=False, loaded=loaded)
        self.hang, self.refuse = hang, refuse
        self.now = 0.0

    def run(
        self, argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """Hang for the whole bound on a named verb, else answer as launchd would."""
        if argv[1] in self.hang:
            self.now += timeout
            raise subprocess.TimeoutExpired(list(argv), timeout)
        if argv[1] in self.refuse:
            return subprocess.CompletedProcess(list(argv), 1, "", "refused")
        return super().run(argv, timeout)

    def ctl(self) -> launchd_agent.Launchctl:
        """The Launchctl crashkeep is handed, on this script's own clock."""
        return launchd_agent.Launchctl(
            run=self.run, uid=UID, clock=lambda: self.now, sleep=lambda _: None
        )


class SlowStatusTest(SwitchCase):
    """`--mode status` with launchctl hanging on some or all of its calls."""

    def setUp(self) -> None:
        """An installed agent with a config, and the library's own `capped` restored."""
        super().setUp()
        real = mock.patch.object(launchd_agent, "capped", REAL_CAPPED)
        real.start()
        self.addCleanup(real.stop)
        self.src.mkdir()
        self.write_config()
        self.install_plist(
            b'<?xml version="1.0"?><plist version="1.0"><dict>'
            b"<key>StartCalendarInterval</key><dict><key>Hour</key><integer>12</integer>"
            b"<key>Minute</key><integer>0</integer></dict><key>WatchPaths</key><array>"
            b"<string>"
            + str(self.src).encode()
            + b"</string><string>"
            + self.devices.encode()
            + b"</string></array></dict></plist>"
        )

    def status(self, script: ScriptedLaunchctl) -> tuple[int, dict[str, object]]:
        """Status in both forms: they must agree on the code, and the JSON is returned."""
        self.script(script)
        self.out.seek(0), self.out.truncate()
        text = self.main("--mode", "status")
        self.out.seek(0), self.out.truncate()
        code = self.main("--mode", "status", "--format", "json")
        self.assertEqual(text, code)
        made = json.loads(self.out.getvalue())
        self.assertEqual(made["exit_code"], code)
        return code, made

    def test_each_late_read_alone_is_a_timeout(self) -> None:
        self.write_record()
        for hang, summary in (
            (("print-disabled",), SWITCH_LATE),
            (("print",), STATE_LATE),
            (ALL, SWITCH_LATE),
        ):
            with self.subTest(hang=hang):
                code, made = self.status(HungLaunchctl(hang=hang))
                self.assertEqual((code, made["summary"]), (75, summary))

    def test_the_text_names_each_late_read(self) -> None:
        self.write_record()
        self.script(HungLaunchctl(hang=ALL))
        self.assertEqual(self.main("--mode", "status"), 75)
        self.assertEqual(
            self.out.getvalue(),
            "crashkeep: Ran out of time:\n"
            f"crashkeep: {SWITCH_LATE}\ncrashkeep: {STATE_LATE}\n",
        )

    def test_a_real_failure_wins_while_every_call_hangs(self) -> None:
        self.write_record(failed=1)
        script = HungLaunchctl(hang=ALL)
        code, made = self.status(script)
        self.assertEqual(code, 1)
        self.assertIn("failed to keep 1", str(made["summary"]))
        # Two runs of status, each inside the 90 s its shortest caller gives it.
        self.assertLessEqual(script.now / 2, 60)

    def test_an_agent_that_may_be_off_owes_no_run_while_every_call_hangs(self) -> None:
        # Switched off, it would have an old run or none, and nothing here says it is on.
        self.assertEqual(self.status(HungLaunchctl(hang=ALL))[0], 75)
        self.write_record(finished=LONG_AGO)
        code, made = self.status(HungLaunchctl(hang=ALL))
        self.assertEqual((code, made["summary"]), (75, SWITCH_LATE))

    def test_a_switch_that_answered_on_still_owes_a_run(self) -> None:
        state_only = HungLaunchctl(hang=("print",))
        code, made = self.status(state_only)
        self.assertEqual((code, made["summary"]), (2, "no recorded run yet"))
        self.write_record(finished=LONG_AGO)
        code, made = self.status(state_only)
        self.assertEqual(code, 1)
        self.assertIn("no run has recorded since", str(made["summary"]))

    def test_an_unreadable_finish_time_wins_while_every_call_hangs(self) -> None:
        # A malformed record is a fault whether or not the agent is off.
        self.write_record()
        written = json.loads((self.state / "last.json").read_text(encoding="utf-8"))
        broken = json.dumps(written | {"finished": "not a time"})
        write_file(self.state, "last.json", broken.encode())
        code, made = self.status(HungLaunchctl(hang=ALL))
        self.assertEqual(code, 1)
        self.assertIn("cannot be read as a time", str(made["summary"]))

    def test_a_state_launchd_refused_wins_while_the_switch_hangs(self) -> None:
        # A refusal is an answer, so it is reported even with no run recorded yet.
        refused = HungLaunchctl(hang=("print-disabled",), refuse=("print",))
        code, made = self.status(refused)
        self.assertEqual(
            (code, made["summary"]), (1, "launchd's answer about the agent was unknown")
        )

    def test_a_malformed_record_wins_while_every_call_hangs(self) -> None:
        write_file(self.state, "last.json", b"not json")
        code, made = self.status(HungLaunchctl(hang=ALL))
        self.assertEqual(code, 1)
        self.assertIn("malformed", str(made["summary"]))

    def test_an_absent_agent_with_a_late_switch_may_be_off(self) -> None:
        # Switched off, it would be unloaded and have no fresh run: neither is a fault.
        absent = HungLaunchctl(hang=("print-disabled",), loaded=False)
        self.assertEqual(self.status(absent)[0], 75)
        self.write_record(finished=LONG_AGO)
        code, made = self.status(absent)
        self.assertEqual((code, made["summary"]), (75, SWITCH_LATE))

    def test_an_absent_agent_with_a_late_switch_still_shows_a_real_failure(
        self,
    ) -> None:
        self.write_record(failed=1)
        absent = HungLaunchctl(hang=("print-disabled",), loaded=False)
        code, made = self.status(absent)
        self.assertEqual(code, 1)
        self.assertIn("failed to keep 1", str(made["summary"]))

    def test_a_stale_run_is_a_fault_when_launchd_holds_the_agent(self) -> None:
        self.write_record(finished=LONG_AGO)
        code, made = self.status(HungLaunchctl(hang=("print-disabled",)))
        self.assertEqual(code, 1)
        self.assertIn("no run has recorded since", str(made["summary"]))

    def test_an_absent_agent_with_no_plist_is_not_installed(self) -> None:
        ck_agent.plist_path(self.home).unlink()
        absent = HungLaunchctl(hang=("print-disabled",), loaded=False)
        code, made = self.status(absent)
        self.assertEqual(
            (code, made["summary"]), (2, "the launchd agent is not installed")
        )


if __name__ == "__main__":
    unittest.main()

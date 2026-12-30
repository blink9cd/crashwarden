"""Tests for crashsieve's status and page when launchd is slow: late is not broken.

launchctl is scripted with a clock that a hung call advances by its own bound, so the time a
status could take is read off that clock and no case waits or reaches the real launchd.
"""

from __future__ import annotations

import dataclasses
import json
import subprocess
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_agent  # noqa: E402 - needs the library path installed above
import cs_alert_record  # noqa: E402 - as above
import cs_alert_status  # noqa: E402 - as above
import cs_config  # noqa: E402 - as above
import cs_page_build  # noqa: E402 - as above
import launchd_agent  # noqa: E402 - as above
from _cs_cli_harness import NOW, REAL_CAPPED, CliCase  # noqa: E402 - as above
from _cs_launchctl_fixture import ScriptedLaunchctl  # noqa: E402 - as above
from cs_alert_record import AlertRecord  # noqa: E402 - as above

SWITCH_LATE = "launchd's switch for the alert agent did not answer in time"
STATE_LATE = "launchd did not answer about the alert agent in time"
ALL = ("print", "print-disabled")
LONG_AGO = NOW - 2 * cs_alert_status.STALE_AFTER


class HungLaunchctl(ScriptedLaunchctl):
    """ScriptedLaunchctl whose verbs named in `hang` use their whole bound and time out."""

    def __init__(self, *, hang: Sequence[str], loaded: bool = True) -> None:
        super().__init__(loaded=loaded)
        self.hang = hang

    def run(
        self, argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """Hang for the whole bound on a named verb, else answer as launchd would."""
        if argv[1] in self.hang:
            self.now += timeout
            raise subprocess.TimeoutExpired(list(argv), timeout)
        return super().run(argv, timeout)


class SlowCase(CliCase):
    """An installed alert agent matching its config, read through the real library."""

    def setUp(self) -> None:
        """Restore the library's own reads, and install a plist that has not drifted."""
        super().setUp()
        self.switched_on.stop()
        for target, name, value in (
            (launchd_agent, "capped", REAL_CAPPED),
            (cs_agent, "drift", lambda _config, _installed: ()),
        ):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        plist = cs_agent.plist_path(self.home)
        plist.parent.mkdir(parents=True)
        plist.write_bytes(b'<?xml version="1.0"?><plist version="1.0"><dict/></plist>')

    def use(self, script: HungLaunchctl) -> None:
        """Hand the Host `script`."""
        self.host = dataclasses.replace(self.host, launchctl=script.ctl)

    def record(
        self, *, stale: bool = False, problem: str = "", finished: str | None = None
    ) -> None:
        """Write the last alert run's record; `finished` replaces its time as written."""
        when = LONG_AGO if stale else NOW
        if finished is None:
            finished = when.isoformat(timespec="seconds")
        cs_alert_record.write_alert_record(
            self.state,
            AlertRecord(finished=finished, problem=problem),
        )


class SlowStatusTest(SlowCase):
    """`--mode status` with launchctl hanging on some or all of its calls."""

    def status(self, script: HungLaunchctl) -> tuple[int, dict[str, object]]:
        """Status in both forms: they must agree on the code, and the JSON is returned."""
        self.use(script)
        self.out.seek(0), self.out.truncate()
        text = self.main("--mode", "status")
        self.out.seek(0), self.out.truncate()
        code = self.main("--mode", "status", "--format", "json")
        self.assertEqual(text, code)
        made = json.loads(self.out.getvalue())
        self.assertEqual(made["exit_code"], code)
        return code, made

    def test_each_late_read_alone_is_a_timeout(self) -> None:
        self.record()
        for hang, summary in (
            (("print-disabled",), SWITCH_LATE),
            (("print",), STATE_LATE),
            (ALL, SWITCH_LATE),
        ):
            with self.subTest(hang=hang):
                code, made = self.status(HungLaunchctl(hang=hang))
                self.assertEqual((code, made["summary"]), (75, summary))

    def test_the_text_names_each_late_read(self) -> None:
        self.record()
        self.use(HungLaunchctl(hang=ALL))
        self.assertEqual(self.main("--mode", "status"), 75)
        self.assertEqual(
            self.out.getvalue(),
            "crashsieve: Ran out of time:\n"
            f"crashsieve: {SWITCH_LATE}\ncrashsieve: {STATE_LATE}\n",
        )

    def test_a_failed_alert_run_wins_while_every_call_hangs(self) -> None:
        self.record(problem="an invented problem")
        script = HungLaunchctl(hang=ALL)
        code, made = self.status(script)
        self.assertEqual(code, 1)
        self.assertIn(": an invented problem", str(made["summary"]))
        # Two runs of status, each inside the 90 s its shortest caller gives it.
        self.assertLessEqual(script.now / 2, 60)

    def test_an_unreadable_record_wins_while_the_switch_hangs(self) -> None:
        (self.state / cs_alert_record.RECORD_NAME).mkdir(parents=True)
        code, made = self.status(HungLaunchctl(hang=ALL))
        self.assertEqual(code, 1)
        self.assertIn("the alert record cannot be read", str(made["summary"]))
        self.assertEqual(len(made["reasons"]), 2)  # type: ignore[arg-type]  # parsed JSON

    def test_an_agent_that_may_be_off_owes_no_run_while_every_call_hangs(self) -> None:
        # Switched off, it would have an old run or none, and nothing here says it is on.
        self.assertEqual(self.status(HungLaunchctl(hang=ALL))[0], 75)
        self.record(stale=True)
        code, made = self.status(HungLaunchctl(hang=ALL))
        self.assertEqual((code, made["summary"]), (75, SWITCH_LATE))

    def test_a_switch_that_answered_on_still_owes_a_run(self) -> None:
        state_only = HungLaunchctl(hang=("print",))
        code, made = self.status(state_only)
        self.assertEqual((code, made["summary"]), (2, "no recorded alert run yet"))
        self.record(stale=True)
        code, made = self.status(state_only)
        self.assertEqual(code, 1)
        self.assertIn("no alert run has recorded since", str(made["summary"]))

    def test_an_unreadable_finish_time_wins_while_every_call_hangs(self) -> None:
        # A malformed record is a fault whether or not the agent is off.
        self.record(finished="not a time")
        code, made = self.status(HungLaunchctl(hang=ALL))
        self.assertEqual(code, 1)
        self.assertIn("cannot be read as a time", str(made["summary"]))

    def test_an_absent_agent_with_a_late_switch_may_be_off(self) -> None:
        # Switched off, it would be unloaded and have no fresh run: neither is a fault.
        absent = HungLaunchctl(hang=("print-disabled",), loaded=False)
        self.assertEqual(self.status(absent)[0], 75)
        self.record(stale=True)
        code, made = self.status(absent)
        self.assertEqual((code, made["summary"]), (75, SWITCH_LATE))

    def test_an_absent_agent_with_a_late_switch_still_shows_a_real_failure(
        self,
    ) -> None:
        self.record(problem="an invented problem")
        absent = HungLaunchctl(hang=("print-disabled",), loaded=False)
        code, made = self.status(absent)
        self.assertEqual(code, 1)
        self.assertIn(": an invented problem", str(made["summary"]))


class SlowPageTest(SlowCase):
    """The sweep page's own look at launchd, which must not hold the page up."""

    def test_the_alert_row_waits_and_gives_launchd_a_short_bound(self) -> None:
        self.record()
        script = HungLaunchctl(hang=ALL)
        self.use(script)
        (row,) = (
            row
            for row in cs_page_build.page_health(
                self.host,
                self.root / "crashsieve",
                cs_alert_record.read_alert_record(self.state),
                cs_config.SieveConfig(store=None, ledger=None, evidence_root=None),
            )
            if row.name == "crashsieve alerts"
        )
        self.assertEqual((row.code, row.line), (75, SWITCH_LATE))
        self.assertEqual(script.now, 2 * launchd_agent.SESSION_CALL_TIMEOUT_S)


if __name__ == "__main__":
    unittest.main()

"""Tests for devicepull.py deciding `off` first, and for a launchctl that cannot be had.

A switched-off agent reports `off`, exit 0, with its device rows, whatever the record or
the install time says, and with no rows when the config cannot load. A host whose
launchctl cannot be made still gets one stdout line from a switch, and status still prints
its JSON object. launchd is replaced at `launchd_agent`'s own calls and every path is under
a temporary folder.
"""

from __future__ import annotations

import dataclasses
import json
import unittest
from unittest import mock

import dp_agent  # noqa: F401 - puts the shared libraries on sys.path, so it comes first
import dp_state
from _dp_cli_case import LOADED, NOW, CliCase

import cw_status  # this and the one below are findable only once dp_agent is imported
import launchd_agent

ROWS = [["device device-one", "on devicectl"]]
#: The last pull row of a copy made at NOW.
COPIED_NOW = ["last pull", NOW.isoformat(timespec="seconds")]


class OffFirstTest(CliCase):
    """The agent switched off: `off`, exit 0, ahead of every other status check."""

    def setUp(self) -> None:
        """The agent reads switched off."""
        super().setUp()
        self.switch_off()

    def status_json(self) -> tuple[int, dict[str, object]]:
        """Run status as JSON: its exit code and the object it printed."""
        with mock.patch.object(launchd_agent, "agent_state", return_value=LOADED):
            code = self.main("--mode", "status", "--format", "json")
        return code, json.loads(self.out.getvalue())

    def assert_off(self, rows: list[list[str]]) -> None:
        """Status is `off`, exit 0, carrying `rows` and no reason."""
        code, made = self.status_json()
        self.assertEqual(code, 0, made)
        self.assertEqual(made["verdict"], cw_status.OFF_VERDICT)
        self.assertEqual(made["rows"], rows)
        self.assertEqual(made["reasons"], [])

    def test_off_with_a_malformed_record(self) -> None:
        self.write_config()
        self.state.mkdir(parents=True)
        (self.state / dp_state.LAST_RUN_NAME).write_text(
            "not json", encoding="utf-8", newline="\n"
        )
        self.assert_off(ROWS)

    def test_off_with_an_unreadable_install_time(self) -> None:
        self.write_config()
        (self.state / dp_state.INSTALLED_NAME).mkdir(parents=True)
        self.assert_off([*ROWS, ["last pull", "never"]])

    def test_off_with_no_config_carries_no_rows(self) -> None:
        self.assert_off([])

    def test_off_with_an_invalid_config_carries_no_rows(self) -> None:
        self.write_config(extra="surprise = 1\n")
        self.assert_off([])


class NoLaunchctlTest(CliCase):
    """A host whose launchctl cannot be made: a switch's line, and status's object."""

    def setUp(self) -> None:
        """The host's launchctl raises when it is asked for."""
        super().setUp()

        def no_launchctl() -> launchd_agent.Launchctl:
            raise launchd_agent.LaunchdError("no launchctl here")

        self.host = dataclasses.replace(self.host, launchctl=no_launchctl)

    def test_a_switch_still_prints_its_line(self) -> None:
        self.assertEqual(self.main("--mode", "disable"), 2)
        self.assertEqual(
            self.out.getvalue(), "devicepull: could not switch off: no launchctl here\n"
        )
        self.assertEqual(self.err.getvalue(), "devicepull: no launchctl here\n")

    def test_status_still_prints_its_object_and_judges_the_rest(self) -> None:
        self.write_config()
        stamp = NOW.isoformat(timespec="seconds")
        self.write_record(dp_state.DeviceRecord(stamp, stamp, stamp, 1, None, None))
        self.assertEqual(self.main("--mode", "status", "--format", "json"), 1)
        made = json.loads(self.out.getvalue())
        self.assertEqual(made["rows"], [*ROWS, COPIED_NOW])
        # One line names the cause; no second "answer was unknown" line repeats it.
        self.assertEqual(
            made["reasons"],
            [
                {
                    "kind": "needs attention",
                    "text": "launchd's switch for the agent cannot be read: "
                    "no launchctl here",
                }
            ],
        )


if __name__ == "__main__":
    unittest.main()

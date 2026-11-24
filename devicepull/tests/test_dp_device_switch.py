"""Tests for devicepull.py with a device switched off by its config's `enabled = false`.

A run skips that device and says so; status never judges it, and its JSON carries one row
per device, on or off, whatever the verdict, including an agent switched off. Every
device id is invented, launchd is replaced at `launchd_agent`'s own calls, and every path
is under a temporary folder.
"""

from __future__ import annotations

import dataclasses
import json
import unittest
from datetime import timedelta
from unittest import mock

import dp_agent  # noqa: F401 - puts the shared libraries on sys.path, so it comes first
import dp_state
from _dp_cli_case import LOADED, NOW, CliCase

import cw_status  # this and the one below are findable only once dp_agent is imported
import launchd_agent

ROWS = [
    ["device device-one", "on devicectl"],
    ["device device-two", "off idevicecrashreport"],
    # Neither device has a recorded copy.
    ["last pull", "never"],
]


class DeviceSwitchCliTest(CliCase):
    """`device-one` on, `device-two` off on the idevicecrashreport route."""

    def setUp(self) -> None:
        """The config with both devices, and their destinations."""
        super().setUp()
        self.write_config()
        two = self.root / "dest-two"
        two.mkdir()
        with self.config.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(
                f'\n[[devices]]\nid = "device-two"\nenabled = false\n'
                f'route = "idevicecrashreport"\ndestination = "{two}"\n'
            )

    def status_json(
        self, agent: launchd_agent.AgentState = LOADED
    ) -> tuple[int, dict[str, object]]:
        """Run status as JSON: its exit code and the object it printed."""
        with mock.patch.object(launchd_agent, "agent_state", return_value=agent):
            code = self.main("--mode", "status", "--format", "json")
        return code, json.loads(self.out.getvalue())

    def record_two_stale(self) -> None:
        """Record device-one copied now and device-two not copied for 30 days."""
        stamp = NOW.isoformat(timespec="seconds")
        old = (NOW - timedelta(days=30)).isoformat(timespec="seconds")
        dp_state.write_last_run(
            self.state,
            dp_state.RunRecord(
                stamp,
                {
                    "device-one": dp_state.DeviceRecord(
                        stamp, stamp, stamp, 1, None, None
                    ),
                    "device-two": dp_state.DeviceRecord(old, old, old, 1, None, None),
                },
            ),
        )

    def test_a_run_skips_the_switched_off_device_and_says_so(self) -> None:
        self.assertEqual(self.main("--mode", "run"), 0, self.err.getvalue())
        self.assertIn("devicepull: device-one: copied", self.out.getvalue())
        self.assertIn(
            "devicepull: device-two: switched off, not copied\n", self.out.getvalue()
        )

    def test_a_stale_switched_off_device_is_never_judged(self) -> None:
        self.record_two_stale()
        with mock.patch.object(launchd_agent, "agent_state", return_value=LOADED):
            self.assertEqual(self.main("--mode", "status"), 0, self.out.getvalue())
        self.assertNotIn("device-two", self.out.getvalue())

    def test_json_rows_carry_every_device_when_healthy(self) -> None:
        self.record_two_stale()
        code, made = self.status_json()
        self.assertEqual(code, 0)
        rows = made["rows"]
        assert isinstance(rows, list)
        # device-two is switched off, so its stale copy is not the last pull.
        self.assertEqual(rows[:2], ROWS[:2])
        self.assertEqual(rows[2], ["last pull", NOW.isoformat(timespec="seconds")])
        self.assertEqual(rows[3][0], cw_status.STATUS_LABEL)

    def test_json_rows_carry_every_device_when_needing_attention(self) -> None:
        dp_state.write_install_time(
            self.state, (NOW - timedelta(days=30)).isoformat(timespec="seconds")
        )
        code, made = self.status_json()
        self.assertEqual(code, 1)
        self.assertEqual(made["rows"], ROWS)
        self.assertTrue(made["reasons"])

    def test_json_rows_carry_every_device_when_it_cannot_judge(self) -> None:
        code, made = self.status_json(launchd_agent.AgentState.ABSENT)
        self.assertEqual(code, 2)
        self.assertEqual(made["rows"], ROWS)

    def test_json_rows_carry_every_device_when_the_agent_is_off(self) -> None:
        self.switch_off()
        code, made = self.status_json()
        self.assertEqual(code, 0)
        self.assertEqual(made["verdict"], cw_status.OFF_VERDICT)
        self.assertEqual(made["rows"], ROWS)

    def test_a_switched_off_device_s_missing_folder_is_no_problem(self) -> None:
        (self.root / "dest-two").rmdir()
        self.record_two_stale()
        with mock.patch.object(launchd_agent, "agent_state", return_value=LOADED):
            self.assertEqual(self.main("--mode", "status"), 0, self.out.getvalue())
        self.assertEqual(self.main("--mode", "run"), 0, self.err.getvalue())
        self.assertIn("devicepull: device-one: copied", self.out.getvalue())
        self.assertNotIn("dest-two", self.err.getvalue())

    def test_text_status_with_every_device_off_prints_the_summary(self) -> None:
        text = self.config.read_text(encoding="utf-8")
        one = 'id = "device-one"\n'
        self.assertIn(one, text)
        self.config.write_text(
            text.replace(one, f"{one}enabled = false\n"),
            encoding="utf-8",
            newline="\n",
        )
        with mock.patch.object(launchd_agent, "agent_state", return_value=LOADED):
            self.assertEqual(self.main("--mode", "status"), 0, self.err.getvalue())
        self.assertEqual(self.out.getvalue(), "devicepull: healthy\n")

    def test_json_rows_end_with_each_device_s_recorded_type(self) -> None:
        self.record_two_stale()
        record = dp_state.read_last_run(self.state).record
        assert record is not None
        typed = {
            key: dataclasses.replace(value, device_type="AppleTV")
            for key, value in record.devices.items()
        }
        dp_state.write_last_run(self.state, dataclasses.replace(record, devices=typed))
        _code, made = self.status_json()
        rows = made["rows"]
        assert isinstance(rows, list)
        devices = ROWS[:2]
        self.assertEqual(
            rows[:2], [[name, f"{value} AppleTV"] for name, value in devices]
        )

    def test_json_without_a_config_has_no_device_rows(self) -> None:
        self.config.unlink()
        code, made = self.status_json()
        self.assertEqual(code, 2)
        self.assertEqual(made["rows"], [])


if __name__ == "__main__":
    unittest.main()

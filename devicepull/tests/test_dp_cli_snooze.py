"""Tests for devicepull.py's `--mode snooze` and `--mode unsnooze`, and what status shows.

The config names invented devices only, the clock is fixed, and launchd is replaced at
`launchd_agent`'s own calls, so no test reaches a device or the real launchd.
"""

from __future__ import annotations

import dataclasses
import json
from datetime import timedelta
from unittest import mock

import dp_agent  # noqa: F401 - puts the shared libraries on sys.path, so it comes first
import dp_snooze
import dp_snooze_view
import dp_state
from _dp_cli_case import LOADED, NOW, CliCase, answers


def _at(days: float) -> str:
    """The ISO time `days` after NOW (before it when negative)."""
    return (NOW + timedelta(days=days)).isoformat(timespec="seconds")


def _stale() -> dp_state.DeviceRecord:
    """device-one's record: last copied ten days ago, unreachable since."""
    return dp_state.DeviceRecord(
        first_attempt=_at(-30),
        last_attempt=_at(0),
        last_success=_at(-10),
        files_added=0,
        error="ERROR: no route",
        failure=dp_state.FAILURE_DEVICE,
        device_type="AppleTV",
    )


class SnoozeModeTest(CliCase):
    """Snooze and unsnooze through main(), each refusal, and status after each."""

    def setUp(self) -> None:
        super().setUp()
        self.write_config()
        self.write_record(_stale())
        dp_state.write_install_time(self.state, _at(-60))

    def status(self, *extra: str) -> int:
        """Run status with the agent loaded, its output reset first."""
        self.out.seek(0)
        self.out.truncate()
        with answers(LOADED):
            return self.main("--mode", "status", *extra)

    def test_snooze_defaults_to_fourteen_days_and_lifts_attention(self) -> None:
        self.assertEqual(self.status(), 1)
        self.assertEqual(self.main("--mode", "snooze", "--id", "device-one"), 0)
        self.assertIn(f"device-one: snoozed until {_at(14)}", self.out.getvalue())
        self.assertEqual(self.status(), 0)
        self.assertIn("snoozed until", self.out.getvalue())

    def test_status_json_carries_the_snooze(self) -> None:
        self.main("--mode", "snooze", "--id", "device-one", "--days", "7")
        self.assertEqual(self.status("--format", "json"), 0)
        made = json.loads(self.out.getvalue())
        self.assertIn(["snooze device-one", f"until {_at(7)}"], made["rows"])
        notes = [row for row in made["rows"] if row[0] == "note"]
        self.assertEqual(len(notes), 1)
        self.assertIn("device-one (AppleTV)", notes[0][1])

    def test_the_snooze_lapses_at_its_end(self) -> None:
        self.main("--mode", "snooze", "--id", "device-one", "--days", "1")
        self.host = dataclasses.replace(self.host, now=lambda: NOW + timedelta(days=2))
        self.assertEqual(self.status(), 1)
        self.assertIn(f"snoozed since {_at(0)}", self.out.getvalue())

    def test_unsnooze_lifts_it_early(self) -> None:
        self.main("--mode", "snooze", "--id", "device-one")
        self.out.seek(0)
        self.out.truncate()
        self.assertEqual(self.main("--mode", "unsnooze", "--id", "device-one"), 0)
        self.assertEqual(self.out.getvalue(), "device-one: unsnoozed\n")
        self.assertEqual(self.status(), 1)

    def test_unsnooze_of_a_device_not_snoozed_says_so(self) -> None:
        self.assertEqual(self.main("--mode", "unsnooze", "--id", "device-one"), 0)
        self.assertEqual(self.out.getvalue(), "device-one: not snoozed\n")

    def test_an_unknown_id_is_refused_naming_the_devices_by_type(self) -> None:
        code = self.main("--mode", "snooze", "--id", "nobody")
        self.assertEqual(code, 2)
        line = self.out.getvalue()
        self.assertTrue(line.startswith("snooze: no device has that id"), line)
        self.assertIn("AppleTV (…-one)", line)
        self.assertNotIn("device-one", line)
        self.assertNotIn("nobody", line)
        self.assertIn("devicepull: no device has that id", self.err.getvalue())
        self.assertFalse((self.state / dp_snooze.SNOOZE_NAME).exists())

    def test_an_unknown_id_without_a_type_is_named_by_route(self) -> None:
        self.write_record(dataclasses.replace(_stale(), device_type=None))
        self.assertEqual(self.main("--mode", "unsnooze", "--id", "nobody"), 2)
        self.assertIn("devicectl (…-one)", self.out.getvalue())

    def test_an_unknown_id_with_no_device_configured_says_so(self) -> None:
        self.config.write_text("stale_days = 7\n", encoding="utf-8", newline="\n")
        self.assertEqual(self.main("--mode", "snooze", "--id", "nobody"), 2)
        self.assertEqual(
            self.out.getvalue(),
            "snooze: no device has that id; the config names no device\n",
        )

    def test_a_missing_id_is_refused(self) -> None:
        self.assertEqual(self.main("--mode", "snooze"), 2)
        self.assertEqual(self.out.getvalue(), "snooze: needs --id\n")

    def test_days_out_of_range_are_refused(self) -> None:
        for days in ("0", "91"):
            with self.subTest(days):
                self.out.seek(0)
                self.out.truncate()
                code = self.main(
                    "--mode", "snooze", "--id", "device-one", "--days", days
                )
                self.assertEqual(code, 2)
                self.assertEqual(self.out.getvalue(), "snooze: --days takes 1 to 90\n")

    def test_days_is_for_snooze_only(self) -> None:
        self.assertEqual(
            self.main("--mode", "unsnooze", "--id", "device-one", "--days", "3"), 2
        )
        self.assertIn("--days is for --mode snooze only", self.err.getvalue())

    def test_an_unreadable_config_is_refused(self) -> None:
        self.config.write_bytes(b"not toml [")
        self.assertEqual(self.main("--mode", "snooze", "--id", "device-one"), 2)
        self.assertTrue(self.out.getvalue().startswith("snooze: "))

    def test_a_busy_snooze_file_is_refused(self) -> None:
        with mock.patch.object(
            dp_snooze, "snooze", side_effect=dp_snooze.SnoozeBusy("busy")
        ):
            self.assertEqual(self.main("--mode", "snooze", "--id", "device-one"), 2)
        self.assertEqual(self.out.getvalue(), "snooze: busy\n")

    def test_an_unreadable_record_still_snoozes(self) -> None:
        (self.state / dp_state.LAST_RUN_NAME).write_bytes(b"{")
        self.assertEqual(self.main("--mode", "snooze", "--id", "device-one"), 0)

    def test_an_unreadable_record_is_taken_as_no_copy(self) -> None:
        with mock.patch.object(dp_state, "read_last_run", side_effect=OSError("no")):
            self.assertEqual(self.main("--mode", "snooze", "--id", "device-one"), 0)

    def test_an_unreadable_snooze_file_honors_no_snooze(self) -> None:
        self.main("--mode", "snooze", "--id", "device-one")
        with mock.patch.object(
            dp_snooze_view, "read_snoozes", side_effect=OSError("no")
        ):
            self.assertEqual(self.status(), 1)
        self.assertIn("snooze file cannot be read (no)", self.out.getvalue())
        self.assertIn("reset the snoozes", self.out.getvalue())

    def test_unsnooze_replaces_a_malformed_file_and_status_clears(self) -> None:
        (self.state / dp_snooze.SNOOZE_NAME).write_bytes(b"{")
        self.assertEqual(self.status(), 1)
        self.assertIn("snooze file is malformed", self.out.getvalue())
        self.out.seek(0)
        self.out.truncate()
        self.assertEqual(self.main("--mode", "unsnooze", "--id", "device-one"), 0)
        self.assertEqual(
            self.out.getvalue(),
            "device-one: not snoozed; the malformed snooze file was replaced\n",
        )
        self.status()
        self.assertNotIn("snooze file", self.out.getvalue())

    def test_an_unreadable_snooze_file_is_refused_with_its_reason(self) -> None:
        (self.state / dp_snooze.SNOOZE_NAME).mkdir()
        for mode in ("snooze", "unsnooze"):
            with self.subTest(mode):
                self.out.seek(0)
                self.out.truncate()
                self.assertEqual(self.main("--mode", mode, "--id", "device-one"), 2)
                self.assertTrue(self.out.getvalue().startswith(f"{mode}: "))
                self.assertIn(dp_snooze.SNOOZE_NAME, self.out.getvalue())

    def test_a_run_that_copies_clears_the_snooze(self) -> None:
        self.main("--mode", "snooze", "--id", "device-one")
        self.assertEqual(self.main("--mode", "run"), 0)
        self.assertEqual(dp_snooze.read_snoozes(self.state).snoozes, {})

    def test_a_run_that_cannot_clear_warns_and_keeps_its_code(self) -> None:
        self.main("--mode", "snooze", "--id", "device-one")
        with mock.patch.object(dp_snooze, "clear", side_effect=OSError("held")):
            self.assertEqual(self.main("--mode", "run"), 0)
        self.assertIn(
            "warning: the snooze could not be cleared: held", self.err.getvalue()
        )

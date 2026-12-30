"""Tests for devicepull.py's `--format`: status as one JSON object, and only status.

The JSON is cw_status's shape, built from the same code and lines the text form prints;
these tests read it back and check its exit code against the command's. The config names
an invented device, and launchd is replaced at `launchd_agent`'s own calls.
"""

from __future__ import annotations

import io
import json
import unittest
from datetime import timedelta
from unittest import mock

import dp_agent  # noqa: F401 - puts the shared libraries on sys.path, so it comes first
import dp_state
from _dp_cli_case import LOADED, NOW, CliCase, answers

import cw_status  # this and the one below are findable only once dp_agent is imported
import launchd_agent


class StatusFormatTest(CliCase):
    """`--format table` prints as before; `--format json` prints one object, status only."""

    def test_the_text_form_is_unchanged_line_for_line(self) -> None:
        with answers(LOADED):
            code = self.main("--mode", "status", "--format", "table")
        self.assertEqual(code, 2)
        self.assertEqual(
            self.out.getvalue(), f"devicepull: not set up: no config at {self.config}\n"
        )

    def status_json(
        self, agent: launchd_agent.AgentState = LOADED
    ) -> tuple[int, dict[str, object]]:
        """Run status as JSON: its exit code and the one object it printed."""
        with answers(agent):
            code = self.main("--mode", "status", "--format", "json")
        text = self.out.getvalue()
        self.assertTrue(text.endswith("\n"), text)
        self.assertEqual(text.count("\n"), 1, text)
        made = json.loads(text)
        self.assertEqual(made["tool"], "devicepull")
        self.assertEqual(made["exit_code"], code)
        self.assertEqual(self.err.getvalue(), "")
        return code, made

    def assert_reasons(self, made: dict[str, object], kind: str, *texts: str) -> None:
        """`made` holds one reason of `kind` per text, each containing it, in order."""
        reasons = made["reasons"]
        assert isinstance(reasons, list)
        self.assertEqual([reason["kind"] for reason in reasons], [kind] * len(texts))
        for reason, text in zip(reasons, texts):
            self.assertIn(text, reason["text"])
            self.assertFalse(reason["text"].startswith("devicepull:"), reason)

    def test_json_without_a_config_cannot_judge(self) -> None:
        code, made = self.status_json()
        self.assertEqual(code, 2)
        self.assert_reasons(made, cw_status.CANNOT_JUDGE, "not set up: no config at")

    def test_json_with_an_invalid_config_needs_attention(self) -> None:
        self.write_config(extra="surprise = 1\n")
        code, made = self.status_json()
        self.assertEqual(code, 1)
        self.assert_reasons(made, cw_status.NEEDS_ATTENTION, "unknown key")

    def test_json_with_a_broken_config_symlink_needs_attention(self) -> None:
        self.config.parent.mkdir(parents=True, exist_ok=True)
        self.config.symlink_to(self.root / "nonexistent-target.toml")
        code, made = self.status_json()
        self.assertEqual(code, 1)
        self.assert_reasons(
            made, cw_status.NEEDS_ATTENTION, "the config needs attention"
        )

    def test_json_with_an_unreadable_record_needs_attention(self) -> None:
        # A record devicepull writes itself, unreadable, is a fault to fix, as crashkeep's is.
        self.write_config()
        (self.state / dp_state.LAST_RUN_NAME).mkdir(parents=True)
        code, made = self.status_json()
        self.assertEqual(code, 1)
        self.assert_reasons(made, cw_status.NEEDS_ATTENTION, "record cannot be read")

    def test_json_with_a_malformed_record_needs_attention(self) -> None:
        self.write_config()
        self.state.mkdir(parents=True)
        (self.state / dp_state.LAST_RUN_NAME).write_text(
            "not json", encoding="utf-8", newline="\n"
        )
        code, made = self.status_json()
        self.assertEqual(code, 1)
        self.assert_reasons(made, cw_status.NEEDS_ATTENTION, "the record is malformed")

    def test_json_with_an_unreadable_install_time_cannot_judge(self) -> None:
        self.write_config()
        (self.state / dp_state.INSTALLED_NAME).mkdir(parents=True)
        code, made = self.status_json()
        self.assertEqual(code, 2)
        self.assert_reasons(made, cw_status.CANNOT_JUDGE, "install time cannot be read")

    def test_json_healthy_shows_each_device_as_a_row(self) -> None:
        self.write_config()
        dp_state.write_install_time(self.state, NOW.isoformat(timespec="seconds"))
        code, made = self.status_json()
        self.assertEqual(code, 0)
        self.assertEqual(made["verdict"], "healthy")
        self.assertEqual(made["reasons"], [])
        rows = made["rows"]
        assert isinstance(rows, list)
        # The device's switch row first, the last pull, then the status line the text
        # form prints.
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0], ["device device-one", "on devicectl"])
        self.assertEqual(rows[1], ["last pull", "never"])
        self.assertEqual(rows[2][0], cw_status.STATUS_LABEL)
        self.assertTrue(rows[2][1].startswith("healthy: device-one: pending"), rows)

    def test_json_healthy_names_the_last_copy(self) -> None:
        self.write_config()
        copied = (NOW - timedelta(hours=3)).isoformat(timespec="seconds")
        self.write_record(dp_state.DeviceRecord(copied, copied, copied, 1, None, None))
        code, made = self.status_json()
        self.assertEqual(code, 0)
        rows = made["rows"]
        assert isinstance(rows, list)
        self.assertEqual(rows[1], ["last pull", copied])

    def test_json_off_still_names_the_last_copy(self) -> None:
        self.write_config()
        copied = (NOW - timedelta(days=9)).isoformat(timespec="seconds")
        self.write_record(dp_state.DeviceRecord(copied, copied, copied, 1, None, None))
        self.switch_off()
        code, made = self.status_json()
        self.assertEqual(code, 0)
        self.assertEqual(made["verdict"], "off")
        self.assertEqual(
            made["rows"], [["device device-one", "on devicectl"], ["last pull", copied]]
        )

    def test_json_with_an_unreadable_record_has_no_last_pull(self) -> None:
        # Unknown is not never: the row is left out, and a client shows no time.
        self.write_config()
        self.switch_off()
        (self.state / dp_state.LAST_RUN_NAME).mkdir(parents=True)
        _code, made = self.status_json()
        self.assertEqual(made["rows"], [["device device-one", "on devicectl"]])

    def test_json_with_a_malformed_record_has_no_last_pull(self) -> None:
        self.write_config()
        self.switch_off()
        self.state.mkdir(parents=True)
        (self.state / dp_state.LAST_RUN_NAME).write_text(
            "not json", encoding="utf-8", newline="\n"
        )
        _code, made = self.status_json()
        self.assertEqual(made["rows"], [["device device-one", "on devicectl"]])

    def test_json_judged_needing_attention(self) -> None:
        self.write_config("stale_days = 2\n")
        old = (NOW - timedelta(days=3)).isoformat(timespec="seconds")
        self.write_record(
            dp_state.DeviceRecord(old, old, old, 0, "ERROR: away", "device")
        )
        code, made = self.status_json()
        self.assertEqual(code, 1)
        self.assert_reasons(made, cw_status.NEEDS_ATTENTION, "no successful copy since")

    def test_json_judged_with_the_agent_absent_cannot_judge(self) -> None:
        self.write_config()
        code, made = self.status_json(launchd_agent.AgentState.ABSENT)
        self.assertEqual(code, 2)
        self.assert_reasons(made, cw_status.CANNOT_JUDGE, "agent is not installed")

    def test_json_is_refused_for_every_mode_but_status(self) -> None:
        self.write_config()
        for mode in ("run", "install", "uninstall"):
            with self.subTest(mode=mode):
                self.err.truncate(0)
                self.err.seek(0)
                with mock.patch.object(launchd_agent, "install_agent") as install:
                    code = self.main("--mode", mode, "--format", "json")
                self.assertEqual(code, 2)
                self.assertIn("--format json", self.err.getvalue())
                install.assert_not_called()
        self.assertFalse((self.dest / "a.ips").exists())
        self.assertEqual(self.out.getvalue(), "")

    def test_an_unknown_format_is_a_usage_error(self) -> None:
        with (
            mock.patch("sys.stderr", io.StringIO()),
            self.assertRaises(SystemExit) as raised,
        ):
            self.main("--mode", "status", "--format", "yaml")
        self.assertEqual(raised.exception.code, 2)


if __name__ == "__main__":
    unittest.main()

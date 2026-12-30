"""Tests for `--mode show-config` and `--mode set-config`."""

from __future__ import annotations

import json
import unittest
from unittest import mock

import dp_edit  # puts the shared libraries on sys.path, so it comes before run_lock
import dp_config
from _dp_cli_case import CliCase

import run_lock


class ShowConfigTest(CliCase):
    """`--mode show-config` reads config or reports defaults, without writing anything."""

    def test_unconfigured_json_returns_defaults_and_creates_nothing(self) -> None:
        self.assertEqual(self.main("--mode", "show-config", "--format", "json"), 0)
        self.assertEqual(self.err.getvalue(), "")
        self.assertEqual(
            json.loads(self.out.getvalue()),
            {
                "configured": False,
                "config_path": str(self.config),
                "defaults": {"daily_at": "12:40"},
                "device_count": 0,
            },
        )
        self.assertFalse(self.config.exists())
        self.assertFalse(self.state.exists())

    def test_unconfigured_text_and_default_format_show_defaults(self) -> None:
        for extra in (("--format", "text"), ()):
            with self.subTest(extra=extra):
                self.out.seek(0)
                self.out.truncate()
                self.err.seek(0)
                self.err.truncate()
                self.assertEqual(self.main("--mode", "show-config", *extra), 0)
                out = self.out.getvalue()
                self.assertIn(str(self.config), out)
                self.assertIn("not configured", out)
                self.assertIn("12:40", out)
                self.assertIn("devices: 0", out)
                self.assertEqual(self.err.getvalue(), "")

    def test_configured_json_returns_daily_at_and_device_count(self) -> None:
        self.write_config(extra='daily_at = "06:30"\n')
        before_mtime = self.config.stat().st_mtime_ns
        self.assertEqual(self.main("--mode", "show-config", "--format", "json"), 0)
        self.assertEqual(self.err.getvalue(), "")
        self.assertEqual(
            json.loads(self.out.getvalue()),
            {
                "configured": True,
                "config_path": str(self.config),
                "daily_at": "06:30",
                "device_count": 1,
            },
        )
        self.assertEqual(self.config.stat().st_mtime_ns, before_mtime)

    def test_configured_text_shows_path_daily_at_and_device_count(self) -> None:
        self.write_config(extra='daily_at = "07:15"\n')
        self.assertEqual(self.main("--mode", "show-config", "--format", "text"), 0)
        out = self.out.getvalue()
        self.assertIn(f"devicepull: config: {self.config}", out)
        self.assertIn("devicepull: daily_at: 07:15", out)
        self.assertIn("devicepull: devices: 1", out)
        self.assertEqual(self.err.getvalue(), "")

    def test_show_config_escapes_control_characters_in_config_path(self) -> None:
        bad_path = self.root / "bad\x1bname.toml"
        self.assertEqual(
            self.main("--mode", "show-config", "--config", str(bad_path)), 0
        )
        out = self.out.getvalue()
        self.assertNotIn("\x1b", out)
        self.assertIn("\\x1b", out)

    def test_configured_without_daily_at_key_reports_default_time(self) -> None:
        self.config.parent.mkdir(parents=True)
        self.config.write_text("stale_days = 7\n", encoding="utf-8", newline="\n")
        self.assertEqual(self.main("--mode", "show-config", "--format", "json"), 0)
        self.assertEqual(
            json.loads(self.out.getvalue()),
            {
                "configured": True,
                "config_path": str(self.config),
                "daily_at": "12:40",
                "device_count": 0,
            },
        )

    def test_invalid_config_is_refused_in_json_and_text(self) -> None:
        self.write_config(extra="surprise = 1\n")
        self.assertEqual(self.main("--mode", "show-config", "--format", "json"), 2)
        made = json.loads(self.out.getvalue())
        self.assertIs(made["ok"], False)
        self.assertIn("unknown key", made["error"])
        self.assertIn("unknown key", self.err.getvalue())

        self.out.seek(0)
        self.out.truncate()
        self.err.seek(0)
        self.err.truncate()
        self.assertEqual(self.main("--mode", "show-config", "--format", "text"), 2)
        self.assertIn("show-config:", self.out.getvalue())
        self.assertIn("unknown key", self.out.getvalue())
        self.assertIn("unknown key", self.err.getvalue())


class SetConfigTest(CliCase):
    """`--mode set-config` edits `daily_at` atomically while keeping comments and devices."""

    def test_set_config_updates_existing_config_preserving_comments_and_devices(
        self,
    ) -> None:
        self.config.parent.mkdir(parents=True)
        original = (
            "# Top comment.\n"
            "stale_days = 7\n"
            "\n"
            "# Living room.\n"
            "[[devices]]\n"
            'id = "tv"\n'
            f'destination = "{self.dest}"\n'
        )
        self.config.write_text(original, encoding="utf-8", newline="\n")
        code = self.main(
            "--mode", "set-config", "--daily-at", "06:30", "--format", "json"
        )
        self.assertEqual(code, 0, self.err.getvalue())
        self.assertEqual(
            json.loads(self.out.getvalue()),
            {
                "ok": True,
                "config_path": str(self.config),
                "daily_at": "06:30",
            },
        )
        written = self.config.read_text(encoding="utf-8")
        self.assertIn("# Top comment.\n", written)
        self.assertIn("# Living room.\n[[devices]]", written)
        self.assertIn('daily_at = "06:30"\n', written)
        self.assertLess(written.index("daily_at"), written.index("[[devices]]"))
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o600)

    def test_set_config_creates_private_config_when_missing(self) -> None:
        code = self.main(
            "--mode", "set-config", "--daily-at", "08:05", "--format", "text"
        )
        self.assertEqual(code, 0, self.err.getvalue())
        self.assertEqual(self.out.getvalue(), "devicepull: daily_at set to 08:05\n")
        self.assertEqual(self.err.getvalue(), "")
        self.assertEqual(
            self.config.read_text(encoding="utf-8"), 'daily_at = "08:05"\n'
        )
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o600)

    def test_set_config_missing_daily_at_is_refused(self) -> None:
        self.assertEqual(self.main("--mode", "set-config", "--format", "json"), 2)
        made = json.loads(self.out.getvalue())
        self.assertIs(made["ok"], False)
        self.assertIn("--daily-at", made["error"])
        self.assertFalse(self.config.exists())

        self.out.seek(0)
        self.out.truncate()
        self.err.seek(0)
        self.err.truncate()
        self.assertEqual(self.main("--mode", "set-config", "--format", "text"), 2)
        self.assertIn("set-config: needs --daily-at", self.out.getvalue())
        self.assertIn("devicepull: needs --daily-at", self.err.getvalue())

    def test_set_config_invalid_daily_at_is_refused_and_writes_nothing(self) -> None:
        self.write_config()
        before = self.config.read_text(encoding="utf-8")
        for bad in ("24:00", "6:30", "12:60", "noon", ""):
            with self.subTest(bad=bad):
                self.out.seek(0)
                self.out.truncate()
                self.err.seek(0)
                self.err.truncate()
                code = self.main(
                    "--mode", "set-config", "--daily-at", bad, "--format", "json"
                )
                self.assertEqual(code, 2)
                made = json.loads(self.out.getvalue())
                self.assertIs(made["ok"], False)
                self.assertIn("HH:MM", made["error"])
                self.assertEqual(self.config.read_text(encoding="utf-8"), before)

    def test_set_config_refuses_when_config_lock_is_held(self) -> None:
        self.write_config()
        before = self.config.read_text(encoding="utf-8")
        held = run_lock.acquire(self.state / dp_edit.CONFIG_LOCK_NAME, private=True)
        assert held is not None
        with held:
            code = self.main(
                "--mode", "set-config", "--daily-at", "09:00", "--format", "text"
            )
        self.assertEqual(code, 2)
        self.assertIn("try again", self.out.getvalue())
        self.assertEqual(self.config.read_text(encoding="utf-8"), before)

    def test_mode_option_guards_refuse_mispaired_daily_at_and_text_format(self) -> None:
        self.assertEqual(
            self.main("--mode", "status", "--daily-at", "06:30"),
            2,
        )
        self.assertIn("--daily-at is for --mode set-config only", self.err.getvalue())

        self.err.seek(0)
        self.err.truncate()
        self.assertEqual(
            self.main("--mode", "status", "--format", "text"),
            2,
        )
        self.assertIn("--format text is for --mode", self.err.getvalue())

    def test_oserror_is_caught_cleanly_by_handle(self) -> None:
        self.write_config()
        with mock.patch.object(
            dp_config, "load_config", side_effect=OSError("permission denied")
        ):
            code = self.main("--mode", "show-config", "--format", "json")
        self.assertEqual(code, 2)
        made = json.loads(self.out.getvalue())
        self.assertIs(made["ok"], False)
        self.assertIn("permission denied", made["error"])


if __name__ == "__main__":
    unittest.main()

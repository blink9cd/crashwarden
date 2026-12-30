"""CLI tests for crashkeep.py `--mode show-config` and `--mode set-config`."""

from __future__ import annotations

import dataclasses
import json
import unittest

from _ck_cli_case import CliCase


class ConfigCliTest(CliCase):
    """CLI wiring for --mode show-config and --mode set-config."""

    def test_show_config_unconfigured_json_and_text(self) -> None:
        self.assertEqual(self.main("--mode", "show-config", "--format", "json"), 0)
        got = json.loads(self.out.getvalue())
        self.assertFalse(got["configured"])
        self.assertEqual(got["config_path"], str(self.config))
        self.assertEqual(got["defaults"]["daily_at"], "12:00")

        self.out.seek(0), self.out.truncate()
        self.assertEqual(self.main("--mode", "show-config", "--format", "text"), 0)
        self.assertIn("not configured", self.out.getvalue())

    def test_show_config_configured_json_and_table(self) -> None:
        self.write_config('daily_at = "07:30"\n')
        self.assertEqual(self.main("--mode", "show-config", "--format", "json"), 0)
        got = json.loads(self.out.getvalue())
        self.assertTrue(got["configured"])
        self.assertEqual(got["archive"], str(self.archive))
        self.assertEqual(got["daily_at"], "07:30")

        self.out.seek(0), self.out.truncate()
        self.assertEqual(self.main("--mode", "show-config"), 0)
        text = self.out.getvalue()
        self.assertIn(f"archive: {self.archive}", text)
        self.assertIn("daily_at: 07:30", text)
        self.assertIn("inbox: (none)", text)

    def test_show_config_invalid_config_exits_2(self) -> None:
        self.write_config("surprise = 1\n")
        self.assertEqual(self.main("--mode", "show-config"), 2)
        self.assertIn("unknown key", self.err.getvalue())

    def test_set_config_updates_all_supported_fields(self) -> None:
        self.write_config()
        new_archive = self.root / "new-archive"
        inbox = self.root / "inbox"
        s1, s2 = self.root / "s1", self.root / "s2"
        extra = self.root / "extra"
        code = self.main(
            "--mode",
            "set-config",
            "--archive",
            str(new_archive),
            "--daily-at",
            "05:15",
            "--inbox",
            str(inbox),
            "--sources-json",
            json.dumps([str(s1), str(s2)]),
            "--extra-sources-json",
            json.dumps([str(extra)]),
            "--format",
            "json",
        )
        self.assertEqual(code, 0, self.err.getvalue())
        got = json.loads(self.out.getvalue())
        self.assertEqual(got["archive"], str(new_archive))
        self.assertEqual(got["daily_at"], "05:15")
        self.assertEqual(got["inbox"], str(inbox))
        self.assertEqual(got["sources"], [str(s1), str(s2)])
        self.assertEqual(got["extra_sources"], [str(extra)])

        self.out.seek(0), self.out.truncate()
        code = self.main("--mode", "set-config", "--inbox", "")
        self.assertEqual(code, 0, self.err.getvalue())
        self.assertIn("updated", self.out.getvalue())
        self.assertNotIn("inbox", self.config.read_text(encoding="utf-8"))

    def test_set_config_requires_at_least_one_option(self) -> None:
        self.write_config()
        self.assertEqual(self.main("--mode", "set-config"), 2)
        self.assertIn("at least one", self.err.getvalue())

    def test_set_config_rejects_bad_json_options_without_modifying_file(self) -> None:
        self.write_config()
        original = self.config.read_text(encoding="utf-8")
        for flag, bad_val in (
            ("--sources-json", "not-json"),
            ("--sources-json", '"string"'),
            ("--sources-json", "[]"),
            ("--sources-json", '[""]'),
            ("--sources-json", "[1]"),
            ("--extra-sources-json", "{"),
            ("--extra-sources-json", "123"),
            ("--extra-sources-json", '[""]'),
        ):
            self.err.seek(0), self.err.truncate()
            with self.subTest(flag=flag, bad_val=bad_val):
                self.assertEqual(self.main("--mode", "set-config", flag, bad_val), 2)
                self.assertEqual(self.config.read_text(encoding="utf-8"), original)

    def test_set_config_only_options_refused_on_other_modes(self) -> None:
        for extra in (
            ("--daily-at", "12:00"),
            ("--inbox", "/tmp/in"),
            ("--sources-json", '["/a"]'),
            ("--extra-sources-json", "[]"),
        ):
            self.err.seek(0), self.err.truncate()
            with self.subTest(extra=extra):
                self.assertEqual(self.main("--mode", "run", *extra), 2)
                self.assertIn("only for --mode set-config", self.err.getvalue())

    def test_set_config_on_windows_refuses_daily_at(self) -> None:
        self.archive = self.home / "archive"
        self.write_config()
        env = {
            "LOCALAPPDATA": str(self.home / "AppData" / "Local"),
            "APPDATA": str(self.home / "AppData" / "Roaming"),
            "SystemRoot": str(self.root / "Windows"),
        }
        self.host = dataclasses.replace(self.host, platform="win32", env=env)
        self.assertEqual(self.main("--mode", "set-config", "--daily-at", "06:00"), 2)
        self.assertIn("daily_at", self.err.getvalue())


if __name__ == "__main__":
    unittest.main()

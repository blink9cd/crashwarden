"""Tests for cs_config: crashsieve's optional config and crashkeep's archive path."""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

import _cs_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import cs_libs

# cs_config reads `daily_at` through launchd_agent, which only cs_libs puts on sys.path.
cs_libs.install(Path(cs_libs.__file__))

import cs_config  # noqa: E402 - needs the library path installed above
from cs_config import ConfigError, SieveConfig  # noqa: E402 - as above

# crashkeep's own modules, from the sibling command's src/, so the test below compares
# cs_config's restated run-record path with the rule crashkeep itself follows.
sys.path.append(str(Path(__file__).resolve().parents[2] / "crashkeep" / "src"))

import ck_config  # noqa: E402 - found only through the sys.path append above
import ck_state  # noqa: E402 - as above
import ck_windows  # noqa: E402 - as above

HOME = Path("/nonexistent-home")


class SieveConfigTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.path = self.folder / "crashsieve.toml"

    def test_default_path_uses_xdg_else_dot_config(self) -> None:
        xdg = Path("/x").resolve()
        self.assertEqual(
            cs_config.default_config_path({"XDG_CONFIG_HOME": str(xdg)}, HOME),
            xdg / "crashwarden" / "crashsieve.toml",
        )
        self.assertEqual(
            cs_config.default_config_path({}, HOME),
            HOME / ".config" / "crashwarden" / "crashsieve.toml",
        )

    def test_an_empty_xdg_value_falls_back_to_dot_config(self) -> None:
        self.assertEqual(
            cs_config.default_config_path({"XDG_CONFIG_HOME": ""}, HOME),
            HOME / ".config" / "crashwarden" / "crashsieve.toml",
        )

    def test_relative_or_driveless_xdg_falls_back_to_dot_config(self) -> None:
        fallback = HOME / ".config" / "crashwarden" / "crashsieve.toml"
        self.assertEqual(
            cs_config.default_config_path({"XDG_CONFIG_HOME": "relative/cfg"}, HOME),
            fallback,
        )
        driveless = "/driveless/cfg"
        expected = (
            Path(driveless) / "crashwarden" / "crashsieve.toml"
            if Path(driveless).is_absolute()
            else fallback
        )
        self.assertEqual(
            cs_config.default_config_path({"XDG_CONFIG_HOME": driveless}, HOME),
            expected,
        )

    def test_a_missing_optional_config_is_empty(self) -> None:
        self.assertEqual(
            cs_config.load_sieve_config(self.path, home=HOME, required=False),
            SieveConfig(None, None, None),
        )

    def test_a_missing_required_config_raises(self) -> None:
        with self.assertRaises(ConfigError):
            cs_config.load_sieve_config(self.path, home=HOME, required=True)

    def test_an_unreadable_config_raises(self) -> None:
        self.path.mkdir()
        with self.assertRaisesRegex(ConfigError, "cannot read"):
            cs_config.load_sieve_config(self.path, home=HOME, required=False)

    def test_a_config_that_is_not_utf8_raises(self) -> None:
        self.path.write_bytes(b'store = "\xff"\n')
        with self.assertRaisesRegex(ConfigError, "cannot read"):
            cs_config.load_sieve_config(self.path, home=HOME, required=True)

    def test_keys_resolve_relative_to_the_config_and_tilde_to_home(self) -> None:
        # An absolute path taken from the temporary folder, so it is absolute on every
        # platform: a drive-less "/e" is not absolute on Windows. A TOML literal string
        # keeps a Windows path's backslashes as written.
        evidence = self.folder / "e"
        self.path.write_text(
            f'store = "s.toml"\nledger = "~/l.md"\nevidence_root = \'{evidence}\'\n',
            encoding="utf-8",
            newline="\n",
        )
        got = cs_config.load_sieve_config(self.path, home=HOME, required=True)
        self.assertEqual(
            got, SieveConfig(self.folder / "s.toml", HOME / "l.md", evidence)
        )

    def test_unset_keys_stay_none(self) -> None:
        self.path.write_text('ledger = "~"\n', encoding="utf-8", newline="\n")
        got = cs_config.load_sieve_config(self.path, home=HOME, required=True)
        self.assertEqual(got, SieveConfig(None, HOME, None))

    def test_each_invalid_config_raises(self) -> None:
        for text in (
            "store = ",
            "store = 1",
            'store = ""',
            "other = 'x'",
            "store = "
            + "[" * 5000
            + "]" * 5000,  # nests past tomllib's recursion limit
            'store = "/a\\u0000"',  # a NUL, which no file system path can hold
        ):
            with self.subTest(text=text[:40]):
                self.path.write_text(text, encoding="utf-8", newline="\n")
                with self.assertRaises(ConfigError):
                    cs_config.load_sieve_config(self.path, home=HOME, required=True)

    def parse(self, text: str) -> SieveConfig:
        """`text` parsed with this test's folder as the config's own."""
        return cs_config.parse_sieve_config(text, home=HOME, base=self.folder)

    def test_daily_at_parses_to_a_calendar_interval(self) -> None:
        got = self.parse('daily_at = "06:30"\n')
        self.assertEqual(got.daily_at, {"Hour": 6, "Minute": 30})

    def test_an_absent_daily_at_is_the_alert_agents_default(self) -> None:
        self.assertEqual(self.parse("").daily_at, {"Hour": 12, "Minute": 15})
        self.assertEqual(cs_config.DEFAULT_DAILY_AT, {"Hour": 12, "Minute": 15})
        missing = cs_config.load_sieve_config(self.path, home=HOME, required=False)
        self.assertEqual(missing.daily_at, {"Hour": 12, "Minute": 15})

    def test_a_bad_daily_at_raises_the_config_error(self) -> None:
        for text in ('daily_at = "6:30"\n', "daily_at = 630\n", 'daily_at = "24:00"\n'):
            with (
                self.subTest(text=text),
                self.assertRaisesRegex(ConfigError, "daily_at"),
            ):
                self.parse(text)

    def test_the_three_paths_parse_as_before_beside_daily_at(self) -> None:
        got = self.parse(
            'store = "s.toml"\nledger = "~/l.md"\nevidence_root = "e"\n'
            'daily_at = "23:59"\n'
        )
        self.assertEqual(
            (got.store, got.ledger, got.evidence_root),
            (self.folder / "s.toml", HOME / "l.md", self.folder / "e"),
        )
        self.assertEqual(got.daily_at, {"Hour": 23, "Minute": 59})

    def test_an_unknown_key_is_still_refused_beside_daily_at(self) -> None:
        with self.assertRaisesRegex(ConfigError, "unknown key"):
            self.parse('daily_at = "06:30"\nother = 1\n')

    def test_buckets_resolves_against_the_configs_folder(self) -> None:
        got = self.parse('buckets = "buckets.toml"\n')
        self.assertEqual(got.buckets, self.folder / "buckets.toml")
        self.assertEqual(got.store, None)

    def test_an_absent_buckets_key_is_none(self) -> None:
        self.assertIsNone(self.parse('store = "s.toml"\n').buckets)
        missing = cs_config.load_sieve_config(self.path, home=HOME, required=False)
        self.assertIsNone(missing.buckets)

    def test_an_empty_buckets_value_is_refused(self) -> None:
        with self.assertRaisesRegex(ConfigError, "`buckets` must be a non-empty"):
            self.parse('buckets = ""\n')

    def test_leads_resolves_like_the_other_paths(self) -> None:
        got = self.parse('leads = "leads.json"\nbuckets = "~/b.toml"\n')
        self.assertEqual(got.leads, self.folder / "leads.json")
        self.assertEqual(got.buckets, HOME / "b.toml")
        self.assertEqual(self.parse('leads = "~/l.json"\n').leads, HOME / "l.json")

    def test_an_absent_leads_key_is_none(self) -> None:
        self.assertIsNone(self.parse('store = "s.toml"\n').leads)
        missing = cs_config.load_sieve_config(self.path, home=HOME, required=False)
        self.assertIsNone(missing.leads)

    def test_a_bad_leads_value_is_refused(self) -> None:
        for text in ('leads = ""\n', "leads = 1\n", 'leads = "a\\u0000"\n'):
            with (
                self.subTest(text=text),
                self.assertRaisesRegex(ConfigError, "`leads`"),
            ):
                self.parse(text)

    @given(st.text(max_size=200))
    def test_fuzz_parse_sieve_config(self, text: str) -> None:
        try:
            cs_config.parse_sieve_config(text, home=HOME, base=self.folder)
        except ConfigError:
            pass


class ResolveTest(unittest.TestCase):
    def test_each_form_resolves(self) -> None:
        base = Path("/base")
        self.assertEqual(cs_config.resolve("~", home=HOME, base=base), HOME)
        self.assertEqual(cs_config.resolve("~/a", home=HOME, base=base), HOME / "a")
        self.assertEqual(cs_config.resolve("/abs", home=HOME, base=base), Path("/abs"))
        self.assertEqual(
            cs_config.resolve("rel/a", home=HOME, base=base), base / "rel/a"
        )


class CrashkeepArchiveTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.xdg = Path(tmp.name)
        self.env = {"XDG_CONFIG_HOME": str(self.xdg)}

    def _write(self, text: str) -> None:
        (self.xdg / "crashkeep").mkdir(exist_ok=True)
        (self.xdg / "crashkeep" / "config.toml").write_text(
            text, encoding="utf-8", newline="\n"
        )

    def test_reads_the_archive_key_of_crashkeeps_config(self) -> None:
        self._write('archive = "kept"\n')
        got = cs_config.crashkeep_archive(self.env, HOME, "darwin")
        self.assertEqual(got, self.xdg / "crashkeep" / "kept")

    def test_no_or_unusable_crashkeep_config_is_none(self) -> None:
        self.assertIsNone(cs_config.crashkeep_archive(self.env, HOME, "darwin"))
        for text in (
            "archive = 3\n",
            'archive = ""\n',
            "archive = \n",
            "other = 1\n",
            "archive = " + "[" * 5000 + "]" * 5000,  # nests past the recursion limit
            'archive = "/a\\u0000"\n',  # a NUL, which no file system path can hold
        ):
            with self.subTest(text=text[:40]):
                self._write(text)
                self.assertIsNone(cs_config.crashkeep_archive(self.env, HOME, "darwin"))

    def test_without_xdg_it_reads_under_the_home_dot_config(self) -> None:
        home = self.xdg / "home"
        (home / ".config" / "crashkeep").mkdir(parents=True)
        (home / ".config" / "crashkeep" / "config.toml").write_text(
            'archive = "~/kept"\n', encoding="utf-8", newline="\n"
        )
        self.assertEqual(cs_config.crashkeep_archive({}, home, "darwin"), home / "kept")


class TwoReadersTest(unittest.TestCase):
    """crashsieve's reading of crashkeep's config beside crashkeep's own, on each system."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # Resolved, since a short temporary path on Windows is another spelling of it.
        self.home = Path(tmp.name).resolve() / "home"
        self.local = self.home / "AppData" / "Local"
        self.config = self.home / ".config" / "crashkeep" / "config.toml"
        self.config.parent.mkdir(parents=True)
        self.env = {
            "LOCALAPPDATA": str(self.local),
            "APPDATA": str(self.home / "AppData" / "Roaming"),
            "SystemRoot": str(self.home.parent / "Windows"),
        }

    def crashkeeps(self, platform: str) -> Path | None:
        """The archive crashkeep would use, None when it refuses the config."""
        rules = ck_windows.config_rules(platform, self.env)
        try:
            return ck_config.load_config(
                self.config, home=self.home, windows=rules
            ).archive
        except ck_config.ConfigError:
            return None

    def test_both_find_the_same_archive_or_none(self) -> None:
        default = self.local / "crashwarden" / "archive"
        kept, beside = self.home / "kept", self.config.parent / "kept"
        for text, on_windows, on_macos in (
            ("", default, None),
            ('lab_programs = ["sample.exe"]\n', default, None),
            ("warn_size_mb = 9\n", default, None),
            ('archive = "~/kept"\n', kept, kept),
            ('archive = "kept"\n', beside, beside),
            ('archive = ""\n', None, None),
            ("archive = 3\n", None, None),
            ('archive = "a\\u0000"\n', None, None),
            ("archive = \n", None, None),
        ):
            self.config.write_text(text, encoding="utf-8", newline="\n")
            for platform, expected in (("win32", on_windows), ("darwin", on_macos)):
                with self.subTest(text=text, platform=platform):
                    self.assertEqual(self.crashkeeps(platform), expected)
                    self.assertEqual(
                        cs_config.crashkeep_archive(self.env, self.home, platform),
                        expected,
                    )

    def test_with_no_config_or_no_profile_folder_there_is_none(self) -> None:
        self.assertIsNone(self.crashkeeps("win32"))
        self.assertIsNone(cs_config.crashkeep_archive(self.env, self.home, "win32"))
        self.config.write_text("", encoding="utf-8", newline="\n")
        for local in ({}, {"LOCALAPPDATA": ""}, {"LOCALAPPDATA": "relative"}):
            with self.subTest(local=local):
                self.assertIsNone(
                    cs_config.crashkeep_archive(local, self.home, "win32")
                )


class StatePathsTest(unittest.TestCase):
    """crashsieve's own state folder, and where crashkeep records its last run."""

    def test_the_state_folder_follows_xdg_state_home(self) -> None:
        xdg = Path("/xs").resolve()
        self.assertEqual(
            cs_config.default_state_dir({"XDG_STATE_HOME": str(xdg)}, HOME),
            xdg / "crashwarden",
        )

    def test_the_state_folder_falls_back_under_the_home_folder(self) -> None:
        for env in ({}, {"XDG_STATE_HOME": ""}):
            with self.subTest(env=env):
                self.assertEqual(
                    cs_config.default_state_dir(env, HOME),
                    HOME / ".local" / "state" / "crashwarden",
                )

    def test_crashkeeps_run_record_is_in_its_own_state_folder(self) -> None:
        xdg = Path("/xs").resolve()
        self.assertEqual(
            cs_config.crashkeep_last_run({"XDG_STATE_HOME": str(xdg)}, HOME),
            xdg / "crashkeep" / "last.json",
        )
        self.assertEqual(
            cs_config.crashkeep_last_run({}, HOME),
            HOME / ".local" / "state" / "crashkeep" / "last.json",
        )

    def test_crashkeeps_run_record_matches_crashkeeps_own_rule(self) -> None:
        xdg = Path("/xs").resolve()
        for env in ({"XDG_STATE_HOME": str(xdg)}, {}):
            with self.subTest(env=env):
                self.assertEqual(
                    cs_config.crashkeep_last_run(env, HOME),
                    ck_config.default_state_dir(env, HOME) / ck_state.LAST_RUN_NAME,
                )


if __name__ == "__main__":
    unittest.main()

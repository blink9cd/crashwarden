"""Tests for ck_edit: show-config payload, comment-preserving TOML edits, and locked writes."""

from __future__ import annotations

import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

import _ck_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import ck_config
import ck_edit
import run_lock
from _ck_fixtures import (
    NEEDS_SYMLINKS,
    NO_SYMLINKS,
    allow_macos_lock,
    assert_mode,
    toml_path,
    write_file,
)
from ck_config import ConfigError

HOME = Path("/nonexistent-home")


def _temp_folder(case: unittest.TestCase) -> Path:
    """A temporary folder removed when `case` finishes."""
    tmp = tempfile.TemporaryDirectory()
    case.addCleanup(tmp.cleanup)
    return Path(tmp.name)


class ShowConfigPayloadTest(unittest.TestCase):
    """show_config_payload: unconfigured defaults, configured values, and Windows rules."""

    def test_missing_config_returns_defaults_for_macos(self) -> None:
        folder = _temp_folder(self)
        path = folder / "config.toml"
        got = ck_edit.show_config_payload(path, home=HOME)
        self.assertEqual(
            got,
            {
                "configured": False,
                "config_path": str(path),
                "defaults": {
                    "sources": list(ck_config.DEFAULT_SOURCES),
                    "extra_sources": [],
                    "daily_at": "12:00",
                    "inbox": "",
                    "discover_crashpad": True,
                    "warn_size_mb": ck_config.DEFAULT_WARN_SIZE_MB,
                },
            },
        )

    def test_missing_config_returns_windows_defaults_when_rules_given(self) -> None:
        folder = _temp_folder(self)
        path = folder / "config.toml"
        rules = ck_config.WindowsRules(
            sources=(HOME / "Dumps",),
            archive=HOME / "Archive",
            synced=(),
            synced_at_home=(),
        )
        got = ck_edit.show_config_payload(path, home=HOME, windows=rules)
        self.assertFalse(got["configured"])
        defaults = got["defaults"]
        assert isinstance(defaults, dict)
        self.assertEqual(defaults["sources"], [str(HOME / "Dumps")])
        self.assertEqual(defaults["warn_size_mb"], ck_config.WINDOWS_WARN_SIZE_MB)

    def test_minimal_config_fills_defaults_for_omitted_keys(self) -> None:
        folder = _temp_folder(self)
        path = write_file(folder, "config.toml", b'archive = "/a"\n')
        got = ck_edit.show_config_payload(path, home=HOME)
        self.assertEqual(
            got,
            {
                "configured": True,
                "config_path": str(path),
                "archive": "/a",
                "sources": list(ck_config.DEFAULT_SOURCES),
                "extra_sources": [],
                "inbox": "",
                "daily_at": "12:00",
                "discover_crashpad": True,
                "warn_size_mb": ck_config.DEFAULT_WARN_SIZE_MB,
            },
        )

    def test_full_config_returns_raw_paths_and_formatted_daily_at(self) -> None:
        folder = _temp_folder(self)
        path = write_file(
            folder,
            "config.toml",
            (
                'archive = "~/arch"\n'
                'sources = ["~/s1", "/s2"]\n'
                'extra_sources = ["~/e1"]\n'
                'inbox = "~/in"\n'
                'daily_at = "06:30"\n'
                "discover_crashpad = false\n"
                "warn_size_mb = 250\n"
            ).encode(),
        )
        got = ck_edit.show_config_payload(path, home=HOME)
        self.assertEqual(
            got,
            {
                "configured": True,
                "config_path": str(path),
                "archive": "~/arch",
                "sources": ["~/s1", "/s2"],
                "extra_sources": ["~/e1"],
                "inbox": "~/in",
                "daily_at": "06:30",
                "discover_crashpad": False,
                "warn_size_mb": 250,
            },
        )

    def test_windows_config_without_archive_uses_default_archive(self) -> None:
        folder = _temp_folder(self)
        win_home = folder / "home"
        path = write_file(folder, "config.toml", b'extra_sources = ["/e"]\n')
        rules = ck_config.WindowsRules(
            sources=(win_home / "Dumps",),
            archive=win_home / "Archive",
            synced=(),
            synced_at_home=(),
        )
        got = ck_edit.show_config_payload(path, home=win_home, windows=rules)
        self.assertEqual(got["archive"], str(win_home / "Archive"))
        self.assertEqual(got["sources"], [str(win_home / "Dumps")])
        self.assertEqual(got["extra_sources"], ["/e"])

    def test_invalid_or_unreadable_config_raises_config_error(self) -> None:
        folder = _temp_folder(self)
        bad = write_file(folder, "bad.toml", b"archive = \n")
        with self.assertRaises(ConfigError):
            ck_edit.show_config_payload(bad, home=HOME)
        with self.assertRaises(ConfigError):
            ck_edit.show_config_payload(folder, home=HOME)
        huge = write_file(
            folder, "huge.toml", b'archive = "/a"\n' + b"#" * ck_edit.MAX_CONFIG_BYTES
        )
        with self.assertRaises(ConfigError):
            ck_edit.show_config_payload(huge, home=HOME)


class EditTomlTextTest(unittest.TestCase):
    """edit_toml_text: comment preservation, multi-line values, additions, removals."""

    def test_replaces_existing_key_preserving_comments_and_inline_comment(self) -> None:
        src = (
            "# top header\n"
            'archive = "/old"  # keep this\n'
            "\n"
            "# middle note\n"
            'daily_at = "12:00"\n'
            "warn_size_mb = 500\n"
        )
        got = ck_edit.edit_toml_text(src, {"archive": "/new", "daily_at": "07:15"})
        self.assertIn("# top header\n", got)
        self.assertIn('archive = "/new"  # keep this\n', got)
        self.assertIn("# middle note\n", got)
        self.assertIn('daily_at = "07:15"\n', got)
        self.assertIn("warn_size_mb = 500\n", got)
        parsed = tomllib.loads(got)
        self.assertEqual(parsed["archive"], "/new")
        self.assertEqual(parsed["daily_at"], "07:15")
        self.assertEqual(parsed["warn_size_mb"], 500)

    def test_replaces_multiline_array_and_multiline_strings(self) -> None:
        src = (
            'archive = """\n/old/\\"path""""  # trailing quote\n'
            "inbox = '''\n/old/inbox''''\n"
            "extra_sources = [\n"
            '  "/one", # inner comment\n'
            '  "/two",\n'
            "]  # outer comment\n"
            "discover_crashpad = false\n"
        )
        got = ck_edit.edit_toml_text(
            src,
            {"archive": "/new", "extra_sources": ["/x", "/y"]},
            removals=frozenset({"inbox"}),
        )
        self.assertIn('archive = "/new"  # trailing quote\n', got)
        self.assertIn('extra_sources = ["/x", "/y"]  # outer comment\n', got)
        self.assertNotIn("inbox", got)
        self.assertIn("discover_crashpad = false\n", got)
        parsed = tomllib.loads(got)
        self.assertEqual(parsed["archive"], "/new")
        self.assertEqual(parsed["extra_sources"], ["/x", "/y"])
        self.assertFalse(parsed["discover_crashpad"])

    def test_handles_literal_strings_escapes_unterminated_and_sections(self) -> None:
        src = (
            "archive = '/a#notcomment'\n"
            'inbox = "/b\\"c#also"\n'
            'broken = "/unterminated\n'
            'meta = { k = "v" }\n'
            "[section]\n"
            'archive = "/in-section"\n'
        )
        got = ck_edit.edit_toml_text(
            src,
            {"archive": "/top", "daily_at": "08:00"},
            removals=frozenset({"inbox", "broken"}),
        )
        self.assertIn('archive = "/top"\n', got)
        self.assertIn('[section]\narchive = "/in-section"\n', got)
        self.assertNotIn("inbox =", got)
        self.assertNotIn("broken =", got)
        parsed = tomllib.loads(got)
        self.assertEqual(parsed["archive"], "/top")
        self.assertEqual(parsed["daily_at"], "08:00")
        self.assertEqual(parsed["section"]["archive"], "/in-section")

    def test_appends_new_keys_and_handles_missing_trailing_newline_or_empty(
        self,
    ) -> None:
        got_empty = ck_edit.edit_toml_text("", {"archive": "/a", "extra_sources": []})
        self.assertEqual(
            tomllib.loads(got_empty), {"archive": "/a", "extra_sources": []}
        )
        got_no_nl = ck_edit.edit_toml_text('archive = "/a"', {"daily_at": "09:00"})
        self.assertEqual(
            tomllib.loads(got_no_nl), {"archive": "/a", "daily_at": "09:00"}
        )

    def test_removing_absent_key_leaves_text_unchanged(self) -> None:
        src = 'archive = "/a"\n'
        self.assertEqual(
            ck_edit.edit_toml_text(src, {}, removals=frozenset({"inbox"})), src
        )

    def test_refuses_control_characters_surrogates_and_bad_types(self) -> None:
        for bad in ("/a\x00b", "/a\nb", "/a\x7fb", "/a\udcffb"):
            with self.subTest(bad=bad), self.assertRaises(ConfigError):
                ck_edit.edit_toml_text('archive = "/a"\n', {"archive": bad})
        with self.assertRaises(ConfigError):
            ck_edit.edit_toml_text('archive = "/a"\n', {"sources": [123]})
        with self.assertRaises(ConfigError):
            ck_edit.edit_toml_text('archive = "/a"\n', {"archive": 42})

    # Property: whatever the input text, edit_toml_text either returns a str or raises ConfigError.
    @given(
        text=st.text(max_size=200),
        archive=st.text(max_size=30),
        remove_inbox=st.booleans(),
    )
    def test_fuzz_edit_toml_text(
        self, text: str, archive: str, remove_inbox: bool
    ) -> None:
        removals = frozenset({"inbox"}) if remove_inbox else frozenset()
        try:
            out = ck_edit.edit_toml_text(text, {"archive": archive}, removals=removals)
        except ConfigError:
            return
        self.assertIsInstance(out, str)


class EditConfigFileTest(unittest.TestCase):
    """edit_config_file: atomic 0600 write, validation before write, and locking."""

    def setUp(self) -> None:
        self.root = _temp_folder(self)
        self.home = self.root / "home"
        self.src = self.root / "src"
        self.archive = self.root / "archive"
        self.config = self.root / "conf" / "config.toml"
        self.lock = self.root / "state" / ck_edit.CONFIG_LOCK_NAME
        allow_macos_lock(self)

    def test_edits_existing_file_atomically_with_mode_0600(self) -> None:
        write_file(
            self.config.parent,
            self.config.name,
            (
                "# user comment\n"
                f"archive = {toml_path(self.archive)}\n"
                f"sources = [{toml_path(self.src)}]\n"
                f"inbox = {toml_path(self.root / 'inbox')}\n"
            ).encode(),
        )
        payload = ck_edit.edit_config_file(
            self.config,
            lock_path=self.lock,
            home=self.home,
            daily_at="06:45",
            inbox="",
            extra_sources=[str(self.root / "extra")],
        )
        assert_mode(self, self.config, 0o600)
        text = self.config.read_text(encoding="utf-8")
        self.assertIn("# user comment\n", text)
        self.assertNotIn("inbox", text)
        self.assertEqual(payload["daily_at"], "06:45")
        self.assertEqual(payload["inbox"], "")
        self.assertEqual(payload["extra_sources"], [str(self.root / "extra")])

    def test_invalid_edit_leaves_existing_config_untouched(self) -> None:
        original = (
            f"archive = {toml_path(self.archive)}\nsources = [{toml_path(self.src)}]\n"
        )
        write_file(self.config.parent, self.config.name, original.encode())
        for label, call in (
            (
                "archive_in_source",
                lambda: ck_edit.edit_config_file(
                    self.config,
                    lock_path=self.lock,
                    home=self.home,
                    archive=str(self.src / "nested"),
                ),
            ),
            (
                "inbox_is_archive",
                lambda: ck_edit.edit_config_file(
                    self.config,
                    lock_path=self.lock,
                    home=self.home,
                    inbox=str(self.archive),
                ),
            ),
            (
                "bad_daily_at",
                lambda: ck_edit.edit_config_file(
                    self.config,
                    lock_path=self.lock,
                    home=self.home,
                    daily_at="25:00",
                ),
            ),
            (
                "empty_sources",
                lambda: ck_edit.edit_config_file(
                    self.config,
                    lock_path=self.lock,
                    home=self.home,
                    sources=[],
                ),
            ),
        ):
            with self.subTest(case=label), self.assertRaises(ConfigError):
                call()
            self.assertEqual(self.config.read_text(encoding="utf-8"), original)

    def test_creates_new_config_when_absent_and_archive_given(self) -> None:
        payload = ck_edit.edit_config_file(
            self.config,
            lock_path=self.lock,
            home=self.home,
            archive=str(self.archive),
            sources=[str(self.src)],
        )
        self.assertTrue(self.config.is_file())
        assert_mode(self, self.config, 0o600)
        self.assertEqual(payload["archive"], str(self.archive))

    def test_contended_lock_raises_config_error_and_leaves_file_untouched(self) -> None:
        original = f"archive = {toml_path(self.archive)}\n"
        write_file(self.config.parent, self.config.name, original.encode())
        with (
            mock.patch.object(run_lock, "acquire", return_value=None),
            self.assertRaisesRegex(ConfigError, "another"),
        ):
            ck_edit.edit_config_file(
                self.config,
                lock_path=self.lock,
                home=self.home,
                daily_at="08:00",
            )
        self.assertEqual(self.config.read_text(encoding="utf-8"), original)

    def test_windows_platform_uses_non_private_lock(self) -> None:
        self.archive = self.home / "archive"
        rules = ck_config.WindowsRules(
            sources=(self.src,),
            archive=self.archive,
            synced=(),
            synced_at_home=(),
        )
        with mock.patch.object(run_lock, "acquire", wraps=run_lock.acquire) as acquire:
            ck_edit.edit_config_file(
                self.config,
                lock_path=self.lock,
                home=self.home,
                windows=rules,
                platform="win32",
                extra_sources=[str(self.root / "extra")],
            )
        acquire.assert_called_once_with(self.lock)

    def test_unreadable_existing_config_raises_config_error(self) -> None:
        write_file(self.config.parent, self.config.name, b'archive = "\xff"\n')
        with self.assertRaisesRegex(ConfigError, "cannot read"):
            ck_edit.edit_config_file(
                self.config,
                lock_path=self.lock,
                home=self.home,
                daily_at="08:00",
            )

    def test_windows_omits_daily_at(self) -> None:
        rules = ck_config.WindowsRules(
            sources=(self.src,),
            archive=self.home / "archive",
            synced=(),
            synced_at_home=(),
        )
        unconfigured = ck_edit.show_config_payload(
            self.config, home=self.home, windows=rules
        )
        assert isinstance(unconfigured["defaults"], dict)
        self.assertNotIn("daily_at", unconfigured["defaults"])
        configured = ck_edit.edit_config_file(
            self.config,
            lock_path=self.lock,
            home=self.home,
            windows=rules,
            platform="win32",
            archive=str(self.home / "archive"),
        )
        self.assertNotIn("daily_at", configured)

    @unittest.skipIf(NO_SYMLINKS, NEEDS_SYMLINKS)
    def test_real_symlinks_are_refused(self) -> None:
        write_file(self.config.parent, self.config.name, b'archive = "/a"\n')
        sym = self.root / "sym.toml"
        sym.symlink_to(self.config)
        with self.assertRaisesRegex(ConfigError, "symlink"):
            ck_edit.show_config_payload(sym, home=self.home)
        sym_dir = self.root / "symdir"
        sym_dir.symlink_to(self.config.parent, target_is_directory=True)
        with self.assertRaisesRegex(ConfigError, "symlink"):
            ck_edit.show_config_payload(sym_dir / "config.toml", home=self.home)

    def test_show_config_refuses_symlink_file_and_parent(self) -> None:
        def is_config(path: Path) -> bool:
            return path == self.config

        def is_parent(path: Path) -> bool:
            return path == self.config.parent

        for pred in (is_config, is_parent):
            with (
                mock.patch.object(Path, "is_symlink", autospec=True, side_effect=pred),
                self.assertRaisesRegex(ConfigError, "symlink"),
            ):
                ck_edit.show_config_payload(self.config, home=self.home)

    def test_symlink_swap_before_rename_is_refused(self) -> None:
        calls = 0

        def swapped(path: Path) -> bool:
            nonlocal calls
            calls += 1
            return calls > 2 and path == self.config

        with (
            mock.patch.object(Path, "is_symlink", autospec=True, side_effect=swapped),
            self.assertRaisesRegex(ConfigError, "symlink"),
        ):
            ck_edit.edit_config_file(
                self.config,
                lock_path=self.lock,
                home=self.home,
                archive=str(self.archive),
                sources=[str(self.src)],
            )
        self.assertFalse(self.config.exists())


if __name__ == "__main__":
    unittest.main()

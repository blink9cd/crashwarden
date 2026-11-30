"""Tests for ck_discover: Crashpad folders found under Application Support, browsers not."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import ck_discover
import ck_run
import ck_state
from _ck_fixtures import write_file
from ck_config import Config
from ck_discover import crashpad_sources, with_discovered

ROOT_READS_ANYTHING = "root lists any folder, so a mode of 0 denies nothing"
#: Checked off Windows only, where `os.geteuid` exists; mypy narrows on the platform test.
_IS_ROOT = sys.platform != "win32" and os.geteuid() == 0


def make_config() -> Config:
    """A config with discovery on and no configured source, its archive invented."""
    return Config(Path("/nonexistent-archive"), (), 500)


class _HomeCase(unittest.TestCase):
    """A temporary home per test, and a helper making folders under Application Support."""

    def setUp(self) -> None:
        """A fresh temporary home; its Application Support is made only on demand."""
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = self.home / "Library" / "Application Support"

    def make(self, relative: str) -> Path:
        """Create `relative` under Application Support and return it."""
        folder = self.root / relative
        folder.mkdir(parents=True)
        return folder


class CrashpadSourcesTest(_HomeCase):
    """Which folders crashpad_sources finds, and which it leaves alone."""

    def test_completed_and_pending_are_found_new_is_not(self) -> None:
        for sub in ("completed", "pending", "new"):
            self.make(f"Messenger/Crashpad/{sub}")
        self.assertEqual(
            crashpad_sources(self.home),
            (
                self.root / "Messenger/Crashpad/completed",
                self.root / "Messenger/Crashpad/pending",
            ),
        )

    def test_found_three_levels_down_not_four(self) -> None:
        self.make("Vendor/Updater/1.2.3/Crashpad/completed")
        self.make("A/B/C/D/Crashpad/completed")
        self.assertEqual(
            crashpad_sources(self.home),
            (self.root / "Vendor/Updater/1.2.3/Crashpad/completed",),
        )

    @unittest.skipIf(sys.platform == "win32", "symlinks need a privilege on Windows")
    def test_a_linked_folder_is_not_followed(self) -> None:
        target = self.make("Real/Crashpad/completed").parent.parent
        (self.root / "Link").symlink_to(target)
        self.assertEqual(
            crashpad_sources(self.home), (self.root / "Real/Crashpad/completed",)
        )

    @unittest.skipIf(sys.platform == "win32", "symlinks need a privilege on Windows")
    def test_a_linked_report_folder_is_not_followed(self) -> None:
        # Regression: a `completed` that is itself a link (to a browser's, say) was taken.
        elsewhere = self.home / "elsewhere"
        write_file(elsewhere, "a.dmp", b"invented minidump")
        self.make("AnyApp/Crashpad").joinpath("completed").symlink_to(elsewhere)
        self.assertEqual(crashpad_sources(self.home), ())

    @unittest.skipIf(sys.platform == "win32", "symlinks need a privilege on Windows")
    def test_a_linked_library_or_application_support_finds_nothing(self) -> None:
        real = self.home / "real"
        (real / "Application Support/Messenger/Crashpad/completed").mkdir(parents=True)
        (self.home / "Library").symlink_to(real)
        self.assertEqual(crashpad_sources(self.home), ())
        (self.home / "Library").unlink()
        (self.home / "Library").mkdir()
        self.root.symlink_to(real / "Application Support")
        self.assertEqual(crashpad_sources(self.home), ())

    def test_ordinary_apps_are_still_found(self) -> None:
        apps = (
            "ExampleApp",
            "Vendor/SyncTool",
            "Vendor/Updater/1.2.3",
            "Messenger",
            "Notes",
        )
        for app in apps:
            self.make(f"{app}/Crashpad/completed")
        self.assertEqual(
            crashpad_sources(self.home),
            tuple(sorted(self.root / app / "Crashpad/completed" for app in apps)),
        )

    def test_no_application_support_finds_nothing(self) -> None:
        self.assertEqual(crashpad_sources(self.home), ())

    @unittest.skipIf(_IS_ROOT, ROOT_READS_ANYTHING)
    def test_an_unreadable_folder_is_passed_over(self) -> None:
        locked = self.make("Locked")
        self.make("Messenger/Crashpad/completed")
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o700)
        self.assertEqual(
            crashpad_sources(self.home), (self.root / "Messenger/Crashpad/completed",)
        )


class BrowserFoldersTest(_HomeCase):
    """Inside a browser's folder, only its own crash folders are found."""

    def test_a_browser_s_own_crash_folders_are_found(self) -> None:
        found = (
            self.make("BraveSoftware/Brave-Browser/Crashpad/pending"),
            self.make("Firefox/Crash Reports/pending"),
            self.make("Google/Chrome/Crashpad/completed"),
        )
        self.make("Google/Chrome/Crashpad/new")
        self.make("Firefox/Crash Reports/submitted")
        self.assertEqual(crashpad_sources(self.home), found)

    def test_a_browser_is_known_by_the_list_or_a_marker_word(self) -> None:
        names = (
            "Some Browser",
            "Google/Chrome for Testing",
            "Vendor/OperaThing",
            "Vivaldi Snapshot",
            "com.operasoftware.OperaNext",
        )
        for name in names:
            self.make(f"{name}/Crashpad/completed")
            # The ordinary search would find this; a browser's folder is never descended.
            self.make(f"{name}/a/Crashpad/completed")
        self.assertEqual(
            crashpad_sources(self.home),
            tuple(sorted(self.root / name / "Crashpad/completed" for name in names)),
        )

    def test_a_browser_is_known_by_its_layout_whatever_its_name(self) -> None:
        # Invented names, holding no marker word: a Firefox-style fork, keeping Profiles
        # beside its Crash Reports, and a Chromium-style one, keeping Local State beside
        # its Crashpad, and one keeping its profiles under User Data.
        found = (
            self.make("Quokka/Crash Reports/pending"),
            self.make("Wombat Surf/Crashpad/completed"),
            self.make("Numbat/User Data/Crashpad/completed"),
        )
        self.make("Quokka/Profiles/x.default/Crashpad/completed")
        write_file(self.root / "Wombat Surf", "Local State", b"{}")
        self.make("Wombat Surf/Default/Crashpad/completed")
        self.make("Numbat/User Data/Default/Crashpad/completed")
        self.assertEqual(crashpad_sources(self.home), tuple(sorted(found)))

    def test_a_browser_known_by_its_layout_never_has_a_profile_listed(self) -> None:
        self.make("Quokka/Profiles/x.default/cache")
        write_file(self.root / "Quokka", "profiles.ini", b"")
        listed: list[str] = []
        real = os.scandir

        def scandir(path: os.PathLike[str] | str) -> object:
            listed.append(Path(path).relative_to(self.root).as_posix())
            return real(path)

        with mock.patch.object(ck_discover.os, "scandir", side_effect=scandir):
            self.assertEqual(crashpad_sources(self.home), ())
        self.assertEqual(listed, [".", "Quokka"])

    def test_folders_deeper_in_a_browser_are_not_found(self) -> None:
        own = self.make("Google/Chrome/Crashpad/completed")
        self.make("Google/Chrome/Default/Crashpad/completed")
        self.make("Firefox/Profiles/x/Crash Reports/pending")
        self.assertEqual(crashpad_sources(self.home), (own,))

    def test_a_subfolder_is_searched_only_when_the_browser_has_none_of_its_own(
        self,
    ) -> None:
        found = self.make("Arc/User Data/Crashpad/completed")
        self.assertEqual(crashpad_sources(self.home), (found,))

    @unittest.skipIf(sys.platform == "win32", "symlinks need a privilege on Windows")
    def test_a_linked_crashpad_or_subfolder_in_a_browser_is_not_followed(self) -> None:
        elsewhere = self.home / "elsewhere"
        (elsewhere / "Crashpad" / "completed").mkdir(parents=True)
        self.make("Google/Chrome").joinpath("Crashpad").symlink_to(
            elsewhere / "Crashpad"
        )
        self.make("BraveSoftware").joinpath("Brave-Browser").symlink_to(elsewhere)
        self.assertEqual(crashpad_sources(self.home), ())


class WithDiscoveredTest(_HomeCase):
    """with_discovered appends what discovery finds, unless the config turns it off."""

    def setUp(self) -> None:
        """A home holding one Crashpad `completed` folder, and one configured source."""
        super().setUp()
        self.completed = self.make("Messenger/Crashpad/completed")
        self.s1 = self.home / "s1"

    def config(self, *sources: Path, discover: bool = True) -> Config:
        """A Config with `sources`, its archive outside every source."""
        return Config(self.home / "archive", sources, 500, discover_crashpad=discover)

    def test_discovered_folders_follow_configured_ones(self) -> None:
        got = with_discovered(self.config(self.s1), home=self.home)
        self.assertEqual(got.sources, (self.s1, self.completed))
        self.assertEqual(got.discovered, (self.completed,))

    def test_turned_off_returns_config_unchanged(self) -> None:
        config = self.config(self.s1, discover=False)
        got = with_discovered(config, home=self.home)
        self.assertEqual(got.sources, (self.s1,))
        self.assertIs(got, config)

    def test_a_folder_already_configured_is_not_repeated(self) -> None:
        got = with_discovered(self.config(self.completed, self.s1), home=self.home)
        self.assertEqual(got.sources, (self.completed, self.s1))
        # Configured, so it keeps the configured behavior: every real crash, not only dumps.
        self.assertEqual(got.discovered, ())


class DiscoveryTest(_HomeCase):
    """discover: the folders found, and the folders it could not list, by path only."""

    @unittest.skipIf(_IS_ROOT, ROOT_READS_ANYTHING)
    def test_a_folder_it_cannot_list_is_reported_not_skipped(self) -> None:
        locked = self.make("discord")
        self.make("discord/Crashpad/completed")
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o700)
        got = ck_discover.discover(self.home)
        self.assertEqual((), got.found)
        self.assertEqual((locked,), got.unlisted)

    def test_a_folder_that_vanishes_while_listed_is_not_reported(self) -> None:
        gone = self.make("Vanishing")
        real = os.scandir

        def scandir(path: os.PathLike[str] | str) -> object:
            if Path(path) == gone:
                raise FileNotFoundError(path)
            return real(path)

        with mock.patch.object(ck_discover.os, "scandir", side_effect=scandir):
            self.assertEqual((), ck_discover.discover(self.home).unlisted)

    @unittest.skipIf(_IS_ROOT, ROOT_READS_ANYTHING)
    def test_an_unlistable_browser_folder_is_named_and_nothing_below_it_is_tried(
        self,
    ) -> None:
        browser = self.make("Firefox")
        browser.chmod(0)
        self.addCleanup(browser.chmod, 0o700)
        got = ck_discover.discover(self.home)
        self.assertEqual((browser,), got.unlisted)
        self.assertEqual((), got.found)

    @unittest.skipIf(_IS_ROOT, ROOT_READS_ANYTHING)
    def test_with_discovered_names_both_lists_relative_to_app_support(self) -> None:
        self.make("Some App/Crashpad/completed")
        locked = self.make("Locked App")
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o700)
        config = ck_discover.with_discovered(make_config(), home=self.home)
        self.assertEqual(("Some App/Crashpad/completed",), config.discovered_names)
        self.assertEqual(("Locked App",), config.unlisted_names)

    @unittest.skipIf(_IS_ROOT, ROOT_READS_ANYTHING)
    def test_an_unlistable_application_support_is_named_as_itself(self) -> None:
        # Application Support's own relative name is ".", which the records take for it.
        self.make("App/Crashpad/completed")
        self.root.chmod(0)
        self.addCleanup(self.root.chmod, 0o700)
        got = ck_discover.discover(self.home)
        self.assertEqual(((), (self.root,)), (got.found, got.unlisted))
        self.assertEqual(".", ck_discover.relative_name(self.root, self.home))

    def test_found_and_unlisted_are_each_sorted(self) -> None:
        later = self.make("Zed/Crashpad/completed")
        earlier = self.make("Alpha/Crashpad/pending")
        got = ck_discover.discover(self.home)
        self.assertEqual(((earlier, later), ()), (got.found, got.unlisted))
        self.assertEqual(ck_discover.crashpad_sources(self.home), got.found)

    def test_a_relative_name_is_posix_and_relative_to_application_support(
        self,
    ) -> None:
        folder = self.root / "Vendor" / "App" / "Crashpad" / "completed"
        self.assertEqual(
            "Vendor/App/Crashpad/completed",
            ck_discover.relative_name(folder, self.home),
        )

    def test_discovery_off_leaves_both_name_lists_empty(self) -> None:
        self.make("Some App/Crashpad/completed")
        config = Config(Path("/nonexistent-archive"), (), 500, discover_crashpad=False)
        got = ck_discover.with_discovered(config, home=self.home)
        self.assertEqual(((), ()), (got.discovered_names, got.unlisted_names))

    def test_a_configured_folder_discovery_finds_is_still_named(self) -> None:
        folder = self.make("Some App/Crashpad/completed")
        config = Config(Path("/nonexistent-archive"), (folder,), 500)
        got = ck_discover.with_discovered(config, home=self.home)
        self.assertEqual(
            ((), ("Some App/Crashpad/completed",)),
            (got.discovered, got.discovered_names),
        )


#: The Apple data stores a launchd run on a real Mac could not list, as named relative to
#: Application Support; written out here, not read from the subject, so a dropped entry fails.
APPLE_STORES = (
    "AddressBook",
    "CallHistoryDB",
    "CallHistoryTransactions",
    "CloudDocs",
    "DifferentialPrivacy",
    "FaceTime",
    "FileProvider",
    "Knowledge",
    "MobileSync",
    "com.apple.avfoundation/Frecents",
    "com.apple.sharedfilelist",
)


class AppleDataStoreTest(_HomeCase):
    """Apple's own data stores are passed over unlisted, never searched or reported."""

    def touched_in(self, *relative: str) -> list[str]:
        """Discover, and return each path listed or looked up at or below `relative`."""
        touched: list[str] = []
        real_scandir, real_lexists = os.scandir, os.path.lexists
        stores = tuple(self.root / name for name in relative)

        def note(path: os.PathLike[str] | str) -> None:
            if any(Path(path).is_relative_to(store) for store in stores):
                touched.append(Path(path).relative_to(self.root).as_posix())

        def scandir(path: os.PathLike[str] | str) -> object:
            note(path)
            return real_scandir(path)

        def lexists(path: os.PathLike[str] | str) -> bool:
            note(path)
            return real_lexists(path)

        with (
            mock.patch.object(ck_discover.os, "scandir", side_effect=scandir),
            mock.patch.object(ck_discover.os.path, "lexists", side_effect=lexists),
        ):
            self.got = ck_discover.discover(self.home)
        return touched

    def test_each_store_is_neither_listed_looked_into_found_nor_reported(self) -> None:
        for name in APPLE_STORES:
            self.make(f"{name}/Crashpad/completed")
        self.assertEqual([], self.touched_in(*APPLE_STORES))
        self.assertEqual(((), ()), (self.got.found, self.got.unlisted))

    def test_a_data_vault_is_passed_over_at_any_depth(self) -> None:
        vaults = ("com.apple.LaunchServicesTemplateApp.dv", "Vendor/Secrets.DV")
        for name in vaults:
            self.make(f"{name}/Crashpad/completed")
        self.assertEqual([], self.touched_in(*vaults))
        self.assertEqual((), self.got.found)

    def test_a_store_is_matched_whatever_its_case(self) -> None:
        self.make("addressbook/Crashpad/completed")
        self.assertEqual([], self.touched_in("addressbook"))

    def test_a_same_named_folder_elsewhere_is_still_searched(self) -> None:
        found = self.make("Vendor/AddressBook/Crashpad/completed")
        self.assertEqual((found,), ck_discover.discover(self.home).found)

    @unittest.skipIf(_IS_ROOT, ROOT_READS_ANYTHING)
    def test_a_locked_store_is_not_reported_while_a_locked_app_still_is(self) -> None:
        store, app = self.make("Knowledge"), self.make("Locked App")
        for folder in (store, app):
            folder.chmod(0)
            self.addCleanup(folder.chmod, 0o700)
        self.assertEqual((app,), ck_discover.discover(self.home).unlisted)


#: An invented app folder whose name holds an escape character, which any process running
#: as the user can create under Application Support.
CONTROL_NAMED = "Rogue\x1bApp"
#: When the round-trip's run finished: any fixed time does.
NOW = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)


@unittest.skipIf(sys.platform == "win32", "Windows refuses control characters in names")
class ControlCharacterNameTest(_HomeCase):
    """A folder whose name the run record would refuse is never discovered."""

    def setUp(self) -> None:
        """One ordinary app's Crashpad folder and one whose name holds a control character."""
        super().setUp()
        self.good = self.make("Good App/Crashpad/completed")
        self.make(f"{CONTROL_NAMED}/Crashpad/completed")
        self.make(f"Vendor/{CONTROL_NAMED}/Crashpad/pending")

    def test_a_control_character_in_its_name_drops_the_folder(self) -> None:
        self.assertEqual((self.good,), ck_discover.discover(self.home).found)

    def test_the_run_record_written_after_discovery_reads_back(self) -> None:
        config = with_discovered(Config(self.home / "archive", (), 500), home=self.home)
        state = self.home / "state"
        ck_state.write_last_run(state, ck_run.archive_all(config, now=lambda: NOW))
        read = ck_state.read_last_run(state)
        self.assertFalse(read.malformed)
        assert read.record is not None
        self.assertEqual(("Good App/Crashpad/completed",), read.record.discovered)


if __name__ == "__main__":
    unittest.main()

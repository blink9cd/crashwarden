"""Tests for vendor_folders: which folders a LocalDumps key names are read, and which refused.

The refusals decided by the text alone, and folders on a drive that exists nowhere, run on
any host; a folder that must exist runs on Windows, inside the test's own temporary folder.
"""

from __future__ import annotations

import contextlib
import os
import sys
import unittest
from collections.abc import Iterator
from pathlib import Path
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

import _ck_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import ck_browsers_windows
import ck_discover_windows
import ck_windows
from _ck_fixtures import at, write_file
from _ck_windows_case import (
    NEEDS_DRIVES,
    WindowsCase,
    key,
    lookup_spy,
    plant_junction,
    scan_spy,
)
from ck_config import ConfigError


@contextlib.contextmanager
def resolving(folder: Path, answer: str) -> Iterator[None]:
    """Windows resolves `folder` to `answer` inside the block, and any other path truly."""
    real = os.path.realpath

    def realpath(path: str | Path, *, strict: bool = False) -> str:
        return answer if Path(path) == folder else real(path, strict=strict)

    with mock.patch.object(os.path, "realpath", realpath):
        yield


class VendorCase(WindowsCase):
    """A helper asking about one folder, every drive taken as local unless told otherwise."""

    def ask(
        self, folder: str | Path, *, local: bool = True, **env: str
    ) -> tuple[tuple[Path, ...], tuple[str, ...]]:
        """The folders and problems for one key naming `folder`."""
        return ck_discover_windows.vendor_folders(
            [key(folder)], {**self.env, **env}, is_local=lambda _drive: local
        )

    def assert_refused(self, folder: str | Path, why: str) -> None:
        """Assert `folder` is no source and gives one line naming the program and `why`."""
        folders, problems = self.ask(folder)
        self.assertEqual(((), 1), (folders, len(problems)))
        self.assertIn("tool.exe", problems[0])
        self.assertIn(why, problems[0])


class TextRulesTest(VendorCase):
    """What the folder's text alone decides, the same on any host."""

    def test_a_local_folder_is_taken_its_variables_filled_in(self) -> None:
        for text in (r"Q:\tool\dumps", "%Data%\\dumps", r"Q:/tool/x/../dumps"):
            with self.subTest(text=text):
                self.assertEqual(
                    ((Path("Q:/tool/dumps"),), ()), self.ask(text, DATA=r"Q:\tool")
                )

    def test_a_key_naming_no_folder_is_silent(self) -> None:
        keys = [key(None), key(""), key(None, None)]
        self.assertEqual(((), ()), ck_discover_windows.vendor_folders(keys, self.env))

    def test_a_folder_named_twice_is_one_source(self) -> None:
        keys = [key(r"Q:\dumps", "a.exe"), key(r"Q:\dumps", "b.exe")]
        folders, _ = ck_discover_windows.vendor_folders(
            keys, self.env, is_local=lambda _drive: True
        )
        self.assertEqual((Path("Q:/dumps"),), folders)

    def test_each_other_shape_is_one_problem_line(self) -> None:
        for text, why in (
            (r"dumps", "not a full path on a lettered drive"),
            (r"\dumps", "not a full path on a lettered drive"),
            (r"Q:dumps", "not a full path on a lettered drive"),
            (r"\\server\share\dumps", "not a full path on a lettered drive"),
            (r"//server/share/dumps", "not a full path on a lettered drive"),
            (r"\\?\Q:\dumps", "not a full path on a lettered drive"),
            (r"\\.\Q:\dumps", "not a full path on a lettered drive"),
            ("Q:\\", "a whole drive"),
            (r"Q:\x\..", "a whole drive"),
            (r"%NOWHERE%\dumps", "%NOWHERE%, which is not set"),
            ("Q:\\a\x00b", "a character no folder name holds"),
            ("Q:\\a\x1bb", "a character no folder name holds"),
            ("Q:\\a\udcff", "a character no folder name holds"),
            (r"Q:\dumps::$INDEX_ALLOCATION", "a character no folder name holds"),
        ):
            with self.subTest(text=text):
                self.assert_refused(text, why)

    def test_a_drive_that_is_not_local_is_refused(self) -> None:
        folders, problems = self.ask(r"Q:\dumps", local=False)
        self.assertEqual((), folders)
        self.assertIn("not on a local drive", problems[0])

    def test_the_parent_key_s_line_says_it_is_windows_own(self) -> None:
        _, problems = ck_discover_windows.vendor_folders([key("dumps", None)], self.env)
        self.assertTrue(problems[0].startswith("the LocalDumps folder for every"))

    def test_a_folder_behind_a_link_is_refused_with_the_link_s_line(self) -> None:
        line = "the link is a link"
        with mock.patch.object(ck_windows, "link_problem", return_value=line):
            self.assert_refused(r"Q:\dumps", line)

    def test_a_browser_s_folder_under_another_spelling_is_refused(self) -> None:
        # A short (8.3) name such as `CHROME~1` holds no marker word; its long one does.
        short, long = Path("Q:/WOMBAT~1/Default"), "Q:/Chrome/Default"
        there = os.path.lexists

        def lexists(path: str | Path) -> bool:
            return Path(path) == short or there(path)

        with (
            resolving(short, long),
            mock.patch.object(ck_discover_windows.os.path, "lexists", lexists),
        ):
            self.assert_refused(short, "a browser's folder")

    # Property: whatever the text, the answer is one folder, one problem, or nothing.
    @given(st.text(max_size=60))
    def test_any_text_gives_a_folder_or_a_problem(self, text: str) -> None:
        folders, problems = self.ask(text)
        self.assertEqual(1 if text else 0, len(folders) + len(problems))


class PrivateStoreRuleTest(VendorCase):
    """private_stores: what it holds, and vendor_folders asking it, on this host's paths."""

    def stores(self) -> ck_discover_windows.PrivateStores:
        """The fake profile's private stores, OneDrive's own folder among them."""
        env = {**self.env, "OneDrive": str(self.tmp / "Synced"), "OneDriveConsumer": ""}
        return ck_discover_windows.private_stores(env, self.folders, self.home)

    def test_a_folder_at_below_or_above_a_store_is_held_in_any_case(self) -> None:
        stores = self.stores()
        for folder in (
            *(self.local / name for name in ck_discover_windows.PASSED_OVER),
            *(self.roaming / name for name in ck_discover_windows.PASSED_OVER),
            *(self.home / name for name in ("Documents", "iCloudDrive")),
            *(self.home / name for name in ("Dropbox", "Google Drive")),
            self.tmp / "Synced",
        ):
            shouted = Path(folder.anchor, *(p.upper() for p in folder.parts[1:]))
            for path in (folder, shouted, folder.parent):
                with self.subTest(path=path):
                    self.assertTrue(stores.hold(path))
        for path in (self.home / "Documents" / "a", self.roaming / "Temp" / "a"):
            self.assertTrue(stores.hold(path))

    def test_other_folders_and_a_subfolder_of_temp_are_not_held(self) -> None:
        stores = self.stores()
        for path in (
            self.local / "CrashDumps",
            self.local / "Temp" / "Tool",
            self.local / "TEMP" / "Tool" / "dumps",
            self.local / "Microsoft" / "WindowsApps",
            self.home / "Documents2",
            self.tmp / "Tool" / "dumps",
        ):
            with self.subTest(path=path):
                self.assertFalse(stores.hold(path))

    def test_a_relative_onedrive_value_names_no_folder(self) -> None:
        env = {**self.env, "OneDrive": "."}
        stores = ck_discover_windows.private_stores(env, self.folders, self.home)
        self.assertFalse(stores.hold(self.tmp / "dumps"))

    def assert_held(self, stores: ck_discover_windows.PrivateStores, *a: Path) -> None:
        """Assert `stores` holds every one of the paths `a`, in capitals too."""
        for path in a:
            shouted = Path(path.anchor, *(p.upper() for p in path.parts[1:]))
            for spelling in (path, shouted):
                with self.subTest(path=spelling):
                    self.assertTrue(stores.hold(spelling))

    def test_other_accounts_folders_are_held_and_this_one_s_are_not(self) -> None:
        profiles = self.home.parent
        self.assert_held(
            self.stores(),
            profiles / "wombat" / "AppData/Local/Microsoft/Windows/WebCache",
            profiles / "wombat" / "Documents",
            profiles / "wombat" / "Tool" / "dumps",
            profiles / "home2",
            profiles,
            profiles.parent,
        )
        for home in (self.home, profiles / "HOME"):
            self.assertFalse(self.stores().hold(home / "Tool" / "dumps"))

    def test_an_account_s_name_that_only_folds_to_this_one_s_is_another(self) -> None:
        home = self.home.parent / "strasse"
        stores = ck_discover_windows.private_stores(self.env, self.folders, home)
        self.assertTrue(stores.hold(self.home.parent / "stra\u00dfe" / "dumps"))

    def test_a_named_profile_that_is_not_the_home_folder_is_held(self) -> None:
        profile = self.tmp / "Profiles" / "wombat"
        env = {**self.env, "USERPROFILE": str(profile)}
        stores = ck_discover_windows.private_stores(env, self.folders, self.home)
        self.assert_held(stores, profile, profile / "Tool" / "dumps")
        self.assertFalse(stores.hold(self.home / "Tool"))

    def test_a_missing_or_relative_profile_variable_names_no_folder(self) -> None:
        for value in ("", "."):
            env = {**self.env, "USERPROFILE": value}
            stores = ck_discover_windows.private_stores(env, self.folders, self.home)
            with self.subTest(value=value):
                self.assertFalse(stores.hold(self.tmp / "Tool"))

    def test_the_windows_folder_is_held_but_for_the_services_dumps(self) -> None:
        stores = self.stores()
        system = self.windows / "System32" / "config" / "systemprofile"
        self.assert_held(
            stores,
            self.windows,
            self.windows.parent,
            self.windows / "dumps",
            system / "AppData" / "Roaming" / "Microsoft" / "Credentials",
            system / "AppData" / "Local",
        )
        for folder in ck_windows.service_folders(self.folders):
            shouted = Path(folder.anchor, *(p.upper() for p in folder.parts[1:]))
            for path in (folder, shouted, folder / "tool"):
                with self.subTest(path=path):
                    self.assertFalse(stores.hold(path))

    def test_program_folders_are_not_held(self) -> None:
        for name in ("ProgramData", "Program Files", "Program Files (x86)"):
            with self.subTest(name=name):
                self.assertFalse(self.stores().hold(self.tmp / name / "Tool"))

    def test_a_resolved_path_is_compared_without_its_prefix(self) -> None:
        with (
            resolving(Path("Q:/dumps"), r"\\?\Q:\kept"),
            mock.patch.object(
                ck_discover_windows.PrivateStores, "hold", return_value=False
            ) as hold,
        ):
            self.ask(r"Q:\dumps")
        self.assertEqual(mock.call(Path(r"Q:\kept")), hold.call_args)

    def test_a_folder_that_resolves_off_every_lettered_drive_is_refused(self) -> None:
        for real in (
            r"\\?\UNC\server\share\dumps",
            r"\\server\share\dumps",
            r"\\?\Volume{0}\dumps",
        ):
            with self.subTest(real=real), resolving(Path("Q:/dumps"), real):
                self.assert_refused(r"Q:\dumps", "network or device path")

    def test_a_folder_held_as_written_is_refused_before_any_lookup(self) -> None:
        with (
            mock.patch.object(
                ck_discover_windows.PrivateStores, "hold", return_value=True
            ),
            mock.patch.object(ck_windows, "link_problem") as link_problem,
        ):
            self.assert_refused(r"Q:\dumps", "a private store")
        link_problem.assert_not_called()

    def test_a_folder_held_as_resolved_is_refused_before_the_browser_check(
        self,
    ) -> None:
        with (
            mock.patch.object(
                ck_discover_windows.PrivateStores, "hold", side_effect=[False, True]
            ),
            mock.patch.object(ck_discover_windows, "reads_a_browser") as browser,
        ):
            self.assert_refused(r"Q:\dumps", "a private store")
        browser.assert_not_called()

    def test_a_folder_that_cannot_be_resolved_is_refused(self) -> None:
        real = os.path.realpath

        def realpath(path: str | Path, *, strict: bool = False) -> str:
            if strict:
                raise PermissionError(13, "Access is denied")
            return real(path)

        with mock.patch.object(ck_discover_windows.os.path, "realpath", realpath):
            self.assert_refused(r"Q:\dumps", "Access is denied")

    def test_no_home_folder_to_guard_is_a_config_error(self) -> None:
        del self.env["USERPROFILE"]
        with self.assertRaisesRegex(ConfigError, "USERPROFILE"):
            self.ask(r"Q:\dumps")


class BrowserRuleTest(VendorCase):
    """reads_a_browser: which folders it takes for a browser's, on this host's own paths."""

    BROWSERS = ("/Data/Chromium", "/Data/Microsoft/Edge", "/Arc")

    def test_only_a_browser_s_known_crash_folders_pass(self) -> None:
        for browser in self.BROWSERS:
            for inside in ("", "/User Data", "/User Data/Default", "/reports"):
                path = Path(at(browser + inside))
                with self.subTest(path=path):
                    self.assertTrue(ck_browsers_windows.reads_a_browser(path, ()))
            crashes = Path(at(f"{browser}/User Data/Crashpad/reports"))
            self.assertFalse(ck_browsers_windows.reads_a_browser(crashes, ()))

    def test_a_crash_folder_s_name_deep_in_a_profile_does_not_pass(self) -> None:
        deep = "/Chromium/User Data/Default/Firefox/Crash Reports/pending"
        self.assertTrue(ck_browsers_windows.reads_a_browser(Path(at(deep)), ()))

    def test_packaged_edge_is_a_browser_s_wherever_it_is(self) -> None:
        for folder in (
            "/x/Packages/Microsoft.MicrosoftEdge_x/AC",
            "/x/PACKAGES/microsoft.microsoftedge.stable_x",
        ):
            with self.subTest(folder=folder):
                path = Path(at(folder))
                self.assertTrue(ck_browsers_windows.reads_a_browser(path, ()))
        other = Path(at("/x/Packages/Vendor.Tool_x/dumps"))
        self.assertFalse(ck_browsers_windows.reads_a_browser(other, ()))

    def test_a_base_s_own_parts_are_not_a_browser_s(self) -> None:
        base = Path(at("/Data/operator"))
        dumps = base / "dumps"
        self.assertTrue(ck_browsers_windows.reads_a_browser(dumps, ()))
        self.assertFalse(ck_browsers_windows.reads_a_browser(dumps, (base,)))


@unittest.skipIf(sys.platform != "win32", NEEDS_DRIVES)
class RealFolderTest(VendorCase):
    """Folders that exist: links, other spellings, and a browser known by its layout."""

    def test_a_vendor_s_folder_in_the_profile_is_taken(self) -> None:
        folder = self.make("Local/Tool/dumps")
        self.assertEqual(((folder,), ()), self.ask(folder))
        self.assertEqual(((folder,), ()), self.ask(r"%LocalAppData%\Tool\dumps"))

    def test_a_junction_at_it_or_on_the_way_is_refused(self) -> None:
        real = self.make("Local/Real/dumps")
        plant_junction(self.local / "Tool", real.parent)
        for folder in (self.local / "Tool", self.local / "Tool" / "dumps"):
            with self.subTest(folder=folder), scan_spy() as seen:
                self.assert_refused(folder, "is a link")
                self.assertEqual([], seen)

    def test_a_browser_s_crash_folder_is_taken_and_its_profile_is_not(self) -> None:
        crashes = self.make("Local/Google/Chrome/User Data/Crashpad/reports")
        self.assertEqual(((crashes,), ()), self.ask(crashes))
        profile = self.make("Local/Google/Chrome/User Data/Default")
        self.assert_refused(profile, "a browser's folder")

    def test_a_browser_known_by_its_layout_is_refused_unlisted(self) -> None:
        browser = self.make("Local/Quokka")
        write_file(browser, "Local State", b"{}")
        profile = self.make("Local/Quokka/Default")
        with scan_spy() as seen:
            for folder in (browser, profile):
                self.assert_refused(folder, "a browser's folder")
        self.assertEqual([], seen)

    def assert_store_untouched(self, folder: Path, store: Path) -> None:
        """Assert `folder` is refused with nothing in `store` listed, opened, or looked up.

        Only `folder` and the folders holding it may be looked up: that resolves the path.
        """
        with scan_spy() as seen, lookup_spy() as looked:
            self.assert_refused(folder, "a private store")
        self.assertEqual([], seen)
        on_the_way = {folder, *folder.parents}
        inside = [
            p
            for p in looked
            if (p.is_relative_to(store) or p.is_relative_to(folder))
            and p not in on_the_way
        ]
        self.assertEqual([], inside)

    def test_a_folder_in_a_private_store_is_refused_untouched(self) -> None:
        synced = self.tmp / "Work Files"
        self.env["OneDriveCommercial"] = str(synced)
        edge = "Packages/Microsoft.MicrosoftEdge_x"
        for store, inside in (
            (self.local / "Microsoft/Windows", "WebCache"),
            (self.local / "Microsoft/Windows", "INetCache"),
            (self.local / "Microsoft/Windows", "History"),
            (self.local / edge, "AC/MicrosoftEdge/User/Default"),
            (self.roaming / "Microsoft/Credentials", ""),
            (self.local / "Temp", ""),
            (self.home / "Documents", "dumps"),
            (self.home / "iCloudDrive", "dumps"),
            (self.home / "Dropbox", "dumps"),
            (self.home / "Google Drive", "dumps"),
            (synced, "dumps"),
        ):
            folder = store / inside
            folder.mkdir(parents=True)
            write_file(folder, "History", b"invented")
            for path in (folder, Path(str(folder).upper()), folder / "missing"):
                if path == self.local / "Temp" / "missing":
                    continue  # a subfolder of Temp is the one exception
                with self.subTest(path=path):
                    self.assert_store_untouched(path, store)

    def test_another_account_s_folder_is_refused_untouched(self) -> None:
        wombat = self.home.parent / "wombat"
        system = self.windows / "ServiceProfiles" / "LocalService"
        for store, inside in (
            (wombat, "AppData/Local/Microsoft/Windows/WebCache"),
            (wombat, "Documents"),
            (system, "AppData/Roaming/Microsoft/Credentials"),
        ):
            folder = store / inside
            folder.mkdir(parents=True)
            write_file(folder, "History", b"invented")
            for path in (folder, Path(str(folder).upper()), folder / "missing"):
                with self.subTest(path=path):
                    self.assert_store_untouched(path, store)

    def test_the_profiles_and_windows_folders_themselves_are_refused(self) -> None:
        for path in (self.home.parent, self.windows):
            for spelling in (path, Path(str(path) + ".")):
                with self.subTest(path=spelling):
                    self.assert_store_untouched(spelling, path)

    def test_another_account_s_folder_under_another_spelling_is_refused(self) -> None:
        # Windows drops a name's last dots, so only the resolved path shows the account.
        (self.home.parent / "wombat" / "dumps").mkdir(parents=True)
        path = self.tmp / "Users." / "wombat" / "dumps"
        self.assert_store_untouched(path, self.home.parent / "wombat")

    def test_a_resolved_path_that_keeps_its_prefix_is_refused(self) -> None:
        kept = "\\\\?\\" + str(self.home / "Documents" / "dumps")
        with resolving(Path("Q:/dumps"), kept):
            self.assert_refused(r"Q:\dumps", "a private store")

    def test_a_service_s_dumps_and_a_program_s_folder_are_taken(self) -> None:
        for folder in (
            *ck_windows.service_folders(self.folders),
            self.tmp / "ProgramData" / "Tool" / "dumps",
            self.tmp / "Program Files" / "Tool" / "dumps",
        ):
            folder.mkdir(parents=True)
            with self.subTest(folder=folder):
                self.assertEqual(((folder,), ()), self.ask(folder))

    def test_a_folder_holding_a_private_store_is_refused(self) -> None:
        for path in (self.local / "Microsoft", self.local, self.roaming, self.home):
            with self.subTest(path=path):
                self.assert_store_untouched(path, self.local / "Microsoft/Windows")

    def test_a_store_under_another_spelling_is_refused_once_resolved(self) -> None:
        # Windows drops a name's last dots, so these reach the store and Temp itself.
        self.make("Local/Microsoft/Windows/WebCache")
        self.make("Local/Temp")
        for text, store in (
            ("Microsoft/Windows./WebCache", "Microsoft/Windows"),
            ("Temp/...", "Temp"),
        ):
            with self.subTest(text=text):
                self.assert_store_untouched(self.local / text, self.local / store)

    def test_a_store_that_is_a_junction_guards_its_target_too(self) -> None:
        target = self.tmp / "moved"
        (target / "dumps").mkdir(parents=True)
        plant_junction(self.home / "Documents", target)
        self.assert_store_untouched(target / "dumps", target)

    def test_a_subfolder_of_temp_is_taken_unless_it_is_a_link(self) -> None:
        folder = self.make("Local/Temp/Tool/dumps")
        self.assertEqual(((folder,), ()), self.ask(folder))
        plant_junction(self.local / "Temp" / "Link", self.make("Local/Other"))
        self.assert_refused(self.local / "Temp" / "Link", "is a link")

    def test_an_account_named_like_a_browser_does_not_refuse_its_folders(self) -> None:
        home = self.tmp / "operator"
        folder = home / "dumps"
        folder.mkdir(parents=True)
        self.assertEqual(((folder,), ()), self.ask(folder, USERPROFILE=str(home)))


if __name__ == "__main__":
    unittest.main()

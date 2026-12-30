"""Tests for ck_discover_windows' walk and its composition: which folders a run reads.

A scan spy proves the privacy rule: nothing in a browser's folder is listed but its known
crash folders, and no junction is followed.
"""

from __future__ import annotations

import dataclasses
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

import ck_discover_windows
import ck_run
import ck_state
import ck_windows
from _ck_cli_case import NOW, CliCase
from _ck_fixtures import crash_ips, deny, plenty_free, toml_path, write_file
from _ck_windows_case import (
    NEEDS_DRIVES,
    NO_JUNCTIONS,
    WindowsCase,
    key,
    plant_junction,
    scan_spy,
)
from ck_config import Config

NEEDS_LINKS = "this account may not create symbolic links on this host"
DUMP = b"invented minidump"


def found_names(case: WindowsCase) -> list[str]:
    """The names discovery records for the case's fake profile."""
    return [name for name, _ in ck_discover_windows.discover(case.folders).found]


class WalkTest(WindowsCase):
    """Apps' Crashpad folders under both roots, and what is passed over unlisted."""

    def test_apps_reports_folders_are_found_under_both_roots(self) -> None:
        wanted = [
            "Local/Vendor/App/1.2/Crashpad/reports",
            "Roaming/Messenger/Crashpad/reports",
        ]
        folders = [self.make(name) for name in wanted]
        self.make("Local/Messenger/Crashpad/completed")
        self.make("Local/A/B/C/D/Crashpad/reports")
        got = ck_discover_windows.discover(self.folders)
        self.assertEqual(list(zip(wanted, folders, strict=True)), list(got.found))
        self.assertEqual((), got.unlisted)

    def test_private_stores_are_never_listed_under_either_root(self) -> None:
        stores = [
            self.make(f"{root}/{name}")
            for root in ("Local", "Roaming")
            for name in (
                "Temp",
                "Packages",
                "Microsoft/Windows",
                "Microsoft/Outlook",
                "Microsoft/Credentials",
                "Microsoft/Vault",
                "Microsoft/Protect",
                "Microsoft/Crypto",
            )
        ]
        for store in stores:
            (store / "Crashpad" / "reports").mkdir(parents=True)
        self.make("Local/Microsoft/Teams/Crashpad/reports")
        with scan_spy() as seen:
            self.assertEqual(
                ["Local/Microsoft/Teams/Crashpad/reports"], found_names(self)
            )
        self.assert_never_below(seen, *stores)
        self.assertIn(self.local / "Microsoft", seen)

    def test_a_folder_it_cannot_list_is_named_with_its_root(self) -> None:
        deny(self, self.make("Roaming/Locked App"))
        got = ck_discover_windows.discover(self.folders)
        self.assertEqual(("Roaming/Locked App",), got.unlisted)

    def test_an_unlistable_root_is_named_as_itself(self) -> None:
        deny(self, self.local)
        got = ck_discover_windows.discover(self.folders)
        self.assertEqual(("Local",), got.unlisted)

    def test_a_missing_root_finds_nothing(self) -> None:
        self.roaming.rmdir()
        self.assertEqual([], found_names(self))

    @unittest.skipIf(NO_JUNCTIONS, NEEDS_LINKS)
    def test_a_junction_is_never_followed_at_any_level(self) -> None:
        elsewhere = self.tmp / "elsewhere"
        (elsewhere / "Crashpad" / "reports").mkdir(parents=True)
        plant_junction(self.local / "LinkedApp", elsewhere)
        plant_junction(self.make("Local/One") / "Crashpad", elsewhere / "Crashpad")
        plant_junction(
            self.make("Local/Two/Crashpad") / "reports",
            elsewhere / "Crashpad" / "reports",
        )
        plant_junction(self.make("Local/Google/Chrome") / "User Data", elsewhere)
        with scan_spy() as seen:
            self.assertEqual([], found_names(self))
        linked = self.local / "LinkedApp", self.local / "One" / "Crashpad"
        self.assert_never_below(seen, elsewhere, *linked)

    @unittest.skipIf(NO_JUNCTIONS, NEEDS_LINKS)
    def test_a_junction_at_a_root_finds_nothing(self) -> None:
        (self.tmp / "other" / "App" / "Crashpad" / "reports").mkdir(parents=True)
        self.local.rmdir()
        plant_junction(self.local, self.tmp / "other")
        self.assertEqual([], found_names(self))


class BrowserTest(WindowsCase):
    """A browser's folder: fixed crash folders only, and the folder itself never listed."""

    #: Each invented profile's crash folder, below the browser's own folder.
    BROWSERS = {
        "Local/Google/Chrome": "User Data/Crashpad/reports",
        "Local/Microsoft/Edge": "User Data/Crashpad/reports",
        "Local/BraveSoftware": "Brave-Browser/User Data/Crashpad/reports",
        "Local/Wombat Surf": "User Data/Crashpad/reports",
        "Local/Vendor/EBWebView": "Crashpad/reports",
        "Roaming/Mozilla": "Firefox/Crash Reports/pending",
        "Roaming/Opera Software": "Opera Stable/Crashpad/reports",
    }

    def test_only_known_crash_folders_are_found_and_nothing_is_listed(self) -> None:
        write_file(self.make("Local/Vendor/EBWebView"), "Local State", b"{}")
        for browser, crashes in self.BROWSERS.items():
            self.make(f"{browser}/{crashes}")
            self.make(f"{browser}/User Data/Default/Crashpad/reports")
            self.make(f"{browser}/Profiles/x.default/Crash Reports/pending")
        with scan_spy() as seen:
            names = found_names(self)
        self.assertEqual(sorted(f"{b}/{c}" for b, c in self.BROWSERS.items()), names)
        self.assert_never_below(
            seen, *(self.home / "AppData" / browser for browser in self.BROWSERS)
        )

    def test_packaged_edge_is_a_browser_in_any_packages_folder(self) -> None:
        edge = self.make("Local/Vendor/Packages/Microsoft.MicrosoftEdge_x")
        self.make("Local/Vendor/Packages/Microsoft.MicrosoftEdge_x/AC/Crashpad/reports")
        with scan_spy() as seen:
            self.assertEqual([], found_names(self))
        self.assert_never_below(seen, edge)
        self.assertIn(edge.parent, seen)

    def test_the_old_windows_browser_is_not_listed_either(self) -> None:
        folder = self.make("Local/Microsoft/Internet Explorer/Recovery")
        with scan_spy() as seen:
            self.assertEqual([], found_names(self))
        self.assert_never_below(seen, folder.parent)


class WithWindowsTest(WindowsCase):
    """with_windows: the configured, vendors', and discovered folders a run then lists."""

    def config(self, *sources: Path, discover: bool = True) -> Config:
        """A Windows config with `sources`, its archive the default one."""
        archive = self.local / "crashwarden" / "archive"
        return Config(archive, sources, 5000, discover, dumps_only=True)

    def compose(
        self, config: Config, *keys: ck_windows.DumpKey, local: bool = True
    ) -> Config:
        """`config` with everything the fake profile and `keys` add."""
        return ck_discover_windows.with_windows(
            config,
            env=self.env,
            home=self.home,
            read_keys=lambda: keys,
            is_local=lambda _drive: local,
        )

    def test_a_discovered_folder_follows_the_configured_ones(self) -> None:
        dumps, app = (
            self.make("Local/CrashDumps"),
            self.make("Local/App/Crashpad/reports"),
        )
        got = self.compose(self.config(dumps))
        self.assertEqual(((dumps, app), (app,)), (got.sources, got.discovered))
        self.assertEqual(("Local/App/Crashpad/reports",), got.discovered_names)
        self.assertEqual((), got.source_problems)

    def test_a_folder_already_configured_is_not_repeated(self) -> None:
        app = self.make("Local/App/Crashpad/reports")
        got = self.compose(self.config(app))
        self.assertEqual(((app,), ()), (got.sources, got.discovered))

    def test_discovery_off_searches_nothing(self) -> None:
        self.make("Local/App/Crashpad/reports")
        with scan_spy() as seen:
            got = self.compose(self.config(discover=False))
        self.assertEqual(((), (), []), (got.sources, got.discovered_names, seen))

    @unittest.skipIf(NO_JUNCTIONS, NEEDS_LINKS)
    def test_a_junction_at_a_service_folder_is_a_problem_line_never_listed(
        self,
    ) -> None:
        secret = self.tmp / "secret"
        write_file(secret, "a.dmp", DUMP)
        service = ck_windows.service_folders(self.folders)[2]
        plant_junction(service, secret)
        got = self.compose(self.config(service))
        self.assertEqual((), got.sources)
        self.assertIn("is a link", " ".join(got.source_problems))
        with scan_spy() as seen:
            record = ck_run.archive_all(got, now=lambda: NOW)
        self.assert_never_below(seen, secret, service)
        self.assertEqual((0, 1), (record.copied, len(record.unreadable)))

    @unittest.skipIf(NO_JUNCTIONS, NEEDS_LINKS)
    def test_a_configured_folder_elsewhere_is_checked_from_its_drive(self) -> None:
        other = self.tmp / "other"
        (other / "real").mkdir(parents=True)
        plant_junction(other / "link", other / "real")
        got = self.compose(self.config(other / "link"))
        self.assertEqual(((), 1), (got.sources, len(got.source_problems)))

    def test_a_registry_that_cannot_be_read_is_one_line_and_the_rest_goes_on(
        self,
    ) -> None:
        def refuse() -> tuple[ck_windows.DumpKey, ...]:
            raise PermissionError(13, "Access is denied")

        dumps = self.make("Local/CrashDumps")
        got = ck_discover_windows.with_windows(
            self.config(dumps), env=self.env, home=self.home, read_keys=refuse
        )
        self.assertEqual((dumps,), got.sources)
        self.assertEqual(
            ("the LocalDumps registry key cannot be read: Access is denied",),
            got.source_problems,
        )

    def test_a_key_that_cannot_be_read_is_one_line_and_the_rest_goes_on(self) -> None:
        dumps = self.make("Local/CrashDumps")
        bad = ck_windows.DumpKey("a.exe", None, None, None, problem="a line")
        got = self.compose(self.config(dumps), bad)
        self.assertEqual(((dumps,), ("a line",)), (got.sources, got.source_problems))

    @unittest.skipIf(sys.platform != "win32", NEEDS_DRIVES)
    def test_the_home_folder_given_guards_its_documents(self) -> None:
        del self.env["USERPROFILE"]
        got = self.compose(
            self.config(discover=False), key(self.home / "Documents" / "dumps")
        )
        self.assertEqual(((), 1), (got.sources, len(got.source_problems)))

    @unittest.skipIf(sys.platform != "win32", NEEDS_DRIVES)
    def test_a_vendor_s_folder_is_added_once_its_line_kept_when_refused(self) -> None:
        dumps, vendor = self.make("Local/CrashDumps"), self.make("Local/Tool/dumps")
        got = self.compose(
            self.config(dumps, discover=False),
            key(vendor),
            key(vendor, "other.exe"),
            key(dumps, None),
            key(r"\\server\share"),
        )
        self.assertEqual((dumps, vendor), got.sources)
        self.assertEqual(1, len(got.source_problems))

    @unittest.skipIf(sys.platform != "win32", NEEDS_DRIVES)
    def test_a_vendor_s_folder_around_or_inside_the_archive_is_refused(self) -> None:
        config = self.config(discover=False)
        month = config.archive / "2026-12"
        month.mkdir(parents=True)
        for folder in (config.archive.parent, config.archive, month):
            with self.subTest(folder=folder):
                got = self.compose(config, key(folder))
                self.assertEqual((), got.sources)
                self.assertIn("the archive", " ".join(got.source_problems))

    @unittest.skipIf(sys.platform != "win32", NEEDS_DRIVES)
    def test_the_archive_is_found_though_a_resolved_path_keeps_its_prefix(self) -> None:
        # Only one of the two keeps it, as when one exists and the other does not.
        config = self.config(discover=False)
        vendor = config.archive / "2026-12"
        real = os.path.realpath

        for kept in (vendor, config.archive):

            def realpath(
                path: str | Path, *, strict: bool = False, kept: Path = kept
            ) -> str:
                resolved = real(path, strict=strict)
                return "\\\\?\\" + resolved if Path(path) == kept else resolved

            with (
                self.subTest(kept=kept),
                mock.patch.object(
                    ck_discover_windows, "vendor_folders", return_value=((vendor,), ())
                ),
                mock.patch.object(os.path, "realpath", realpath),
            ):
                self.assertEqual((), self.compose(config).sources)

    def test_named_folders_are_added_unless_they_touch_the_archive(self) -> None:
        # The names are answered for, so this runs where no drive has a letter.
        config = self.config(discover=False)
        vendor = self.make("Local/Tool/dumps")
        named = ((vendor, config.archive.parent, config.archive / "2026-12"), ("line",))
        with mock.patch.object(
            ck_discover_windows, "vendor_folders", return_value=named
        ):
            got = self.compose(config)
        self.assertEqual((vendor,), got.sources)
        self.assertEqual(
            ("line", 3), (got.source_problems[0], len(got.source_problems))
        )

    def test_only_dmp_files_are_kept_from_every_source(self) -> None:
        app = self.make("Local/App/Crashpad/reports")
        dumps = self.make("Local/CrashDumps")
        for folder in (app, dumps):
            write_file(folder, "a.ips", crash_ips())
            write_file(folder, "b.hang", b"a hang")
            write_file(folder, "c.extra", b"URL=https://example.invalid/")
        write_file(app, "app.dmp", DUMP)
        write_file(dumps, "tool.exe.1.dmp", DUMP + b"2")
        config = self.compose(self.config(dumps))
        with scan_spy() as seen:
            record = ck_run.archive_all(config, now=lambda: NOW)
        self.assertEqual(
            (2, 6, 0), (record.copied, record.skipped, record.failed), record.failures
        )
        kept = sorted(p.name for p in config.archive.rglob("*") if p.is_file())
        self.assertEqual(["app.dmp", "tool.exe.1.dmp"], kept)
        opened = [p.name for p in seen if p.suffix in (".ips", ".hang", ".extra")]
        self.assertEqual([], opened)


class RunCliTest(CliCase):
    """--mode run on a Windows host, through the entry point, on a fake profile."""

    def test_a_run_keeps_dumps_reads_the_keys_and_its_record_reads_back(self) -> None:
        plenty_free(self)
        local = self.home / "AppData" / "Local"
        write_file(local / "CrashDumps", "tool.exe.1.dmp", DUMP)
        write_file(local / "CrashDumps", "notes.ips", crash_ips())
        chrome = local / "Google" / "Chrome" / "User Data"
        write_file(chrome / "Crashpad" / "reports", "b.dmp", DUMP + b"b")
        write_file(chrome / "Default", "History", b"invented history")
        reads: list[str] = []

        def dump_keys() -> tuple[ck_windows.DumpKey, ...]:
            reads.append("read")
            return ()

        self.host = dataclasses.replace(
            self.host,
            platform="win32",
            env={
                "LOCALAPPDATA": str(local),
                "APPDATA": str(self.home / "AppData" / "Roaming"),
                "SystemRoot": str(self.root / "Windows"),
            },
            dump_keys=dump_keys,
        )
        archive = self.home / "kept"
        write_file(
            self.config.parent,
            self.config.name,
            f"archive = {toml_path(archive)}\n".encode(),
        )
        with scan_spy() as seen:
            code = self.main("--mode", "run")
        self.assertEqual((0, ["read"]), (code, reads), self.err.getvalue())
        self.assertIn("2 new, 0 already kept, 1 skipped", self.out.getvalue())
        self.assertFalse((archive / "2021-03" / "History").exists())
        browser = [p for p in seen if p.is_relative_to(local / "Google" / "Chrome")]
        reports = chrome / "Crashpad" / "reports"
        self.assertTrue(browser)
        self.assertEqual([], [p for p in browser if not p.is_relative_to(reports)])
        read = ck_state.read_last_run(self.state)
        self.assertFalse(read.malformed)
        assert read.record is not None
        self.assertEqual(
            ("Local/Google/Chrome/User Data/Crashpad/reports",), read.record.discovered
        )

    def test_a_missing_variable_is_one_line_and_exit_2(self) -> None:
        self.write_config()
        self.host = dataclasses.replace(self.host, platform="win32")
        self.assertEqual(2, self.main("--mode", "run"))
        self.assertIn("LOCALAPPDATA", self.err.getvalue())


if __name__ == "__main__":
    unittest.main()

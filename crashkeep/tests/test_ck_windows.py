"""Tests for ck_windows: the folders, the keys, the link check, and the config's rules."""

from __future__ import annotations

import json
import os
import sys
import unittest
from collections.abc import Callable, Mapping
from pathlib import Path
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

import _ck_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import ck_config
import ck_windows
from _ck_fixtures import at, toml_path
from _ck_windows_case import (
    NEEDS_DRIVES,
    NO_JUNCTIONS,
    WindowsCase,
    plant_junction,
    scan_spy,
)
from ck_config import ConfigError

NEEDS_LINKS = "this account may not create symbolic links on this host"


class FoldersTest(WindowsCase):
    """folders_from_env, and the source folders built from its answer."""

    def test_the_three_folders_come_from_the_environment(self) -> None:
        self.assertEqual(self.folders, ck_windows.folders_from_env(self.env))

    def test_a_missing_empty_or_relative_variable_is_a_config_error(self) -> None:
        for name in ("LOCALAPPDATA", "APPDATA", "SystemRoot"):
            for value in (None, "", "relative"):
                env = {k: v for k, v in self.env.items() if k != name}
                if value is not None:
                    env[name] = value
                with (
                    self.subTest(name=name, value=value),
                    self.assertRaisesRegex(ConfigError, name),
                ):
                    ck_windows.folders_from_env(env)

    def test_the_default_sources_are_crashdumps_lab_services_and_kernel(self) -> None:
        dumps = Path("AppData", "Local", "CrashDumps")
        services = (
            self.windows / "System32" / "config" / "systemprofile" / dumps,
            self.windows / "SysWOW64" / "config" / "systemprofile" / dumps,
            self.windows / "ServiceProfiles" / "LocalService" / dumps,
            self.windows / "ServiceProfiles" / "NetworkService" / dumps,
        )
        kernels = (
            self.windows / "Minidump",
            self.windows / "LiveKernelReports",
        )
        self.assertEqual(services, ck_windows.service_folders(self.folders))
        self.assertEqual(
            (("Minidump",), ("LiveKernelReports",)), ck_windows.KERNEL_FOLDERS
        )
        self.assertEqual(kernels, ck_windows.kernel_folders(self.windows))
        own = (self.local / "CrashDumps", self.local / "CrashDumps" / "lab")
        sources = ck_windows.default_sources(self.folders)
        self.assertEqual((*own, *services, *kernels), sources)
        self.assertNotIn(self.windows / "MEMORY.DMP", sources)

    def test_plain_subdirs_skips_entry_raising_oserror(self) -> None:
        root = self.make("Windows/LiveKernelReports")
        good = root / "WATCHDOG"
        good.mkdir()
        vanishing = root / "WHEA"
        vanishing.mkdir()
        real_is_link = ck_windows.is_link

        def flaky_is_link(path: Path) -> bool:
            if path.name == "WHEA":
                raise PermissionError(13, "Access is denied")
            return real_is_link(path)

        with mock.patch.object(ck_windows, "is_link", side_effect=flaky_is_link):
            self.assertEqual([good], ck_windows.plain_subdirs(root))


class DumpKeyTest(unittest.TestCase):
    """dump_key: one registry key's values, a value of the wrong type read as unset."""

    def test_the_values_are_taken_whatever_their_name_s_case(self) -> None:
        values = {"DUMPFOLDER": r"%TEMP%\x", "dumpcount": 7, "DumpType": 2}
        self.assertEqual(
            ck_windows.DumpKey("a.exe", r"%TEMP%\x", 7, 2),
            ck_windows.dump_key("a.exe", values),
        )

    def test_a_missing_or_mistyped_value_is_none(self) -> None:
        empty = ck_windows.DumpKey(None, None, None, None)
        self.assertEqual(empty, ck_windows.dump_key(None, {}))
        mistyped = {"DumpFolder": 3, "DumpCount": "7", "DumpType": b"\x02"}
        self.assertEqual(empty, ck_windows.dump_key(None, mistyped))


class _NoMoreItems(OSError):
    """What the registry raises for an index past the last item."""

    winerror = 259


class DumpKeysTest(unittest.TestCase):
    """dump_keys_from and list_items, driven by an invented registry."""

    FOLDER = {"DumpFolder": r"Q:\dumps"}

    def read(
        self, keys: Mapping[str, Mapping[str, object] | OSError]
    ) -> tuple[ck_windows.DumpKey, ...]:
        """The keys read from a registry holding `keys`, the parent's own name empty."""

        def open_key(path: str) -> tuple[list[str], Mapping[str, object]]:
            held = keys[path.removeprefix(ck_windows.LOCAL_DUMPS_KEY).strip("\\")]
            if isinstance(held, OSError):
                raise held
            return [name for name in keys if name], held

        return ck_windows.dump_keys_from(open_key)

    def test_the_parent_comes_first_then_each_program(self) -> None:
        got = self.read({"": {"DumpCount": 3}, "a.exe": self.FOLDER, "b.exe": {}})
        self.assertEqual(
            (
                ck_windows.DumpKey(None, None, 3, None),
                ck_windows.DumpKey("a.exe", r"Q:\dumps", None, None),
                ck_windows.DumpKey("b.exe", None, None, None),
            ),
            got,
        )

    def test_no_parent_key_is_no_keys(self) -> None:
        self.assertEqual((), self.read({"": FileNotFoundError(2, "gone")}))

    def test_an_unreadable_parent_key_is_raised(self) -> None:
        with self.assertRaises(PermissionError):
            self.read({"": PermissionError(13, "Access is denied")})

    def test_a_bad_program_key_gives_its_problem_and_loses_no_other(self) -> None:
        got = self.read(
            {
                "": {},
                "a.exe": PermissionError(13, "Access is denied"),
                "b.exe": FileNotFoundError(2, "The key is gone"),
                "c.exe": OSError("odd"),
                "d.exe": self.FOLDER,
            }
        )
        self.assertEqual(
            [None, "a.exe", "b.exe", "c.exe", "d.exe"], [k.program for k in got]
        )
        line = "the LocalDumps key for {} cannot be read: {}"
        self.assertEqual(
            [
                None,
                line.format("a.exe", "Access is denied"),
                line.format("b.exe", "The key is gone"),
                line.format("c.exe", "odd"),
                None,
            ],
            [k.problem for k in got],
        )
        self.assertEqual(r"Q:\dumps", got[-1].folder)

    def test_items_are_listed_until_there_are_no_more(self) -> None:
        def item(error: OSError) -> Callable[[int], str]:
            def at_index(index: int) -> str:
                if index == 2:
                    raise error
                return f"row {index}"

            return at_index

        self.assertEqual(
            ["row 0", "row 1"], ck_windows.list_items(item(_NoMoreItems()))
        )
        with self.assertRaises(PermissionError):
            ck_windows.list_items(item(PermissionError(13, "Access is denied")))


class ScanSpyTest(WindowsCase):
    """scan_spy sees a file opened in any of the ways Python has."""

    def test_every_way_to_open_or_list_is_seen(self) -> None:
        file = self.home / "a.dmp"
        file.write_bytes(b"invented")

        def builtin() -> None:
            with open(file, "rb"):
                pass

        def method() -> None:
            with file.open("rb"):
                pass

        for name, act, path in (
            ("open", builtin, file),
            ("Path.open", method, file),
            ("Path.read_bytes", file.read_bytes, file),
            ("os.open", lambda: os.close(os.open(file, os.O_RDONLY)), file),
            ("os.listdir", lambda: os.listdir(self.home), self.home),
            ("Path.iterdir", lambda: list(self.home.iterdir()), self.home),
        ):
            with self.subTest(name=name):
                with scan_spy() as seen:
                    act()
                self.assertIn(path, seen)


@unittest.skipIf(NO_JUNCTIONS, NEEDS_LINKS)
class LinkProblemTest(WindowsCase):
    """link_problem: a junction anywhere below the base refuses the path."""

    def test_a_real_folder_and_a_missing_one_are_fine(self) -> None:
        real = self.make("Local/CrashDumps")
        self.assertIsNone(ck_windows.link_problem(real, self.local))
        self.assertIsNone(ck_windows.link_problem(real / "no" / "lab", self.local))

    def test_a_junction_at_the_folder_or_on_the_way_is_refused(self) -> None:
        elsewhere = self.tmp / "elsewhere"
        (elsewhere / "lab").mkdir(parents=True)
        link = self.local / "CrashDumps"
        plant_junction(link, elsewhere)
        for path in (link, link / "lab"):
            with self.subTest(path=path):
                problem = ck_windows.link_problem(path, self.local)
                assert problem is not None
                self.assertIn(f"{link} is a link", problem)

    def test_a_junction_above_the_base_is_the_owner_s_own_arrangement(self) -> None:
        (self.tmp / "real" / "Local" / "CrashDumps").mkdir(parents=True)
        plant_junction(self.tmp / "moved", self.tmp / "real")
        base = self.tmp / "moved" / "Local"
        self.assertIsNone(ck_windows.link_problem(base / "CrashDumps", base))


@unittest.skipIf(NO_JUNCTIONS, NEEDS_LINKS)
class UncheckedPartTest(WindowsCase):
    """A part above a service folder may refuse the check: the resolved path decides."""

    def setUp(self) -> None:
        """A service folder whose own parent may not be looked at."""
        super().setUp()
        self.closed = self.windows / "systemprofile"
        self.dumps = self.closed / "CrashDumps"
        real = Path.lstat

        def lstat(path: Path) -> os.stat_result:
            if path == self.closed:
                raise PermissionError(13, "Permission denied", str(path))
            return real(path)

        self.enterContext(mock.patch.object(Path, "lstat", lstat))

    def test_a_folder_that_resolves_to_itself_is_fine(self) -> None:
        self.dumps.mkdir(parents=True)
        self.assertIsNone(ck_windows.link_problem(self.dumps, self.windows))

    def test_a_link_hidden_by_the_refusal_is_still_refused(self) -> None:
        elsewhere = self.tmp / "elsewhere"
        (elsewhere / "CrashDumps").mkdir(parents=True)
        plant_junction(self.closed, elsewhere)
        problem = ck_windows.link_problem(self.dumps, self.windows)
        assert problem is not None
        self.assertIn("a link on the way", problem)

    def test_a_folder_that_cannot_be_resolved_is_refused_with_the_reason(self) -> None:
        denied = PermissionError(13, "Permission denied")
        self.dumps.mkdir(parents=True)
        with mock.patch.object(ck_windows.os.path, "realpath", side_effect=denied):
            problem = ck_windows.link_problem(self.dumps, self.windows)
        self.assertEqual(f"{self.dumps}: Permission denied", problem)

    @unittest.skipIf(sys.platform != "win32", NEEDS_DRIVES)
    def test_a_resolved_path_that_keeps_its_prefix_is_no_link(self) -> None:
        self.dumps.mkdir(parents=True)
        real = os.path.realpath

        def realpath(path: str | Path, *, strict: bool = False) -> str:
            resolved = real(path, strict=strict)
            return "\\\\?\\" + resolved if strict else resolved

        with mock.patch.object(ck_windows.os.path, "realpath", realpath):
            self.assertIsNone(ck_windows.link_problem(self.dumps, self.windows))

    def test_a_missing_folder_is_quiet(self) -> None:
        self.closed.mkdir()
        self.assertIsNone(ck_windows.link_problem(self.dumps, self.windows))


class ResolvedPathTest(unittest.TestCase):
    """without_prefix and resolved_path: the extended form Windows may answer with."""

    def test_the_prefix_is_dropped_and_a_network_path_is_one_again(self) -> None:
        for text, plain in (
            (r"\\?\Q:\a\b", r"Q:\a\b"),
            (r"\\?\UNC\server\share\a", r"\\server\share\a"),
            (r"\\?\unc\server\share", r"\\server\share"),
            (r"Q:\a", r"Q:\a"),
            (r"\\server\share\a", r"\\server\share\a"),
            # Without its prefix this would be a relative path, so it stays a device's.
            (r"\\?\Volume{0}\a", r"\\?\Volume{0}\a"),
        ):
            with self.subTest(text=text):
                self.assertEqual(plain, ck_windows.without_prefix(text))

    def test_a_path_is_resolved_without_the_prefix(self) -> None:
        with mock.patch.object(
            ck_windows.os.path, "realpath", return_value=r"\\?\Q:\a"
        ):
            self.assertEqual(Path(r"Q:\a"), ck_windows.resolved_path(Path("b")))


class WindowsConfigTest(WindowsCase):
    """parse_config under Windows' rules: defaults, lab programs, and refusals."""

    def parse(self, text: str, **env: str) -> ck_config.Config:
        """Parse `text` as on Windows, with `env` added to the fake environment."""
        rules = ck_windows.config_rules("win32", {**self.env, **env})
        return ck_config.parse_config(
            text, home=self.home, base=self.home / "conf", windows=rules
        )

    def test_an_empty_config_takes_windows_defaults(self) -> None:
        config = self.parse("")
        self.assertEqual(self.local / "crashwarden" / "archive", config.archive)
        self.assertEqual(ck_windows.default_sources(self.folders), config.sources)
        self.assertEqual((5000, ()), (config.warn_size_mb, config.lab_programs))
        self.assertTrue(config.dumps_only)

    def test_other_systems_have_no_rules_and_keep_their_own_answers(self) -> None:
        self.assertIsNone(ck_windows.config_rules("darwin", {}))
        config = ck_config.parse_config(
            'archive = "a"', home=self.home, base=self.home, windows=None
        )
        self.assertEqual(ck_config.DEFAULT_WARN_SIZE_MB, config.warn_size_mb)
        self.assertFalse(config.dumps_only)
        with self.assertRaisesRegex(ConfigError, r"unknown key\(s\): lab_programs"):
            ck_config.parse_config(
                'archive = "a"\nlab_programs = []', home=self.home, base=self.home
            )

    def test_configured_values_replace_the_defaults(self) -> None:
        source = self.home / "dumps"
        config = self.parse(f"sources = [{toml_path(source)}]\nwarn_size_mb = 7")
        self.assertEqual(((source,), 7), (config.sources, config.warn_size_mb))

    def test_daily_at_is_refused_even_when_valid(self) -> None:
        with self.assertRaises(ConfigError) as caught:
            self.parse('daily_at = "06:30"')
        self.assertEqual(
            "daily_at is for macOS; on Windows crashkeep runs every hour",
            str(caught.exception),
        )

    def test_lab_programs_are_exact_file_names(self) -> None:
        longest = "a" * 60 + ".exe"
        names = ["planted.exe", "_t-1.2.exe", longest]
        config = self.parse(f"lab_programs = {json.dumps(names)}")
        self.assertEqual(tuple(names), config.lab_programs)

    def test_a_lab_program_named_twice_is_kept_once_whatever_its_case(self) -> None:
        config = self.parse('lab_programs = ["Lab.exe", "b.exe", "lab.exe"]')
        self.assertEqual(
            ["lab.exe", "b.exe"], [name.casefold() for name in config.lab_programs]
        )

    def test_any_other_lab_program_is_refused(self) -> None:
        bad = (
            '["*.exe"]',
            '["a"]',
            '["a.exe\\n"]',
            '["-a.exe"]',
            '[".exe"]',
            '["a b.exe"]',
            '["x\\\\a.exe"]',
            '["é.exe"]',
            f'["{"a" * 61}.exe"]',
            "[1]",
            '"a.exe"',
        )
        for value in bad:
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(ConfigError, "lab_programs"),
            ):
                self.parse(f"lab_programs = {value}")

    def test_an_archive_outside_the_home_folder_is_refused(self) -> None:
        for archive in (at("/elsewhere/archive"), str(self.tmp / "home2")):
            with (
                self.subTest(archive=archive),
                self.assertRaisesRegex(ConfigError, "outside the home folder"),
            ):
                self.parse(f"archive = {toml_path(archive)}")

    def test_an_archive_in_a_synced_folder_is_refused(self) -> None:
        synced = self.home / "work files"
        for name in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
            with (
                self.subTest(name=name),
                self.assertRaisesRegex(ConfigError, "synced"),
            ):
                self.parse(
                    f"archive = {toml_path(synced / 'a')}", **{name: str(synced)}
                )
        for name in ("iCloudDrive", "Dropbox", "Google Drive"):
            for archive in (self.home / name, self.home / name / "a"):
                with (
                    self.subTest(archive=archive),
                    self.assertRaisesRegex(ConfigError, "synced"),
                ):
                    self.parse(f"archive = {toml_path(archive)}")

    def test_an_empty_onedrive_variable_names_no_folder(self) -> None:
        config = self.parse('archive = "~/kept"', OneDrive="")
        self.assertEqual(self.home / "kept", config.archive)

    @unittest.skipIf(NO_JUNCTIONS, NEEDS_LINKS)
    def test_a_junction_hides_neither_an_outside_nor_a_synced_archive(self) -> None:
        (self.tmp / "outside").mkdir()
        (self.home / "Dropbox").mkdir()
        plant_junction(self.home / "out", self.tmp / "outside")
        plant_junction(self.home / "sync", self.home / "Dropbox")
        with self.assertRaisesRegex(ConfigError, "outside the home folder"):
            self.parse('archive = "~/out/a"')
        with self.assertRaisesRegex(ConfigError, "synced"):
            self.parse('archive = "~/sync/a"')

    # Property: under Windows' rules too, text parses or raises ConfigError, nothing else.
    @given(st.lists(st.text(max_size=40), max_size=3), st.text(max_size=40))
    def test_windows_shaped_text_parses_or_raises_config_error(
        self, names: list[str], archive: str
    ) -> None:
        text = f"lab_programs = {json.dumps(names)}\narchive = {json.dumps(archive)}"
        try:
            self.parse(text)
        except ConfigError:
            pass


if __name__ == "__main__":
    unittest.main()

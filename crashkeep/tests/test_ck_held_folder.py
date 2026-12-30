"""Tests for a source folder swapped for a junction after it was checked, on real folders.

Every folder is in the suite's own temporary one. A run is composed as the entry point composes
one, so what is swapped is a folder whose check has passed.
"""

from __future__ import annotations

import os
import shutil
import sys
import unittest
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from unittest import mock

import ck_discover_windows
import ck_open_windows
import ck_run
import ck_state
import ck_stream
import ck_windows
from _ck_cli_case import NOW
from _ck_fixtures import write_file
from _ck_windows_case import (
    NO_JUNCTIONS,
    WindowsCase,
    plant_junction,
    turn_into_junction,
)
from ck_config import Config

DUMP = b"MDMP an invented dump"
SECRET = b"MDMP a dump in a folder the rules refuse"
SETTLED = (NOW - timedelta(hours=1)).timestamp()
NEEDS_LINKS = "this account may not create a link on this host"
WINDOWS_HOLDS = "only Windows keeps a folder that is open from being renamed"


def short_name(path: Path) -> Path | None:
    """`path` with its short names, or None where its drive keeps none."""
    if sys.platform != "win32":
        return None
    import ctypes

    text = ctypes.create_unicode_buffer(32768)
    ctypes.windll.kernel32.GetShortPathNameW(str(path), text, len(text))
    return Path(text.value) if "~" in Path(text.value).name else None


class HeldCase(WindowsCase):
    """One service's dump folder holding a dump, and a refused folder with one of its name."""

    def setUp(self) -> None:
        """Lay out both folders."""
        super().setUp()
        self.service = ck_windows.service_folders(self.folders)[2]
        self.dump = write_file(self.service, "a.dmp", DUMP, mtime=SETTLED)
        self.secret = self.tmp / "secret"
        write_file(self.secret, "a.dmp", SECRET, mtime=SETTLED)
        self.archive = self.local / "crashwarden" / "archive"

    def checked(self, source: Path | None = None) -> Config:
        """The config of a run whose one source, the service's unless told, has passed."""
        sources = (source or self.service,)
        got = ck_discover_windows.with_windows(
            Config(self.archive, sources, 5000, False, dumps_only=True),
            env=self.env,
            home=self.home,
            read_keys=lambda: (),
        )
        self.assertEqual((sources, ()), (got.sources, got.source_problems))
        return got

    def run_all(self, config: Config) -> ck_state.RunRecord:
        """One run at the fixed time."""
        return ck_run.archive_all(config, now=lambda: NOW)

    def kept(self) -> list[bytes]:
        """What each file in the archive holds."""
        return [p.read_bytes() for p in self.archive.rglob("*") if p.is_file()]


@unittest.skipIf(NO_JUNCTIONS, NEEDS_LINKS)
class SwappedTest(HeldCase):
    """The folder, or the one above it, is a junction by the time the run gets there."""

    def swap(self, folder: Path, target: Path) -> None:
        """Move `folder` away and put a junction to `target` in its place."""
        folder.rename(folder.with_name("moved"))
        plant_junction(folder, target)

    def assert_nothing_kept(self, record: ck_state.RunRecord) -> None:
        """The run copied nothing, and said that a link was in the way."""
        self.assertEqual((0, []), (record.copied, self.kept()))
        self.assertIn("link", " ".join((*record.unreadable, *record.failures)))

    def test_a_folder_swapped_before_the_listing_is_not_listed(self) -> None:
        config = self.checked()
        self.swap(self.service, self.secret)
        with mock.patch.object(ck_run, "_regular_files") as listed:
            record = self.run_all(config)
        self.assert_nothing_kept(record)
        self.assertEqual(1, len(record.unreadable))
        listed.assert_not_called()

    def test_a_parent_swapped_before_the_listing_is_not_listed(self) -> None:
        write_file(self.secret / "CrashDumps", "a.dmp", SECRET, mtime=SETTLED)
        config = self.checked()
        self.swap(self.service.parent, self.secret)
        with mock.patch.object(ck_run, "_regular_files") as listed:
            record = self.run_all(config)
        self.assert_nothing_kept(record)
        self.assertEqual(1, len(record.unreadable))
        listed.assert_not_called()

    def turn(self) -> None:
        """Empty the service's folder and make that same folder the junction."""
        if not ck_windows.is_link(self.service):
            self.dump.unlink()
            turn_into_junction(self.service, self.secret)

    def after(self, owner: object, name: str) -> mock._patch[Callable[..., object]]:
        """`owner.name`, with the folder turned into a junction as soon as it returns."""
        real = getattr(owner, name)

        def call(*args: object, **kwargs: object) -> object:
            result = real(*args, **kwargs)
            self.turn()
            return result

        return mock.patch.object(owner, name, call)

    def test_a_folder_turned_into_a_junction_as_it_is_listed_is_dropped(self) -> None:
        config = self.checked()
        with self.after(ck_run, "_regular_files"):
            record = self.run_all(config)
        self.assert_nothing_kept(record)
        self.assertEqual((1, 0), (len(record.unreadable), record.failed))

    def test_a_held_folder_that_leads_nowhere_as_it_is_listed_is_a_line(self) -> None:
        # Not a folder that was never there: this one was there, and held.
        config = self.checked()
        gone = FileNotFoundError(2, "No such file or directory")
        with mock.patch.object(ck_run, "_regular_files", side_effect=gone):
            record = self.run_all(config)
        self.assertIn(str(self.service), " ".join(record.unreadable))

    def test_a_folder_turned_into_a_junction_before_the_open_yields_no_dump(
        self,
    ) -> None:
        config = self.checked()
        with self.after(ck_stream, "without_opening"):
            record = self.run_all(config)
        self.assertTrue(ck_windows.is_link(self.service))
        self.assert_nothing_kept(record)
        self.assertEqual((0, 1), (len(record.unreadable), record.failed))

    @unittest.skipIf(sys.platform != "win32", WINDOWS_HOLDS)
    def test_neither_can_be_swapped_by_name_once_the_folder_is_held(self) -> None:
        refused = []
        real = ck_stream.without_opening

        def try_to_swap(*args: Path, **kwargs: float) -> object:
            for folder in (self.service, self.service.parent):
                try:
                    folder.rename(folder.with_name("moved"))
                except PermissionError:
                    refused.append(folder)
            return real(*args, **kwargs)  # type: ignore[arg-type]  # handed on as given

        config = self.checked()
        with mock.patch.object(ck_stream, "without_opening", try_to_swap):
            record = self.run_all(config)
        self.assertEqual({self.service, self.service.parent}, set(refused))
        self.assertEqual((1, [DUMP]), (record.copied, self.kept()))
        self.service.rename(self.service.with_name("moved"))  # let go after the run


class RefusedFolderTest(HeldCase):
    """A source that cannot be held is one unreadable line, and is let go."""

    def assert_unreadable(self, source: Path, why: str) -> None:
        """A run over `source` keeps nothing and says `why`; nothing holds it afterwards."""
        with mock.patch.object(os, "close", wraps=os.close) as close:
            record = self.run_all(self.checked(source))
        self.assertEqual((0, 1), (record.copied, len(record.unreadable)), record)
        self.assertIn(why, record.unreadable[0])
        close.assert_called_once()

    @unittest.skipIf(sys.platform != "win32", "other hosts refuse the open itself")
    def test_a_file_is_not_a_folder(self) -> None:
        self.assert_unreadable(self.dump, "a.dmp is not a folder")

    @unittest.skipIf(sys.platform != "win32", "only Windows is asked")
    def test_a_folder_windows_cannot_place_is_refused(self) -> None:
        tilde = self.service.with_name("dumps~1")
        shutil.copytree(self.service, tilde)
        for name, source in (
            ("_final_path_name", self.service),
            ("_long_path_name", tilde),
        ):
            with (
                self.subTest(name=name),
                mock.patch.object(ck_open_windows, name, return_value=0),
            ):
                self.assert_unreadable(source, str(source))

    def test_a_held_file_is_not_a_folder_on_any_host(self) -> None:
        # Off Windows the open refuses a file first, so the check itself is asked here.
        with (
            ck_open_windows.HeldFolder(
                os.open(self.dump, os.O_RDONLY), self.dump, self.dump
            ) as held,
            self.assertRaisesRegex(OSError, "a.dmp is not a folder"),
        ):
            held.check()

    def test_a_dump_really_in_another_folder_is_refused_and_closed(self) -> None:
        with ck_open_windows.hold_folder(self.service, (self.windows,)) as held:
            other = write_file(self.secret, "b.dmp", SECRET)
            with (
                mock.patch.object(os, "close", wraps=os.close) as close,
                self.assertRaises(OSError) as got,
            ):
                held.open_dump(other)
            close.assert_called_once()
        self.assertIn("a link now leads to another folder", str(got.exception))


class OrdinaryFolderTest(HeldCase):
    """What the check must go on letting through."""

    def assert_kept(self, source: Path) -> None:
        """A run over `source` keeps its dump."""
        record = self.run_all(self.checked(source))
        self.assertEqual((1, [DUMP]), (record.copied, self.kept()), record)

    def test_a_folder_reached_as_it_is_written_is_read(self) -> None:
        self.assert_kept(self.service)

    @unittest.skipIf(sys.platform != "win32", "only Windows ignores a name's case")
    def test_a_path_in_another_case_is_read(self) -> None:
        self.assert_kept(self.service.parent / "CRASHDUMPS")

    def test_a_folder_whose_own_name_has_a_tilde_is_read(self) -> None:
        # Not a short name, only written like one, so its long form is itself on any host.
        tilde = self.service.with_name("dumps~1")
        shutil.copytree(self.service, tilde)
        self.assert_kept(tilde)

    def test_a_short_name_is_read(self) -> None:
        folder = self.tmp / "a vendor with a long name" / "its crash dumps"
        write_file(folder, "a.dmp", DUMP, mtime=SETTLED)
        short = short_name(folder)
        if short is None:
            self.skipTest("this drive keeps no short names")
        self.assert_kept(short)

    @unittest.skipIf(NO_JUNCTIONS, NEEDS_LINKS)
    def test_a_windows_folder_or_profile_behind_a_junction_is_read(self) -> None:
        real = self.tmp / "elsewhere"
        shutil.move(self.windows, real)
        plant_junction(self.windows, real)
        self.assert_kept(self.service)

    def test_programs_create_rotate_and_delete_files_in_a_folder_being_read(
        self,
    ) -> None:
        real = ck_stream.without_opening

        def rotate(*args: Path, **kwargs: float) -> object:
            result = real(*args, **kwargs)  # type: ignore[arg-type]  # handed on as given
            newer = write_file(self.service, "b.dmp", DUMP)
            newer.rename(self.service / "c.dmp")
            os.replace(self.service / "c.dmp", self.service / "d.dmp")
            (self.service / "d.dmp").unlink()
            return result

        with mock.patch.object(ck_stream, "without_opening", rotate):
            self.assert_kept(self.service)


if __name__ == "__main__":
    unittest.main()

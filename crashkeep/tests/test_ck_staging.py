"""Tests for ck_staging: what an interrupted run left is removed, and nothing like it is."""

from __future__ import annotations

import io
import os
import unittest
from collections.abc import Iterator
from pathlib import Path
from unittest import mock

import ck_run
import ck_staging
import ck_state
import ck_stream
import run_lock
from _ck_cli_case import NOW
from _ck_fixtures import NEEDS_SYMLINKS, NO_SYMLINKS, write_file
from _ck_windows_case import NO_JUNCTIONS, WindowsCase, plant_junction
from ck_config import Config

import atomic_write

TOKEN = "0123456789abcdef"
MONTH = "2021-03"


def leftover(name: str = "a.dmp", token: str = TOKEN) -> str:
    """The staging name of a copy of `name`."""
    return atomic_write.staging_name(name, token)


class LeftoverCase(WindowsCase):
    """An archive with one month folder; no tests."""

    def setUp(self) -> None:
        """Make the archive."""
        super().setUp()
        self.archive = self.home / "archive"
        self.month = self.archive / MONTH
        self.month.mkdir(parents=True)

    def clean(self) -> tuple[str, ...]:
        """Remove what is left over."""
        return ck_staging.remove_leftovers(self.archive)


class RemoveLeftoversTest(LeftoverCase):
    """remove_leftovers, by name, kind, and place."""

    def test_a_dumps_staging_file_goes_and_its_neighbors_stay(self) -> None:
        for name in ("a.dmp", "tool.exe.4242.1.dmp", ".odd name.dmp"):
            write_file(self.month, leftover(name), b"half a dump")
        kept = write_file(self.month, "a.dmp", b"whole")
        self.assertEqual((), self.clean())
        self.assertEqual([kept], list(self.month.iterdir()))

    def test_the_name_a_copy_really_stages_under_is_matched(self) -> None:
        source = write_file(self.home / "src", "TOOL.DMP", b"a dump", mtime=1e9)
        staged: list[Path] = []

        def stop(staging: Path, target: Path) -> None:
            staged.append(staging)
            raise KeyboardInterrupt

        def copy() -> None:
            ck_stream.archive_stream(
                source,
                self.archive,
                max_bytes=100,
                free=lambda _: 1 << 40,
                now=2e9,
                open_settled=lambda path: os.open(path, os.O_RDONLY),
                is_browser_dump=lambda _: False,
            )

        # As a run killed before its rename leaves it: nothing got to clean up.
        with (
            mock.patch.object(os, "rename", stop),
            mock.patch.object(ck_stream, "_discard"),
            self.assertRaises(KeyboardInterrupt),
        ):
            copy()
        self.assertTrue(staged[0].exists())
        self.assertEqual((), self.clean())
        self.assertFalse(staged[0].exists())

    def test_a_near_miss_name_is_left_alone(self) -> None:
        names = (
            leftover().removeprefix("."),
            leftover("a.sanitizer"),
            leftover("a.dmpx"),
            leftover(token=TOKEN[1:]),
            leftover(token=TOKEN + "0"),
            leftover(token="0123456789abcdeg"),
            leftover() + "x",
            leftover().replace(".partial", ".part"),
            f".a.dmp{TOKEN}.partial",
        )
        for name in names:
            write_file(self.month, name, b"someone's")
        self.assertEqual((), self.clean())
        self.assertEqual(sorted(names), sorted(p.name for p in self.month.iterdir()))

    def test_only_a_month_folder_is_looked_in(self) -> None:
        for folder in (
            self.archive,
            *(self.archive / n for n in ("2021-13", "2021-3", "notes", "x2021-03")),
            self.month / MONTH,
        ):
            write_file(folder, leftover(), b"someone's")
        write_file(self.archive, "2021-04", b"a file, not a month's folder")
        self.assertEqual((), self.clean())
        self.assertEqual(6, len(list(self.archive.rglob("*.partial"))))

    def test_a_folder_of_that_shape_is_left_alone(self) -> None:
        folder = self.month / leftover()
        folder.mkdir()
        self.assertEqual((), self.clean())
        self.assertTrue(folder.is_dir())

    @unittest.skipIf(NO_SYMLINKS, NEEDS_SYMLINKS)
    def test_a_link_of_that_shape_is_left_alone_with_its_target(self) -> None:
        target = write_file(self.home, "target.dmp", b"someone's")
        link = self.month / leftover()
        link.symlink_to(target)
        self.assertEqual((), self.clean())
        self.assertTrue(link.is_symlink() and target.exists())

    def test_a_reparse_point_that_reads_as_a_file_is_left_alone(self) -> None:
        placed = write_file(self.month, leftover(), b"a cloud drive's")
        with mock.patch.object(atomic_write, "is_link_like", return_value=True):
            self.assertEqual((), self.clean())
        self.assertTrue(placed.exists())

    @unittest.skipIf(NO_JUNCTIONS, NEEDS_SYMLINKS)
    def test_a_month_folder_that_is_a_link_is_not_looked_in(self) -> None:
        planted = write_file(self.home / "elsewhere", leftover(), b"someone's")
        plant_junction(self.archive / "2021-04", planted.parent)
        self.assertEqual((), self.clean())
        self.assertTrue(planted.exists())

    def test_one_that_stays_is_a_line_and_the_next_still_goes(self) -> None:
        for name in ("a.dmp", "b.dmp"):
            write_file(self.month, leftover(name), b"half")
        real = Path.unlink

        def unlink(path: Path, missing_ok: bool = False) -> None:
            if path.name == leftover("a.dmp"):
                raise PermissionError(13, "in use", str(path))
            real(path, missing_ok=missing_ok)

        with mock.patch.object(Path, "unlink", unlink):
            [line] = self.clean()
        self.assertEqual(
            f"{MONTH}/{leftover('a.dmp')}, left by an interrupted run, could not be "
            "removed: in use",
            line,
        )
        self.assertEqual([leftover("a.dmp")], [p.name for p in self.month.iterdir()])

    def test_a_folder_that_cannot_be_listed_is_a_line_and_a_missing_one_is_not(
        self,
    ) -> None:
        with mock.patch.object(os, "scandir", side_effect=PermissionError(13, "no")):
            [line] = self.clean()
        self.assertIn("could not be checked for what an interrupted run left: no", line)
        self.archive = self.home / "none yet"
        self.assertEqual((), self.clean())


class BadMonthTest(LeftoverCase):
    """One month folder that cannot be listed costs the later ones nothing."""

    def setUp(self) -> None:
        """A leftover in each of two months."""
        super().setUp()
        self.first = write_file(self.month, leftover(), b"half")
        self.later = write_file(self.archive / "2021-04", leftover(), b"half")

    def clean_with(self, error: OSError) -> tuple[str, ...]:
        """Clean while listing the first month raises `error`."""
        real = os.scandir

        def scandir(path: Path) -> Iterator[os.DirEntry[str]]:
            if path == self.month:
                raise error
            return real(path)

        with mock.patch.object(os, "scandir", scandir):
            return self.clean()

    def test_one_that_cannot_be_listed_is_a_line_and_the_next_is_cleaned(self) -> None:
        [line] = self.clean_with(PermissionError(13, "no \x1b[2J"))
        self.assertEqual(
            f"{self.month} could not be checked for what an interrupted run left: "
            r"no \x1b[2J",
            line,
        )
        self.assertTrue(self.first.exists())
        self.assertFalse(self.later.exists())

    def test_one_that_vanished_is_no_line_and_the_next_is_cleaned(self) -> None:
        self.assertEqual((), self.clean_with(FileNotFoundError(2, "gone")))
        self.assertFalse(self.later.exists())


class RunCleansTest(LeftoverCase):
    """When a run removes them."""

    def setUp(self) -> None:
        """One leftover, and a state folder."""
        super().setUp()
        self.left = write_file(self.month, leftover(), b"half")
        self.state = self.home / "state"
        self.err = io.StringIO()

    def run_once(self, *, dumps_only: bool = True) -> ck_state.RunRecord | None:
        """One run as Windows, over no source."""
        config = Config(self.archive, (), 500, dumps_only=dumps_only)
        return ck_run.run_once(
            config, self.state, now=lambda: NOW, platform="win32", err=self.err
        )

    def test_a_run_removes_it_only_while_it_holds_the_lock(self) -> None:
        lock = run_lock.acquire(self.state / ck_state.LOCK_NAME)
        assert lock is not None
        with lock:
            self.assertIsNone(self.run_once())
            self.assertTrue(self.left.exists())
        self.assertIsNotNone(self.run_once())
        self.assertFalse(self.left.exists())
        self.assertEqual("", self.err.getvalue())

    def test_a_macos_archive_is_left_as_it_is(self) -> None:
        self.assertIsNotNone(self.run_once(dumps_only=False))
        self.assertTrue(self.left.exists())

    def test_one_that_stays_never_fails_the_run(self) -> None:
        with mock.patch.object(
            Path, "unlink", side_effect=PermissionError(13, "in use")
        ):
            record = self.run_once()
        assert record is not None
        self.assertEqual(
            (0, (), ()), (record.failed, record.failures, record.unreadable)
        )
        self.assertIn(f"crashkeep: {MONTH}/{leftover()}, left by", self.err.getvalue())


if __name__ == "__main__":
    unittest.main()

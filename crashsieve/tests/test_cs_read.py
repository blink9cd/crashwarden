"""Tests for cs_read and the sweep's readers: no link followed, no pipe waited on.

Every reader the sweep picks (`.ips`, `.hang`, `.dmp`, a sanitizer report, and a file of no
known suffix) goes through cs_read, so a symbolic link reads as unreadable whatever its
suffix, and a named pipe with no writer is refused by its type instead of blocking the
sweep. A pipe test runs the sweep in a thread with a bound, so a regression fails rather
than hangs, and its cleanup opens the pipe's writing end, which ends any blocked read.
Every file is invented, in a temporary folder.
"""

from __future__ import annotations

import os
import stat
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import atomic_write  # noqa: E402 - needs the library path installed above
import cs_read  # noqa: E402 - as above
import cs_row  # noqa: E402 - as above
import cs_sweep  # noqa: E402 - as above
from _cs_dump_fixtures import dump_bytes  # noqa: E402 - as above
from _cs_fixtures import report_bytes, write_report  # noqa: E402 - as above
from _cs_sanitizer_fixtures import REPORT  # noqa: E402 - as above
from cs_row import Row, Unreadable  # noqa: E402 - as above

#: How long a sweep over one pipe may take before the test calls it blocked.
_SWEEP_BOUND_S = 10.0
#: An invented hang report's header, enough to read as one.
_HANG = b"Command:         SampleApp\nPath:            /Applications/SampleApp\n"
#: Each reader's suffix, and a real report of that kind for a link to point at.
_KINDS = {
    ".ips": report_bytes(),
    ".hang": _HANG,
    ".dmp": dump_bytes(),
    ".sanitizer": REPORT.encode("utf-8"),
}


class _FolderCase(unittest.TestCase):
    """A fresh temporary folder per test."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)


def _read_one(path: Path) -> Row | Unreadable:
    """The sweep's reading of `path`, named directly, as `--path` names one file.

    A walked folder yields only regular files and links to them; a file named directly is
    read whatever it is, which is how a pipe, or a name of no known suffix, reaches a reader.
    """
    rows, unreadable = cs_sweep.collect([path], since=None)
    found: list[Row | Unreadable] = [*rows, *unreadable]
    (only,) = found
    return only


class LinkTests(_FolderCase):
    """A symbolic link is unreadable whatever its suffix; the file it names reads."""

    @unittest.skipIf(sys.platform == "win32", "symbolic links need a privilege there")
    def test_a_link_reads_as_unreadable_for_every_reader(self) -> None:
        for suffix, data in _KINDS.items():
            with self.subTest(suffix=suffix):
                target = write_report(self.root, f"r{suffix}", data)
                link = self.root / f"link{suffix}"
                link.symlink_to(target)
                self.assertIsInstance(_read_one(link), Unreadable)
                self.assertNotIsInstance(_read_one(target), Unreadable)

    @unittest.skipIf(sys.platform == "win32", "symbolic links need a privilege there")
    def test_a_walked_folder_reads_a_link_as_unreadable(self) -> None:
        target = write_report(self.root / "real", "r.ips", report_bytes())
        link = write_report(self.root / "walked", "keep.txt", b"").with_name("l.ips")
        link.symlink_to(target)
        rows, unreadable = cs_sweep.collect([link.parent], since=None)
        self.assertEqual((rows, [u.file for u in unreadable]), ((), [str(link)]))


class PipeTests(_FolderCase):
    """A named pipe with no writer is refused, never waited on, under every name."""

    def pipe(self, name: str) -> Path:
        """A named pipe at `name`, whose writing end cleanup opens to end any read."""
        # Skipped in the body, not by decorator, so mypy narrows past the platform test.
        if sys.platform == "win32":
            self.skipTest("Windows has no named pipes in the file system")
        path = self.root / name
        os.mkfifo(path)
        self.addCleanup(self._release, path)
        return path

    @staticmethod
    def _release(path: Path) -> None:
        """Open and close the pipe's writing end, so a reader blocked on it sees EOF."""
        if sys.platform == "win32":  # pragma: no cover - pipe() skips there first
            return
        try:
            fd = os.open(path, os.O_WRONLY | os.O_NONBLOCK)
        except OSError:
            return  # no reader is waiting, so nothing is blocked
        os.close(fd)

    def sweep_within_bound(self, path: Path) -> Row | Unreadable:
        """Read `path` in a thread; fail when it is still reading after the bound."""
        found: list[Row | Unreadable] = []
        worker = threading.Thread(target=lambda: found.append(_read_one(path)))
        worker.daemon = True
        worker.start()
        worker.join(_SWEEP_BOUND_S)
        self.assertFalse(worker.is_alive(), f"the sweep blocked on {path.name}")
        return found[0]

    def test_a_pipe_is_unreadable_under_every_name(self) -> None:
        for name in ("pipe", "pipe.ips", "pipe.hang", "pipe.dmp", "pipe.sanitizer"):
            with self.subTest(name=name):
                path = self.pipe(name)
                self.assertIsInstance(self.sweep_within_bound(path), Unreadable)
                path.unlink()


class OverCapTests(_FolderCase):
    """An `.ips` report past the parser's bound is unreadable, with its wording kept."""

    def test_an_ips_over_its_bound_is_unreadable(self) -> None:
        path = write_report(self.root, "big.ips", b"x" * 9)
        with mock.patch.object(cs_row, "MAX_IPS_BYTES", 8):
            row = cs_row.read_row(path)
        self.assertEqual(
            row, Unreadable(str(path), "not a crash report: larger than 8 bytes")
        )


class ReadHeadTests(_FolderCase):
    """`read_head`: the first bytes of a regular file, never through a link."""

    def test_the_head_is_at_most_the_limit(self) -> None:
        path = write_report(self.root, "a.txt", b"x" * 10)
        self.assertEqual(cs_read.read_head(path, 4), b"xxxx")
        self.assertEqual(cs_read.read_head(path, 40), b"x" * 10)

    def test_a_file_swapped_before_the_open_is_refused(self) -> None:
        path = write_report(self.root, "a.txt", b"checked")
        other = write_report(self.root, "b.txt", b"planted")
        real = os.open

        def swap(name: Path, flags: int) -> int:
            os.replace(other, path)
            return real(name, flags)

        with (
            mock.patch.object(cs_read.os, "open", swap),
            self.assertRaisesRegex(OSError, "replaced"),
        ):
            cs_read.read_head(path, 4)

    def test_a_link_is_refused_where_the_open_would_follow_it(self) -> None:
        path = write_report(self.root, "a.txt", b"abcd")
        with (
            mock.patch.object(cs_read, "_NOFOLLOW", 0),
            mock.patch.object(atomic_write, "is_link_like", return_value=True),
            self.assertRaisesRegex(OSError, "link"),
        ):
            cs_read.read_head(path, 4)

    def test_a_volume_without_file_numbers_is_refused_the_same_way(self) -> None:
        path = write_report(self.root, "a.txt", b"abcd")
        nameless = os.stat_result((stat.S_IFREG | 0o600, 0, 0, 1, 0, 0, 4, 0, 0, 0))
        with (
            mock.patch.object(cs_read, "_NOFOLLOW", 0),
            mock.patch.object(atomic_write, "is_link_like", return_value=False),
            mock.patch.object(Path, "lstat", return_value=nameless),
            mock.patch.object(cs_read.os, "fstat", return_value=nameless),
            self.assertRaisesRegex(OSError, "cannot be checked"),
        ):
            cs_read.read_head(path, 4)

    def test_a_real_link_is_refused_on_every_host(self) -> None:
        target = write_report(self.root, "a.txt", b"abcd")
        link = self.root / "link.txt"
        try:
            link.symlink_to(target)
        except OSError:
            self.skipTest("this account may not create symbolic links")
        with self.assertRaises(OSError):
            cs_read.read_head(link, 4)

    def test_a_folder_is_no_head(self) -> None:
        self.assertIsNone(cs_read.read_head(self.root, 4))

    def test_a_folder_refused_with_permission_error_is_no_head(self) -> None:
        # Windows raises PermissionError on os.open(dir) rather than opening the folder.
        with mock.patch("os.open", side_effect=PermissionError("denied")):
            self.assertIsNone(cs_read.read_head(self.root, 4))

    def test_a_regular_file_refused_with_permission_error_raises(self) -> None:
        path = write_report(self.root, "locked.txt", b"x")
        with (
            mock.patch("os.open", side_effect=PermissionError("denied")),
            self.assertRaises(PermissionError),
        ):
            cs_read.read_head(path, 4)

    def test_a_missing_file_raises(self) -> None:
        with self.assertRaises(OSError):
            cs_read.read_head(self.root / "missing", 4)

    def test_a_non_regular_fd_is_no_head(self) -> None:
        path = write_report(self.root, "a.txt", b"abcd")
        fake_stat = os.stat_result((stat.S_IFIFO | 0o600, 0, 0, 1, 0, 0, 0, 0, 0, 0))
        with mock.patch.object(cs_read.os, "fstat", return_value=fake_stat):
            self.assertIsNone(cs_read.read_head(path, 4))

    def test_hang_row_refuses_a_folder(self) -> None:
        folder = self.root / "dir.hang"
        folder.mkdir()
        with self.assertRaisesRegex(OSError, "not a regular file"):
            cs_row.hang_row(folder)


if __name__ == "__main__":  # pragma: no cover - the suite is run by unittest discovery
    unittest.main()

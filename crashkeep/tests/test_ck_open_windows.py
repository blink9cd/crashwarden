"""Tests for ck_open_windows: a file a program is still writing, a link, and a device refused.

The sharing tests hold open only a file this suite made in its own temporary folder.
"""

from __future__ import annotations

import os
import stat
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import ck_open_windows
from _ck_fixtures import NEEDS_SYMLINKS, NO_SYMLINKS, write_file
from ck_open_windows import StillOpen, open_settled

#: Bytes a descriptor in text mode would change: line endings, and Windows' end-of-file mark.
AWKWARD = b"MDMP\r\n\n\x1a after"
WINDOWS_SHARING = "only Windows refuses an open while another program writes the file"


class OpenSettledTest(unittest.TestCase):
    """open_settled on files in a temporary folder."""

    def setUp(self) -> None:
        """One invented dump."""
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = write_file(self.root, "a.dmp", AWKWARD)

    def assert_opens(self) -> None:
        """The dump opens and reads back byte for byte."""
        descriptor = open_settled(self.path)
        self.addCleanup(os.close, descriptor)
        self.assertEqual(AWKWARD, os.read(descriptor, 100))

    def test_a_settled_file_opens_for_reading_its_exact_bytes(self) -> None:
        self.assert_opens()

    def test_a_missing_file_is_a_file_not_found_error(self) -> None:
        for path in (self.root / "gone.dmp", self.root / "gone" / "a.dmp"):
            with self.subTest(path=path), self.assertRaises(FileNotFoundError) as got:
                open_settled(path)
            self.assertEqual(str(path), got.exception.filename)

    def test_a_folder_is_refused(self) -> None:
        with self.assertRaises(OSError):
            os.close(open_settled(self.root))

    def test_a_device_is_refused_and_its_descriptor_closed(self) -> None:
        with (
            mock.patch.object(os, "close", wraps=os.close) as close,
            self.assertRaises(OSError) as got,
        ):
            open_settled(Path(os.devnull))
        self.assertIn("not a regular file", str(got.exception))
        close.assert_called_once()

    @unittest.skipIf(NO_SYMLINKS, NEEDS_SYMLINKS)
    def test_a_link_is_refused_not_followed(self) -> None:
        link = self.root / "link.dmp"
        link.symlink_to(self.path)
        with self.assertRaises(OSError):
            os.close(open_settled(link))

    def test_a_file_that_is_a_reparse_point_is_refused(self) -> None:
        # What Windows says of a link opened as itself, so it is checked on every host.
        linked = types.SimpleNamespace(st_mode=stat.S_IFREG, st_file_attributes=0x400)
        with (
            mock.patch.object(os, "fstat", return_value=linked),
            self.assertRaises(OSError) as got,
        ):
            open_settled(self.path)
        self.assertIn("link", str(got.exception))

    @unittest.skipIf(sys.platform != "win32", WINDOWS_SHARING)
    def test_a_file_held_open_for_writing_is_still_open_until_it_closes(self) -> None:
        with self.path.open("r+b"), self.assertRaises(StillOpen) as got:
            open_settled(self.path)
        self.assertEqual(str(self.path), got.exception.filename)
        self.assert_opens()

    @unittest.skipIf(sys.platform != "win32", WINDOWS_SHARING)
    def test_nothing_can_open_it_for_writing_while_it_is_read(self) -> None:
        descriptor = open_settled(self.path)
        self.addCleanup(os.close, descriptor)
        with self.assertRaises(PermissionError):
            self.path.open("r+b")

    @unittest.skipIf(sys.platform != "win32", WINDOWS_SHARING)
    def test_a_file_only_being_read_opens(self) -> None:
        with self.path.open("rb"):
            self.assert_opens()

    def test_it_can_be_deleted_while_it_is_read_and_still_reads_in_full(self) -> None:
        descriptor = open_settled(self.path)
        self.addCleanup(os.close, descriptor)
        self.path.unlink()
        self.assertEqual(AWKWARD, os.read(descriptor, 100))

    @unittest.skipIf(sys.platform != "win32", "a Windows handle is what would leak")
    def test_a_handle_that_gets_no_descriptor_is_closed(self) -> None:
        if sys.platform == "win32":  # what mypy narrows on
            import msvcrt

            full = OSError(24, "Too many open files")
            with (
                mock.patch.object(msvcrt, "open_osfhandle", side_effect=full),
                self.assertRaises(OSError),
            ):
                ck_open_windows.open_settled(self.path)
        with self.path.open("r+b"):  # refused were the handle still held
            pass


if __name__ == "__main__":
    unittest.main()

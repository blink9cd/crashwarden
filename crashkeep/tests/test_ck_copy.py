"""Tests for ck_copy: one report into the archive, verified, never overwriting."""

from __future__ import annotations

import os
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import ck_copy
from _ck_fixtures import crash_ips, write_file

# 2021-03-04 05:06:07 local time, far from any month boundary in every time zone.
MTIME = time.mktime((2021, 3, 4, 5, 6, 7, 0, 0, -1))
#: Creating a symlink on Windows needs a privilege a test cannot assume.
_NO_SYMLINKS = sys.platform == "win32"


class ArchiveOneTest(unittest.TestCase):
    """archive_one against temporary source and archive folders."""

    def setUp(self) -> None:
        """Lay out a temporary source folder and a not-yet-created archive."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.src = root / "src"
        self.archive = root / "archive"
        self.month = self.archive / "2021-03"

    def test_a_new_report_is_copied_into_its_month_private_and_with_its_mtime(
        self,
    ) -> None:
        source = write_file(self.src, "a.ips", crash_ips(), mtime=MTIME)
        result = ck_copy.archive_one(source, self.archive)
        copy = self.month / "a.ips"
        self.assertEqual(result.outcome, ck_copy.COPIED)
        self.assertEqual(result.detail, str(copy))
        self.assertEqual(copy.read_bytes(), source.read_bytes())
        self.assertEqual(stat.S_IMODE(copy.stat().st_mode), 0o600)
        self.assertEqual(int(copy.stat().st_mtime), int(MTIME))

    def test_the_archive_and_month_folders_it_creates_are_private(self) -> None:
        source = write_file(self.src, "a.ips", crash_ips(), mtime=MTIME)
        ck_copy.archive_one(source, self.archive)
        self.assertEqual(stat.S_IMODE(self.archive.stat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.month.stat().st_mode), 0o700)

    def test_an_existing_archive_folder_keeps_its_own_mode(self) -> None:
        self.archive.mkdir(mode=0o755)
        self.archive.chmod(0o755)
        source = write_file(self.src, "a.ips", crash_ips(), mtime=MTIME)
        ck_copy.archive_one(source, self.archive)
        self.assertEqual(stat.S_IMODE(self.archive.stat().st_mode), 0o755)
        self.assertEqual(stat.S_IMODE(self.month.stat().st_mode), 0o700)

    def test_an_identical_copy_already_there_is_left_alone(self) -> None:
        source = write_file(self.src, "a.ips", crash_ips(), mtime=MTIME)
        ck_copy.archive_one(source, self.archive)
        result = ck_copy.archive_one(source, self.archive)
        self.assertEqual(result.outcome, ck_copy.PRESENT)
        self.assertEqual(sorted(p.name for p in self.month.iterdir()), ["a.ips"])

    def test_a_different_report_of_the_same_name_gets_a_suffix_and_nothing_is_overwritten(
        self,
    ) -> None:
        first = write_file(self.src, "a.ips", crash_ips("one"), mtime=MTIME)
        ck_copy.archive_one(first, self.archive)
        second = write_file(self.src, "a.ips", crash_ips("two"), mtime=MTIME)
        result = ck_copy.archive_one(second, self.archive)
        self.assertEqual(result.outcome, ck_copy.COPIED)
        self.assertEqual((self.month / "a.ips").read_bytes(), crash_ips("one"))
        self.assertEqual((self.month / "a.1.ips").read_bytes(), crash_ips("two"))

    def test_a_folder_at_the_name_is_passed_over_for_a_suffix(self) -> None:
        (self.month / "a.ips").mkdir(parents=True)
        source = write_file(self.src, "a.ips", crash_ips(), mtime=MTIME)
        result = ck_copy.archive_one(source, self.archive)
        self.assertEqual(result.outcome, ck_copy.COPIED)
        self.assertEqual((self.month / "a.1.ips").read_bytes(), crash_ips())

    @unittest.skipIf(_NO_SYMLINKS, "symlinks need a privilege on Windows")
    def test_a_dangling_link_at_the_name_is_passed_over_for_a_suffix(self) -> None:
        """A link to nothing is not a free name: the copy takes a suffix, the link stays."""
        self.month.mkdir(parents=True)
        link = self.month / "a.ips"
        link.symlink_to(self.month / "nowhere")
        source = write_file(self.src, "a.ips", crash_ips(), mtime=MTIME)
        result = ck_copy.archive_one(source, self.archive)
        self.assertEqual(result.outcome, ck_copy.COPIED)
        self.assertEqual((self.month / "a.1.ips").read_bytes(), crash_ips())
        self.assertTrue(link.is_symlink())
        self.assertEqual(link.readlink(), self.month / "nowhere")

    @unittest.skipIf(_NO_SYMLINKS, "symlinks need a privilege on Windows")
    def test_a_live_link_to_the_same_content_reads_as_already_kept(self) -> None:
        """A link to an identical file keeps its behavior: present, nothing written."""
        self.month.mkdir(parents=True)
        real = write_file(self.month, "real", crash_ips())
        (self.month / "a.ips").symlink_to(real)
        source = write_file(self.src, "a.ips", crash_ips(), mtime=MTIME)
        result = ck_copy.archive_one(source, self.archive)
        self.assertEqual(result.outcome, ck_copy.PRESENT)
        self.assertTrue((self.month / "a.ips").is_symlink())
        self.assertFalse((self.month / "a.1.ips").exists())

    def test_a_name_without_an_extension_gets_a_trailing_suffix(self) -> None:
        self.assertEqual(list(ck_copy.candidate_names("a"))[:2], ["a", "a.1"])

    def test_a_leading_dot_name_gets_a_trailing_suffix(self) -> None:
        self.assertEqual(list(ck_copy.candidate_names(".a"))[:2], [".a", ".a.1"])

    def test_a_copy_that_reads_back_different_is_removed_and_failed(self) -> None:
        source = write_file(self.src, "a.ips", crash_ips(), mtime=MTIME)
        result = ck_copy.archive_one(
            source, self.archive, read_back=lambda _p: "not-the-digest"
        )
        self.assertEqual(result.outcome, ck_copy.FAILED)
        self.assertFalse((self.month / "a.ips").exists())
        self.assertEqual(source.read_bytes(), crash_ips())

    def test_a_vanished_source_is_pruned_not_failed(self) -> None:
        # macOS prunes old reports on its own schedule; one listed and then gone is no
        # failure of ours, and nothing is written for it.
        result = ck_copy.archive_one(self.src / "gone.ips", self.archive)
        self.assertEqual(result.outcome, ck_copy.PRUNED)
        self.assertFalse(self.archive.exists())

    def test_a_source_vanishing_after_its_read_is_still_kept_whole(self) -> None:
        # The copy is written from the bytes already read, through a staging file renamed
        # into place, so a source pruned mid-copy leaves no partial or stray file.
        source = write_file(self.src, "a.ips", crash_ips(), mtime=MTIME)
        real = ck_copy.atomic_write.read_bytes_nofollow

        def read_then_prune(path: Path, *, max_bytes: int) -> object:
            read = real(path, max_bytes=max_bytes)
            path.unlink()
            return read

        with mock.patch.object(
            ck_copy.atomic_write, "read_bytes_nofollow", side_effect=read_then_prune
        ):
            result = ck_copy.archive_one(source, self.archive)
        self.assertEqual(result.outcome, ck_copy.COPIED)
        self.assertEqual([p.name for p in self.month.iterdir()], ["a.ips"])
        self.assertEqual((self.month / "a.ips").read_bytes(), crash_ips())

    def test_a_copy_vanishing_from_the_archive_is_a_failure_not_a_prune(self) -> None:
        # Only the source going missing is a prune; a missing copy of ours is a failure.
        source = write_file(self.src, "a.ips", crash_ips(), mtime=MTIME)

        def gone(path: Path) -> str:
            raise FileNotFoundError(2, "No such file or directory", str(path))

        result = ck_copy.archive_one(source, self.archive, read_back=gone)
        self.assertEqual(result.outcome, ck_copy.FAILED)
        self.assertIn("FileNotFoundError", result.detail)

    def test_an_oversized_source_is_refused(self) -> None:
        source = write_file(self.src, "a.ips", b"x", mtime=MTIME)
        saved = ck_copy.MAX_REPORT_BYTES
        ck_copy.MAX_REPORT_BYTES = 0
        self.addCleanup(setattr, ck_copy, "MAX_REPORT_BYTES", saved)
        result = ck_copy.archive_one(source, self.archive)
        self.assertEqual(result.outcome, ck_copy.FAILED)
        self.assertFalse(self.archive.exists())

    @unittest.skipIf(_NO_SYMLINKS, "symlinks need a privilege on Windows")
    def test_a_link_swapped_in_after_listing_is_not_followed(self) -> None:
        # Listing leaves links out; one put at the name after that must still be refused,
        # or a link to /dev/zero is an endless read and one to any file copies it.
        real = write_file(self.src, "elsewhere.txt", crash_ips(), mtime=MTIME)
        (self.src / "a.ips").symlink_to(real)
        result = ck_copy.archive_one(self.src / "a.ips", self.archive)
        self.assertEqual(result.outcome, ck_copy.FAILED)
        self.assertIn("ReadRefused", result.detail)
        self.assertFalse(self.archive.exists())

    def test_a_pipe_swapped_in_after_listing_is_refused_at_once(self) -> None:
        # Skipped in the body, not by decorator, so mypy narrows past the platform test.
        if sys.platform == "win32":
            self.skipTest("Windows has no named pipes in the file system")
        self.src.mkdir()
        os.mkfifo(self.src / "a.ips")
        result = ck_copy.archive_one(self.src / "a.ips", self.archive)
        self.assertEqual(result.outcome, ck_copy.FAILED)
        self.assertIn("ReadRefused", result.detail)

    def test_running_out_of_suffixes_fails_the_item(self) -> None:
        saved = ck_copy.MAX_SAME_NAME
        ck_copy.MAX_SAME_NAME = 2
        self.addCleanup(setattr, ck_copy, "MAX_SAME_NAME", saved)
        for proc in ("one", "two"):
            report = write_file(self.src, "a.ips", crash_ips(proc), mtime=MTIME)
            ck_copy.archive_one(report, self.archive)
        third = write_file(self.src, "a.ips", crash_ips("three"), mtime=MTIME)
        result = ck_copy.archive_one(third, self.archive)
        self.assertEqual(result.outcome, ck_copy.FAILED)
        self.assertEqual(
            sorted(p.name for p in self.month.iterdir()), ["a.1.ips", "a.ips"]
        )

    def test_a_modification_time_no_calendar_holds_fails_the_item(self) -> None:
        # A volume other than APFS can carry a time past year 9999 (OverflowError) or one
        # that is not a number (ValueError); either fails this item, never the run.
        source = write_file(self.src, "a.ips", crash_ips(), mtime=MTIME)
        read = ck_copy.atomic_write.read_bytes_nofollow(source, max_bytes=1 << 20)
        for mtime, error in ((1e20, "OverflowError"), (float("nan"), "ValueError")):
            with self.subTest(error=error):
                fields = list(read.status)
                fields[stat.ST_MTIME] = mtime
                odd = read._replace(status=os.stat_result(fields))
                got = ck_copy.keep_read(source, self.archive, odd)
                self.assertEqual(ck_copy.FAILED, got.outcome)
                self.assertTrue(got.detail.startswith(f"{error}: "), got.detail)

    def test_file_digest_is_the_sha256_of_the_bytes(self) -> None:
        source = write_file(self.src, "a.ips", b"abc")
        self.assertEqual(
            ck_copy.file_digest(source),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
        )


if __name__ == "__main__":
    unittest.main()

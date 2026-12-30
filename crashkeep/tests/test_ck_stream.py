"""Tests for ck_stream: one settled dump of any size into the archive, in pieces.

The limits are reached with small files and answered-for free space, never real big ones.
"""

from __future__ import annotations

import os
import stat
import tempfile
import time
import types
import unittest
from collections.abc import Callable, Iterator
from io import FileIO
from pathlib import Path
from unittest import mock

import ck_copy
import ck_open_windows
import ck_stream
from _ck_fixtures import NEEDS_SYMLINKS, NO_SYMLINKS, assert_mode, write_file
from _ck_windows_case import scan_spy
from ck_inbox import WAITING

# 2021-03-04 05:06:07 local time, far from any month boundary in every time zone.
MTIME = time.mktime((2021, 3, 4, 5, 6, 7, 0, 0, -1))
#: An hour later, so a file dated `MTIME` has settled.
NOW = MTIME + 3600
DUMP = b"MDMP an invented dump, longer than a piece is patched to be"
GB = 1024**3


def plenty(_folder: Path) -> int:
    """Free space no copy here could use up."""
    return 100 * GB


class StreamCase(unittest.TestCase):
    """A source folder holding one invented dump, and an archive not made yet."""

    def setUp(self) -> None:
        """Lay both out in a temporary folder."""
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.src = self.root / "src"
        self.archive = self.root / "archive"
        self.month = self.archive / "2021-03"
        self.source = write_file(self.src, "a.exe.1.dmp", DUMP, mtime=MTIME)

    def stream(
        self,
        source: Path | None = None,
        *,
        max_bytes: int = 1000,
        free: Callable[[Path], int] = plenty,
        now: float = NOW,
        open_settled: Callable[[Path], int] = ck_open_windows.open_settled,
    ) -> ck_copy.ItemResult:
        """archive_stream on `source`, the case's own dump when None."""
        return ck_stream.archive_stream(
            source or self.source,
            self.archive,
            max_bytes=max_bytes,
            free=free,
            now=now,
            open_settled=open_settled,
            is_browser_dump=lambda _: False,
        )

    def names(self) -> list[str]:
        """Every file in the archive, staging files included."""
        return sorted(p.name for p in self.archive.rglob("*") if p.is_file())


class CopyTest(StreamCase):
    """What a copy is, and when one is not made."""

    def test_a_dump_is_copied_whole_with_its_time_and_leaves_no_staging_file(
        self,
    ) -> None:
        with mock.patch.object(ck_stream, "PIECE_BYTES", 7):
            result = self.stream()
        copy = self.month / "a.exe.1.dmp"
        self.assertEqual(
            (ck_copy.COPIED, str(copy), copy),
            (result.outcome, result.detail, result.target),
        )
        self.assertEqual(DUMP, copy.read_bytes())
        self.assertEqual(self.source.stat().st_mtime_ns, copy.stat().st_mtime_ns)
        self.assertEqual([copy.name], self.names())
        assert_mode(self, copy, 0o600)
        assert_mode(self, self.month, 0o700)

    def test_no_read_asks_for_more_than_a_piece(self) -> None:
        real = ck_stream._pieces
        asked: list[int] = []

        def spy(handle: FileIO, size: int) -> Iterator[bytes]:
            for piece in real(handle, size):
                asked.append(len(piece))
                yield piece

        with (
            mock.patch.object(ck_stream, "PIECE_BYTES", 10),
            mock.patch.object(ck_stream, "_pieces", spy),
        ):
            self.stream()
        self.assertEqual((10, len(DUMP)), (max(asked), sum(asked)))

    def test_a_dump_deleted_while_it_is_copied_is_still_kept_whole(self) -> None:
        real = ck_stream._pieces

        def delete_after_one(handle: FileIO, size: int) -> Iterator[bytes]:
            for piece in real(handle, size):
                yield piece
                self.source.unlink(missing_ok=True)

        with (
            mock.patch.object(ck_stream, "PIECE_BYTES", 7),
            mock.patch.object(ck_stream, "_pieces", delete_after_one),
        ):
            result = self.stream()
        self.assertEqual(ck_copy.COPIED, result.outcome, result)
        copy = self.month / self.source.name
        self.assertEqual((DUMP, MTIME), (copy.read_bytes(), copy.stat().st_mtime))
        self.assertFalse(self.source.exists())

    def test_the_suffix_is_kept_in_the_case_the_archive_s_readers_match(self) -> None:
        source = write_file(self.src, "TOOL.DMP", DUMP, mtime=MTIME)
        self.assertEqual(ck_copy.COPIED, self.stream(source).outcome)
        self.assertEqual(["TOOL.dmp"], self.names())
        never = mock.Mock(side_effect=AssertionError)
        again = self.stream(source, open_settled=never)
        self.assertEqual(
            (ck_copy.PRESENT, self.month / "TOOL.dmp"), (again.outcome, again.target)
        )

    def test_an_empty_dump_is_kept(self) -> None:
        source = write_file(self.src, "empty.dmp", b"", mtime=MTIME)
        self.assertEqual(ck_copy.COPIED, self.stream(source).outcome)

    def test_a_different_dump_of_the_same_name_gets_a_suffix(self) -> None:
        self.stream()
        # The same size, so only the content tells them apart; then another size.
        for data, name in (
            (DUMP[::-1], "a.exe.1.1.dmp"),
            (DUMP + b"more", "a.exe.1.2.dmp"),
        ):
            write_file(self.src, self.source.name, data, mtime=MTIME + 5)
            result = self.stream()
            self.assertEqual(ck_copy.COPIED, result.outcome)
            self.assertEqual(data, (self.month / name).read_bytes())
        self.assertEqual(DUMP, (self.month / "a.exe.1.dmp").read_bytes())

    def test_a_folder_at_the_name_is_passed_over_for_a_suffix(self) -> None:
        (self.month / self.source.name).mkdir(parents=True)
        self.assertEqual(ck_copy.COPIED, self.stream().outcome)
        self.assertEqual(["a.exe.1.1.dmp"], self.names())

    def test_running_out_of_suffixes_fails_the_item(self) -> None:
        with mock.patch.object(ck_copy, "MAX_SAME_NAME", 1):
            self.stream()
            write_file(self.src, self.source.name, b"MDMP other", mtime=MTIME + 5)
            result = self.stream()
        self.assertEqual(ck_copy.FAILED, result.outcome)
        self.assertIn("already named", result.detail)
        self.assertEqual(["a.exe.1.dmp"], self.names())


class AlreadyKeptTest(StreamCase):
    """A dump seen again each hour is recognized, without reading it where that can be."""

    def test_a_second_run_opens_neither_copy(self) -> None:
        self.stream()
        opened = AssertionError("a file was opened")
        with (
            mock.patch("io.open", side_effect=opened),
            mock.patch("builtins.open", side_effect=opened),
            mock.patch.object(os, "open", side_effect=opened),
        ):
            result = self.stream(open_settled=mock.Mock(side_effect=opened))
        self.assertEqual(
            (ck_copy.PRESENT, self.month / self.source.name),
            (result.outcome, result.target),
        )

    def test_a_copy_kept_under_a_suffix_is_recognized_unopened_too(self) -> None:
        write_file(self.month, self.source.name, b"MDMP another", mtime=MTIME)
        self.stream()
        result = self.stream(open_settled=mock.Mock(side_effect=AssertionError))
        self.assertEqual(self.month / "a.exe.1.1.dmp", result.target)

    def test_the_same_content_with_another_time_is_told_by_its_digest(self) -> None:
        self.stream()
        os.utime(self.source, (MTIME + 5, MTIME + 5))
        with mock.patch.object(
            ck_copy, "file_digest", wraps=ck_copy.file_digest
        ) as digest:
            result = self.stream()
        self.assertEqual(ck_copy.PRESENT, result.outcome)
        digest.assert_called_once_with(self.month / self.source.name)
        self.assertEqual([self.source.name], self.names())

    def test_a_kept_file_of_another_size_is_not_read(self) -> None:
        write_file(self.month, self.source.name, b"MDMP short", mtime=MTIME)
        with mock.patch.object(
            ck_copy, "file_digest", wraps=ck_copy.file_digest
        ) as digest:
            self.assertEqual(ck_copy.COPIED, self.stream().outcome)
        read = [call.args[0].suffix for call in digest.call_args_list]
        self.assertEqual([".partial"], read)  # only the new copy, read back

    def test_a_kept_dump_needs_no_free_space(self) -> None:
        self.stream()
        os.utime(self.source, (MTIME + 5, MTIME + 5))
        self.assertEqual(ck_copy.PRESENT, self.stream(free=lambda _: 0).outcome)

    def test_a_link_at_the_target_name_is_not_followed_or_hashed(self) -> None:
        decoy = write_file(self.month, self.source.name, DUMP, mtime=MTIME + 5)
        real_lstat = Path.lstat

        def fake_lstat(path: Path) -> object:
            info = real_lstat(path)
            if path == decoy:
                return types.SimpleNamespace(
                    st_mode=stat.S_IFLNK | 0o777,
                    st_size=info.st_size,
                    st_mtime_ns=info.st_mtime_ns,
                    st_file_attributes=0,
                )
            return info

        with (
            mock.patch.object(Path, "lstat", fake_lstat),
            mock.patch.object(
                ck_copy, "file_digest", wraps=ck_copy.file_digest
            ) as digest,
        ):
            result = self.stream()
        self.assertEqual(ck_copy.COPIED, result.outcome)
        self.assertEqual(self.month / "a.exe.1.1.dmp", result.target)
        hashed = [call.args[0] for call in digest.call_args_list]
        self.assertNotIn(decoy, hashed)


class WaitingTest(StreamCase):
    """A dump that may still be growing waits, and is never a failure."""

    def test_a_dump_changed_in_the_last_minute_waits_unopened(self) -> None:
        for age, outcome in ((0, WAITING), (30, WAITING), (60, WAITING)):
            with self.subTest(age=age):
                never = mock.Mock(side_effect=AssertionError)
                result = self.stream(now=MTIME + age, open_settled=never)
                self.assertEqual(outcome, result.outcome)
        self.assertFalse(self.archive.exists())

    def test_a_dump_older_than_a_minute_or_dated_ahead_does_not_wait(self) -> None:
        for age in (61, -1, -86400):
            with self.subTest(age=age):
                source = write_file(self.src, f"{age}.dmp", DUMP, mtime=MTIME)
                self.assertEqual(
                    ck_copy.COPIED, self.stream(source, now=MTIME + age).outcome
                )

    def test_a_dump_a_program_still_has_open_waits(self) -> None:
        held = ck_open_windows.StillOpen(13, "in use")
        result = self.stream(open_settled=mock.Mock(side_effect=held))
        self.assertEqual(WAITING, result.outcome)
        self.assertFalse(self.archive.exists())

    def test_a_dump_changed_just_before_it_was_opened_waits(self) -> None:
        def touch_then_open(path: Path) -> int:
            os.utime(path, (NOW - 1, NOW - 1))
            return ck_open_windows.open_settled(path)

        self.assertEqual(WAITING, self.stream(open_settled=touch_then_open).outcome)
        self.assertFalse(self.archive.exists())


class RefusedTest(StreamCase):
    """The bounds, and a failure that leaves nothing of its own behind."""

    def assert_failed(self, result: ck_copy.ItemResult, why: str) -> None:
        """`result` failed for `why`, and nothing is in the archive."""
        self.assertEqual(ck_copy.FAILED, result.outcome, result)
        self.assertIn(why, result.detail)
        self.assertEqual([], self.names())

    def assert_no_excerpt(self, result: ck_copy.ItemResult) -> None:
        """`result` is of a dump over the cap that is none, and nothing is archived."""
        self.assertEqual(ck_stream.NO_EXCERPT, result.outcome, result)
        self.assertEqual([], self.names())

    def test_a_dump_over_the_cap_is_not_copied_and_one_at_it_is(self) -> None:
        self.assert_no_excerpt(self.stream(max_bytes=len(DUMP) - 1))
        self.assertEqual(ck_copy.COPIED, self.stream(max_bytes=len(DUMP)).outcome)

    def test_a_dump_grown_past_the_cap_before_its_open_is_not_copied(self) -> None:
        def grow_then_open(path: Path) -> int:
            write_file(self.src, path.name, DUMP * 2, mtime=MTIME)
            return ck_open_windows.open_settled(path)

        result = self.stream(max_bytes=len(DUMP), open_settled=grow_then_open)
        self.assert_no_excerpt(result)

    def test_a_dump_whose_size_changes_while_it_is_read_is_refused(self) -> None:
        real = os.fstat
        for change in (-1, 1):

            def misstated(descriptor: int, change: int = change) -> object:
                info = real(descriptor)
                return types.SimpleNamespace(
                    st_mode=info.st_mode,
                    st_size=info.st_size + change,
                    st_mtime=info.st_mtime,
                    st_mtime_ns=info.st_mtime_ns,
                    st_atime_ns=info.st_atime_ns,
                )

            with (
                self.subTest(change=change),
                mock.patch.object(os, "fstat", misstated),
            ):
                self.assert_failed(self.stream(), "changed size")

    def test_a_copy_that_reads_back_different_is_removed(self) -> None:
        with mock.patch.object(ck_copy, "file_digest", return_value="other"):
            result = self.stream()
        self.assert_failed(result, "read back different")
        self.assertEqual(DUMP, self.source.read_bytes())

    def test_a_failed_write_or_rename_removes_the_staging_file(self) -> None:
        for name in ("fsync", "utime", "rename"):
            broken = mock.patch.object(os, name, side_effect=OSError(28, "No space"))
            with self.subTest(step=name), broken:
                self.assert_failed(self.stream(), "OSError: No space")

    def test_a_staging_file_that_stays_does_not_hide_the_failure_behind_it(
        self,
    ) -> None:
        stays = mock.patch.object(
            Path, "unlink", side_effect=PermissionError(13, "Access is denied")
        )
        for broken, why in (
            (mock.patch.object(os, "fsync", side_effect=OSError(28, "Full")), "Full"),
            (
                mock.patch.object(ck_copy, "file_digest", return_value="other"),
                "read back different",
            ),
        ):
            with self.subTest(why=why):
                with broken, stays:
                    result = self.stream()
                self.assertEqual(ck_copy.FAILED, result.outcome)
                left = self.names()
                self.assertEqual(1, len(left), left)
                self.assertRegex(result.detail, f"^OSError: .*{why}.*; ")
                self.assertIn(f"2021-03/{left[0]} was left behind", result.detail)
                self.assertIn("Access is denied", result.detail)
                (self.month / left[0]).unlink()

    def test_a_dump_not_found_but_still_in_its_folder_fails(self) -> None:
        # What Windows says of a path it finds too long.
        lost = FileNotFoundError(2, "The system cannot find the path specified")
        with mock.patch.object(Path, "lstat", side_effect=lost), scan_spy() as seen:
            result = self.stream()
        self.assert_failed(result, "still in its folder")
        self.assertIn(f"{len(str(self.source))} characters", result.detail)
        # Its own folder is one the run lists already; no other is looked in.
        self.assertEqual([self.src], seen)

    def test_a_dump_not_found_in_a_folder_that_cannot_be_listed_fails(self) -> None:
        denied = PermissionError(13, "Access is denied")
        with mock.patch.object(os, "scandir", side_effect=denied):
            result = self.stream(self.src / "gone.dmp")
        self.assert_failed(result, "PermissionError: Access is denied")

    def test_a_dump_gone_with_its_folder_is_pruned(self) -> None:
        source = self.root / "gone" / "a.dmp"
        self.assertEqual(ck_copy.PRUNED, self.stream(source).outcome)

    def test_a_dump_gone_before_it_is_looked_at_or_opened_is_pruned(self) -> None:
        self.assertEqual(ck_copy.PRUNED, self.stream(self.src / "gone.dmp").outcome)
        gone = mock.Mock(side_effect=FileNotFoundError(2, "gone"))
        self.assertEqual(ck_copy.PRUNED, self.stream(open_settled=gone).outcome)
        self.assertFalse(self.archive.exists())

    def test_a_dump_that_cannot_be_looked_at_or_opened_fails(self) -> None:
        denied = PermissionError(13, "Access is denied")
        with mock.patch.object(Path, "lstat", side_effect=denied):
            looked = self.stream()
        opened = self.stream(open_settled=mock.Mock(side_effect=denied))
        for result in (looked, opened):
            self.assert_failed(result, "PermissionError: Access is denied")

    def test_a_folder_put_at_the_name_is_refused(self) -> None:
        (self.src / "b.dmp").mkdir()
        self.assert_failed(self.stream(self.src / "b.dmp"), "not a regular file")

    @unittest.skipIf(NO_SYMLINKS, NEEDS_SYMLINKS)
    def test_a_link_put_at_the_name_is_refused(self) -> None:
        (self.src / "b.dmp").symlink_to(self.source)
        self.assert_failed(self.stream(self.src / "b.dmp"), "not a regular file")

    def test_a_time_no_calendar_holds_fails_the_item(self) -> None:
        for error in (OverflowError("too far"), ValueError("no year")):
            with (
                self.subTest(error=error),
                mock.patch.object(time, "localtime", side_effect=error),
            ):
                self.assert_failed(self.stream(), type(error).__name__)

    def test_an_archive_that_cannot_be_made_fails_the_item(self) -> None:
        self.archive.write_bytes(b"not a folder")
        self.assertEqual(ck_copy.FAILED, self.stream().outcome)
        self.assertEqual(b"not a folder", self.archive.read_bytes())


class FreeSpaceTest(StreamCase):
    """A copy that would leave under 10 GB free is not made."""

    def test_the_last_copy_leaves_exactly_the_reserve(self) -> None:
        enough = 10 * GB + len(DUMP)
        short = self.stream(free=lambda _: enough - 1)
        self.assertEqual(ck_stream.FULL, short.outcome)
        self.assertIn("10.0 GB is free", short.detail)
        self.assertEqual([], self.names())
        self.assertEqual(ck_copy.COPIED, self.stream(free=lambda _: enough).outcome)

    def test_the_archive_s_own_drive_is_asked(self) -> None:
        asked: list[Path] = []

        def free(folder: Path) -> int:
            asked.append(folder)
            return plenty(folder)

        self.stream(free=free)
        self.assertEqual([self.month], asked)

    def test_the_real_answer_is_a_drive_s_free_bytes(self) -> None:
        self.assertGreater(ck_stream.free_bytes(self.root), 0)


if __name__ == "__main__":
    unittest.main()

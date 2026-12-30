"""Tests for ck_run on Windows' behalf: its opens, its size limits, and its free-space stop."""

from __future__ import annotations

import dataclasses
import struct
import sys
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

import ck_copy
import ck_open_windows
import ck_run
import ck_state
import ck_stream
from _ck_cli_case import NOW
from _ck_fixtures import NEEDS_SYMLINKS, NO_SYMLINKS, write_file
from _ck_windows_case import WindowsCase
from ck_config import Config

DUMP = b"MDMP an invented dump"
#: An hour before the run, so a dump has settled.
SETTLED = (NOW - timedelta(hours=1)).timestamp()
GB = 1024**3


def simulated_dump() -> bytes:
    """A Windows minidump of Crashpad's, taken with no crash, which no run keeps."""
    header = struct.pack("<4sIIIIIQ", b"MDMP", 0xA793, 2, 32, 0, 0, 0)
    entries = struct.pack("<IIIIII", 7, 56, 56, 6, 168, 112)
    system = bytes(20) + struct.pack("<I", 2) + bytes(32)
    return (
        header + entries + system + struct.pack("<III", 1, 0, 0x0517A7ED) + bytes(156)
    )


class WindowsRunTest(WindowsCase):
    """archive_all with Windows' config, over the fake profile's own dump folder."""

    def setUp(self) -> None:
        """The account's dump folder and its lab folder, as the two sources."""
        super().setUp()
        self.dumps = self.make("Local/CrashDumps")
        self.lab = self.make("Local/CrashDumps/lab")
        self.config = Config(
            self.home / "archive",
            (self.dumps, self.lab),
            5000,
            dumps_only=True,
            lab_folder=self.lab,
            link_bases=(self.home,),
        )

    def plant(self, name: str, data: bytes = DUMP, folder: Path | None = None) -> Path:
        """A settled dump called `name`, in the account's own folder unless told."""
        return write_file(folder or self.dumps, name, data, mtime=SETTLED)

    def run_all(self) -> ck_state.RunRecord:
        """One run at the fixed time."""
        return ck_run.archive_all(self.config, now=lambda: NOW)

    def counts(self) -> tuple[int, int, int, int, int]:
        """One run's new, kept, skipped, waiting and failed counts."""
        got = self.run_all()
        return (got.copied, got.present, got.skipped, got.waiting, got.failed)

    def test_a_second_run_opens_no_dump(self) -> None:
        self.plant("a.dmp")
        self.plant("b.dmp", folder=self.lab)
        self.assertEqual((2, 0, 0, 0, 0), self.counts())
        never = mock.Mock(side_effect=AssertionError)
        with (
            mock.patch.object(ck_open_windows, "open_settled", never),
            mock.patch.object(ck_copy, "file_digest", never),
        ):
            self.assertEqual((0, 2, 0, 0, 0), self.counts())

    def test_a_fresh_or_open_dump_waits_and_the_run_is_healthy(self) -> None:
        write_file(self.dumps, "fresh.dmp", DUMP, mtime=NOW.timestamp() - 5)
        held = self.plant("held.dmp")
        real = ck_open_windows.open_settled

        def busy(path: Path) -> int:
            if path == held:
                raise ck_open_windows.StillOpen(13, "in use", str(path))
            return real(path)

        self.plant("a.dmp")
        with mock.patch.object(ck_open_windows, "open_settled", busy):
            self.assertEqual((1, 0, 0, 2, 0), self.counts())

    @unittest.skipIf(sys.platform != "win32", "only Windows refuses such an open")
    def test_a_dump_held_open_for_writing_waits_then_is_kept(self) -> None:
        with self.plant("a.dmp").open("r+b"):
            self.assertEqual((0, 0, 0, 1, 0), self.counts())
        self.assertEqual((1, 0, 0, 0, 0), self.counts())

    def test_a_fresh_file_that_is_no_dump_is_skipped_not_waiting(self) -> None:
        write_file(self.dumps, "a.extra", b"notes", mtime=NOW.timestamp())
        self.assertEqual((0, 0, 1, 0, 0), self.counts())

    def test_a_simulated_dump_is_skipped(self) -> None:
        path = self.plant("a.dmp", simulated_dump())
        with mock.patch.object(
            ck_open_windows, "open_settled", wraps=ck_open_windows.open_settled
        ) as opened:
            self.assertEqual((0, 0, 1, 0, 0), self.counts())
        # Its first bytes were read through the open that refuses a link and a writer.
        opened.assert_called_once_with(path)
        self.assertFalse(self.config.archive.exists())

    def test_only_the_lab_folder_has_the_larger_cap(self) -> None:
        small = 64 * 1024**2
        for folder, limit in (
            (self.dumps, small),
            (self.lab, 4 * GB),
            (self.dumps / "LAB", 4 * GB),
            (self.home / "lab", small),
            (self.lab / "x", small),
            (self.local / "Vendor" / "CrashDumps" / "lab", small),
        ):
            with self.subTest(folder=folder):
                got = ck_run._dump_limit(folder / "a.dmp", self.lab)
                self.assertEqual(limit, got)
        self.assertEqual(small, ck_run._dump_limit(self.lab / "a.dmp", None))
        with (
            mock.patch.object(ck_copy, "MAX_REPORT_BYTES", 5),
            mock.patch.object(ck_stream, "MAX_LAB_BYTES", len(DUMP)),
        ):
            self.plant("small.dmp")
            self.plant("full.dmp", folder=self.lab)
            record = self.run_all()
        # No excerpt can be made of a dump holding no crash, so the one over is skipped.
        self.assertEqual(
            (1, 1, 1, 0),
            (record.copied, record.skipped, record.no_excerpt, record.failed),
        )
        self.assertTrue((self.config.archive / f"{NOW:%Y-%m}" / "full.dmp").exists())

    def test_a_drive_near_full_is_one_line_and_stops_the_copying(self) -> None:
        self.plant("kept.dmp")
        self.run_all()
        for name in ("a.dmp", "b.dmp", "z.dmp"):
            self.plant(name)
        # Room again after the first refusal: the run has stopped, and copies no more.
        free = mock.Mock(side_effect=[8 * GB, 100 * GB, 100 * GB])
        with mock.patch.object(ck_stream, "free_bytes", free):
            record = self.run_all()
        self.assertEqual(
            (0, 1, 2, 1),
            (record.copied, record.present, record.waiting, record.failed),
        )
        self.assertEqual(1, len(record.failures))
        self.assertIn("8.0 GB is free", record.failures[0])
        self.assertIsNone(record.archive_deleted)  # not every dump was looked at

    def test_the_free_space_line_is_kept_ahead_of_every_other_failure(self) -> None:
        real = ck_open_windows.open_settled

        def refuse_all_but_z(path: Path) -> int:
            if path.name != "z.dmp":
                raise PermissionError(13, "Access is denied")
            return real(path)

        for number in range(ck_state.MAX_FAILURES_KEPT + 5):
            self.plant(f"{number:02}.dmp")
        self.plant("z.dmp")
        with (
            mock.patch.object(ck_open_windows, "open_settled", refuse_all_but_z),
            mock.patch.object(ck_stream, "free_bytes", return_value=8 * GB),
        ):
            record = self.run_all()
        self.assertEqual(ck_state.MAX_FAILURES_KEPT + 6, record.failed)
        self.assertEqual(ck_state.MAX_FAILURES_KEPT, len(record.failures))
        # It leads its own line too, so a long path cannot get it clipped off.
        self.assertTrue(record.failures[0].startswith("only 8.0 GB is free"))
        self.assertIn("z.dmp", record.failures[0])

    def test_the_suffix_is_matched_in_any_case(self) -> None:
        self.plant("TOOL.DMP")
        self.plant("SIM.Dmp", simulated_dump())
        record = self.run_all()
        self.assertEqual(
            (1, 1, 0), (record.copied, record.skipped, record.failed), record
        )
        again = self.run_all()
        self.assertEqual((0, 1, 1), (again.copied, again.present, again.skipped))
        # Counted and followed like any other archived dump, by either run.
        for run in (record, again):
            self.assertEqual((1, 0), (run.archive_total, run.archive_deleted))

    def test_macos_matches_dmp_suffix_in_any_case(self) -> None:
        self.plant("TOOL.DMP")
        for discovered, expected in (
            ((), (1, 0, 0, 0, 0)),
            ((self.dumps,), (0, 1, 0, 0, 0)),
        ):
            self.config = dataclasses.replace(
                self.config, dumps_only=False, discovered=discovered
            )
            with self.subTest(discovered=discovered):
                self.assertEqual(expected, self.counts())

    def test_a_dump_gone_or_refused_at_its_open_is_pruned_or_failed(self) -> None:
        self.plant("a.dmp")
        for error, pruned, failed in (
            (FileNotFoundError(2, "gone"), 1, 0),
            (PermissionError(13, "Access is denied"), 0, 1),
        ):
            refuse = mock.Mock(side_effect=error)
            with (
                self.subTest(error=error),
                mock.patch.object(ck_open_windows, "open_settled", refuse),
            ):
                record = self.run_all()
                self.assertEqual((pruned, failed), (record.pruned, record.failed))

    @unittest.skipIf(NO_SYMLINKS, NEEDS_SYMLINKS)
    def test_a_link_swapped_in_after_the_look_is_not_followed(self) -> None:
        secret = write_file(self.tmp / "secret", "s.dmp", DUMP, mtime=SETTLED)
        path = self.plant("a.dmp")
        real = ck_stream.without_opening

        def look_then_swap(source: Path, archive: Path, **kwargs: float) -> object:
            result = real(source, archive, **kwargs)  # type: ignore[arg-type]  # as given
            path.unlink()
            path.symlink_to(secret)
            return result

        with mock.patch.object(ck_stream, "without_opening", look_then_swap):
            record = self.run_all()
        self.assertEqual((0, 1), (record.copied, record.failed))

    def test_macos_keeps_its_own_copy_path(self) -> None:
        self.plant("a.dmp")
        self.config = dataclasses.replace(self.config, dumps_only=False)
        never = mock.Mock(side_effect=AssertionError)
        with (
            mock.patch.object(ck_stream, "archive_stream", never),
            mock.patch.object(ck_open_windows, "open_settled", never),
        ):
            self.assertEqual((1, 0, 0, 0, 0), self.counts())

    def test_the_wait_is_measured_for_each_dump_not_from_the_run_s_start(self) -> None:
        # A run copying gigabytes outlasts a dump's minute.
        for name in ("a.dmp", "b.dmp"):
            write_file(self.dumps, name, DUMP, mtime=NOW.timestamp())
        clock = iter((NOW, NOW + timedelta(minutes=5), NOW + timedelta(minutes=5)))
        record = ck_run.archive_all(self.config, now=lambda: next(clock))
        self.assertEqual((1, 1), (record.waiting, record.copied))

    def test_live_kernel_reports_walks_subdirectories_up_to_depth_two(self) -> None:
        live = self.windows / "LiveKernelReports"
        write_file(live, "top.dmp", b"PAGEDU64 top", mtime=SETTLED)
        write_file(
            live / "WATCHDOG", "WATCHDOG-20260101.dmp", b"PAGEDU64 wd", mtime=SETTLED
        )
        write_file(
            live / "WATCHDOG" / "Sub", "depth2.dmp", b"PAGEDU64 d2", mtime=SETTLED
        )
        write_file(
            live / "WATCHDOG" / "Sub" / "TooDeep",
            "depth3.dmp",
            b"PAGEDU64 d3",
            mtime=SETTLED,
        )
        self.config = dataclasses.replace(
            self.config, sources=(live,), link_bases=(self.windows,)
        )
        record = self.run_all()
        self.assertEqual((3, 0, 0), (record.copied, record.skipped, record.failed))
        month = self.config.archive / f"{NOW:%Y-%m}"
        self.assertEqual(
            ["WATCHDOG-20260101.dmp", "depth2.dmp", "top.dmp"],
            sorted(p.name for p in month.iterdir()),
        )

    def test_live_kernel_reports_skips_linked_subdirectories(self) -> None:
        live = self.windows / "LiveKernelReports"
        real_sub = live / "WATCHDOG"
        linked_sub = live / "Linked"
        write_file(real_sub, "ok.dmp", b"PAGEDU64 ok", mtime=SETTLED)
        write_file(linked_sub, "secret.dmp", b"PAGEDU64 secret", mtime=SETTLED)
        self.config = dataclasses.replace(
            self.config, sources=(live,), link_bases=(self.windows,)
        )
        with mock.patch.object(
            ck_run.ck_windows, "is_link", side_effect=lambda p: p == linked_sub
        ):
            record = self.run_all()
        self.assertEqual((1, 0, 0), (record.copied, record.skipped, record.failed))
        month = self.config.archive / f"{NOW:%Y-%m}"
        self.assertEqual(["ok.dmp"], [p.name for p in month.iterdir()])

    def test_oversized_pagedu64_dump_is_skipped_as_no_excerpt(self) -> None:
        live = self.windows / "LiveKernelReports"
        big = b"PAGEDU64" + bytes(120)
        small = b"PAGEDU64" + bytes(16)
        write_file(live / "WATCHDOG", "huge.dmp", big, mtime=SETTLED)
        write_file(live / "WHEA", "small.dmp", small, mtime=SETTLED)
        self.config = dataclasses.replace(
            self.config, sources=(live,), link_bases=(self.windows,)
        )
        with mock.patch.object(ck_copy, "MAX_REPORT_BYTES", 64):
            record = self.run_all()
        self.assertEqual(
            (1, 1, 1, 0),
            (record.copied, record.skipped, record.no_excerpt, record.failed),
        )
        month = self.config.archive / f"{NOW:%Y-%m}"
        self.assertEqual(["small.dmp"], [p.name for p in month.iterdir()])


if __name__ == "__main__":
    unittest.main()

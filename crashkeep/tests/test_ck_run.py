"""Tests for ck_run: one run over the sources, and the lock."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import ck_run
import ck_state
import run_lock
from _ck_fixtures import (
    NEEDS_SYMLINKS,
    NO_SYMLINKS,
    allow_macos_lock,
    assert_mode,
    crash_ips,
    deny,
    plant_unreadable,
    write_file,
)
from ck_config import Config

NOW = datetime(2021, 3, 4, 5, 6, 7, tzinfo=timezone.utc)
ROOT_READS_ANYTHING = "root reads any file, so a mode of 0 denies nothing"
#: Checked off Windows only, where `os.geteuid` exists; mypy narrows on the platform test.
_IS_ROOT = sys.platform != "win32" and os.geteuid() == 0


class RunTest(unittest.TestCase):
    """run_once and list_sources against temporary sources, archive and state."""

    def setUp(self) -> None:
        """Lay out a temporary source, a missing source, an archive and a state folder."""
        allow_macos_lock(self)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root / "src"
        self.state = self.root / "state"
        self.config = Config(
            self.root / "archive", (self.src, self.root / "missing"), 500
        )

    def run_once(self) -> ck_state.RunRecord | None:
        """One run over this test's config, at the fixed time NOW."""
        return ck_run.run_once(
            self.config, self.state, now=lambda: NOW, platform="darwin"
        )

    def test_keeps_crashes_and_hangs_and_skips_the_rest(self) -> None:
        write_file(self.src, "a.ips", crash_ips())
        write_file(self.src, "b.hang", b"hang")
        write_file(self.src, "JetsamEvent.ips", crash_ips(bug_type="298"))
        write_file(self.src, "x.diag", b"{}")
        record = self.run_once()
        assert record is not None
        self.assertEqual(
            (record.copied, record.present, record.skipped, record.failed),
            (2, 0, 2, 0),
        )
        self.assertEqual(record.unreadable, ())  # a missing source is silently empty
        self.assertEqual(record.finished, "2021-03-04T05:06:07+00:00")
        self.assertEqual(ck_state.read_last_run(self.state).record, record)

    def test_a_minidump_is_kept_by_name_beside_a_crash(self) -> None:
        # Mid-month at noon, so the month folder is March in every time zone.
        march = datetime(2021, 3, 15, 12, tzinfo=timezone.utc).timestamp()
        write_file(self.src, "a.dmp", b"invented minidump", mtime=march)
        write_file(self.src, "b.ips", crash_ips())
        write_file(self.src, "c.txt", b"notes")
        record = self.run_once()
        assert record is not None
        self.assertEqual((record.copied, record.skipped, record.failed), (2, 1, 0))
        kept = self.config.archive / "2021-03" / "a.dmp"
        self.assertEqual(kept.read_bytes(), b"invented minidump")
        assert_mode(self, kept, 0o600)

    @unittest.skipIf(_IS_ROOT, ROOT_READS_ANYTHING)
    def test_a_discovered_source_keeps_only_minidumps(self) -> None:
        found = self.root / "found"
        self.config = Config(
            self.root / "archive",
            (self.src, found),
            500,
            discovered=(found,),
        )
        # Firefox's `.extra` sidecar can hold URLs: from a discovered folder it is never kept.
        for folder, dump, extra, crash in (
            (found, "a.dmp", "a.extra", "b.ips"),
            (self.src, "c.dmp", "c.extra", "d.ips"),
        ):
            write_file(folder, dump, b"invented minidump")
            write_file(folder, extra, b"invented sidecar")
            write_file(folder, crash, crash_ips())
        write_file(found, "e.hang", b"hang")
        write_file(found, "UPPER.DMP", b"invented uppercase minidump")
        # Unreadable: a skip, not a failure, proves it is skipped without being opened.
        unread = found / "b.ips"
        deny(self, unread)
        record = self.run_once()
        assert record is not None
        self.assertEqual((record.copied, record.skipped, record.failed), (4, 4, 0))
        kept = sorted(path.name for path in self.config.archive.rglob("*.*"))
        self.assertEqual(kept, ["UPPER.DMP", "a.dmp", "c.dmp", "d.ips"])

    def test_a_report_deleted_from_its_source_stays_in_the_archive(self) -> None:
        # The motivating case: macOS pruned the report after crashkeep had kept it.
        source = write_file(self.src, "a.ips", crash_ips())
        self.run_once()
        kept = next(self.config.archive.rglob("a.ips"))
        before = kept.read_bytes()
        source.unlink()
        record = self.run_once()
        assert record is not None
        self.assertEqual(kept.read_bytes(), before)
        self.assertEqual(record.copied + record.present, 0)

    def test_a_second_run_finds_everything_present(self) -> None:
        write_file(self.src, "a.ips", crash_ips())
        self.run_once()
        record = self.run_once()
        assert record is not None
        self.assertEqual((record.copied, record.present), (0, 1))

    @unittest.skipIf(_IS_ROOT, ROOT_READS_ANYTHING)
    def test_an_unreadable_source_is_recorded_not_fatal(self) -> None:
        self.src.mkdir()
        deny(self, self.src)
        record = self.run_once()
        assert record is not None
        self.assertEqual(len(record.unreadable), 1)
        self.assertIn(str(self.src), record.unreadable[0])

    @unittest.skipIf(_IS_ROOT, ROOT_READS_ANYTHING)
    def test_a_listable_but_unsearchable_source_fails_its_items_not_the_run(
        self,
    ) -> None:
        # Read without execute: the names list, but nothing inside can be stat'ed or opened.
        report = write_file(self.src, "a.ips", crash_ips())
        if os.name == "posix":
            os.chmod(self.src, 0o400)
            self.addCleanup(os.chmod, self.src, 0o700)
        else:
            deny(self, report)
        record = self.run_once()
        assert record is not None
        self.assertEqual(record.unreadable, ())
        self.assertEqual(record.failed, 1)
        self.assertIn("a.ips", record.failures[0])

    @unittest.skipIf(_IS_ROOT, ROOT_READS_ANYTHING)
    def test_a_file_that_cannot_be_read_fails_that_item(self) -> None:
        path = write_file(self.src, "a.ips", crash_ips())
        deny(self, path)
        record = self.run_once()
        assert record is not None
        self.assertEqual(record.failed, 1)
        # str(OSError) already names the file; the line names it once.
        self.assertEqual(record.failures[0].count("a.ips"), 1)

    @unittest.skipIf(_IS_ROOT, ROOT_READS_ANYTHING)
    def test_a_file_skipped_by_name_is_never_opened(self) -> None:
        # A root-only telemetry file must not fail every run: its name alone decides.
        path = write_file(self.src, "x.diag", b"{}")
        deny(self, path)
        record = self.run_once()
        assert record is not None
        self.assertEqual((record.skipped, record.failed), (1, 0))

    def test_a_copy_that_fails_is_counted_and_described(self) -> None:
        write_file(self.src, "a.ips", crash_ips())
        self.config.archive.write_bytes(b"a file where the archive folder should be")
        record = self.run_once()
        assert record is not None
        self.assertEqual((record.copied, record.failed), (0, 1))
        self.assertIn("a.ips", record.failures[0])

    def test_failure_lines_are_capped_but_the_count_stays_exact(self) -> None:
        write_file(self.src, "a.ips", crash_ips())
        write_file(self.src, "b.ips", crash_ips())
        self.config.archive.write_bytes(b"not a folder")
        with mock.patch.object(ck_state, "MAX_FAILURES_KEPT", 1):
            record = self.run_once()
        assert record is not None
        self.assertEqual(record.failed, 2)
        self.assertEqual(len(record.failures), 1)

    def test_a_failure_line_spells_out_control_characters_in_a_name(self) -> None:
        # A name holding an escape or a line break would act on the terminal, or forge a
        # line, when the failure is printed and when status reads it back.
        name = "a\x1b[2J\nb.ips"
        if os.name == "posix":
            write_file(self.src, name, crash_ips())
        else:
            plant_unreadable(self, self.src / name)
        self.config.archive.parent.mkdir(parents=True, exist_ok=True)
        self.config.archive.write_bytes(b"not a folder")
        record = self.run_once()
        assert record is not None
        self.assertEqual(record.failed, 1)
        (line,) = record.failures
        self.assertNotIn("\x1b", line)
        self.assertNotIn("\n", line)
        self.assertIn("a\\x1b[2J\\x0ab.ips: ", line)
        self.assertEqual(ck_state.read_last_run(self.state).record, record)

    def test_an_unreadable_source_line_spells_out_control_characters(self) -> None:
        source = self.root / "not-a-folder\x1b[2J"
        # Windows refuses the name itself, so the listing fails there without the file.
        if os.name == "posix":
            source.write_bytes(b"")
        listing = ck_run.list_sources((source,))
        (line,) = listing.unreadable
        self.assertNotIn("\x1b", line)
        self.assertIn("not-a-folder\\x1b[2J: ", line)

    def test_the_classifier_sees_at_most_its_prefix(self) -> None:
        big = crash_ips() + b" " * (ck_run.PREFIX_BYTES * 2)
        write_file(self.src, "a.ips", big)
        seen: list[int] = []
        real = ck_run.classify

        def spy(name: str, prefix: bytes) -> object:
            seen.append(len(prefix))
            return real(name, prefix)

        with mock.patch.object(ck_run, "classify", spy):
            self.run_once()
        self.assertEqual(seen, [ck_run.PREFIX_BYTES])

    def test_a_held_lock_makes_the_run_step_aside(self) -> None:
        lock = run_lock.acquire(self.state / ck_state.LOCK_NAME, private=True)
        assert lock is not None
        self.addCleanup(lock.release)
        self.assertIsNone(self.run_once())
        self.assertIsNone(ck_state.read_last_run(self.state).record)

    @unittest.skipUnless(hasattr(os, "O_NOFOLLOW"), "needs O_NOFOLLOW")
    def test_a_link_swapped_in_before_the_prefix_read_is_not_followed(self) -> None:
        real = write_file(self.root / "outside", "real.ips", crash_ips())
        self.src.mkdir()
        (self.src / "a.ips").symlink_to(real)
        with self.assertRaises(OSError):
            ck_run._verdict(self.src / "a.ips")

    def test_a_pipe_swapped_in_before_the_prefix_read_is_refused_at_once(
        self,
    ) -> None:
        # A blocking open of a pipe with no writer would wait forever. Skipped in the
        # body, not by decorator, so mypy narrows past the platform test.
        if sys.platform == "win32":
            self.skipTest("Windows has no named pipes in the file system")
        self.src.mkdir()
        os.mkfifo(self.src / "a.ips")
        with self.assertRaises(OSError) as caught:
            ck_run._verdict(self.src / "a.ips")
        self.assertIn("not a regular file", str(caught.exception))

    def test_the_prefix_read_refuses_a_device(self) -> None:
        # The null device is on every host, so this proves the check where pipes cannot.
        with self.assertRaises(OSError) as caught:
            ck_run._read_prefix(Path(os.devnull))
        self.assertIn("not a regular file", str(caught.exception))

    def listing_then_prune(self, *names: str) -> mock._patch[mock.MagicMock]:
        """Patch the listing to delete `names` from the source just after listing them.

        This is the race macOS runs: it prunes old reports on its own schedule, so a file
        listed at the start of a run can be gone by the time it is read.
        """
        real = ck_run.list_sources

        def list_then_delete(sources: tuple[Path, ...]) -> ck_run.Listing:
            listing = real(sources)
            for name in names:
                (self.src / name).unlink()
            return listing

        return mock.patch.object(ck_run, "list_sources", side_effect=list_then_delete)

    def assert_pruned_not_failed(self, record: ck_state.RunRecord | None) -> None:
        """`record` counts one pruned file, and no failure line or failed count."""
        assert record is not None
        self.assertEqual((record.pruned, record.failed, record.failures), (1, 0, ()))
        self.assertEqual(ck_state.read_last_run(self.state).record, record)

    def test_a_file_pruned_before_its_prefix_read_is_pruned_not_failed(self) -> None:
        # The live case: two JetsamEvent .ips files listed, then pruned by macOS.
        write_file(self.src, "JetsamEvent-1.ips", crash_ips(bug_type="298"))
        with self.listing_then_prune("JetsamEvent-1.ips"):
            record = self.run_once()
        self.assert_pruned_not_failed(record)

    def test_a_file_pruned_before_its_copy_is_pruned_not_failed(self) -> None:
        # A .hang is decided by its name, so the copy's read is the first to find it gone.
        write_file(self.src, "a.hang", b"hang")
        with self.listing_then_prune("a.hang"):
            record = self.run_once()
        self.assert_pruned_not_failed(record)
        self.assertFalse(self.config.archive.exists())

    def test_a_crash_pruned_between_its_prefix_read_and_its_copy_is_pruned(
        self,
    ) -> None:
        source = write_file(self.src, "a.ips", crash_ips())
        real = ck_run._read_prefix

        def read_then_prune(path: Path) -> bytes:
            prefix = real(path)
            source.unlink()
            return prefix

        with mock.patch.object(ck_run, "_read_prefix", side_effect=read_then_prune):
            record = self.run_once()
        self.assert_pruned_not_failed(record)

    def test_another_read_error_is_still_a_failure_not_a_prune(self) -> None:
        write_file(self.src, "a.ips", crash_ips())
        refused = PermissionError(13, "Permission denied")
        with mock.patch.object(ck_run, "_read_prefix", side_effect=refused):
            record = self.run_once()
        assert record is not None
        self.assertEqual((record.pruned, record.failed), (0, 1))

    @unittest.skipIf(NO_SYMLINKS, NEEDS_SYMLINKS)
    def test_symlinks_and_folders_in_a_source_are_ignored(self) -> None:
        write_file(self.src, "a.ips", crash_ips())
        (self.src / "sub").mkdir()
        (self.src / "link.ips").symlink_to(self.src / "a.ips")
        listing = ck_run.list_sources((self.src,))
        self.assertEqual([p.name for p in listing.files], ["a.ips"])

    def test_the_discovered_and_unlisted_names_go_into_the_record_unchanged(
        self,
    ) -> None:
        config = replace(
            self.config,
            discovered_names=("App/Crashpad/completed",),
            unlisted_names=("Locked App",),
        )
        record = ck_run.archive_all(config, now=lambda: NOW)
        self.assertEqual(
            (("App/Crashpad/completed",), ("Locked App",)),
            (record.discovered, record.unlisted),
        )

    def test_the_names_kept_are_capped(self) -> None:
        many = tuple(f"A{n}/Crashpad/completed" for n in range(250))
        config = replace(self.config, discovered_names=many, unlisted_names=many)
        record = ck_run.archive_all(config, now=lambda: NOW)
        cap = ck_state.MAX_DISCOVERY_KEPT
        self.assertEqual((many[:cap], many[:cap]), (record.discovered, record.unlisted))


if __name__ == "__main__":
    unittest.main()

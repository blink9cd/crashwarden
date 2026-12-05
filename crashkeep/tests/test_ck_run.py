"""Tests for ck_run: one run over the sources, and the lock."""

from __future__ import annotations

import io
import os
import stat
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import ck_presence
import ck_run
import ck_state
import run_lock
from _ck_fixtures import crash_ips, write_file
from ck_config import Config

NOW = datetime(2021, 3, 4, 5, 6, 7, tzinfo=timezone.utc)
ROOT_READS_ANYTHING = "root reads any file, so a mode of 0 denies nothing"
#: Checked off Windows only, where `os.geteuid` exists; mypy narrows on the platform test.
_IS_ROOT = sys.platform != "win32" and os.geteuid() == 0


class RunTest(unittest.TestCase):
    """run_once and list_sources against temporary sources, archive and state."""

    def setUp(self) -> None:
        """Lay out a temporary source, a missing source, an archive and a state folder."""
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
        return ck_run.run_once(self.config, self.state, now=lambda: NOW)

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
        self.assertEqual(stat.S_IMODE(kept.stat().st_mode), 0o600)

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
        # Unreadable: a skip, not a failure, proves it is skipped without being opened.
        unread = found / "b.ips"
        unread.chmod(0)
        self.addCleanup(unread.chmod, 0o600)
        record = self.run_once()
        assert record is not None
        self.assertEqual((record.copied, record.skipped, record.failed), (3, 4, 0))
        kept = sorted(path.name for path in self.config.archive.rglob("*.*"))
        self.assertEqual(kept, ["a.dmp", "c.dmp", "d.ips"])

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
        os.chmod(self.src, 0)
        self.addCleanup(os.chmod, self.src, 0o700)
        record = self.run_once()
        assert record is not None
        self.assertEqual(len(record.unreadable), 1)
        self.assertIn(str(self.src), record.unreadable[0])

    @unittest.skipIf(_IS_ROOT, ROOT_READS_ANYTHING)
    def test_a_listable_but_unsearchable_source_fails_its_items_not_the_run(
        self,
    ) -> None:
        # Read without execute: the names list, but nothing inside can be stat'ed or opened.
        write_file(self.src, "a.ips", crash_ips())
        os.chmod(self.src, 0o400)
        self.addCleanup(os.chmod, self.src, 0o700)
        record = self.run_once()
        assert record is not None
        self.assertEqual(record.unreadable, ())
        self.assertEqual(record.failed, 1)
        self.assertIn("a.ips", record.failures[0])

    @unittest.skipIf(_IS_ROOT, ROOT_READS_ANYTHING)
    def test_a_file_that_cannot_be_read_fails_that_item(self) -> None:
        path = write_file(self.src, "a.ips", crash_ips())
        os.chmod(path, 0)
        self.addCleanup(os.chmod, path, 0o600)
        record = self.run_once()
        assert record is not None
        self.assertEqual(record.failed, 1)
        # str(OSError) already names the file; the line names it once.
        self.assertEqual(record.failures[0].count("a.ips"), 1)

    @unittest.skipIf(_IS_ROOT, ROOT_READS_ANYTHING)
    def test_a_file_skipped_by_name_is_never_opened(self) -> None:
        # A root-only telemetry file must not fail every run: its name alone decides.
        path = write_file(self.src, "x.diag", b"{}")
        os.chmod(path, 0)
        self.addCleanup(os.chmod, path, 0o600)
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
        write_file(self.src, "a\x1b[2J\nb.ips", crash_ips())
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
        source = write_file(self.root, "not-a-folder\x1b[2J", b"")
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

    @unittest.skipIf(sys.platform == "win32", "symlinks need a privilege on Windows")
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


class PresenceTrackingTest(unittest.TestCase):
    """Presence snapshot and archive pruning counts written during runs."""

    def setUp(self) -> None:
        """Temporary active source, Retired source, archive, and state folder."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.active_src = self.root / "DiagnosticReports"
        self.retired_src = self.root / "DiagnosticReports" / "Retired"
        self.archive = self.root / "archive"
        self.state = self.root / "state"
        self.config = Config(self.archive, (self.active_src, self.retired_src), 500)

    def _run(
        self, config: Config | None = None, *, err: io.StringIO | None = None
    ) -> ck_state.RunRecord:
        record = ck_run.run_once(
            config or self.config, self.state, now=lambda: NOW, err=err
        )
        assert record is not None
        return record

    def _presence(self) -> ck_presence.PresenceSnapshot:
        raw = (self.state / ck_presence.PRESENCE_NAME).read_bytes()
        parsed = ck_presence.parse_presence(raw)
        assert parsed is not None
        return parsed

    def test_classifies_active_retired_and_deleted_and_writes_presence(self) -> None:
        write_file(self.active_src, "active.ips", crash_ips("Active"))
        write_file(self.retired_src, "retired.ips", crash_ips("Retired"))
        doomed = write_file(self.active_src, "doomed.ips", crash_ips("Doomed"))
        first = self._run()
        self.assertEqual(
            (first.archive_total, first.archive_retired, first.archive_deleted),
            (3, 1, 0),
        )
        doomed.unlink()
        second = self._run()
        self.assertEqual(
            (second.archive_total, second.archive_retired, second.archive_deleted),
            (3, 1, 1),
        )
        snap = self._presence()
        self.assertTrue(snap.complete)
        self.assertEqual(snap.archive, str(self.archive.resolve()))
        self.assertEqual(len(snap.active), 1)
        self.assertTrue(snap.active[0].endswith("/active.ips"))
        self.assertEqual(len(snap.retired), 1)
        self.assertTrue(snap.retired[0].endswith("/retired.ips"))

    def test_active_wins_when_same_report_is_in_active_and_retired(self) -> None:
        payload = crash_ips("Both")
        write_file(self.active_src, "same.ips", payload)
        write_file(self.retired_src, "same.ips", payload)
        record = self._run()
        self.assertEqual(
            (record.archive_total, record.archive_retired, record.archive_deleted),
            (1, 0, 0),
        )
        snap = self._presence()
        self.assertEqual(len(snap.active), 1)
        self.assertEqual(snap.retired, ())

    def test_suffixed_duplicate_tracked_independently_by_target(self) -> None:
        src_file = write_file(self.active_src, "foo.ips", crash_ips("First"))
        self._run()
        src_file.write_bytes(crash_ips("Second"))
        record = self._run()
        self.assertEqual(
            (record.archive_total, record.archive_retired, record.archive_deleted),
            (2, 0, 1),
        )
        snap = self._presence()
        self.assertEqual(len(snap.active), 1)
        self.assertTrue(snap.active[0].endswith("/foo.1.ips"))

    def test_inbox_reports_are_excluded_from_archive_counts_and_presence(self) -> None:
        inbox = self.root / "inbox"
        write_file(self.active_src, "a.ips", crash_ips())
        body = (
            b"==1==ERROR: AddressSanitizer: heap-use-after-free\n"
            b"SUMMARY: AddressSanitizer: heap-use-after-free\n"
        )
        write_file(inbox, "app.1.asan", body)
        cfg = replace(self.config, inbox=inbox)
        record = self._run(cfg)
        self.assertEqual(
            (record.archive_total, record.archive_retired, record.archive_deleted),
            (1, 0, 0),
        )
        snap = self._presence()
        self.assertEqual(len(snap.active), 1)
        self.assertTrue(snap.active[0].endswith("/a.ips"))

    @unittest.skipIf(_IS_ROOT, ROOT_READS_ANYTHING)
    def test_unreadable_source_sets_incomplete_and_deleted_none(self) -> None:
        write_file(self.retired_src, "r.ips", crash_ips("Retired"))
        self._run()
        locked = self.root / "locked"
        locked.mkdir()
        os.chmod(locked, 0)
        self.addCleanup(os.chmod, locked, 0o700)
        cfg = replace(self.config, sources=(self.active_src, self.retired_src, locked))
        record = self._run(cfg)
        self.assertEqual(
            (record.archive_total, record.archive_retired, record.archive_deleted),
            (1, 1, None),
        )
        self.assertFalse(self._presence().complete)

    def test_source_read_failure_sets_incomplete_and_deleted_none(self) -> None:
        write_file(self.active_src, "a.ips", crash_ips())
        self._run()
        with mock.patch.object(
            ck_run, "_read_prefix", side_effect=PermissionError(13, "denied")
        ):
            record = self._run()
        self.assertEqual(
            (record.archive_total, record.archive_retired, record.archive_deleted),
            (1, 0, None),
        )
        self.assertFalse(self._presence().complete)

    def test_inbox_failure_alone_does_not_mark_presence_incomplete(self) -> None:
        inbox = self.root / "inbox"
        write_file(self.active_src, "a.ips", crash_ips())
        cfg = replace(self.config, inbox=inbox)
        self._run(cfg)
        # An unreadable inbox (a regular file where a folder is expected) fails inbox only.
        inbox.write_bytes(b"not a directory")
        record = self._run(cfg)
        self.assertEqual(
            (record.archive_total, record.archive_retired, record.archive_deleted),
            (1, 0, 0),
        )
        self.assertTrue(self._presence().complete)

    def test_oversized_presence_warns_to_err_and_still_writes_last_run(self) -> None:
        write_file(self.active_src, "a.ips", crash_ips())
        self._run()
        err = io.StringIO()
        with mock.patch.object(ck_presence, "MAX_PRESENCE_BYTES", 10):
            record = self._run(err=err)
        self.assertEqual(ck_state.read_last_run(self.state).record, record)
        self.assertFalse((self.state / ck_presence.PRESENCE_NAME).exists())
        self.assertIn("presence.json", err.getvalue())
        stderr = io.StringIO()
        with (
            mock.patch.object(ck_presence, "MAX_PRESENCE_BYTES", 10),
            mock.patch.object(sys, "stderr", stderr),
        ):
            self._run(err=None)
        self.assertIn("presence.json", stderr.getvalue())


if __name__ == "__main__":
    unittest.main()

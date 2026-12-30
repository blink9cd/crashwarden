"""Tests for what a run writes about presence: the snapshot and the archive's counts."""

from __future__ import annotations

import io
import os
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
from _ck_fixtures import allow_macos_lock, crash_ips, deny, write_file
from ck_config import Config

NOW = datetime(2021, 3, 4, 5, 6, 7, tzinfo=timezone.utc)
ROOT_READS_ANYTHING = "root reads any file, so a mode of 0 denies nothing"
#: Checked off Windows only, where `os.geteuid` exists; mypy narrows on the platform test.
_IS_ROOT = sys.platform != "win32" and os.geteuid() == 0


class PresenceTrackingTest(unittest.TestCase):
    """Presence snapshot and archive pruning counts written during runs."""

    def setUp(self) -> None:
        """Temporary active source, Retired source, archive, and state folder."""
        allow_macos_lock(self)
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
            config or self.config,
            self.state,
            now=lambda: NOW,
            platform="darwin",
            err=err,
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
        deny(self, locked)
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

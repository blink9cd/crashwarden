"""Tests for ck_presence: presence snapshot serialization, parsing, scanning, and persistence."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

import _ck_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import ck_presence
from _ck_fixtures import NEEDS_SYMLINKS, NO_SYMLINKS, assert_mode, at
from ck_presence import PresenceSnapshot

SAMPLE = PresenceSnapshot(
    finished="2026-12-04T22:00:00-05:00",
    archive=at("/tmp/archive"),
    complete=True,
    active=("2026-12/App-2026-12-04.ips", "2026-12/Crash.dmp"),
    retired=("2026-11/OldApp-2026-11-10.ips",),
)


def _temp_folder(case: unittest.TestCase) -> Path:
    """A temporary folder removed when `case` finishes."""
    tmp = tempfile.TemporaryDirectory()
    case.addCleanup(tmp.cleanup)
    return Path(tmp.name)


class SourceReportNameTest(unittest.TestCase):
    """is_source_report_name matches only watched source report extensions."""

    def test_matches_ips_hang_panic_and_dmp_only(self) -> None:
        for name in (
            "App.ips",
            "Spin.hang",
            "Kernel.panic",
            "Crash.dmp",
            "Crash.DMP",
            "App.IPS",
            "nested.1.ips",
        ):
            with self.subTest(name=name):
                self.assertTrue(ck_presence.is_source_report_name(name))
        for name in (
            "report.sanitizer",
            "report.json",
            "report.claim.json",
            "telemetry.diag",
            "notes.txt",
            "",
        ):
            with self.subTest(name=name):
                self.assertFalse(ck_presence.is_source_report_name(name))


class ArchivedSourceReportsTest(unittest.TestCase):
    """archived_source_reports walks the archive without following symlinks."""

    def setUp(self) -> None:
        """Create a temporary archive with source reports, inbox files, and subfolders."""
        self.root = _temp_folder(self)
        self.archive = self.root / "archive"
        (self.archive / "2026-12").mkdir(parents=True)
        (self.archive / "2026-12" / "a.ips").write_bytes(b"ips")
        (self.archive / "2026-12" / "b.hang").write_bytes(b"hang")
        (self.archive / "2026-12" / "c.dmp").write_bytes(b"dmp")
        (self.archive / "2026-12" / "e.panic").write_bytes(b"panic")
        (self.archive / "2026-12" / "d.sanitizer").write_bytes(b"san")
        (self.archive / "2026-12" / "d.json").write_bytes(b"{}")
        (self.archive / "2026-12" / "d.claim.json").write_bytes(b"{}")

    def test_collects_only_source_reports_as_relative_posix_paths(self) -> None:
        self.assertEqual(
            ck_presence.archived_source_reports(self.archive),
            {"2026-12/a.ips", "2026-12/b.hang", "2026-12/c.dmp", "2026-12/e.panic"},
        )

    def test_missing_archive_returns_empty_set(self) -> None:
        self.assertEqual(
            ck_presence.archived_source_reports(self.root / "missing"), set()
        )

    @unittest.skipIf(NO_SYMLINKS, NEEDS_SYMLINKS)
    def test_ignores_symlinks_to_files_and_folders(self) -> None:
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "x.ips").write_bytes(b"outside")
        (self.archive / "2026-12" / "link.ips").symlink_to(outside / "x.ips")
        (self.archive / "linked-dir").symlink_to(outside, target_is_directory=True)
        self.assertEqual(
            ck_presence.archived_source_reports(self.archive),
            {"2026-12/a.ips", "2026-12/b.hang", "2026-12/c.dmp", "2026-12/e.panic"},
        )

    def test_ignores_vanishing_file_during_walk(self) -> None:
        real_lstat = os.lstat

        def lstat_vanish(path: Path) -> os.stat_result:
            if Path(path).name == "b.hang":
                raise FileNotFoundError(path)
            return real_lstat(path)

        with mock.patch.object(os, "lstat", side_effect=lstat_vanish):
            found = ck_presence.archived_source_reports(self.archive)
        self.assertEqual(found, {"2026-12/a.ips", "2026-12/c.dmp", "2026-12/e.panic"})


class ParsePresenceTest(unittest.TestCase):
    """presence_bytes and parse_presence round-trip and reject malformed inputs."""

    def test_round_trip_preserves_snapshot_and_sorts_paths(self) -> None:
        unsorted = PresenceSnapshot(
            finished=SAMPLE.finished,
            archive=SAMPLE.archive,
            complete=False,
            active=("2026-12/z.ips", "2026-12/a.ips"),
            retired=("2026-11/b.ips", "2026-11/a.ips"),
        )
        raw = ck_presence.presence_bytes(unsorted)
        obj = json.loads(raw)
        self.assertEqual(obj["format"], ck_presence.PRESENCE_FORMAT)
        self.assertEqual(obj["active"], ["2026-12/a.ips", "2026-12/z.ips"])
        self.assertEqual(obj["retired"], ["2026-11/a.ips", "2026-11/b.ips"])
        parsed = ck_presence.parse_presence(raw)
        self.assertEqual(
            parsed,
            PresenceSnapshot(
                finished=SAMPLE.finished,
                archive=SAMPLE.archive,
                complete=False,
                active=("2026-12/a.ips", "2026-12/z.ips"),
                retired=("2026-11/a.ips", "2026-11/b.ips"),
            ),
        )

    def _mutated(self, **overrides: object) -> bytes:
        obj = json.loads(ck_presence.presence_bytes(SAMPLE))
        obj.update(overrides)
        return json.dumps(obj).encode()

    def test_rejects_malformed_or_invalid_payloads(self) -> None:
        bad_payloads: list[bytes] = [
            b"not json",
            b"\xff\xfe",
            b"[]",
            b"[" * 100_000 + b"]" * 100_000,
            b"{" + b" " * ck_presence.MAX_PRESENCE_BYTES + b"}",
            self._mutated(format=2),
            self._mutated(format=True),
            self._mutated(format=1.0),
            self._mutated(format="1"),
            self._mutated(finished=123),
            self._mutated(finished=""),
            self._mutated(finished="2026-12-04\x1b"),
            self._mutated(archive=123),
            self._mutated(archive=""),
            self._mutated(archive="relative/archive"),
            self._mutated(archive=at("/bad\x1b/path")),
            ck_presence.presence_bytes(SAMPLE).decode("utf-8").encode("utf-16"),
            self._mutated(complete="yes"),
            self._mutated(complete=1),
            self._mutated(active="2026-12/a.ips"),
            self._mutated(active=[123]),
            self._mutated(retired="2026-11/a.ips"),
            self._mutated(retired=[None]),
            self._mutated(active=["/abs/a.ips"]),
            self._mutated(active=["../escape.ips"]),
            self._mutated(active=["2026-12/./a.ips"]),
            self._mutated(active=["2026-12//a.ips"]),
            self._mutated(active=[""]),
            self._mutated(active=["2026-12/a\x1b.ips"]),
            self._mutated(retired=["2026-11/a\x00.ips"]),
            self._mutated(
                active=["2026-12/same.ips"],
                retired=["2026-12/same.ips"],
            ),
        ]
        for data in bad_payloads:
            with self.subTest(data=data[:60]):
                self.assertIsNone(ck_presence.parse_presence(data))

    @given(st.binary())
    def test_fuzz_parse_presence(self, data: bytes) -> None:
        """Arbitrary bytes never crash parse_presence."""
        parsed = ck_presence.parse_presence(data)
        self.assertTrue(parsed is None or isinstance(parsed, PresenceSnapshot))


class WritePresenceTest(unittest.TestCase):
    """write_presence persists atomically at 0600 and removes stale files when oversized."""

    def test_writes_privately_and_parses_back(self) -> None:
        state = _temp_folder(self) / "state"
        ck_presence.write_presence(state, SAMPLE)
        target = state / ck_presence.PRESENCE_NAME
        assert_mode(self, state, 0o700)
        assert_mode(self, target, 0o600)
        self.assertEqual(ck_presence.parse_presence(target.read_bytes()), SAMPLE)

    def test_oversized_payload_removes_stale_file_and_raises(self) -> None:
        state = _temp_folder(self) / "state"
        ck_presence.write_presence(state, SAMPLE)
        target = state / ck_presence.PRESENCE_NAME
        self.assertTrue(target.exists())
        with mock.patch.object(ck_presence, "MAX_PRESENCE_BYTES", 10):
            with self.assertRaises(ck_presence.PresenceTooLarge):
                ck_presence.write_presence(state, SAMPLE)
        self.assertFalse(target.exists())

    def test_oversized_payload_without_existing_file_still_raises(self) -> None:
        state = _temp_folder(self) / "state"
        with mock.patch.object(ck_presence, "MAX_PRESENCE_BYTES", 10):
            with self.assertRaises(ck_presence.PresenceTooLarge):
                ck_presence.write_presence(state, SAMPLE)
        self.assertFalse((state / ck_presence.PRESENCE_NAME).exists())


if __name__ == "__main__":
    unittest.main()

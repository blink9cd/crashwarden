"""Tests for ck_inbox: which inbox files are sanitizer reports, and one run over an inbox.

Every report here is invented: the program names, addresses and frames are made up, and a
source path is written `/<build>/src/<file>.c`, so no test carries a real report or a home
folder. The runs use temporary folders only, at a fixed clock.
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from hypothesis import assume, given
from hypothesis import strategies as st

import _ck_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import ck_inbox
import ck_run
import ck_state
from _ck_fixtures import (
    NEEDS_SYMLINKS,
    NO_SYMLINKS,
    allow_macos_lock,
    assert_mode,
    deny,
    write_file,
)
from ck_config import Config
from ck_inbox import ReportState

#: The shared library ck_inbox reads through, reached through it: it is on `sys.path` only
#: once ck_inbox has imported, so a suite run alone cannot import it first.
atomic_write = ck_inbox.atomic_write

NOW = datetime(2021, 3, 15, 12, tzinfo=timezone.utc)
#: An hour before NOW: a report this fresh still waits for its SUMMARY line.
FRESH = (NOW - timedelta(hours=1)).timestamp()
#: Mid-month at noon in another month, so a month folder is the same in every time zone.
FEBRUARY = datetime(2021, 2, 15, 12, tzinfo=timezone.utc).timestamp()
#: Checked off Windows only, where `os.geteuid` exists; mypy narrows on the platform test.
_IS_ROOT = sys.platform != "win32" and os.geteuid() == 0

ASAN_START = b"==4242==ERROR: AddressSanitizer: heap-buffer-overflow on address 0x0"
FRAME = b"    #0 0x1000 in png_read_row /<build>/src/pngread.c:12:5"
SUMMARY = b"SUMMARY: AddressSanitizer: heap-buffer-overflow /<build>/src/pngread.c:12"


def report(*, summary: bool = True, before: bytes = b"") -> bytes:
    """An invented ASan report, with or without its SUMMARY line."""
    lines = [before, ASAN_START, FRAME, SUMMARY if summary else b""]
    return b"\n".join(lines) + b"\n"


class ReportStateTest(unittest.TestCase):
    """report_state: a start line, then a SUMMARY line, and nothing parsed beyond them."""

    def test_each_start_form_with_a_summary_is_a_report(self) -> None:
        for start in (
            ASAN_START,
            b"==9==ERROR: LeakSanitizer: detected memory leaks",
            b"==7== ERROR: libFuzzer: timeout after 25 seconds",
            b"/<build>/src/png.c:3:9: runtime error: signed integer overflow",
        ):
            with self.subTest(start=start):
                data = b"program output\n" + start + b"\nSUMMARY: x: y\n"
                self.assertIs(ck_inbox.report_state(data), ReportState.REPORT)

    def test_a_start_line_with_no_summary_after_it_waits(self) -> None:
        self.assertIs(ck_inbox.report_state(report(summary=False)), ReportState.WAITING)
        # A SUMMARY line before the start is the program's own output, not the report's.
        early = report(summary=False, before=SUMMARY)
        self.assertIs(ck_inbox.report_state(early), ReportState.WAITING)

    def test_a_summary_line_must_start_the_line(self) -> None:
        data = ASAN_START + b"\n  SUMMARY: AddressSanitizer: x\n"
        self.assertIs(ck_inbox.report_state(data), ReportState.WAITING)

    def test_no_start_line_is_not_a_report(self) -> None:
        for data in (b"", b"hello\nSUMMARY: x: y\n", b"ERROR: Sanitizer: x\nSUMMARY:"):
            with self.subTest(data=data):
                self.assertIs(ck_inbox.report_state(data), ReportState.NOT_A_REPORT)

    def test_a_non_ascii_tool_name_is_no_start_line(self) -> None:
        # The contract's `\w` is ASCII: a letter outside it names no sanitizer.
        data = "ERROR: \u00c4Sanitizer: x\nSUMMARY: x\n".encode()
        self.assertIs(ck_inbox.report_state(data), ReportState.NOT_A_REPORT)

    def test_crlf_endings_and_invalid_utf8_still_scan(self) -> None:
        crlf = report().replace(b"\n", b"\r\n")
        self.assertIs(ck_inbox.report_state(crlf), ReportState.REPORT)
        self.assertIs(
            ck_inbox.report_state(b"\xff\xfe\n" + report()), ReportState.REPORT
        )

    def test_more_than_65536_lines_is_too_many_before_any_line_is_made(self) -> None:
        # The contract's line cap: 65,535 line feeds make 65,536 lines, the last empty.
        at_cap = b"\n" * (65535 - report().count(b"\n")) + report()
        self.assertEqual(ck_inbox.MAX_LINES, 65536)
        self.assertIs(ck_inbox.report_state(at_cap), ReportState.REPORT)
        # Counted on the bytes: the lines are never split out, so the cap bounds memory.
        with mock.patch.object(ck_inbox, "_lines", side_effect=AssertionError):
            over = ck_inbox.report_state(b"\n" + at_cap)
        self.assertIs(over, ReportState.TOO_MANY_LINES)

    @given(st.binary(max_size=2048), st.binary(max_size=512))
    def test_fuzz_report_state(self, data: bytes, more: bytes) -> None:
        state = ck_inbox.report_state(data)
        # A finished report stays finished whatever lines are written after it.
        if state is ReportState.REPORT:
            extended = ck_inbox.report_state(data + b"\n" + more)
            self.assertIs(extended, ReportState.REPORT)
        # Any output followed by a whole report is a report.
        tail = b"\n==1==ERROR: AddressSanitizer: x\nSUMMARY: x\n"
        self.assertIs(ck_inbox.report_state(data + tail), ReportState.REPORT)

    @given(st.binary(max_size=2048))
    def test_fuzz_report_state_needs_a_start_marker(self, data: bytes) -> None:
        assume(b"ERROR: " not in data and b"runtime error:" not in data)
        self.assertIs(ck_inbox.report_state(data), ReportState.NOT_A_REPORT)


class NamesTest(unittest.TestCase):
    """The archived name of a report and of its sidecar."""

    def test_a_report_gains_the_suffix_once(self) -> None:
        self.assertEqual(ck_inbox.archived_name("pngfix.4242"), "pngfix.4242.sanitizer")
        self.assertEqual(ck_inbox.archived_name("a.sanitizer"), "a.sanitizer")

    def test_the_caps_and_the_wait(self) -> None:
        self.assertEqual(ck_inbox.MAX_REPORT_BYTES, 4 * 1024 * 1024)
        self.assertEqual(ck_inbox.MAX_SIDECAR_BYTES, 64 * 1024)
        self.assertEqual(ck_inbox.KEEP_UNFINISHED_AFTER, timedelta(hours=24))


class InboxRunTest(unittest.TestCase):
    """One run with an inbox configured, through ck_run.run_once."""

    def setUp(self) -> None:
        """A temporary inbox, an empty source, an archive and a state folder."""
        allow_macos_lock(self)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.inbox = self.root / "inbox"
        self.inbox.mkdir()
        self.archive = self.root / "archive"
        self.config = Config(
            self.archive, (self.root / "missing",), 500, inbox=self.inbox
        )

    def run_once(self) -> ck_state.RunRecord:
        """One run at NOW; it always records here, since no lock is held."""
        record = ck_run.run_once(
            self.config, self.root / "state", now=lambda: NOW, platform="darwin"
        )
        assert record is not None
        return record

    def put(self, name: str, data: bytes, mtime: float = FEBRUARY) -> Path:
        """Write `name` into the inbox with the given modification time."""
        return write_file(self.inbox, name, data, mtime=mtime)

    def kept(self, name: str, month: str = "2021-02") -> Path:
        """The archived file `name` in `month`'s folder."""
        return self.archive / month / name

    def counts(self, record: ck_state.RunRecord) -> tuple[int, ...]:
        """copied, present, skipped, failed, pruned, waiting."""
        return (
            record.copied,
            record.present,
            record.skipped,
            record.failed,
            record.pruned,
            record.waiting,
        )

    def test_a_log_path_report_is_archived_privately_by_its_mtime(self) -> None:
        self.put("pngfix.4242", report())
        record = self.run_once()
        self.assertEqual(self.counts(record), (1, 0, 0, 0, 0, 0))
        kept = self.kept("pngfix.4242.sanitizer")
        self.assertEqual(kept.read_bytes(), report())
        assert_mode(self, kept, 0o600)
        self.assertTrue((self.inbox / "pngfix.4242").exists())  # never removed

    def test_a_report_already_named_sanitizer_keeps_its_name(self) -> None:
        self.put("fz-a.sanitizer", report())
        self.run_once()
        self.assertEqual(self.kept("fz-a.sanitizer").read_bytes(), report())

    def test_a_second_run_finds_it_already_kept(self) -> None:
        self.put("a.sanitizer", report())
        self.put("a.sanitizer.json", b'{"schema": 1}')
        self.run_once()
        self.assertEqual(self.counts(self.run_once()), (0, 2, 0, 0, 0, 0))

    def test_a_fresh_report_with_no_summary_waits_and_is_not_a_failure(self) -> None:
        self.put("a.sanitizer", report(summary=False), mtime=FRESH)
        record = self.run_once()
        self.assertEqual(self.counts(record), (0, 0, 0, 0, 0, 1))
        self.assertFalse(self.archive.exists())

    def test_an_unfinished_report_a_day_old_is_kept_as_it_is(self) -> None:
        day_old = (NOW - timedelta(hours=24)).timestamp()
        self.put("a.7", report(summary=False), mtime=day_old)
        record = self.run_once()
        self.assertEqual(self.counts(record), (1, 0, 0, 0, 0, 0))
        month = datetime.fromtimestamp(day_old).strftime("%Y-%m")
        self.assertEqual(
            self.kept("a.7.sanitizer", month).read_bytes(), report(summary=False)
        )

    def test_a_file_with_no_start_line_is_skipped(self) -> None:
        self.put("notes.txt", b"nothing to see\n")
        self.assertEqual(self.counts(self.run_once()), (0, 0, 1, 0, 0, 0))
        self.assertFalse(self.archive.exists())

    def test_a_report_over_the_cap_fails_and_names_itself(self) -> None:
        self.put("big.1", report() + b"x" * ck_inbox.MAX_REPORT_BYTES)
        record = self.run_once()
        self.assertEqual(self.counts(record), (0, 0, 0, 1, 0, 0))
        self.assertIn("big.1", record.failures[0])
        self.assertIn("ReadRefused", record.failures[0])

    def test_a_report_over_the_line_cap_fails_and_names_itself(self) -> None:
        self.put("many.1", b"\n" * ck_inbox.MAX_LINES + report())
        record = self.run_once()
        self.assertEqual(self.counts(record), (0, 0, 0, 1, 0, 0))
        self.assertIn("many.1", record.failures[0])
        self.assertIn("more than 65536 lines", record.failures[0])
        self.assertFalse(self.archive.exists())

    def test_a_report_gone_before_its_read_is_pruned(self) -> None:
        self.put("a.sanitizer", report())
        with mock.patch.object(
            atomic_write, "read_bytes_nofollow", side_effect=FileNotFoundError
        ):
            record = self.run_once()
        self.assertEqual(self.counts(record), (0, 0, 0, 0, 1, 0))

    def test_a_sidecar_follows_its_report_into_the_report_s_month(self) -> None:
        self.put("a.sanitizer", report())
        # The sidecar's own month differs: it follows the report's.
        self.put("a.sanitizer.json", b'{"schema": 1}', mtime=FRESH)
        record = self.run_once()
        self.assertEqual(self.counts(record), (2, 0, 0, 0, 0, 0))
        side = self.kept("a.sanitizer.json")
        self.assertEqual(side.read_bytes(), b'{"schema": 1}')
        assert_mode(self, side, 0o600)

    def test_a_log_path_report_s_sidecar_takes_the_archived_name(self) -> None:
        self.put("pngfix.4242", report())
        self.put("pngfix.4242.json", b"{}")
        self.run_once()
        self.assertEqual(self.kept("pngfix.4242.sanitizer.json").read_bytes(), b"{}")

    def test_a_suffixed_report_takes_its_sidecar_with_the_suffix(self) -> None:
        write_file(self.archive / "2021-02", "a.sanitizer", b"another report")
        self.put("a.sanitizer", report())
        self.put("a.sanitizer.json", b"{}")
        self.run_once()
        self.assertEqual(self.kept("a.1.sanitizer").read_bytes(), report())
        self.assertEqual(self.kept("a.1.sanitizer.json").read_bytes(), b"{}")
        self.assertFalse(self.kept("a.sanitizer.json").exists())

    def test_a_sidecar_arriving_after_its_suffixed_report_takes_the_suffix(
        self,
    ) -> None:
        write_file(self.archive / "2021-02", "a.sanitizer", b"another report")
        self.put("a.sanitizer", report())
        self.assertEqual(self.counts(self.run_once()), (1, 0, 0, 0, 0, 0))
        self.assertEqual(self.kept("a.1.sanitizer").read_bytes(), report())
        self.put("a.sanitizer.json", b"{}")
        self.assertEqual(self.counts(self.run_once()), (1, 1, 0, 0, 0, 0))
        self.assertEqual(self.kept("a.1.sanitizer.json").read_bytes(), b"{}")
        self.assertFalse(self.kept("a.sanitizer.json").exists())

    def test_dot_named_files_are_never_read_or_counted(self) -> None:
        # A producer's staging file (atomic_write's `.<name>.<token>.partial`) and Finder's.
        self.put(".x.sanitizer.tok.partial", report())
        self.put(".DS_Store", b"\x00\x00\x00\x01Bud1")
        self.put(".a.sanitizer.json", b"{}")
        self.assertEqual(self.counts(self.run_once()), (0, 0, 0, 0, 0, 0))
        self.assertFalse(self.archive.exists())

    def test_a_sidecar_name_already_taken_is_skipped_never_overwritten(self) -> None:
        write_file(self.archive / "2021-02", "a.sanitizer.json", b"another sidecar")
        self.put("a.sanitizer", report())
        self.put("a.sanitizer.json", b"{}")
        record = self.run_once()
        self.assertEqual(self.counts(record), (1, 0, 1, 0, 0, 0))
        self.assertEqual(record.failures, ())
        self.assertEqual(self.kept("a.sanitizer.json").read_bytes(), b"another sidecar")
        self.assertFalse(self.kept("a.1.sanitizer.json").exists())

    def test_a_sidecar_changed_after_its_report_was_kept_never_fails(self) -> None:
        # The contract does not forbid a producer writing a sidecar again; failing every
        # later run for it would be permanent, so the new one is skipped, the kept one stays.
        self.put("a.sanitizer", report())
        self.put("a.sanitizer.json", b'{"schema": 1}')
        self.assertEqual(self.counts(self.run_once()), (2, 0, 0, 0, 0, 0))
        self.put("a.sanitizer.json", b'{"schema": 1, "build": "later"}')
        for _ in range(2):
            record = self.run_once()
            self.assertEqual(self.counts(record), (0, 1, 1, 0, 0, 0))
            self.assertEqual(record.failures, ())
        self.assertEqual(self.kept("a.sanitizer.json").read_bytes(), b'{"schema": 1}')
        self.assertFalse(self.kept("a.1.sanitizer.json").exists())

    def test_a_sidecar_alone_or_beside_a_skipped_report_is_skipped(self) -> None:
        self.put("lone.sanitizer.json", b"{}")
        self.put("notes", b"no report here\n")
        self.put("notes.json", b"{}")
        record = self.run_once()
        self.assertEqual(self.counts(record), (0, 0, 3, 0, 0, 0))
        self.assertFalse(self.archive.exists())

    def test_a_waiting_report_s_sidecar_waits_with_it(self) -> None:
        self.put("a.sanitizer", report(summary=False), mtime=FRESH)
        self.put("a.sanitizer.json", b"{}")
        self.assertEqual(self.counts(self.run_once()), (0, 0, 0, 0, 0, 1))
        self.assertFalse(self.archive.exists())

    def test_a_sidecar_over_its_cap_fails_and_its_report_is_kept(self) -> None:
        self.put("a.sanitizer", report())
        self.put("a.sanitizer.json", b" " * (ck_inbox.MAX_SIDECAR_BYTES + 1))
        record = self.run_once()
        self.assertEqual(self.counts(record), (1, 0, 0, 1, 0, 0))
        self.assertIn("a.sanitizer.json", record.failures[0])

    def test_a_sidecar_gone_before_its_read_is_pruned(self) -> None:
        self.put("a.sanitizer", report())
        self.put("a.sanitizer.json", b"{}")
        real = atomic_write.read_bytes_nofollow

        def gone_sidecar(path: Path, *, max_bytes: int) -> atomic_write.NofollowRead:
            if path.name.endswith(".json"):
                raise FileNotFoundError(path)
            return real(path, max_bytes=max_bytes)

        with mock.patch.object(atomic_write, "read_bytes_nofollow", gone_sidecar):
            record = self.run_once()
        self.assertEqual(self.counts(record), (1, 0, 0, 0, 1, 0))

    @unittest.skipIf(NO_SYMLINKS, NEEDS_SYMLINKS)
    def test_links_and_named_pipes_are_never_read(self) -> None:
        target = write_file(self.root / "elsewhere", "real", report())
        (self.inbox / "link.sanitizer").symlink_to(target)
        if sys.platform != "win32":  # Windows has no named pipes in the file system
            os.mkfifo(self.inbox / "pipe.sanitizer")
        record = self.run_once()
        self.assertEqual(self.counts(record), (0, 0, 0, 0, 0, 0))
        self.assertFalse(self.archive.exists())

    def test_a_link_swapped_in_after_the_listing_is_refused(self) -> None:
        self.put("a.sanitizer", report())
        refused = atomic_write.ReadRefused("a.sanitizer is a symbolic link")
        with mock.patch.object(
            atomic_write, "read_bytes_nofollow", side_effect=refused
        ):
            record = self.run_once()
        self.assertEqual(self.counts(record), (0, 0, 0, 1, 0, 0))

    def test_nothing_in_the_inbox_is_ever_removed(self) -> None:
        for name, data in (
            ("a.sanitizer", report()),
            ("a.sanitizer.json", b"{}"),
            ("w.1", report(summary=False)),
            ("notes", b"x"),
        ):
            self.put(name, data, mtime=FRESH)
        before = sorted(os.listdir(self.inbox))
        self.run_once()
        self.assertEqual(sorted(os.listdir(self.inbox)), before)

    def test_a_missing_inbox_is_empty(self) -> None:
        self.inbox.rmdir()
        record = self.run_once()
        self.assertEqual((self.counts(record), record.unreadable), ((0,) * 6, ()))

    @unittest.skipIf(_IS_ROOT, "root reads any folder, so a mode of 0 denies nothing")
    def test_an_unreadable_inbox_is_recorded(self) -> None:
        deny(self, self.inbox)
        record = self.run_once()
        self.assertEqual(len(record.unreadable), 1)
        self.assertIn(str(self.inbox), record.unreadable[0])

    def test_no_inbox_configured_never_looks_at_one(self) -> None:
        self.put("a.sanitizer", report())
        self.config = Config(self.archive, (self.inbox,), 500)
        # As a source, the inbox's report is not a crash report type: skipped.
        self.assertEqual(self.counts(self.run_once()), (0, 0, 1, 0, 0, 0))


if __name__ == "__main__":
    unittest.main()

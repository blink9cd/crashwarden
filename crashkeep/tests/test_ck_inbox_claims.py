"""Tests for ck_inbox's claim files: `*.claim.json`, archived as they are, never parsed.

A claim is crashsieve's to read (its "Claims" section); crashkeep only bounds its size and
copies it into the month folder of its modification time. Every claim here is invented:
the producer, process, and link are made up. The runs use temporary folders only, at a
fixed clock.
"""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import ck_copy
import ck_inbox
import ck_run
import ck_state
from _ck_fixtures import allow_macos_lock, assert_mode, write_file
from ck_config import Config

#: The shared library ck_inbox reads through, reached through it: it is on `sys.path` only
#: once ck_inbox has imported, so a suite run alone cannot import it first.
atomic_write = ck_inbox.atomic_write

NOW = datetime(2021, 3, 15, 12, tzinfo=timezone.utc)
#: Mid-month at noon, so a month folder is the same in every time zone.
FEBRUARY = datetime(2021, 2, 15, 12, tzinfo=timezone.utc).timestamp()
JANUARY = datetime(2021, 1, 15, 12, tzinfo=timezone.utc).timestamp()

CLAIM = (
    b'{"format": 1, "producer": "example-tool", "process": "example_reader",'
    b' "pid": 4321, "started": "2021-02-15T11:00:00+00:00",'
    b' "ended": "2021-02-15T11:05:00+00:00", "bucket": "lab",'
    b' "link": "bug_reports/example/"}\n'
)
REPORT = (
    b"==4242==ERROR: AddressSanitizer: heap-buffer-overflow on address 0x0\n"
    b"    #0 0x1000 in png_read_row /<build>/src/pngread.c:12:5\n"
    b"SUMMARY: AddressSanitizer: heap-buffer-overflow /<build>/src/pngread.c:12\n"
)


class ClaimArchiveTest(unittest.TestCase):
    """archive_inbox over an inbox holding claims beside a report and its sidecar."""

    def setUp(self) -> None:
        """A temporary inbox and archive."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.inbox = self.root / "inbox"
        self.archive = self.root / "archive"

    def put(self, name: str, data: bytes, mtime: float = FEBRUARY) -> Path:
        """Write `name` into the inbox with the given modification time."""
        return write_file(self.inbox, name, data, mtime=mtime)

    def run_inbox(self) -> ck_inbox.InboxRun:
        """One pass over the inbox's listing, sorted as a listing is."""
        files = tuple(sorted(self.inbox.iterdir()))
        return ck_inbox.archive_inbox(files, self.archive, now=NOW)

    def test_the_suffix(self) -> None:
        self.assertEqual(ck_inbox.CLAIM_SUFFIX, ".claim.json")

    def test_a_claim_is_kept_in_its_own_month_beside_a_paired_report(self) -> None:
        self.put("run.claim.json", CLAIM, mtime=JANUARY)
        self.put("a.sanitizer", REPORT)
        self.put("a.sanitizer.json", b"{}")
        run = self.run_inbox()
        kept = self.archive / "2021-01" / "run.claim.json"
        self.assertEqual(kept.read_bytes(), CLAIM)
        assert_mode(self, kept, 0o600)
        self.assertEqual(
            (self.archive / "2021-02" / "a.sanitizer.json").read_bytes(), b"{}"
        )
        self.assertEqual(run.counts["claims"], 1)
        self.assertEqual(run.counts[ck_copy.COPIED], 3)
        self.assertEqual(run.counts[ck_copy.SKIPPED], 0)
        self.assertEqual(run.failures, ())

    def test_a_claim_kept_already_is_present_on_the_next_run(self) -> None:
        self.put("run.claim.json", CLAIM)
        self.run_inbox()
        run = self.run_inbox()
        self.assertEqual(run.counts[ck_copy.PRESENT], 1)
        self.assertEqual(run.counts["claims"], 1)
        self.assertEqual(run.counts[ck_copy.COPIED], 0)

    def test_a_claim_is_kept_as_it_is_even_when_it_is_not_json(self) -> None:
        # crashkeep never parses a claim: crashsieve refuses a bad one, not crashkeep.
        self.put("run.claim.json", b"not json at all")
        run = self.run_inbox()
        self.assertEqual(run.counts[ck_copy.COPIED], 1)
        kept = self.archive / "2021-02" / "run.claim.json"
        self.assertEqual(kept.read_bytes(), b"not json at all")

    def test_a_claim_over_the_sidecar_cap_fails_with_its_size(self) -> None:
        self.put("big.claim.json", b" " * (ck_inbox.MAX_SIDECAR_BYTES + 1))
        run = self.run_inbox()
        self.assertEqual(run.counts[ck_copy.FAILED], 1)
        self.assertEqual(run.counts["claims"], 1)
        self.assertIn("big.claim.json", run.failures[0])
        self.assertIn(str(ck_inbox.MAX_SIDECAR_BYTES), run.failures[0])
        self.assertFalse(self.archive.exists())

    def test_a_claim_changed_after_it_was_kept_is_skipped_not_suffixed(self) -> None:
        self.put("run.claim.json", CLAIM)
        self.run_inbox()
        self.put("run.claim.json", CLAIM.replace(b"lab", b"fuzz"))
        run = self.run_inbox()
        self.assertEqual(run.counts[ck_copy.SKIPPED], 1)
        self.assertEqual(run.failures, ())
        folder = self.archive / "2021-02"
        self.assertEqual((folder / "run.claim.json").read_bytes(), CLAIM)
        self.assertEqual(sorted(p.name for p in folder.iterdir()), ["run.claim.json"])

    def test_a_report_named_claim_keeps_no_claim_as_its_sidecar(self) -> None:
        # `x.claim.json` is both a claim and the would-be sidecar of a report named
        # `x.claim`; the claim reading wins, so the report is kept alone.
        self.put("x.claim", REPORT)
        self.put("x.claim.json", CLAIM)
        run = self.run_inbox()
        folder = self.archive / "2021-02"
        self.assertEqual((folder / "x.claim.sanitizer").read_bytes(), REPORT)
        self.assertEqual((folder / "x.claim.json").read_bytes(), CLAIM)
        self.assertFalse((folder / "x.claim.sanitizer.json").exists())
        self.assertEqual(run.counts["claims"], 1)
        self.assertEqual(run.counts[ck_copy.COPIED], 2)
        self.assertEqual(run.failures, ())

    def test_a_hidden_claim_is_never_read_or_counted(self) -> None:
        self.put(".x.claim.json", CLAIM)
        run = self.run_inbox()
        self.assertEqual(sum(run.counts.values()), 0)
        self.assertFalse(self.archive.exists())

    def test_a_claim_gone_before_its_read_is_pruned(self) -> None:
        self.put("run.claim.json", CLAIM)
        with mock.patch.object(
            atomic_write, "read_bytes_nofollow", side_effect=FileNotFoundError
        ):
            run = self.run_inbox()
        self.assertEqual(run.counts[ck_copy.PRUNED], 1)

    def test_a_claim_that_cannot_be_read_fails(self) -> None:
        self.put("run.claim.json", CLAIM)
        with mock.patch.object(
            atomic_write, "read_bytes_nofollow", side_effect=PermissionError("denied")
        ):
            run = self.run_inbox()
        self.assertEqual(run.counts[ck_copy.FAILED], 1)
        self.assertIn("PermissionError", run.failures[0])


class ClaimRunTest(unittest.TestCase):
    """A claim through ck_run.run_once counts as a copy, as any kept file does."""

    def test_a_claim_counts_as_new_then_already_kept(self) -> None:
        allow_macos_lock(self)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        write_file(root / "inbox", "run.claim.json", CLAIM, mtime=FEBRUARY)
        config = Config(
            root / "archive", (root / "missing",), 500, inbox=root / "inbox"
        )
        records: list[ck_state.RunRecord] = []
        for _ in range(2):
            record = ck_run.run_once(
                config, root / "state", now=lambda: NOW, platform="darwin"
            )
            assert record is not None
            records.append(record)
        first, second = records
        self.assertEqual((first.copied, first.present, first.skipped), (1, 0, 0))
        self.assertEqual((second.copied, second.present, second.skipped), (0, 1, 0))


if __name__ == "__main__":  # pragma: no cover - run through test_crashkeep
    unittest.main()

"""Tests for the run record's size bound: capped source lines, and a refused oversize write.

The attack: any process running as the user can create thousands of `<name>/Crashpad/
completed` folders under Application Support with mode 000. Discovery finds each one, the
run cannot list it, and each became one `unreadable` line, pushing `last.json` past the
reader's cap so every status read it back as malformed. The listing is injected here, so
no real Application Support is read.
"""

from __future__ import annotations

import errno
import json
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import ck_run
import ck_state
import ck_status
from _ck_cli_case import CliCase
from _ck_fixtures import allow_macos_lock, toml_path, write_file
from ck_config import Config
from launchd_agent import AgentState

NOW = datetime(2021, 3, 4, 5, 6, 7, tzinfo=timezone.utc)
#: The reproduced attack's folder count.
PLANTED = 4000


def _temp_folder(case: unittest.TestCase) -> Path:
    """A temporary folder removed when `case` finishes."""
    tmp = tempfile.TemporaryDirectory()
    case.addCleanup(tmp.cleanup)
    return Path(tmp.name)


def _refuse_listing(source: Path) -> list[Path]:
    """Stand in for listing a mode-000 folder: always a permission error."""
    raise PermissionError(errno.EACCES, "Permission denied", str(source))


def _planted_sources(root: Path) -> tuple[Path, ...]:
    """`PLANTED` invented crash folders, each with a long vendor name, as discovery finds."""
    support = root / "Library" / "Application Support"
    return tuple(
        support / f"planted-vendor-{index:05d}-{'x' * 200}" / "Crashpad" / "completed"
        for index in range(PLANTED)
    )


class UnreadableCapTest(unittest.TestCase):
    """Thousands of unlistable sources keep a bounded record that reads back."""

    def setUp(self) -> None:
        """A config whose sources are all planted, discovered crash folders."""
        allow_macos_lock(self)
        self.root = _temp_folder(self)
        sources = _planted_sources(self.root)
        self.config = Config(self.root / "archive", sources, 500, discovered=sources)
        self.state = self.root / "state"

    def _run(self) -> ck_state.RunRecord:
        """One run with every source's listing refused."""
        with mock.patch.object(ck_run, "_regular_files", _refuse_listing):
            record = ck_run.run_once(
                self.config, self.state, now=lambda: NOW, platform="darwin"
            )
        assert record is not None
        return record

    def test_the_lines_are_capped_and_the_rest_counted(self) -> None:
        record = self._run()
        kept = ck_state.MAX_UNREADABLE_KEPT
        self.assertEqual(len(record.unreadable), kept)
        self.assertEqual(record.unreadable_more, PLANTED - kept)
        self.assertIn("planted-vendor-00000", record.unreadable[0])

    def test_the_record_stays_under_the_cap_and_reads_back(self) -> None:
        record = self._run()
        size = (self.state / ck_state.LAST_RUN_NAME).stat().st_size
        self.assertLessEqual(size, ck_state.MAX_RECORD_BYTES)
        self.assertEqual(
            ck_state.read_last_run(self.state), ck_state.RecordRead(record)
        )

    def test_status_names_how_many_more_could_not_be_read(self) -> None:
        record = self._run()
        facts = ck_status.StatusFacts(
            agent=AgentState.LOADED,
            record=record,
            archive_bytes=0,
            warn_size_mb=500,
            now=NOW,
        )
        verdict = ck_status.judge(facts)
        self.assertEqual(verdict.code, ck_status.EXIT_ATTENTION)
        more = PLANTED - ck_state.MAX_UNREADABLE_KEPT
        self.assertEqual(verdict.lines[-1], f"{more} more source(s) could not be read")
        self.assertEqual(len(verdict.lines), ck_state.MAX_UNREADABLE_KEPT + 1)


class MoreCountTest(unittest.TestCase):
    """The `unreadable_more` count on disk: optional, left out at 0, and checked."""

    BASE = ck_state.RunRecord("2021-03-04T05:06:07+00:00", 0, 0, 0, 0, (), ())

    def test_left_out_when_zero_so_an_earlier_record_is_unchanged(self) -> None:
        obj = json.loads(ck_state.record_bytes(self.BASE))
        self.assertNotIn("unreadable_more", obj)

    def test_round_trips_when_set(self) -> None:
        record = replace(self.BASE, unreadable_more=7)
        self.assertEqual(
            ck_state.parse_run_record(ck_state.record_bytes(record)), record
        )

    def test_a_negative_or_mistyped_count_is_malformed(self) -> None:
        for value in (-1, "7", True):
            with self.subTest(value=value):
                obj = json.loads(ck_state.record_bytes(self.BASE))
                obj["unreadable_more"] = value
                self.assertIsNone(ck_state.parse_run_record(json.dumps(obj).encode()))


class OversizeWriteTest(unittest.TestCase):
    """A record past the reader's cap is never written; the previous one stays."""

    def test_an_oversize_record_is_refused_and_the_old_one_kept(self) -> None:
        state = _temp_folder(self)
        old = ck_state.RunRecord("2021-03-04T05:06:07+00:00", 1, 0, 0, 0, (), ())
        ck_state.write_last_run(state, old)
        line = "y" * 1024
        huge = replace(
            old, failures=(line,) * (ck_state.MAX_RECORD_BYTES // len(line) + 1)
        )
        with self.assertRaises(ck_state.RecordTooLarge) as caught:
            ck_state.write_last_run(state, huge)
        self.assertIsInstance(caught.exception, OSError)
        self.assertIn("previous record is kept", str(caught.exception))
        self.assertEqual(ck_state.read_last_run(state), ck_state.RecordRead(old))


class RunCliTest(CliCase):
    """`--mode run` prints the count past the kept lines, and fails loudly on oversize."""

    def _write_config_with_file_sources(self, count: int) -> None:
        """A config naming `count` sources, each a file where a folder should be."""
        sources = [
            str(write_file(self.root / "plain", f"source-{index:02d}", b""))
            for index in range(count)
        ]
        names = ", ".join(toml_path(source) for source in sources)
        text = f"archive = {toml_path(self.archive)}\nsources = [{names}]\n"
        write_file(self.config.parent, self.config.name, text.encode())

    def test_run_prints_how_many_more_sources_could_not_be_read(self) -> None:
        more = 3
        self._write_config_with_file_sources(ck_state.MAX_UNREADABLE_KEPT + more)
        self.assertEqual(self.main("--mode", "run"), 0, self.err.getvalue())
        lines = self.err.getvalue().splitlines()
        self.assertEqual(len(lines), ck_state.MAX_UNREADABLE_KEPT + 1)
        self.assertEqual(
            lines[-1], f"crashkeep: {more} more source(s) could not be read"
        )

    def test_an_oversize_record_fails_the_run_and_keeps_the_old_one(self) -> None:
        self.write_config()
        self.write_record()
        old = ck_state.read_last_run(self.state)
        with mock.patch.object(ck_state, "MAX_RECORD_BYTES", 10):
            self.assertEqual(self.main("--mode", "run"), 2)
        self.assertIn("previous record is kept", self.err.getvalue())
        self.assertEqual(ck_state.read_last_run(self.state), old)


if __name__ == "__main__":
    unittest.main()

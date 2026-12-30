"""Tests for the run record's per-entry bound: long names cannot push it past its cap.

The attack: any process running as the user can plant folders under Application Support
whose names are near the file system's 255-byte limit and cost six JSON bytes per byte
(a control character) or per two-byte character. Discovery names each one, the count caps
alone let 200 of each through, and the record grew past `MAX_RECORD_BYTES`: the write
was refused on every run from then on. These tests plant such folders in a temporary
home, with invented names, and run the real discovery and run against it.
"""

from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import ck_discover
import ck_installed
import ck_run
import ck_state
import ck_status
from _ck_fixtures import plant_unreadable
from ck_config import Config

NOW = datetime(2021, 3, 4, 5, 6, 7, tzinfo=timezone.utc)
#: How many folders of each kind are planted: the count cap, so only length can tell.
PLANTED = ck_state.MAX_DISCOVERY_KEPT
#: A file system name's byte limit, less room for an index, so each name stays legal.
NAME_BYTES = 250
#: A character costing six JSON bytes for one UTF-8 byte: a control character.
CONTROL = "\x01"
#: A character costing six JSON bytes for two UTF-8 bytes.
TWO_BYTE = "é"


def _control_name(index: int) -> str:
    """An invented folder name of `NAME_BYTES` bytes, nearly all control characters."""
    tag = f"{index:03d}"
    return CONTROL * (NAME_BYTES - len(tag)) + tag


def _two_byte_name(index: int) -> str:
    """An invented folder name of about `NAME_BYTES` bytes of two-byte characters."""
    tag = f"{index:03d}"
    return TWO_BYTE * ((NAME_BYTES - len(tag)) // 2) + tag


def _unlock_tree(top: Path) -> None:
    """Give every folder under `top` back its owner's permissions, so cleanup can remove it."""
    for folder, _subdirs, _files in os.walk(top):
        os.chmod(folder, stat.S_IRWXU)
        for sub in _subdirs:
            os.chmod(os.path.join(folder, sub), stat.S_IRWXU)


@unittest.skipIf(
    sys.platform == "win32",
    "Windows refuses a control character in a name, the planted names' whole content",
)
@unittest.skipIf(
    hasattr(os, "geteuid") and os.geteuid() == 0, "root lists a mode-000 folder"
)
class LongNamesTest(unittest.TestCase):
    """Planted long-named folders leave a record that is written, bounded, and readable."""

    def setUp(self) -> None:
        """A temporary home with `PLANTED` unlistable and `PLANTED` discovered folders."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "home"
        self.addCleanup(_unlock_tree, Path(tmp.name))
        support = self.home / ck_discover.APP_SUPPORT
        locked_parent = support / _control_name(998) / _control_name(999)
        for index in range(PLANTED):
            locked = locked_parent / _control_name(index)
            locked.mkdir(parents=True)
            locked.chmod(0)
        vendor = support / _two_byte_name(999)
        for index in range(PLANTED):
            (vendor / _two_byte_name(index) / "Crashpad" / "completed").mkdir(
                parents=True
            )
        self.state = Path(tmp.name) / "state"
        configured = Config(Path(tmp.name) / "archive", (), 500)
        self.config = ck_discover.with_discovered(configured, home=self.home)

    def _run(self) -> ck_state.RunRecord:
        """One run of the real discovery's config, writing the record."""
        record = ck_run.run_once(
            self.config, self.state, now=lambda: NOW, platform="darwin"
        )
        assert record is not None
        return record

    def test_the_planted_folders_are_all_seen(self) -> None:
        self.assertEqual(len(self.config.discovered), PLANTED)
        self.assertEqual(len(self.config.unlisted_names), PLANTED)

    def test_the_record_is_written_under_the_cap_and_reads_back(self) -> None:
        record = self._run()
        size = (self.state / ck_state.LAST_RUN_NAME).stat().st_size
        self.assertLessEqual(size, ck_state.MAX_RECORD_BYTES)
        self.assertEqual(
            ck_state.read_last_run(self.state), ck_state.RecordRead(record)
        )

    def test_the_long_names_are_dropped_and_counted(self) -> None:
        record = self._run()
        self.assertEqual(record.discovered, ())
        self.assertEqual(record.unlisted, ())
        self.assertEqual(record.discovered_more, PLANTED)
        self.assertEqual(record.unlisted_more, PLANTED)

    def test_the_dropped_folders_are_still_kept_from(self) -> None:
        self.assertTrue(set(self.config.discovered) <= set(self.config.sources))

    def test_status_counts_the_folders_it_does_not_name(self) -> None:
        note = ck_status.discovery_note(self._run())
        self.assertEqual(
            note,
            f"discovered {PLANTED} crash folders ({PLANTED} not named); "
            f"could not list {PLANTED}: {PLANTED} not named",
        )


class WorstCaseTest(unittest.TestCase):
    """Every count cap times the per-entry bound, plus the fixed fields, fits the cap."""

    @staticmethod
    def _entry(fill: str) -> str:
        """A line or name whose JSON form is exactly `MAX_ENTRY_JSON_BYTES`."""
        quotes = len(json.dumps(""))
        return fill * (ck_state.MAX_ENTRY_JSON_BYTES - quotes)

    def test_the_largest_record_a_run_can_write_fits(self) -> None:
        line = self._entry("y")
        name = self._entry("y")[: -len("/completed")] + "/completed"
        huge = 10**30
        record = ck_state.RunRecord(
            finished=NOW.isoformat(timespec="seconds"),
            copied=huge,
            present=huge,
            skipped=huge,
            failed=huge,
            unreadable=(line,) * ck_state.MAX_UNREADABLE_KEPT,
            failures=(line,) * ck_state.MAX_FAILURES_KEPT,
            pruned=huge,
            discovered=(name,) * ck_state.MAX_DISCOVERY_KEPT,
            unlisted=(name,) * ck_state.MAX_DISCOVERY_KEPT,
            waiting=huge,
            unreadable_more=huge,
            discovered_more=huge,
            unlisted_more=huge,
        )
        self.assertEqual(len(json.dumps(name)), ck_state.MAX_ENTRY_JSON_BYTES)
        self.assertLess(len(ck_state.record_bytes(record)), ck_state.MAX_RECORD_BYTES)


class ClipLineTest(unittest.TestCase):
    """A stored line is clipped to the per-entry bound, measured in JSON bytes."""

    def test_a_short_line_is_unchanged(self) -> None:
        self.assertEqual(ck_state.clip_line("short"), "short")

    def test_a_line_at_the_bound_is_unchanged(self) -> None:
        line = "z" * (ck_state.MAX_ENTRY_JSON_BYTES - 2)
        self.assertEqual(ck_state.clip_line(line), line)

    def test_a_long_line_is_clipped_to_the_bound_and_marked(self) -> None:
        for fill in ("z", TWO_BYTE, "\U0001f600"):
            with self.subTest(fill=fill):
                clipped = ck_state.clip_line(fill * ck_state.MAX_ENTRY_JSON_BYTES)
                self.assertLessEqual(
                    len(json.dumps(clipped)), ck_state.MAX_ENTRY_JSON_BYTES
                )
                self.assertTrue(clipped.endswith(ck_state.CLIP_MARK))
                self.assertTrue(clipped.startswith(fill))

    @unittest.skipIf(
        hasattr(os, "geteuid") and os.geteuid() == 0, "root reads a mode-000 file"
    )
    def test_unreadable_and_failure_lines_are_clipped_in_the_record(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        # A file where a source folder should be: listing it fails, naming it.
        not_a_folder = root / (CONTROL * NAME_BYTES)
        if os.name == "posix":  # Windows refuses the name itself, so listing fails too
            not_a_folder.write_bytes(b"")
        # An unreadable report: classifying it fails, naming it.
        source = root / "source"
        locked = source / (CONTROL * (NAME_BYTES - len(".ips")) + ".ips")
        plant_unreadable(self, locked)
        config = Config(root / "archive", (not_a_folder, source), 500)
        record = ck_run.archive_all(config, now=lambda: NOW)
        self.assertEqual((len(record.unreadable), len(record.failures)), (1, 1))
        for line in (*record.unreadable, *record.failures):
            self.assertLessEqual(len(json.dumps(line)), ck_state.MAX_ENTRY_JSON_BYTES)
            self.assertTrue(line.endswith(ck_state.CLIP_MARK))


class FitNamesTest(unittest.TestCase):
    """Names over the bound are dropped, the rest capped, and both counted."""

    def test_long_names_are_dropped_and_the_count_cap_applies(self) -> None:
        long_name = "n" * ck_state.MAX_ENTRY_JSON_BYTES
        names = (long_name, *(f"a{i}" for i in range(ck_state.MAX_DISCOVERY_KEPT + 3)))
        kept, more = ck_state.fit_names(names)
        self.assertEqual(len(kept), ck_state.MAX_DISCOVERY_KEPT)
        self.assertNotIn(long_name, kept)
        self.assertEqual(more, 4)

    def test_the_install_record_drops_the_same_names(self) -> None:
        long_name = TWO_BYTE * ck_state.MAX_ENTRY_JSON_BYTES + "/Crashpad/completed"
        short = "Vendor/Crashpad/completed"
        made = ck_installed.record_for(
            Config(Path("archive"), (), 500), (long_name, short), ()
        )
        self.assertEqual(made.discovered, (short,))


if __name__ == "__main__":
    unittest.main()

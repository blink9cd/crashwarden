"""Tests for ck_state: the last run's record."""

from __future__ import annotations

import stat
import tempfile
import unittest
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

import _ck_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import ck_state
from ck_state import RunRecord

RECORD = RunRecord(
    "2021-03-04T05:06:07+00:00",
    2,
    3,
    4,
    1,
    ("/x: Permission denied",),
    ("/y: boom",),
)


def _temp_folder(case: unittest.TestCase) -> Path:
    """A temporary folder removed when `case` finishes."""
    tmp = tempfile.TemporaryDirectory()
    case.addCleanup(tmp.cleanup)
    return Path(tmp.name)


class RecordTest(unittest.TestCase):
    """Writing, reading and parsing the last-run record."""

    def test_write_then_read_round_trips_privately(self) -> None:
        state = _temp_folder(self) / "state"
        ck_state.write_last_run(state, RECORD)
        self.assertEqual(ck_state.read_last_run(state), ck_state.RecordRead(RECORD))
        record_mode = (state / ck_state.LAST_RUN_NAME).stat().st_mode
        self.assertEqual(stat.S_IMODE(record_mode), 0o600)
        self.assertEqual(stat.S_IMODE(state.stat().st_mode), 0o700)

    def test_no_record_reads_as_none_and_not_malformed(self) -> None:
        read = ck_state.read_last_run(_temp_folder(self))
        self.assertEqual(read, ck_state.RecordRead(None))
        self.assertFalse(read.malformed)

    def test_a_malformed_record_reads_as_none_and_malformed(self) -> None:
        state = _temp_folder(self)
        (state / ck_state.LAST_RUN_NAME).write_bytes(b"not json")
        self.assertEqual(
            ck_state.read_last_run(state), ck_state.RecordRead(None, malformed=True)
        )

    def test_each_malformed_record_parses_to_none(self) -> None:
        good = ck_state.record_bytes(RECORD)
        for data in (
            b"not json",
            b"\xff\xfe",
            b"[]",
            b"[" * 100_000 + b"]" * 100_000,
            good.replace(b'"copied": 2', b'"copied": -1'),
            good.replace(b'"copied": 2', b'"copied": true'),
            good.replace(b'"finished": "2021', b'"finished": 7, "x": "2021'),
            good.replace(b'"unreadable": [', b'"unreadable": [1, '),
            good.replace(b'"failures": [', b'"failures": 3, "x": ['),
            b"{" + b" " * ck_state.MAX_RECORD_BYTES + b"}",
        ):
            with self.subTest(data=data[:40]):
                self.assertIsNone(ck_state.parse_run_record(data))

    @given(st.binary(max_size=512))
    def test_fuzz_parse_run_record(self, data: bytes) -> None:
        result = ck_state.parse_run_record(data)
        self.assertTrue(result is None or isinstance(result, RunRecord))


if __name__ == "__main__":
    unittest.main()

"""Tests for ck_state: the last run's record."""

from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

import _ck_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import ck_state
from _ck_fixtures import assert_mode
from ck_state import RunRecord

RECORD = RunRecord(
    "2021-03-04T05:06:07+00:00",
    2,
    3,
    4,
    1,
    ("/x: Permission denied",),
    ("/y: boom",),
    5,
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
        assert_mode(self, state / ck_state.LAST_RUN_NAME, 0o600)
        assert_mode(self, state, 0o700)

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
            good.replace(b'"pruned": 5', b'"pruned": -1'),
            good.replace(b'"pruned": 5', b'"pruned": true'),
            good.replace(b'"pruned": 5', b'"pruned": "5"'),
            good.replace(b'"finished": "2021', b'"finished": 7, "x": "2021'),
            good.replace(b'"unreadable": [', b'"unreadable": [1, '),
            good.replace(b'"failures": [', b'"failures": 3, "x": ['),
            b"{" + b" " * ck_state.MAX_RECORD_BYTES + b"}",
        ):
            with self.subTest(data=data[:40]):
                self.assertIsNone(ck_state.parse_run_record(data))

    def test_the_pruned_count_round_trips(self) -> None:
        parsed = ck_state.parse_run_record(ck_state.record_bytes(RECORD))
        assert parsed is not None
        self.assertEqual(parsed.pruned, 5)

    def test_a_record_from_before_the_pruned_count_loads_with_none_pruned(self) -> None:
        # An earlier version wrote no `pruned` key; its record still loads.
        obj = json.loads(ck_state.record_bytes(RECORD))
        del obj["pruned"]
        parsed = ck_state.parse_run_record(json.dumps(obj).encode())
        self.assertEqual(parsed, replace(RECORD, pruned=0))

    @given(st.binary(max_size=512))
    def test_fuzz_parse_run_record(self, data: bytes) -> None:
        result = ck_state.parse_run_record(data)
        self.assertTrue(result is None or isinstance(result, RunRecord))


class DiscoveryFieldsTest(unittest.TestCase):
    """The record's `discovered` and `unlisted` names: their shape, and every refusal."""

    FOUND = replace(
        RECORD,
        discovered=("App/Crashpad/completed", "Firefox/Crash Reports/pending"),
        unlisted=("Locked App", "."),
    )

    def with_field(self, key: str, value: object) -> bytes:
        """FOUND's bytes with `key` set to `value`."""
        obj = json.loads(ck_state.record_bytes(self.FOUND))
        obj[key] = value
        return json.dumps(obj).encode()

    def test_both_fields_round_trip(self) -> None:
        parsed = ck_state.parse_run_record(ck_state.record_bytes(self.FOUND))
        self.assertEqual(parsed, self.FOUND)

    def test_a_record_from_before_them_reads_both_as_empty(self) -> None:
        obj = json.loads(ck_state.record_bytes(self.FOUND))
        del obj["discovered"], obj["unlisted"]
        parsed = ck_state.parse_run_record(json.dumps(obj).encode())
        self.assertEqual(parsed, RECORD)
        assert parsed is not None
        self.assertEqual(((), ()), (parsed.discovered, parsed.unlisted))

    def test_the_cap_is_two_hundred(self) -> None:
        self.assertEqual(200, ck_state.MAX_DISCOVERY_KEPT)

    def test_each_malformed_name_list_makes_the_record_malformed(self) -> None:
        over = ["A/Crashpad/completed"] * (ck_state.MAX_DISCOVERY_KEPT + 1)
        bad: list[tuple[str, object]] = []
        for key in ("discovered", "unlisted"):
            bad += [
                (key, ["/abs/Crashpad/completed"]),
                (key, ["a/../Crashpad/completed"]),
                (key, ["a//Crashpad/completed"]),
                (key, ["a/./Crashpad/completed"]),
                (key, [""]),
                (key, [7]),
                (key, "A/Crashpad/completed"),
                (key, over),
            ]
        bad += [("discovered", ["App/Crashpad/new"]), ("discovered", ["."])]
        for key, value in bad:
            with self.subTest(key=key, value=str(value)[:40]):
                self.assertIsNone(
                    ck_state.parse_run_record(self.with_field(key, value))
                )

    def test_a_discovered_name_with_a_control_character_or_nul_is_malformed(
        self,
    ) -> None:
        for name in (
            "A\x1b/Crashpad/completed",
            "A\x00/Crashpad/completed",
            "A\x7f/Crashpad/pending",
        ):
            with self.subTest(name=repr(name)):
                data = self.with_field("discovered", [name])
                self.assertIsNone(ck_state.parse_run_record(data))

    def test_an_unlisted_name_with_a_control_character_still_loads(self) -> None:
        # Unlisted names are only shown, spelled out by status; never watched.
        data = self.with_field("unlisted", ["Locked\x1bApp"])
        parsed = ck_state.parse_run_record(data)
        assert parsed is not None
        self.assertEqual(("Locked\x1bApp",), parsed.unlisted)

    def test_exactly_the_cap_is_kept(self) -> None:
        names = ["A/Crashpad/completed"] * ck_state.MAX_DISCOVERY_KEPT
        parsed = ck_state.parse_run_record(self.with_field("discovered", names))
        assert parsed is not None
        self.assertEqual(tuple(names), parsed.discovered)


class ArchiveCountsTest(unittest.TestCase):
    """Optional `archive_total`, `archive_retired`, and `archive_deleted` fields."""

    def test_round_trips_complete_and_incomplete_counts(self) -> None:
        complete = replace(
            RECORD, archive_total=142, archive_retired=14, archive_deleted=89
        )
        incomplete = replace(
            RECORD, archive_total=142, archive_retired=14, archive_deleted=None
        )
        exact = replace(RECORD, archive_total=5, archive_retired=2, archive_deleted=3)
        zero = replace(RECORD, archive_total=0, archive_retired=0, archive_deleted=0)
        for sample in (complete, incomplete, exact, zero):
            with self.subTest(sample=sample):
                raw = ck_state.record_bytes(sample)
                self.assertEqual(ck_state.parse_run_record(raw), sample)

    def test_omitted_when_none_and_backward_compatible_on_read(self) -> None:
        raw = ck_state.record_bytes(RECORD)
        obj = json.loads(raw)
        for key in ("archive_total", "archive_retired", "archive_deleted"):
            self.assertNotIn(key, obj)
        parsed = ck_state.parse_run_record(raw)
        self.assertEqual(parsed, RECORD)
        assert parsed is not None
        self.assertEqual(
            (parsed.archive_total, parsed.archive_retired, parsed.archive_deleted),
            (None, None, None),
        )

    def test_rejects_invalid_types_and_inconsistent_counts(self) -> None:
        base = json.loads(ck_state.record_bytes(RECORD))
        bad_cases: list[dict[str, object]] = [
            {"archive_total": True},
            {"archive_total": -1},
            {"archive_total": "10"},
            {"archive_total": None},
            {"archive_total": 10, "archive_retired": False},
            {"archive_total": 10, "archive_retired": -1},
            {"archive_total": 10, "archive_deleted": True},
            {"archive_total": 10, "archive_deleted": -2},
            {"archive_retired": 1},
            {"archive_deleted": 1},
            {"archive_total": 5, "archive_retired": 3, "archive_deleted": 3},
            {"archive_total": 5, "archive_retired": 6},
            {"archive_total": 5, "archive_deleted": 6},
        ]
        for extra in bad_cases:
            with self.subTest(extra=extra):
                obj = {**base, **extra}
                self.assertIsNone(ck_state.parse_run_record(json.dumps(obj).encode()))


class WindowsFieldsTest(unittest.TestCase):
    """The awake time and the count of waiting dumps, which only a Windows run records."""

    def test_both_round_trip_and_are_left_out_when_there_are_none(self) -> None:
        record = replace(RECORD, waiting=3, waiting_dumps=2, awake_s=0)
        data = ck_state.record_bytes(record)
        self.assertEqual(record, ck_state.parse_run_record(data))
        without = json.loads(ck_state.record_bytes(RECORD))
        self.assertTrue({"awake_s", "waiting_dumps"}.isdisjoint(without))

    def test_an_unusable_awake_time_is_unknown_and_loses_no_record(self) -> None:
        base = json.loads(ck_state.record_bytes(RECORD))
        for value in (True, -1, 1.5, "7", None, 10**12):
            with self.subTest(value=value):
                data = json.dumps({**base, "awake_s": value}).encode()
                self.assertEqual(RECORD, ck_state.parse_run_record(data))

    def test_the_count_of_dumps_with_no_excerpt_is_kept_and_is_part_of_the_skipped(
        self,
    ) -> None:
        record = replace(RECORD, skipped=2, no_excerpt=2)
        data = ck_state.record_bytes(record)
        self.assertEqual(record, ck_state.parse_run_record(data))
        self.assertNotIn(b"no_excerpt", ck_state.record_bytes(RECORD))
        for bad in (3, True, -1):
            with self.subTest(bad=bad):
                spoiled = {**json.loads(data), "no_excerpt": bad}
                self.assertIsNone(
                    ck_state.parse_run_record(json.dumps(spoiled).encode())
                )

    def test_more_waiting_dumps_than_waiting_files_is_malformed(self) -> None:
        base = json.loads(ck_state.record_bytes(RECORD))
        for extra in (
            {"waiting_dumps": 1},
            {"waiting": 1, "waiting_dumps": 2},
            {"waiting": 1, "waiting_dumps": True},
        ):
            with self.subTest(extra=extra):
                data = json.dumps({**base, **extra}).encode()
                self.assertIsNone(ck_state.parse_run_record(data))


if __name__ == "__main__":
    unittest.main()

"""Tests for cs_alert_record: the alert record's strict reader, its writer, and its file.

Every record here is invented: the IDs are made-up hex, the store path is a placeholder
outside any home folder, and each file lives in a temporary folder.
"""

from __future__ import annotations

import json
import os
import stat
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

import _cs_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import cs_libs

# cs_alert_record imports the shared atomic_write library, which only cs_libs' bounded
# search puts on sys.path; installing here lets this suite import alone.
cs_libs.install(Path(cs_libs.__file__))

import cs_alert_record  # noqa: E402 - needs the library path installed above
from cs_alert_record import AlertRecord, LeadMark  # noqa: E402 - as above

SIG_A = "0123456789ab"
SIG_B = "abcdef012345"
BURST = "fedcba987654"
ENTRY = "00aa11bb22cc"
FULL = AlertRecord(
    signatures=frozenset({SIG_A}),
    bursts=frozenset({BURST}),
    leads={SIG_B: 2},
    lead_marks={SIG_B: LeadMark(count=2, entry=ENTRY)},
    store="/opt/sample/signatures.toml",
    finished="2021-03-04T05:06:07+00:00",
    problem="",
    failure_notified="2021-03-04",
    reset_pending=True,
)
_IDS = st.from_regex(r"[0-9a-f]{12}", fullmatch=True)
_MARKS = st.builds(
    LeadMark, count=st.integers(min_value=0, max_value=10**6), entry=_IDS
)
_RECORDS = st.builds(
    AlertRecord,
    signatures=st.frozensets(_IDS, max_size=4),
    bursts=st.frozensets(_IDS, max_size=4),
    leads=st.dictionaries(_IDS, st.integers(min_value=0, max_value=10**6), max_size=4),
    lead_marks=st.dictionaries(_IDS, _MARKS, max_size=4),
    store=st.text(max_size=20),
    finished=st.text(max_size=20),
    problem=st.text(max_size=20),
    failure_notified=st.sampled_from(["", "2021-03-04"]),
    reset_pending=st.booleans(),
    overflow=st.sampled_from(["", f"2021-03-04 {SIG_A}"]),
)


def _document(**changes: object) -> bytes:
    """FULL's JSON with `changes` applied, a key set to `...` removed."""
    document = json.loads(cs_alert_record.record_bytes(FULL))
    for key, value in changes.items():
        if value is ...:
            del document[key]
        else:
            document[key] = value
    return json.dumps(document).encode()


class ParseTest(unittest.TestCase):
    """parse_alert_record and record_bytes."""

    def test_a_full_record_round_trips(self) -> None:
        self.assertEqual(
            cs_alert_record.parse_alert_record(cs_alert_record.record_bytes(FULL)), FULL
        )

    def test_the_empty_record_round_trips(self) -> None:
        empty = AlertRecord()
        self.assertEqual(
            cs_alert_record.parse_alert_record(cs_alert_record.record_bytes(empty)),
            empty,
        )

    def test_the_bytes_do_not_depend_on_insertion_order(self) -> None:
        one = AlertRecord(
            signatures=frozenset({SIG_A, SIG_B}),
            leads={SIG_A: 1, SIG_B: 2},
            lead_marks={SIG_A: LeadMark(1, ENTRY), SIG_B: LeadMark(2, ENTRY)},
        )
        two = AlertRecord(
            signatures=frozenset({SIG_B, SIG_A}),
            leads={SIG_B: 2, SIG_A: 1},
            lead_marks={SIG_B: LeadMark(2, ENTRY), SIG_A: LeadMark(1, ENTRY)},
        )
        self.assertEqual(
            cs_alert_record.record_bytes(one), cs_alert_record.record_bytes(two)
        )

    def test_lead_marks_follow_leads_in_the_bytes(self) -> None:
        keys = list(json.loads(cs_alert_record.record_bytes(FULL)))
        self.assertEqual(keys.index("lead_marks"), keys.index("leads") + 1)

    def test_each_mistyped_or_misshapen_field_is_refused(self) -> None:
        good_mark = {"count": 2, "entry": ENTRY}
        changes: tuple[dict[str, object], ...] = (
            {"version": 2},
            {"version": True},
            {"version": 1.0},
            {"version": ...},
            {"signatures": "x"},
            {"signatures": ["not-hex-at-all"]},
            {"signatures": ["0123456789AB"]},
            {"bursts": [1]},
            {"leads": []},
            {"leads": {"short": 1}},
            {"leads": {SIG_A: -1}},
            {"leads": {SIG_A: True}},
            {"lead_marks": ...},
            {"lead_marks": []},
            {"lead_marks": {"short": good_mark}},
            {"lead_marks": {SIG_A: 2}},
            {"lead_marks": {SIG_A: {"count": 2}}},
            {"lead_marks": {SIG_A: {**good_mark, "extra": 1}}},
            {"lead_marks": {SIG_A: {"count": -1, "entry": ENTRY}}},
            {"lead_marks": {SIG_A: {"count": True, "entry": ENTRY}}},
            {"lead_marks": {SIG_A: {"count": "2", "entry": ENTRY}}},
            {"lead_marks": {SIG_A: {"count": 2, "entry": 5}}},
            {"lead_marks": {SIG_A: {"count": 2, "entry": "short"}}},
            {"lead_marks": {SIG_A: {"count": 2, "entry": "00AA11BB22CC"}}},
            {"store": 1},
            {"finished": None},
            {"problem": []},
            {"failure_notified": "yesterday"},
            {"failure_notified": ...},
            {"reset_pending": 1},
            {"reset_pending": "true"},
            {"reset_pending": None},
            {"extra": 1},
        )
        for change in changes:
            with self.subTest(change=change):
                self.assertIsNone(
                    cs_alert_record.parse_alert_record(_document(**change))
                )

    def test_reset_pending_is_written_only_when_set(self) -> None:
        unset = replace(FULL, reset_pending=False)
        self.assertNotIn(b"reset_pending", cs_alert_record.record_bytes(unset))
        self.assertIn(b'"reset_pending": true', cs_alert_record.record_bytes(FULL))
        self.assertEqual(
            cs_alert_record.parse_alert_record(_document(reset_pending=...)), unset
        )
        self.assertEqual(
            cs_alert_record.parse_alert_record(_document(reset_pending=False)), unset
        )

    def test_text_that_is_not_one_json_object_is_refused(self) -> None:
        for data in (b"", b"{", b"[]", b"null", b"\xff\xfe", b"[" * 100_000):
            with self.subTest(data=data[:8]):
                self.assertIsNone(cs_alert_record.parse_alert_record(data))

    def test_a_record_past_the_size_bound_is_refused(self) -> None:
        data = cs_alert_record.record_bytes(FULL)
        at_bound = data + b" " * (cs_alert_record.MAX_RECORD_BYTES - len(data))
        self.assertEqual(cs_alert_record.parse_alert_record(at_bound), FULL)
        self.assertIsNone(cs_alert_record.parse_alert_record(at_bound + b" "))

    @given(st.binary(max_size=4096))
    def test_fuzz_parse_alert_record(self, data: bytes) -> None:
        result = cs_alert_record.parse_alert_record(data)
        self.assertTrue(result is None or isinstance(result, AlertRecord))

    @given(_RECORDS)
    def test_every_valid_record_round_trips(self, record: AlertRecord) -> None:
        self.assertEqual(
            cs_alert_record.parse_alert_record(cs_alert_record.record_bytes(record)),
            record,
        )


class PackedTest(unittest.TestCase):
    """A record past its bound packs its IDs, and reads back the same."""

    many = replace(FULL, signatures=frozenset(f"{n:012x}" for n in range(300)))

    def packed(self) -> bytes:
        """`many` serialized under a bound its listed form passes."""
        with mock.patch.object(cs_alert_record, "MAX_RECORD_BYTES", 4000):
            self.assertFalse(cs_alert_record.fits(self.many))
            self.assertTrue(cs_alert_record.fits_packed(self.many))
            return cs_alert_record.record_bytes(self.many)

    def test_a_packed_record_reads_back(self) -> None:
        data = self.packed()
        self.assertLess(len(data), 4000)
        self.assertEqual(cs_alert_record.parse_alert_record(data), self.many)

    def test_a_record_that_fits_is_never_packed(self) -> None:
        self.assertNotIn(b"packed", cs_alert_record.record_bytes(self.many))

    def test_packed_room_is_what_still_fits(self) -> None:
        with mock.patch.object(cs_alert_record, "MAX_RECORD_BYTES", 4000):
            room = cs_alert_record.packed_room(FULL)
            for count, fits in ((room, True), (room + 20, False)):
                ids = frozenset(f"{n:012x}" for n in range(count))
                held = replace(FULL, signatures=ids, bursts=frozenset())
                with self.subTest(count=count):
                    self.assertEqual(cs_alert_record.fits_packed(held), fits)

    def test_a_malformed_packing_or_overflow_is_refused(self) -> None:
        good = {"signatures": "AAAAAAAA", "bursts": ""}
        self.assertIsNotNone(cs_alert_record.parse_alert_record(_document(packed=good)))
        refused: tuple[dict[str, object], ...] = (
            {"packed": []},
            {"packed": {"signatures": ""}},
            {"packed": {**good, "more": ""}},
            {"packed": {**good, "bursts": 1}},
            {"packed": {**good, "bursts": "AAAA"}},
            {"packed": {**good, "bursts": "AAA*AAAA"}},
            {"packed": {**good, "bursts": "\u00e9"}},
            {"overflow": 1},
            {"overflow": ""},
            {"overflow": "2021-03-04"},
        )
        for changes in refused:
            with self.subTest(changes=changes):
                self.assertIsNone(
                    cs_alert_record.parse_alert_record(_document(**changes))
                )


class FileTest(unittest.TestCase):
    """read_alert_record and write_alert_record against a temporary state folder."""

    def setUp(self) -> None:
        """A temporary folder whose `state` child does not exist yet."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name) / "state"

    def test_a_missing_record_reads_as_empty_and_fresh(self) -> None:
        read = cs_alert_record.read_alert_record(self.state)
        self.assertEqual(
            (read.record, read.state, read.fresh),
            (AlertRecord(), cs_alert_record.READ_MISSING, True),
        )

    def test_a_malformed_record_reads_as_empty_and_fresh(self) -> None:
        self.state.mkdir()
        (self.state / cs_alert_record.RECORD_NAME).write_bytes(b"{not json")
        read = cs_alert_record.read_alert_record(self.state)
        self.assertEqual(
            (read.record, read.state, read.fresh),
            (AlertRecord(), cs_alert_record.READ_MALFORMED, True),
        )

    def test_a_written_record_reads_back_and_is_private(self) -> None:
        cs_alert_record.write_alert_record(self.state, FULL)
        read = cs_alert_record.read_alert_record(self.state)
        self.assertEqual((read.record, read.fresh), (FULL, False))
        path = self.state / cs_alert_record.RECORD_NAME
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(self.state.stat().st_mode), 0o700)

    def test_a_record_past_the_read_bound_is_never_written(self) -> None:
        # One it could not read back would reset every later run to a fresh start.
        cs_alert_record.write_alert_record(self.state, AlertRecord())
        path = self.state / cs_alert_record.RECORD_NAME
        before = path.read_bytes()
        size = len(cs_alert_record.record_bytes(FULL))
        with mock.patch.object(cs_alert_record, "MAX_RECORD_BYTES", size - 1):
            with self.assertRaises(cs_alert_record.RecordTooLarge) as caught:
                cs_alert_record.write_alert_record(self.state, FULL)
        self.assertIsInstance(caught.exception, OSError)
        self.assertEqual(path.read_bytes(), before)

    def test_a_record_exactly_at_the_read_bound_is_written(self) -> None:
        size = len(cs_alert_record.record_bytes(FULL))
        with mock.patch.object(cs_alert_record, "MAX_RECORD_BYTES", size):
            cs_alert_record.write_alert_record(self.state, FULL)
            self.assertEqual(cs_alert_record.read_alert_record(self.state).record, FULL)

    def test_a_record_that_cannot_be_read_raises(self) -> None:
        (self.state / cs_alert_record.RECORD_NAME).mkdir(parents=True)
        with self.assertRaises(OSError):
            cs_alert_record.read_alert_record(self.state)


if __name__ == "__main__":
    unittest.main()

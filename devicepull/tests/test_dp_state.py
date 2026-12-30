"""Tests for dp_state: the per-device record, written atomically and parsed as untrusted."""

from __future__ import annotations

import dataclasses
import json
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _dp_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import dp_state
from hypothesis import given
from hypothesis import strategies as st

DEVICE = dp_state.DeviceRecord(
    first_attempt="2021-03-01T00:00:00+00:00",
    last_attempt="2021-03-04T00:00:00+00:00",
    last_success="2021-03-04T00:00:00+00:00",
    files_added=2,
    error=None,
    failure=None,
)
RECORD = dp_state.RunRecord(
    finished="2021-03-04T00:00:05+00:00", devices={"device-one": DEVICE}
)


class RoundTripTest(unittest.TestCase):
    """record_bytes and parse_run_record agree; every malformed shape is refused."""

    def test_a_record_round_trips(self) -> None:
        self.assertEqual(
            dp_state.parse_run_record(dp_state.record_bytes(RECORD)), RECORD
        )

    def test_a_failed_device_round_trips(self) -> None:
        failed = dp_state.DeviceRecord(
            "2021-03-01T00:00:00+00:00",
            "2021-03-04T00:00:00+00:00",
            None,
            0,
            "the device could not be reached",
            dp_state.FAILURE_DEVICE,
        )
        record = dp_state.RunRecord("2021-03-04T00:00:05+00:00", {"d": failed})
        self.assertEqual(
            dp_state.parse_run_record(dp_state.record_bytes(record)), record
        )

    def test_a_recorded_device_type_round_trips(self) -> None:
        typed = dataclasses.replace(DEVICE, device_type="AppleTV")
        record = dp_state.RunRecord(RECORD.finished, {"device-one": typed})
        self.assertEqual(
            dp_state.parse_run_record(dp_state.record_bytes(record)), record
        )

    def test_a_record_from_before_the_device_type_reads_with_none(self) -> None:
        old = json.loads(dp_state.record_bytes(RECORD))
        del old["devices"]["device-one"]["device_type"]
        parsed = dp_state.parse_run_record(json.dumps(old).encode())
        assert parsed is not None
        self.assertIsNone(parsed.devices["device-one"].device_type)

    def test_malformed_records_are_none(self) -> None:
        good = json.loads(dp_state.record_bytes(RECORD))
        device = good["devices"]["device-one"]
        cases: dict[str, object] = {
            "list": [],
            "no finished": {"devices": {}},
            "devices not a dict": {"finished": "x", "devices": []},
            "device not a dict": {"finished": "x", "devices": {"d": 1}},
            "bad count": {
                "finished": "x",
                "devices": {"d": {**device, "files_added": -1}},
            },
            "bool count": {
                "finished": "x",
                "devices": {"d": {**device, "files_added": True}},
            },
            "bad first": {
                "finished": "x",
                "devices": {"d": {**device, "first_attempt": 1}},
            },
            "bad success": {
                "finished": "x",
                "devices": {"d": {**device, "last_success": 1}},
            },
            "bad error": {"finished": "x", "devices": {"d": {**device, "error": []}}},
            "bad failure": {
                "finished": "x",
                "devices": {"d": {**device, "failure": "x"}},
            },
            "bad type": {
                "finished": "x",
                "devices": {"d": {**device, "device_type": 3}},
            },
        }
        for label, obj in cases.items():
            with self.subTest(label):
                self.assertIsNone(dp_state.parse_run_record(json.dumps(obj).encode()))
        self.assertIsNone(dp_state.parse_run_record(b"{not json"))
        self.assertIsNone(dp_state.parse_run_record(b"[" * 100000))
        self.assertIsNone(
            dp_state.parse_run_record(b" " * (dp_state.MAX_RECORD_BYTES + 1))
        )

    @given(st.binary(max_size=400))
    def test_fuzz_parse_run_record(self, data: bytes) -> None:
        """Any bytes parse to a record or None, never an exception."""
        record = dp_state.parse_run_record(data)
        if record is not None:
            self.assertEqual(
                dp_state.parse_run_record(dp_state.record_bytes(record)), record
            )


class ShownTest(unittest.TestCase):
    """shown spells out control characters, and is a fixed point."""

    def test_control_characters_are_spelled_out(self) -> None:
        line = dp_state.shown("a\x1bb\nc")
        self.assertNotIn("\x1b", line)
        self.assertNotIn("\n", line)
        self.assertEqual(dp_state.shown(line), line)


class DiskTest(unittest.TestCase):
    """write_last_run and read_last_run against a temporary state folder."""

    def setUp(self) -> None:
        """A temporary state folder, not yet created."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name) / "state"

    def test_a_missing_record_is_none_and_not_malformed(self) -> None:
        read = dp_state.read_last_run(self.state)
        self.assertEqual((read.record, read.malformed), (None, False))

    def test_a_written_record_reads_back_private(self) -> None:
        dp_state.write_last_run(self.state, RECORD)
        self.assertEqual(dp_state.read_last_run(self.state).record, RECORD)
        path = self.state / dp_state.LAST_RUN_NAME
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.state).st_mode), 0o700)

    def test_a_malformed_record_reads_as_malformed(self) -> None:
        self.state.mkdir()
        (self.state / dp_state.LAST_RUN_NAME).write_text(
            "nope", encoding="utf-8", newline="\n"
        )
        read = dp_state.read_last_run(self.state)
        self.assertEqual((read.record, read.malformed), (None, True))

    def test_the_install_time_round_trips_privately(self) -> None:
        self.assertIsNone(dp_state.read_install_time(self.state))
        dp_state.write_install_time(self.state, "2021-03-04T05:06:07+00:00")
        self.assertEqual(
            dp_state.read_install_time(self.state), "2021-03-04T05:06:07+00:00"
        )
        path = self.state / dp_state.INSTALLED_NAME
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.state).st_mode), 0o700)

    def test_an_oversized_or_undecodable_install_time_reads_bounded(self) -> None:
        self.state.mkdir()
        path = self.state / dp_state.INSTALLED_NAME
        path.write_bytes(b"\xff\x1b" + b"9" * (dp_state.MAX_INSTALLED_BYTES * 4))
        text = dp_state.read_install_time(self.state)
        assert text is not None
        self.assertLessEqual(len(text), dp_state.MAX_INSTALLED_BYTES * 4)
        self.assertNotIn("\x1b", text)

    def test_an_unreadable_install_time_raises(self) -> None:
        (self.state / dp_state.INSTALLED_NAME).mkdir(parents=True)
        with self.assertRaises(OSError):
            dp_state.read_install_time(self.state)

    def test_a_symlink_install_time_raises(self) -> None:
        with (
            mock.patch.object(Path, "is_symlink", return_value=True),
            self.assertRaisesRegex(OSError, "is a link"),
        ):
            dp_state.read_install_time(self.state)

    def test_an_unreadable_record_raises(self) -> None:
        (self.state / dp_state.LAST_RUN_NAME).mkdir(parents=True)
        with self.assertRaises(OSError):
            dp_state.read_last_run(self.state)

    def test_recorded_types_are_each_typed_devices_type(self) -> None:
        typed = dataclasses.replace(DEVICE, device_type="iPhone")
        record = dp_state.RunRecord("x", {"a": typed, "b": DEVICE})
        dp_state.write_last_run(self.state, record)
        self.assertEqual(dp_state.recorded_types(self.state), {"a": "iPhone"})

    def test_recorded_types_are_none_without_a_readable_record(self) -> None:
        # Missing, malformed or unreadable: the rows only lose their labels.
        self.assertEqual(dp_state.recorded_types(self.state), {})
        self.state.mkdir()
        (self.state / dp_state.LAST_RUN_NAME).write_text(
            "nope", encoding="utf-8", newline="\n"
        )
        self.assertEqual(dp_state.recorded_types(self.state), {})
        (self.state / dp_state.LAST_RUN_NAME).unlink()
        (self.state / dp_state.LAST_RUN_NAME).mkdir()
        self.assertEqual(dp_state.recorded_types(self.state), {})


if __name__ == "__main__":
    unittest.main()

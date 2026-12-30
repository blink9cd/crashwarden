"""Tests for dp_listing: the `devices` answer, as the app reads it."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import dp_config
import dp_folder
import dp_listing
import dp_problem
import dp_state

OLD = "2021-03-01T00:00:00+00:00"
NEW = "2021-03-04T05:06:07+00:00"
PENDING = "ERROR: Could not connect to lockdownd, error code -19"
ROOT = Path("/invented/devices")
HOME = Path("/invented/home")
CONFIG = dp_config.Config(
    devices=(
        dp_config.Device("tv-0001", ROOT / "tv", name="Living room"),
        dp_config.Device("phone-0002", ROOT / "phone", dp_config.ROUTE_AUTO),
        dp_config.Device("tablet-0003", ROOT / "tablet", enabled=False),
    ),
    stale_days=7,
    timeout_seconds=120,
)
RECORD = dp_state.RunRecord(
    NEW,
    {
        "tv-0001": dp_state.DeviceRecord(OLD, NEW, NEW, 3, None, None, "AppleTV"),
        "phone-0002": dp_state.DeviceRecord(
            OLD, NEW, None, 0, PENDING, dp_state.FAILURE_DEVICE, "iPhone 12 mini"
        ),
    },
)
UNTRIED = {
    "last_attempt": None,
    "last_success": None,
    "files_added": 0,
    "problem": None,
    "detail": None,
}


class ListingTest(unittest.TestCase):
    """`listing` over a temporary state folder."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)
        there = mock.patch.object(dp_folder, "problem", return_value=None)
        there.start()
        self.addCleanup(there.stop)

    def listing(self) -> dict[str, object]:
        return dp_listing.listing(
            CONFIG, self.state, home=HOME, running=False, agent="on"
        )

    def test_the_whole_contract_for_copied_failed_and_never_tried(self) -> None:
        dp_state.write_last_run(self.state, RECORD)
        wanted = {
            "ok": True,
            "running": False,
            "agent": "on",
            "devices": [
                {
                    "id": "tv-0001",
                    "label": "Living room",
                    "enabled": True,
                    "route": "devicectl",
                    "destination": "/invented/devices/tv",
                    "last_attempt": NEW,
                    "last_success": NEW,
                    "files_added": 3,
                    "problem": None,
                    "detail": None,
                },
                {
                    "id": "phone-0002",
                    "label": "iPhone 12 mini",
                    "enabled": True,
                    "route": "auto",
                    "destination": "/invented/devices/phone",
                    "last_attempt": NEW,
                    "last_success": None,
                    "files_added": 0,
                    "problem": dp_problem.TRUST,
                    "detail": PENDING,
                },
                {
                    "id": "tablet-0003",
                    "label": "Device ending 0003",
                    "enabled": False,
                    "route": "devicectl",
                    "destination": "/invented/devices/tablet",
                    **UNTRIED,
                },
            ],
        }
        self.assertEqual(json.loads(json.dumps(self.listing())), wanted)

    def test_no_record_and_a_malformed_one_list_every_device_untried(self) -> None:
        for data in (None, b"{ not a record"):
            if data is not None:
                (self.state / dp_state.LAST_RUN_NAME).write_bytes(data)
            with self.subTest(data):
                rows = self.listing()["devices"]
                assert isinstance(rows, list)
                self.assertEqual(
                    [row["id"] for row in rows], [d.id for d in CONFIG.devices]
                )
                for row in rows:
                    self.assertEqual({key: row[key] for key in UNTRIED}, UNTRIED)

    def test_a_record_that_cannot_be_read_raises(self) -> None:
        (self.state / dp_state.LAST_RUN_NAME).mkdir()
        with self.assertRaises(OSError):
            self.listing()

    def test_a_recorded_failure_is_shown_with_its_control_characters_spelled_out(
        self,
    ) -> None:
        # The record is a file anyone running as this user can write, so it is untrusted.
        entry = dp_state.DeviceRecord(
            OLD, NEW, None, 0, "strange\x1b[2J", dp_state.FAILURE_DEVICE
        )
        dp_state.write_last_run(self.state, dp_state.RunRecord(NEW, {"tv-0001": entry}))
        rows = self.listing()["devices"]
        assert isinstance(rows, list)
        shown = dp_state.shown("strange\x1b[2J")
        self.assertEqual(rows[0]["detail"], shown)
        self.assertEqual(rows[0]["problem"], dp_problem.sentence(shown, "device"))
        for key in ("problem", "detail"):
            self.assertNotIn("\x1b", rows[0][key])

    def test_an_unknown_running_and_no_devices_are_passed_through(self) -> None:
        empty = dp_config.Config((), 7, 120)
        self.assertEqual(
            dp_listing.listing(
                empty, self.state, home=HOME, running=None, agent="unknown"
            ),
            {"ok": True, "running": None, "agent": "unknown", "devices": []},
        )


class LabelTest(unittest.TestCase):
    """A label holds no control or format character, wherever it came from."""

    def test_the_name_then_the_type_then_the_end_of_the_id(self) -> None:
        named = dp_config.Device("phone-0002", ROOT, name="Mine")
        bare = dp_config.Device("phone-0002", ROOT)
        self.assertEqual(dp_listing.label(named, "iPhone"), "Mine")
        self.assertEqual(dp_listing.label(bare, "iPhone"), "iPhone")
        self.assertEqual(dp_listing.label(bare, None), "Device ending 0002")

    def test_every_source_is_cleaned(self) -> None:
        bare = dp_config.Device("phone-0\u202e02", ROOT)
        self.assertEqual(dp_listing.label(bare, "i\u202ePhone\x07"), "iPhone")
        self.assertEqual(dp_listing.label(bare, "\u200b"), "Device ending 002")


if __name__ == "__main__":
    unittest.main()

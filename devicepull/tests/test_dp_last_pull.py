"""Tests for dp_status's `last pull` row: the newest copy among the switched-on devices.

Every device and time is invented. The row names no device, only a time or `never`.
"""

from __future__ import annotations

import unittest
from pathlib import Path

import dp_config
import dp_state
import dp_status_rows

#: Two copy times in different offsets: the first is the later instant (13:00 UTC).
_LATER = "2021-03-09T08:00:00-05:00"
_EARLIER = "2021-03-09T12:00:00+00:00"


def _entry(success: str | None) -> dp_state.DeviceRecord:
    """A device record whose last success is `success`."""
    return dp_state.DeviceRecord(_EARLIER, _EARLIER, success, 1, None, None)


def _device(device_id: str, *, enabled: bool = True) -> dp_config.Device:
    """An invented configured device."""
    return dp_config.Device(device_id, Path(f"/in/{device_id}"), enabled=enabled)


def _record(**successes: str | None) -> dp_state.RunRecord:
    """A record holding one entry per keyword: the device's id and its last success."""
    devices = {device_id: _entry(when) for device_id, when in successes.items()}
    return dp_state.RunRecord(_EARLIER, devices)


class LastPullTest(unittest.TestCase):
    """The row's value: the newest switched-on copy, else every device's, else never."""

    def row(
        self, devices: tuple[dp_config.Device, ...], record: dp_state.RunRecord | None
    ) -> tuple[str, str]:
        """The row, checked to be labeled `last pull`."""
        row = dp_status_rows.last_pull_row(devices, record)
        self.assertEqual(row[0], dp_status_rows.LAST_PULL_LABEL)
        self.assertEqual(row[0], "last pull")
        return row

    def test_the_newest_copy_among_switched_on_devices_by_instant(self) -> None:
        devices = (_device("AAAA"), _device("BBBB"))
        row = self.row(devices, _record(AAAA=_EARLIER, BBBB=_LATER))
        self.assertEqual(row, ("last pull", _LATER))

    def test_a_switched_off_device_is_left_out_while_another_is_on(self) -> None:
        devices = (_device("AAAA"), _device("BBBB", enabled=False))
        row = self.row(devices, _record(AAAA=_EARLIER, BBBB=_LATER))
        self.assertEqual(row[1], _EARLIER)

    def test_every_device_counts_when_none_is_switched_on(self) -> None:
        devices = (_device("AAAA", enabled=False), _device("BBBB", enabled=False))
        row = self.row(devices, _record(AAAA=_LATER, BBBB=_EARLIER))
        self.assertEqual(row[1], _LATER)

    def test_never_without_a_record(self) -> None:
        self.assertEqual(self.row((_device("AAAA"),), None)[1], "never")

    def test_never_when_no_device_was_copied(self) -> None:
        row = self.row((_device("AAAA"), _device("BBBB")), _record(AAAA=None))
        self.assertEqual(row[1], dp_status_rows.NEVER_PULLED)
        self.assertEqual(row[1], "never")

    def test_never_without_configured_devices(self) -> None:
        self.assertEqual(self.row((), _record(AAAA=_LATER))[1], "never")

    def test_a_time_that_cannot_be_read_is_passed_over(self) -> None:
        devices = (_device("AAAA"), _device("BBBB"), _device("CCCC"))
        record = _record(AAAA="not a time", BBBB=_EARLIER, CCCC="2021-03-09T12:00:00")
        self.assertEqual(self.row(devices, record)[1], _EARLIER)

    def test_the_row_never_names_a_device(self) -> None:
        devices = (_device("SECRETID"),)
        row = self.row(devices, _record(SECRETID=_LATER))
        self.assertNotIn("SECRETID", "".join(row))


if __name__ == "__main__":
    unittest.main()

"""Tests for dp_discover: which kinds of device it offers.

A fake runner answers for devicectl and idevice_id: no test runs either, or reaches a device.
"""

from __future__ import annotations

import json
import subprocess
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

import dp_discover

PHONE = "00000000-00000000000000AA"
OTHER = "00000000-00000000000000BB"
CORE = "00000000-0000-0000-0000-000000000001"


def _entry(udid: str = PHONE, **hardware: object) -> dict[str, object]:
    """One invented devicectl entry with the given `hardwareProperties`."""
    return {"identifier": CORE, "hardwareProperties": {"udid": udid, **hardware}}


def _found(listed: Sequence[object], usb: Sequence[str] = ()) -> list[str]:
    """The ids offered when devicectl lists `listed` and idevice_id lists `usb`."""

    def run(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
        del timeout
        args = list(argv)
        if "--json-output" not in args:
            return subprocess.CompletedProcess(args, 0, "\n".join(usb), "")
        answer = json.dumps({"result": {"devices": list(listed)}})
        Path(args[args.index("--json-output") + 1]).write_bytes(answer.encode())
        return subprocess.CompletedProcess(args, 0, "", "")

    tool = "/invented/idevice_id"
    with mock.patch.object(dp_discover, "find_idevice_id", return_value=tool):
        found, _ok, _tool, _list_tool = dp_discover.discover_devices(
            runner=run, locate=lambda _configured: None, path_env=""
        )
    return [device.udid for device in found]


class OfferedKindsTest(unittest.TestCase):
    """Only physical iPhones, iPads and Apple TVs are offered."""

    def test_physical_phones_tablets_and_apple_tvs_are_offered(self) -> None:
        for platform in ("iOS", "iPadOS", "tvOS", "IOS"):
            for reality in ("physical", "Physical"):
                with self.subTest(platform=platform, reality=reality):
                    entry = _entry(platform=platform, reality=reality)
                    self.assertEqual(_found([entry]), [PHONE])

    def test_an_entry_without_the_fields_is_offered(self) -> None:
        for hardware in ({}, {"platform": "", "reality": 3}, {"platform": None}):
            with self.subTest(hardware):
                self.assertEqual(_found([_entry(**hardware)]), [PHONE])

    def test_simulators_and_other_kinds_are_left_out_of_both_listings(self) -> None:
        for hardware in (
            {"deviceType": "iPhone", "platform": "iOS", "reality": "simulated"},
            {"reality": "Simulated"},
            {"platform": "watchOS", "reality": "physical"},
            {"platform": "visionOS"},
            {"platform": "macOS"},
        ):
            with self.subTest(hardware):
                entry = _entry(**hardware)
                self.assertEqual(_found([entry]), [])
                # idevice_id naming it too must not bring it back.
                self.assertEqual(_found([entry], [PHONE.lower(), OTHER]), [OTHER])


if __name__ == "__main__":
    unittest.main()

"""Tests for dp_run's two routes: devicectl, and idevicecrashreport for an iPhone or iPad.

A fake runner stands in for every tool: it answers devicectl's list and copy, and
idevicecrashreport's copy, by writing invented nested reports into the folder each command
names, or by failing, and ideviceinfo's type read with an invented device class. The locator is a fake too, so no test runs either real tool, searches
this Mac's PATH, or reaches a device.
"""

from __future__ import annotations

import dataclasses
import json
import subprocess
import tempfile
import unittest
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path

import dp_config
import dp_device_type
import dp_devicectl
import dp_idevice
import dp_run

NOW = datetime(2021, 3, 4, 5, 6, 7, tzinfo=timezone.utc)
EXE = "/opt/example/bin/idevicecrashreport"
INFO = "/opt/example/bin/ideviceinfo"
TREE = {"Retired/a.ips": b"1", "b.ips.synced": b"2"}
DEVICECTL = dp_config.ROUTE_DEVICECTL
IDEVICE = dp_config.ROUTE_IDEVICECRASHREPORT


def _argument(argv: Sequence[str], option: str) -> str:
    """The value following `option` in `argv`."""
    return argv[list(argv).index(option) + 1]


def _write_tree(folder: Path) -> None:
    """Write the invented nested copy into `folder`."""
    for relative, data in TREE.items():
        path = folder / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def _listing(**modes: str) -> bytes:
    """devicectl's list JSON naming each device id with its cached Developer Mode status."""
    devices = [
        {
            "hardwareProperties": {"udid": udid},
            "deviceProperties": {"developerModeStatus": mode},
        }
        for udid, mode in modes.items()
    ]
    return json.dumps({"result": {"devices": devices}}).encode()


def _typed_listing(**models: str) -> bytes:
    """devicectl's list JSON naming each device id with its marketing name."""
    devices = [
        {"hardwareProperties": {"udid": udid, "marketingName": model}}
        for udid, model in models.items()
    ]
    return json.dumps({"result": {"devices": devices}}).encode()


class FakeTools:
    """devicectl and idevicecrashreport, answered from prepared outcomes per device.

    `devicectl` and `usb` / `network` map a device id to a CompletedProcess (exit 0
    writes the tree) or an exception; a device not named succeeds. `types` maps a device
    id to the device class ideviceinfo answers, or an exception; one not named is an iPhone.
    """

    def __init__(
        self,
        *,
        listing: bytes | None = None,
        devicectl: dict[str, subprocess.CompletedProcess[str]] | None = None,
        usb: dict[str, subprocess.CompletedProcess[str] | BaseException] | None = None,
        network: dict[str, subprocess.CompletedProcess[str] | BaseException]
        | None = None,
        types: dict[str, str | BaseException] | None = None,
    ) -> None:
        self.listing = listing
        self.types = types or {}
        self.devicectl = devicectl or {}
        self.usb = usb or {}
        self.network = network or {}
        self.calls: list[list[str]] = []
        self.timeouts: list[float] = []

    def __call__(
        self, argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """Answer one call by its program."""
        self.calls.append(list(argv))
        self.timeouts.append(timeout)
        if argv[0] == EXE:
            return self._idevice(list(argv))
        if argv[0] == INFO:
            return self._info(list(argv))
        if argv[2] == "list":
            if self.listing is None:
                return subprocess.CompletedProcess(argv, 1, "", "ERROR: no list\n")
            Path(_argument(argv, "--json-output")).write_bytes(self.listing)
            return subprocess.CompletedProcess(argv, 0, "", "")
        done = self.devicectl.get(
            _argument(argv, "--device"), subprocess.CompletedProcess(argv, 0, "", "")
        )
        if done.returncode == 0:
            _write_tree(Path(_argument(argv, "--destination")))
        return done

    def _idevice(self, argv: list[str]) -> subprocess.CompletedProcess[str]:
        """Answer one idevicecrashreport call from the USB or network outcomes."""
        table = self.network if "-n" in argv else self.usb
        answer = table.get(
            _argument(argv, "-u"), subprocess.CompletedProcess(argv, 0, "", "")
        )
        if isinstance(answer, BaseException):
            raise answer
        if answer.returncode == 0:
            _write_tree(Path(argv[-1]))
        return answer

    def _info(self, argv: list[str]) -> subprocess.CompletedProcess[str]:
        """Answer one ideviceinfo type read from `types`."""
        answer = self.types.get(_argument(argv, "-u"), "iPhone")
        if isinstance(answer, BaseException):
            raise answer
        return subprocess.CompletedProcess(argv, 0, f"{answer}\n", "")

    def info_calls(self) -> list[list[str]]:
        """Every ideviceinfo argv received."""
        return [argv for argv in self.calls if argv[0] == INFO]

    def idevice_calls(self) -> list[list[str]]:
        """Every idevicecrashreport argv received."""
        return [argv for argv in self.calls if argv[0] == EXE]

    def programs(self) -> list[str]:
        """Each call's program: `devices` (the list) or `copy` for devicectl.

        A call to idevicecrashreport reads as `idevice`, and one to ideviceinfo as `info`.
        """
        named = {EXE: "idevice", INFO: "info"}
        return [named[a[0]] if a[0] in named else a[3] for a in self.calls]


def _failed(err: str) -> subprocess.CompletedProcess[str]:
    """A tool call that failed with `err` on stderr."""
    return subprocess.CompletedProcess(["tool"], 1, "", err)


class RoutesTest(unittest.TestCase):
    """run_once over devices on each route, against temporary folders."""

    def setUp(self) -> None:
        """A state folder and a destination per invented device."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = self.root / "state"
        self.located: list[Path | None] = []
        #: Every idevicecrashreport argv any test's runner received, pinned at the end.
        self.all_idevice: list[list[str]] = []

    def device(self, device_id: str, route: str) -> dp_config.Device:
        """A device on `route` with its own fresh destination."""
        destination = self.root / device_id
        destination.mkdir()
        return dp_config.Device(device_id, destination, route)

    def run_once(
        self,
        tools: FakeTools,
        *devices: dp_config.Device,
        executable: str | None = EXE,
        configured: Path | None = None,
    ) -> dp_run.RunResult:
        """Run once over `devices`; the locator answers `executable`."""

        def locate(path: Path | None) -> str | None:
            self.located.append(path)
            return executable

        config = dp_config.Config(devices, 7, 90, configured)
        result = dp_run.run_once(
            config, self.state, runner=tools, now=lambda: NOW, locate=locate
        )
        assert result is not None
        self.all_idevice.extend(tools.idevice_calls())
        return result

    def tearDown(self) -> None:
        """The -k pin: no call in any test may remove a report from a device."""
        for argv in self.all_idevice:
            self.assertIn("-k", argv)
            self.assertNotIn("--remove-all", argv)

    def contents(self, device: dp_config.Device) -> dict[str, bytes]:
        """The files flattened into `device`'s destination."""
        return {p.name: p.read_bytes() for p in device.destination.iterdir()}

    def work_dirs(self) -> list[Path]:
        """Temporary folders left in the state folder."""
        return [p for p in self.state.iterdir() if p.name.startswith("work-")]

    # --- idevicecrashreport ------------------------------------------------------------

    def test_an_idevicecrashreport_device_is_copied_and_flattened(self) -> None:
        phone = self.device("phone", IDEVICE)
        tools = FakeTools()
        configured = Path("/opt/chosen/idevicecrashreport")
        result = self.run_once(tools, phone, configured=configured)
        self.assertEqual(
            [(o.kind, o.added) for o in result.outcomes], [(dp_run.COPIED, 2)]
        )
        # The `.synced` suffix is gone, so crashkeep sees an `.ips` report.
        self.assertEqual(self.contents(phone), {"a.ips": b"1", "b.ips": b"2"})
        # Only idevicecrashreport ran: no devicectl preflight for an idevice-only config.
        self.assertEqual(tools.programs(), ["idevice", "info"])
        self.assertEqual(self.located, [configured])
        target = Path(tools.calls[0][-1])
        self.assertEqual(target.parent.parent, self.state)
        self.assertEqual(self.work_dirs(), [])

    def test_the_executable_is_located_once_per_run(self) -> None:
        devices = (self.device("phone", IDEVICE), self.device("pad", IDEVICE))
        result = self.run_once(FakeTools(), *devices)
        self.assertEqual([o.kind for o in result.outcomes], [dp_run.COPIED] * 2)
        self.assertEqual(self.located, [None])

    def test_a_devicectl_only_config_never_locates_idevicecrashreport(self) -> None:
        self.run_once(FakeTools(), self.device("tv", DEVICECTL))
        self.assertEqual(self.located, [])

    def test_not_found_is_recorded_like_an_unreachable_device(self) -> None:
        phone = self.device("phone", IDEVICE)
        tools = FakeTools()
        result = self.run_once(tools, phone, executable=None)
        self.assertEqual(
            [(o.kind, o.error) for o in result.outcomes],
            [(dp_run.UNREACHABLE, dp_idevice.NOT_FOUND)],
        )
        self.assertIn("brew", dp_idevice.NOT_FOUND.lower())
        self.assertFalse(result.failed)
        self.assertEqual(tools.calls, [])
        self.assertEqual(self.work_dirs(), [])

    def test_a_usb_failure_falls_back_to_the_network(self) -> None:
        phone = self.device("phone", IDEVICE)
        tools = FakeTools(usb={"phone": _failed("No device found.\n")})
        result = self.run_once(tools, phone)
        self.assertEqual([o.kind for o in result.outcomes], [dp_run.COPIED])
        self.assertEqual(["-n" in argv for argv in tools.calls], [False, True, True])
        self.assertEqual(self.contents(phone), {"a.ips": b"1", "b.ips": b"2"})

    def test_both_failing_is_unreachable_with_each_reason(self) -> None:
        phone = self.device("phone", IDEVICE)
        expired = subprocess.TimeoutExpired([EXE], 120)
        tools = FakeTools(
            usb={"phone": _failed("No device found.\n")}, network={"phone": expired}
        )
        result = self.run_once(tools, phone)
        outcome = result.outcomes[0]
        self.assertEqual(outcome.kind, dp_run.UNREACHABLE)
        self.assertIn("No device found.", outcome.error or "")
        self.assertIn("did not finish within", outcome.error or "")
        self.assertEqual(self.contents(phone), {})
        self.assertFalse(result.failed)
        self.assertEqual(self.work_dirs(), [])

    def test_a_usb_timeout_still_tries_the_network(self) -> None:
        phone = self.device("phone", IDEVICE)
        tools = FakeTools(usb={"phone": subprocess.TimeoutExpired([EXE], 120)})
        result = self.run_once(tools, phone)
        self.assertEqual([o.kind for o in result.outcomes], [dp_run.COPIED])
        self.assertEqual(len(tools.idevice_calls()), 2)

    # --- devicectl ---------------------------------------------------------------------

    def test_a_stale_disabled_status_no_longer_skips_the_copy(self) -> None:
        # The cached status read "disabled" while Developer Mode was on: the copy works.
        phone = self.device("phone", DEVICECTL)
        tools = FakeTools(listing=_listing(phone="disabled"))
        result = self.run_once(tools, phone)
        self.assertEqual([o.kind for o in result.outcomes], [dp_run.COPIED])
        self.assertEqual(tools.programs(), ["devices", "copy"])
        self.assertEqual(self.contents(phone), {"a.ips": b"1", "b.ips": b"2"})

    def test_a_device_missing_from_the_list_is_still_attempted(self) -> None:
        tv = self.device("tv", DEVICECTL)
        tools = FakeTools(listing=_listing(other="enabled"))
        result = self.run_once(tools, tv)
        self.assertEqual([o.kind for o in result.outcomes], [dp_run.COPIED])
        self.assertEqual(tools.programs(), ["devices", "copy"])

    def test_a_failed_copy_with_a_cached_disabled_status_keeps_its_line(self) -> None:
        phone = self.device("phone", DEVICECTL)
        tools = FakeTools(
            listing=_listing(phone="disabled"),
            devicectl={"phone": _failed("ERROR: no route\n")},
        )
        result = self.run_once(tools, phone)
        note = dp_devicectl.CACHED_OFF_NOTE
        self.assertEqual(
            [(o.kind, o.error) for o in result.outcomes],
            [(dp_run.UNREACHABLE, f"ERROR: no route; {note}")],
        )

    def test_a_12040_failure_gets_the_hint_without_a_cached_status(self) -> None:
        phone = self.device("phone", DEVICECTL)
        tools = FakeTools(
            listing=_listing(phone="enabled"),
            devicectl={"phone": _failed("ERROR: failed (CoreDeviceError 12040)\n")},
        )
        result = self.run_once(tools, phone)
        self.assertEqual(result.outcomes[0].error, dp_devicectl.DEVELOPER_MODE_HINT)

    def test_an_ordinary_failure_with_an_enabled_status_keeps_its_line(self) -> None:
        tv = self.device("tv", DEVICECTL)
        tools = FakeTools(
            listing=_listing(tv="enabled"),
            devicectl={"tv": _failed("ERROR: no route\n")},
        )
        result = self.run_once(tools, tv)
        self.assertEqual(result.outcomes[0].error, "ERROR: no route")

    def test_a_mixed_config_lists_once_and_runs_each_route(self) -> None:
        tv, phone = self.device("tv", DEVICECTL), self.device("phone", IDEVICE)
        tools = FakeTools(listing=_listing(tv="enabled"))
        result = self.run_once(tools, tv, phone)
        self.assertEqual([o.kind for o in result.outcomes], [dp_run.COPIED] * 2)
        self.assertEqual(tools.programs(), ["devices", "copy", "idevice", "info"])
        self.assertEqual(self.contents(tv), self.contents(phone))

    def test_a_route_used_only_by_a_switched_off_device_is_never_asked(self) -> None:
        tv = dataclasses.replace(self.device("tv", DEVICECTL), enabled=False)
        phone = self.device("phone", IDEVICE)
        tools = FakeTools(listing=_listing(tv="enabled"))
        result = self.run_once(tools, tv, phone)
        self.assertEqual(
            [o.kind for o in result.outcomes], [dp_run.SWITCHED_OFF, dp_run.COPIED]
        )
        self.assertEqual(tools.programs(), ["idevice", "info"])
        off_phone = dataclasses.replace(self.device("pad", IDEVICE), enabled=False)
        self.located.clear()
        self.run_once(FakeTools(), self.device("box", DEVICECTL), off_phone)
        self.assertEqual(self.located, [])

    # --- the device type each successful pull records ----------------------------------

    def recorded(self, result: dp_run.RunResult, device_id: str) -> str | None:
        """The type `result`'s record holds for `device_id`."""
        return result.record.devices[device_id].device_type

    def test_an_idevice_pull_records_the_device_class(self) -> None:
        tools = FakeTools(types={"phone": "iPad"})
        result = self.run_once(tools, self.device("phone", IDEVICE))
        self.assertEqual(self.recorded(result, "phone"), "iPad")
        self.assertEqual(
            tools.info_calls(), [[INFO, "-u", "phone", "-k", "DeviceClass"]]
        )
        self.assertEqual(tools.timeouts[-1], dp_device_type.TYPE_TIMEOUT_S)

    def test_an_idevice_pull_takes_the_model_from_the_run_s_devicectl_list(
        self,
    ) -> None:
        tv, phone = self.device("tv", DEVICECTL), self.device("phone", IDEVICE)
        listing = _typed_listing(tv="Apple TV 4K", phone="iPhone 16 Pro")
        tools = FakeTools(listing=listing)
        result = self.run_once(tools, tv, phone)
        self.assertEqual(self.recorded(result, "phone"), "iPhone 16 Pro")
        # The listed model is enough: no ideviceinfo call is made for it.
        self.assertEqual(tools.info_calls(), [])

    def test_a_phone_the_list_does_not_name_falls_back_to_ideviceinfo(self) -> None:
        tv, phone = self.device("tv", DEVICECTL), self.device("phone", IDEVICE)
        tools = FakeTools(
            listing=_typed_listing(tv="Apple TV 4K"), types={"phone": "iPad"}
        )
        result = self.run_once(tools, tv, phone)
        self.assertEqual(self.recorded(result, "phone"), "iPad")

    def test_a_network_pull_reads_the_type_over_the_network(self) -> None:
        tools = FakeTools(usb={"phone": _failed("No device found.\n")})
        self.run_once(tools, self.device("phone", IDEVICE))
        self.assertIn("-n", tools.info_calls()[0])

    def test_a_failed_type_read_keeps_the_last_type_and_the_pull(self) -> None:
        phone = self.device("phone", IDEVICE)
        self.run_once(FakeTools(types={"phone": "iPad"}), phone)
        expired = subprocess.TimeoutExpired([INFO], 10)
        result = self.run_once(FakeTools(types={"phone": expired}), phone)
        self.assertEqual([o.kind for o in result.outcomes], [dp_run.COPIED])
        self.assertEqual(self.recorded(result, "phone"), "iPad")

    def test_an_unreachable_device_keeps_its_type_and_asks_nothing(self) -> None:
        phone = self.device("phone", IDEVICE)
        self.run_once(FakeTools(), phone)
        down = _failed("No device found.\n")
        tools = FakeTools(usb={"phone": down}, network={"phone": down})
        result = self.run_once(tools, phone)
        self.assertEqual(result.outcomes[0].kind, dp_run.UNREACHABLE)
        self.assertEqual(self.recorded(result, "phone"), "iPhone")
        self.assertEqual(tools.info_calls(), [])

    def test_a_devicectl_pull_records_the_listed_model_with_no_extra_call(self) -> None:
        tv = self.device("tv", DEVICECTL)
        tools = FakeTools(listing=_typed_listing(tv="Apple TV 4K"))
        result = self.run_once(tools, tv)
        self.assertEqual(self.recorded(result, "tv"), "Apple TV 4K")
        self.assertEqual(tools.programs(), ["devices", "copy"])
        # A later run with no listing keeps the type the earlier one recorded.
        result = self.run_once(FakeTools(), tv)
        self.assertEqual(self.recorded(result, "tv"), "Apple TV 4K")

    def test_a_failed_devicectl_copy_records_no_new_type(self) -> None:
        tv = self.device("tv", DEVICECTL)
        tools = FakeTools(
            listing=_typed_listing(tv="Apple TV 4K"),
            devicectl={"tv": _failed("ERROR: no route\n")},
        )
        self.assertIsNone(self.recorded(self.run_once(tools, tv), "tv"))


if __name__ == "__main__":
    unittest.main()

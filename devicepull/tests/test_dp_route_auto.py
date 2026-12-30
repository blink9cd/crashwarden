"""Tests for `route = "auto"`: devicectl first, then idevicecrashreport when it fails.

The tools are test_dp_routes' fakes, so no test runs a real tool or reaches a device;
doctor's check runs through main() with a fake discovery runner. Every id is invented.
"""

from __future__ import annotations

import dataclasses
import json
import subprocess
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path

import dp_agent  # noqa: F401 - puts the shared libraries on sys.path, so it comes first
import dp_config
import dp_run
import dp_state
from _dp_cli_case import CliCase
from test_dp_routes import EXE, NOW, FakeTools, _failed

AUTO = dp_config.ROUTE_AUTO


class AutoRouteTest(unittest.TestCase):
    """run_once over an auto device, each route's outcome in turn."""

    def setUp(self) -> None:
        """A state folder under a temporary root."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = self.root / "state"

    def device(self, device_id: str, route: str) -> dp_config.Device:
        """A device on `route` with its own fresh destination."""
        destination = self.root / device_id
        destination.mkdir()
        return dp_config.Device(device_id, destination, route)

    def run_once(
        self, tools: FakeTools, *devices: dp_config.Device, executable: str | None = EXE
    ) -> dp_run.RunResult:
        """Run once over `devices`; the locator answers `executable`."""
        config = dp_config.Config(devices, 7, 90, None)
        result = dp_run.run_once(
            config,
            self.state,
            runner=tools,
            now=lambda: NOW,
            locate=lambda _configured: executable,
        )
        assert result is not None
        # The -k pin, as test_dp_routes holds it: no call removes a report.
        for argv in tools.idevice_calls():
            self.assertIn("-k", argv)
            self.assertNotIn("--remove-all", argv)
        return result

    def contents(self, device: dp_config.Device) -> dict[str, bytes]:
        """The files flattened into `device`'s destination."""
        return {p.name: p.read_bytes() for p in device.destination.iterdir()}

    def work_dirs(self) -> list[Path]:
        """Temporary folders left in the state folder."""
        return [p for p in self.state.iterdir() if p.name.startswith("work-")]

    def test_auto_is_a_route_and_the_default_is_unchanged(self) -> None:
        self.assertIn(AUTO, dp_config.ROUTES)
        config = dp_config.parse_config(
            f'[[devices]]\nid = "phone"\ndestination = "{self.root}"\nroute = "auto"\n',
            home=self.root,
            base=self.root,
        )
        self.assertEqual(config.devices[0].route, AUTO)
        self.assertEqual(
            dp_config.Device("x", self.root).route, dp_config.ROUTE_DEVICECTL
        )

    def test_devicectl_copying_needs_no_fallback(self) -> None:
        phone = self.device("phone", AUTO)
        tools = FakeTools()
        result = self.run_once(tools, phone)
        (outcome,) = result.outcomes
        self.assertEqual((outcome.kind, outcome.via), (dp_run.COPIED, "devicectl"))
        self.assertIsNone(outcome.fallback)
        self.assertEqual(tools.idevice_calls(), [])
        self.assertIn("devices", tools.programs())
        self.assertEqual(
            dp_run.outcome_line(outcome),
            "phone: copied via devicectl, 2 new, 0 already there, 0 skipped",
        )

    def test_devicectl_failing_falls_back_to_idevicecrashreport(self) -> None:
        phone = self.device("phone", AUTO)
        tools = FakeTools(devicectl={"phone": _failed("ERROR: Developer Mode off\n")})
        result = self.run_once(tools, phone)
        (outcome,) = result.outcomes
        self.assertEqual(outcome.kind, dp_run.COPIED)
        self.assertEqual(outcome.via, "idevicecrashreport")
        self.assertEqual(self.contents(phone), {"a.ips": b"1", "b.ips": b"2"})
        self.assertEqual(
            dp_run.outcome_line(outcome),
            "phone: copied via idevicecrashreport (devicectl: ERROR: Developer Mode off), "
            "2 new, 0 already there, 0 skipped",
        )
        record = result.record.devices["phone"]
        self.assertIsNone(record.error)
        self.assertIsNotNone(record.last_success)
        self.assertEqual(self.work_dirs(), [])

    def test_both_failing_keeps_every_half_within_the_reason_cap(self) -> None:
        phone = self.device("phone", AUTO)
        long = "x" * 400 + "\n"
        tools = FakeTools(
            devicectl={"phone": _failed("D" + long)},
            usb={"phone": _failed("U" + long)},
            network={"phone": _failed("N" + long)},
        )
        result = self.run_once(tools, phone)
        (outcome,) = result.outcomes
        self.assertEqual(outcome.kind, dp_run.UNREACHABLE)
        error = outcome.error or ""
        self.assertLessEqual(len(error), dp_state.MAX_REASON_CHARS)
        self.assertTrue(error.startswith("devicectl: Dxxx"), error)
        self.assertIn("; idevicecrashreport: over USB: Uxxx", error)
        self.assertIn("; over the network: Nxxx", error)
        self.assertFalse(error.endswith(dp_state.CLIPPED_MARK + "x"), error)

    def test_short_reasons_are_kept_whole(self) -> None:
        phone = self.device("phone", AUTO)
        tools = FakeTools(
            devicectl={"phone": _failed("ERROR: asleep\n")},
            usb={"phone": _failed("no USB\n")},
            network={"phone": _failed("lockdownd -8\n")},
        )
        (outcome,) = self.run_once(tools, phone).outcomes
        self.assertEqual(
            outcome.error,
            "devicectl: ERROR: asleep; idevicecrashreport: over USB: no USB; "
            "over the network: lockdownd -8",
        )

    def test_no_idevicecrashreport_executable_is_the_second_half(self) -> None:
        phone = self.device("phone", AUTO)
        tools = FakeTools(devicectl={"phone": _failed("ERROR: asleep\n")})
        (outcome,) = self.run_once(tools, phone, executable=None).outcomes
        self.assertEqual(outcome.kind, dp_run.UNREACHABLE)
        self.assertEqual(
            outcome.error,
            "devicectl: ERROR: asleep; idevicecrashreport: "
            "idevicecrashreport not found; install libimobiledevice "
            "(Homebrew: libimobiledevice)",
        )

    def test_explicit_routes_name_no_route_in_their_line(self) -> None:
        tv = self.device("tv", dp_config.ROUTE_DEVICECTL)
        (outcome,) = self.run_once(FakeTools(), tv).outcomes
        self.assertIsNone(outcome.via)
        self.assertEqual(
            dp_run.outcome_line(outcome),
            "tv: copied, 2 new, 0 already there, 0 skipped",
        )


class AutoDoctorTest(CliCase):
    """doctor's check that an auto device has at least one route's tool."""

    def write_auto_config(self, route: str = AUTO) -> None:
        """A config with one invented device on `route`."""
        self.dest.mkdir(exist_ok=True)
        self.config.parent.mkdir(parents=True, exist_ok=True)
        self.config.write_bytes(
            f'[[devices]]\nid = "phone"\ndestination = "{self.dest}"\n'
            f'route = "{route}"\n'.encode()
        )

    def doctor(self, *, devicectl: bool, idevice: bool) -> dict[str, str]:
        """Run doctor as JSON with each tool present or not; each check's status by name."""

        def runner(
            argv: Sequence[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            del timeout
            args = list(argv)
            if len(args) >= 3 and args[1] == "devicectl" and devicectl:
                Path(args[args.index("--json-output") + 1]).write_bytes(
                    json.dumps({"result": {"devices": []}}).encode()
                )
                return subprocess.CompletedProcess(args, 0, "", "")
            return subprocess.CompletedProcess(args, 1, "", "absent\n")

        found = "/opt/example/bin/idevicecrashreport" if idevice else None
        self.host = dataclasses.replace(
            self.host, runner=runner, locate=lambda _configured: found
        )
        self.out.seek(0)
        self.out.truncate()
        self.code = self.main("--mode", "doctor", "--format", "json")
        doc = json.loads(self.out.getvalue())
        self.details = {c["name"]: c["detail"] for c in doc["checks"]}
        return {c["name"]: c["status"] for c in doc["checks"]}

    def test_auto_with_neither_tool_fails(self) -> None:
        self.write_auto_config()
        checks = self.doctor(devicectl=False, idevice=False)
        self.assertEqual(checks["auto_route"], "fail")
        self.assertEqual(self.code, 1)

    def test_auto_with_one_tool_warns_that_it_has_no_fallback(self) -> None:
        self.write_auto_config()
        self.assertEqual(
            self.doctor(devicectl=True, idevice=False)["auto_route"], "warn"
        )
        self.assertIn("idevicecrashreport", self.details["auto_route"])
        self.assertEqual(
            self.doctor(devicectl=False, idevice=True)["auto_route"], "warn"
        )
        self.assertIn("devicectl", self.details["auto_route"])

    def test_auto_with_both_tools_is_ok(self) -> None:
        self.write_auto_config()
        self.assertEqual(self.doctor(devicectl=True, idevice=True)["auto_route"], "ok")
        self.assertEqual(self.code, 0)

    def test_no_auto_device_has_no_auto_check(self) -> None:
        self.write_auto_config(dp_config.ROUTE_DEVICECTL)
        self.assertNotIn("auto_route", self.doctor(devicectl=False, idevice=False))

    def test_no_config_has_no_auto_check(self) -> None:
        self.assertNotIn("auto_route", self.doctor(devicectl=True, idevice=True))

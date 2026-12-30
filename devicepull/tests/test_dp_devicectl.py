"""Tests for dp_devicectl: the command line it builds and how it reads devicectl's answer.

A fake runner stands in for every call: no test runs xcrun or devicectl, or reaches a device.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path

import _dp_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import dp_devicectl
from hypothesis import given
from hypothesis import strategies as st

DEST = Path("/work/copy")
JSON = Path("/work/devicectl.json")


class FakeRunner:
    """Answers each call with a prepared result or exception, recording argv and timeout."""

    def __init__(self, answer: subprocess.CompletedProcess[str] | Exception) -> None:
        self.answer = answer
        self.calls: list[tuple[list[str], float]] = []

    def __call__(
        self, argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """Record the call, then answer."""
        self.calls.append((list(argv), timeout))
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


def _done(code: int, out: str = "", err: str = "") -> subprocess.CompletedProcess[str]:
    """A finished devicectl process with the given exit code and output."""
    return subprocess.CompletedProcess(["xcrun"], code, out, err)


class ArgvTest(unittest.TestCase):
    """copy_argv: the exact command the brief fixes."""

    def test_the_command_copies_the_system_crash_log_domain(self) -> None:
        self.assertEqual(
            dp_devicectl.copy_argv(
                "device-one", DEST, timeout_seconds=90, json_output=JSON
            ),
            [
                "/usr/bin/xcrun",
                "devicectl",
                "device",
                "copy",
                "from",
                "--device",
                "device-one",
                "--domain-type",
                "systemCrashLogs",
                "--source",
                ".",
                "--destination",
                "/work/copy",
                "--timeout",
                "90",
                "--json-output",
                "/work/devicectl.json",
                "--quiet",
            ],
        )

    def test_the_process_bound_is_a_little_above_devicectl_s_own(self) -> None:
        self.assertGreater(dp_devicectl.process_timeout(90), 90)


class CopyDomainTest(unittest.TestCase):
    """copy_domain: None on success, else the first line of the reason."""

    def copy(self, runner: FakeRunner, *, cached_off: bool = False) -> str | None:
        """Copy the invented device's domain through `runner`."""
        return dp_devicectl.copy_domain(
            "device-one",
            DEST,
            json_output=JSON,
            timeout_seconds=90,
            runner=runner,
            cached_off=cached_off,
        )

    def test_exit_zero_is_success_and_runs_under_the_process_bound(self) -> None:
        runner = FakeRunner(_done(0))
        self.assertIsNone(self.copy(runner))
        self.assertEqual(runner.calls[0][1], dp_devicectl.process_timeout(90))

    def test_a_failure_gives_the_first_non_blank_line_of_stderr(self) -> None:
        runner = FakeRunner(_done(1, "ignored", "\n  ERROR: unreachable  \nmore\n"))
        self.assertEqual(self.copy(runner), "ERROR: unreachable")

    def test_a_failure_with_a_silent_stderr_uses_stdout(self) -> None:
        self.assertEqual(
            self.copy(FakeRunner(_done(3, "said this\n", " \n"))), "said this"
        )

    def test_a_silent_failure_names_the_exit_code(self) -> None:
        self.assertEqual(
            self.copy(FakeRunner(_done(4))), "devicectl exited with code 4"
        )

    def test_a_timeout_names_the_bound(self) -> None:
        expired = subprocess.TimeoutExpired(["xcrun"], 120)
        reason = self.copy(FakeRunner(expired))
        self.assertIsNotNone(reason)
        assert reason is not None
        self.assertIn("did not finish within", reason)

    def test_a_missing_xcrun_is_a_devicectl_failure(self) -> None:
        reason = self.copy(FakeRunner(FileNotFoundError(2, "No such file", "xcrun")))
        self.assertIsNotNone(reason)
        assert reason is not None
        self.assertIn("could not start", reason)

    def test_a_disk_image_failure_gives_the_developer_mode_hint(self) -> None:
        for err, out in (
            ("ERROR: The operation failed (CoreDeviceError 12040)", ""),
            ("", "The developer disk image could not be mounted on this device."),
        ):
            with self.subTest(err=err, out=out):
                self.assertEqual(
                    self.copy(FakeRunner(_done(1, out, err))),
                    dp_devicectl.DEVELOPER_MODE_HINT,
                )

    def test_the_hint_names_the_idevicecrashreport_route(self) -> None:
        self.assertIn('route = "idevicecrashreport"', dp_devicectl.DEVELOPER_MODE_HINT)

    def test_a_cached_disabled_status_notes_without_hiding_the_real_reason(
        self,
    ) -> None:
        # The cache is stale in both directions, so it may only add to a failure's
        # reason: a phone that is merely asleep must still read as devicectl said.
        expired = subprocess.TimeoutExpired(["xcrun"], 120)
        note = dp_devicectl.CACHED_OFF_NOTE
        for runner, real in (
            (FakeRunner(_done(1, "", "ERROR: no route\n")), "ERROR: no route"),
            (FakeRunner(expired), "devicectl did not finish within 120 s"),
        ):
            with self.subTest(real=real):
                self.assertEqual(self.copy(runner, cached_off=True), f"{real}; {note}")

    def test_the_cached_note_says_it_may_be_stale_and_names_the_route(self) -> None:
        note = dp_devicectl.CACHED_OFF_NOTE
        self.assertIn("can be stale", note)
        self.assertIn('route = "idevicecrashreport"', note)
        self.assertNotIn("is off on this device", note)

    def test_a_disk_image_failure_gives_the_plain_hint_even_when_cached_off(
        self,
    ) -> None:
        runner = FakeRunner(_done(1, "", "ERROR: failed (CoreDeviceError 12040)"))
        self.assertEqual(
            self.copy(runner, cached_off=True), dp_devicectl.DEVELOPER_MODE_HINT
        )

    def test_a_cached_disabled_status_never_stops_a_copy_that_works(self) -> None:
        runner = FakeRunner(_done(0))
        self.assertIsNone(self.copy(runner, cached_off=True))
        self.assertEqual(len(runner.calls), 1)

    def test_a_cached_disabled_status_does_not_hide_a_missing_xcrun(self) -> None:
        missing = FakeRunner(FileNotFoundError(2, "No such file", "xcrun"))
        reason = self.copy(missing, cached_off=True)
        self.assertIn("could not start", reason or "")

    def test_without_a_cached_status_an_ordinary_failure_keeps_its_line(self) -> None:
        runner = FakeRunner(_done(1, "", "ERROR: no route\n"))
        self.assertEqual(self.copy(runner), "ERROR: no route")


def listing_json(*entries: object) -> bytes:
    """devicectl's list JSON holding `entries`, in its observed shape."""
    return json.dumps({"info": {}, "result": {"devices": list(entries)}}).encode()


def entry(
    *, udid: str = "<udid-one>", identifier: str = "<core-one>", mode: str = "enabled"
) -> dict[str, object]:
    """One invented device entry; every identifier is a placeholder."""
    return {
        "identifier": identifier,
        "hardwareProperties": {
            "udid": udid,
            "deviceType": "iPhone",
            "platform": "iOS",
            "reality": "physical",
        },
        "deviceProperties": {"developerModeStatus": mode, "osVersionNumber": "0.0"},
        "connectionProperties": {"pairingState": "paired"},
    }


class ParseDeviceListTest(unittest.TestCase):
    """parse_device_list: the observed shape, and malformed input."""

    def test_the_udid_and_identifier_both_name_the_device(self) -> None:
        listing = dp_devicectl.parse_device_list(listing_json(entry(mode="disabled")))
        self.assertEqual(
            listing,
            (
                dp_devicectl.ListedDevice(
                    frozenset({"<udid-one>", "<core-one>"}),
                    "disabled",
                    "iPhone",
                    platform="iOS",
                    reality="physical",
                ),
            ),
        )

    def test_the_model_is_the_marketing_name_then_the_product_then_the_type(
        self,
    ) -> None:
        hardware = {
            "udid": "<udid-one>",
            "marketingName": "Apple TV 4K",
            "productType": "AppleTV0,0",
            "deviceType": "appleTV",
        }
        cases = (
            (hardware, "Apple TV 4K"),
            ({**hardware, "marketingName": ""}, "AppleTV0,0"),
            ({**hardware, "marketingName": 3, "productType": None}, "appleTV"),
            ({"udid": "<udid-one>"}, None),
        )
        for properties, model in cases:
            with self.subTest(model=model):
                listing = dp_devicectl.parse_device_list(
                    listing_json({"hardwareProperties": properties})
                )
                assert listing is not None
                self.assertEqual(listing[0].model, model)

    def test_missing_or_mistyped_fields_are_absent(self) -> None:
        listing = dp_devicectl.parse_device_list(
            listing_json({"identifier": 3, "hardwareProperties": []}, "not a dict")
        )
        empty = dp_devicectl.ListedDevice(frozenset(), None)
        self.assertEqual(listing, (empty, empty))

    def test_malformed_lists_are_none(self) -> None:
        for data in (
            b"{nope",
            b"[]",
            b'{"result": {}}',
            b'{"result": {"devices": {}}}',
            b"[" * 100000,
            b" " * (dp_devicectl.MAX_LIST_BYTES + 1),
        ):
            with self.subTest(data=data[:20]):
                self.assertIsNone(dp_devicectl.parse_device_list(data))

    @given(st.binary(max_size=300))
    def test_fuzz_parse_device_list(self, data: bytes) -> None:
        """Any bytes parse to a listing or None, never an exception."""
        listing = dp_devicectl.parse_device_list(data)
        if listing is not None:
            self.assertIsInstance(listing, tuple)

    @given(
        st.dictionaries(
            st.sampled_from(["udid", "deviceType", "platform", "reality"]),
            st.none() | st.integers() | st.text(max_size=20) | st.lists(st.text()),
        )
    )
    def test_fuzz_parse_device_list_hardware(self, hardware: dict[str, object]) -> None:
        """Each hardware field is the text devicectl gave, or None; never another type."""
        listing = dp_devicectl.parse_device_list(
            listing_json({"hardwareProperties": hardware})
        )
        assert listing is not None
        for key, kept in (
            ("platform", listing[0].platform),
            ("reality", listing[0].reality),
        ):
            given_value = hardware.get(key)
            text = given_value if isinstance(given_value, str) else None
            self.assertEqual(kept, text or None)


class ListingRunner:
    """Answers the list call by writing `data` to its --json-output file."""

    def __init__(self, data: bytes | None, code: int = 0) -> None:
        self.data, self.code = data, code
        self.calls: list[list[str]] = []

    def __call__(
        self, argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """Write the listing, then answer with the exit code."""
        self.calls.append(list(argv))
        if self.data is not None:
            Path(argv[argv.index("--json-output") + 1]).write_bytes(self.data)
        return _done(self.code)


class ListDevicesTest(unittest.TestCase):
    """list_devices and cached_developer_mode_off."""

    def setUp(self) -> None:
        """A temporary folder for the list's JSON file."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.json = Path(tmp.name) / "list.json"

    def listing(self, runner: dp_devicectl.Runner) -> dp_devicectl.Listing | None:
        """List through `runner`."""
        return dp_devicectl.list_devices(
            json_output=self.json, timeout_seconds=90, runner=runner
        )

    def test_the_list_command(self) -> None:
        runner = ListingRunner(listing_json(entry()))
        self.assertIsNotNone(self.listing(runner))
        self.assertEqual(
            runner.calls[0],
            [
                "/usr/bin/xcrun",
                "devicectl",
                "list",
                "devices",
                "--json-output",
                str(self.json),
                "--timeout",
                "90",
            ],
        )

    def test_every_listing_failure_is_none(self) -> None:
        expired = FakeRunner(subprocess.TimeoutExpired(["xcrun"], 1))
        for runner in (
            ListingRunner(listing_json(entry()), code=1),
            ListingRunner(None),
            ListingRunner(b"{nope"),
            expired,
        ):
            with self.subTest(runner=runner):
                # Each case starts without a list file, as a fresh run's folder does.
                self.json.unlink(missing_ok=True)
                self.assertIsNone(self.listing(runner))

    def test_only_a_listed_disabled_status_reads_as_cached_off(self) -> None:
        listing = (
            dp_devicectl.ListedDevice(
                frozenset({"<udid-one>", "<core-one>"}), "enabled"
            ),
            dp_devicectl.ListedDevice(frozenset({"<udid-two>"}), "disabled"),
            dp_devicectl.ListedDevice(frozenset({"<udid-four>"}), None),
        )
        cached_off = dp_devicectl.cached_developer_mode_off
        self.assertFalse(cached_off(None, "<anything>"))
        self.assertFalse(cached_off(listing, "<udid-one>"))
        self.assertFalse(cached_off(listing, "<core-one>"))
        self.assertTrue(cached_off(listing, "<udid-two>"))
        # Missing from the list, or with no status: still tried, never annotated.
        self.assertFalse(cached_off(listing, "<udid-three>"))
        self.assertFalse(cached_off(listing, "<udid-four>"))


if __name__ == "__main__":
    unittest.main()

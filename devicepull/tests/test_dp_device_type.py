"""Tests for dp_device_type: a device's type, read after a pull and recorded as a label.

A scripted runner stands in for `ideviceinfo`, so no test runs it or reaches a device;
every identifier is an invented placeholder.
"""

from __future__ import annotations

import subprocess
import unittest
from collections.abc import Sequence

import _dp_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import dp_device_type
import dp_devicectl
from hypothesis import given
from hypothesis import strategies as st

EXE = "/opt/example/bin/idevicecrashreport"
INFO = "/opt/example/bin/ideviceinfo"


class ScriptedInfo:
    """ideviceinfo answering each `-k` key from `answers`: text, or an exception raised."""

    def __init__(self, answers: dict[str, str | BaseException]) -> None:
        self.answers = answers
        self.calls: list[list[str]] = []
        self.timeouts: list[float] = []

    def __call__(
        self, argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """Answer one call by the key it asks for; a key not scripted exits 1."""
        self.calls.append(list(argv))
        self.timeouts.append(timeout)
        answer = self.answers.get(argv[-1])
        if isinstance(answer, BaseException):
            raise answer
        if answer is None:
            return subprocess.CompletedProcess(argv, 1, "", "ERROR: no device\n")
        return subprocess.CompletedProcess(argv, 0, answer, "")


def _read(info: ScriptedInfo, *, network: bool = False) -> str | None:
    """The type `info` gives for the invented device."""
    return dp_device_type.read_idevice_type(
        EXE, "<udid-one>", network=network, runner=info
    )


class CleanLabelTest(unittest.TestCase):
    """clean_label: control characters dropped, at most 40 characters, none when empty."""

    def test_a_plain_label_is_kept_without_its_outer_spaces(self) -> None:
        self.assertEqual(dp_device_type.clean_label("  AppleTV \n"), "AppleTV")

    def test_control_characters_are_dropped(self) -> None:
        self.assertEqual(dp_device_type.clean_label("i\x1b[0mPh\u202eone"), "i[0mPhone")

    def test_a_long_label_is_cut_to_forty(self) -> None:
        self.assertEqual(dp_device_type.clean_label("x" * 50), "x" * 40)
        self.assertEqual(dp_device_type.MAX_LABEL_LENGTH, 40)

    def test_nothing_left_is_none(self) -> None:
        for text in ("", "   ", "\x00\x07", None, 3):
            with self.subTest(text=text):
                self.assertIsNone(dp_device_type.clean_label(text))

    @given(st.text(max_size=80))
    def test_fuzz_clean_label(self, text: str) -> None:
        """Any text cleans to None or a short label with no control character."""
        label = dp_device_type.clean_label(text)
        if label is not None:
            self.assertTrue(0 < len(label) <= dp_device_type.MAX_LABEL_LENGTH)
            self.assertEqual(dp_device_type.clean_label(label), label)
            self.assertTrue(all(dp_device_type.is_plain(char) for char in label))


class ReadIdeviceTypeTest(unittest.TestCase):
    """read_idevice_type: DeviceClass, else ProductType, else None, never an exception."""

    def test_the_device_class_is_the_type(self) -> None:
        info = ScriptedInfo({"DeviceClass": "iPhone\n"})
        self.assertEqual(_read(info), "iPhone")
        self.assertEqual(info.calls, [[INFO, "-u", "<udid-one>", "-k", "DeviceClass"]])
        self.assertEqual(info.timeouts, [dp_device_type.TYPE_TIMEOUT_S])

    def test_over_the_network_when_the_pull_went_that_way(self) -> None:
        info = ScriptedInfo({"DeviceClass": "iPad"})
        self.assertEqual(_read(info, network=True), "iPad")
        self.assertEqual(
            info.calls, [[INFO, "-u", "<udid-one>", "-n", "-k", "DeviceClass"]]
        )

    def test_an_empty_device_class_falls_back_to_the_product_type(self) -> None:
        info = ScriptedInfo({"DeviceClass": "\n", "ProductType": "iPhone0,0\n"})
        self.assertEqual(_read(info), "iPhone0,0")
        self.assertEqual(
            [call[-1] for call in info.calls], ["DeviceClass", "ProductType"]
        )

    def test_a_failed_read_is_none(self) -> None:
        cases: dict[str, dict[str, str | BaseException]] = {
            "exits non-zero": {},
            "times out": {
                "DeviceClass": subprocess.TimeoutExpired([INFO], 10.0),
                "ProductType": subprocess.TimeoutExpired([INFO], 10.0),
            },
            "cannot start": {
                "DeviceClass": FileNotFoundError(2, "missing"),
                "ProductType": FileNotFoundError(2, "missing"),
            },
            "both empty": {"DeviceClass": "", "ProductType": " \n"},
        }
        for label, answers in cases.items():
            with self.subTest(label):
                self.assertIsNone(_read(ScriptedInfo(answers)))


class ListedTypeTest(unittest.TestCase):
    """listed_type: the device's model from the run's devicectl listing, when it names it."""

    def listing(self, model: str | None) -> dp_devicectl.Listing:
        """A listing naming the invented device with `model`."""
        return (
            dp_devicectl.ListedDevice(frozenset({"<udid-one>"}), None, model),
            dp_devicectl.ListedDevice(frozenset({"<udid-two>"}), None, "Other"),
        )

    def test_the_listed_model_is_the_type(self) -> None:
        listing = self.listing("Apple TV 4K")
        self.assertEqual(
            dp_device_type.listed_type(listing, "<udid-one>"), "Apple TV 4K"
        )

    def test_no_listing_no_entry_or_no_model_is_none(self) -> None:
        self.assertIsNone(dp_device_type.listed_type(None, "<udid-one>"))
        self.assertIsNone(dp_device_type.listed_type(self.listing(None), "<udid-one>"))
        self.assertIsNone(dp_device_type.listed_type(self.listing("x"), "<udid-three>"))


if __name__ == "__main__":
    unittest.main()

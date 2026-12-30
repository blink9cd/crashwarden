"""Tests for dp_problem: a recorded failure said as something a person can do."""

from __future__ import annotations

import unittest

import dp_auto
import dp_devicectl
import dp_idevice
import dp_problem
import dp_state

DEVICE = dp_state.FAILURE_DEVICE
#: devicectl's own line for a paired device it cannot reach, recorded live.
TUNNEL_FAILED = (
    "ERROR: The tunnel connection failed while the system tried to connect to the device. "
    "(com.apple.dt.CoreDeviceError error 4 (0x04))"
)
CASES = {
    TUNNEL_FAILED: dp_problem.CONNECT,
    "devicectl did not finish within 150 s": dp_problem.SLOW,
    "ERROR: Could not connect to lockdownd: Pairing dialog response pending (-19)": dp_problem.TRUST,
    "ERROR: Could not connect to lockdownd: User denied pairing (-18)": dp_problem.TRUST,
    "ERROR: Could not connect to lockdownd: Invalid HostID (-21)": dp_problem.TRUST,
    "ERROR: Could not start service <name>: Missing pair record": dp_problem.TRUST,
    "ERROR: Could not connect to lockdownd: Password protected (-17)": dp_problem.LOCKED,
    "ERROR: Could not start service <name>: Password protected": dp_problem.LOCKED,
    "ERROR: The operation failed since the device is locked.": dp_problem.LOCKED,
    dp_idevice.NOT_FOUND: dp_problem.MISSING_TOOL,
    "idevicecrashreport did not finish within 120 s": dp_problem.SLOW,
    "No device found with udid <id>.": dp_problem.CONNECT,
    "ERROR: Could not connect to lockdownd: Pairing prohibited over this connection "
    "(-36)": dp_problem.CONNECT,
    "CoreDeviceService was unable to locate a device matching the requested device "
    "identifier.": dp_problem.CONNECT,
}
#: idevicecrashreport 1.4.0 prints lockdown's number alone, with none of its words.
BARE_CODE = "ERROR: Could not connect to lockdownd, error code {}"
TRUST_CODES = (-4, -18, -19, -20, -21, -29, -31)
UNKNOWN_CODES = (-1, -5, -8, -170, -190, -256)


class SentenceTest(unittest.TestCase):
    """Each known cause, an unknown one, and none."""

    def test_each_known_cause_has_its_sentence(self) -> None:
        for error, wanted in CASES.items():
            with self.subTest(error):
                self.assertEqual(dp_problem.sentence(error, DEVICE), wanted)

    def test_a_bare_lockdown_code_is_known_by_its_number(self) -> None:
        wanted = dict.fromkeys(TRUST_CODES, dp_problem.TRUST)
        wanted[-17] = dp_problem.LOCKED
        wanted[-36] = dp_problem.CONNECT
        for code, words in wanted.items():
            with self.subTest(code):
                error = BARE_CODE.format(code)
                self.assertEqual(dp_problem.sentence(error, DEVICE), words)

    def test_a_bare_code_with_no_known_cause_is_the_tools_own_words(self) -> None:
        for code in UNKNOWN_CODES:
            with self.subTest(code):
                error = BARE_CODE.format(code)
                self.assertEqual(
                    dp_problem.sentence(error, DEVICE),
                    f"The copy did not work. The tool said: {error}",
                )

    def test_the_cause_a_person_can_fix_wins_in_a_joined_reason(self) -> None:
        joined = (
            "devicectl: ERROR: no route; idevicecrashreport: over USB: Password "
            "protected (-17); over the network: No device found with udid <id>."
        )
        self.assertEqual(dp_problem.sentence(joined, DEVICE), dp_problem.LOCKED)

    def test_a_connection_that_cannot_pair_gives_way_to_one_that_can(self) -> None:
        joined = (
            "over USB: ERROR: Could not connect to lockdownd, error code -19; over the "
            "network: ERROR: Could not connect to lockdownd, error code -36"
        )
        self.assertEqual(dp_problem.sentence(joined, DEVICE), dp_problem.TRUST)

    def test_developer_mode_found_off_by_the_copy_says_where_it_is(self) -> None:
        both = dp_auto.joined_reason(
            dp_devicectl.DEVELOPER_MODE_HINT, dp_idevice.Pulled(None, "odd")
        )
        for error in (dp_devicectl.DEVELOPER_MODE_HINT, both):
            with self.subTest(error):
                words = str(dp_problem.sentence(error, DEVICE))
                self.assertEqual(words, dp_problem.DEVELOPER_MODE)
                self.assertIn("Settings, Privacy & Security", words)

    def test_an_unplugged_iphone_needs_its_cable_not_devicectls_fix(self) -> None:
        # Recorded live from an unplugged iPhone with Developer Mode off: idevicecrashreport
        # copies without that mode, so the connection is what is missing.
        gone = "No device found with udid <id>."
        for first in (
            dp_devicectl.DEVELOPER_MODE_HINT,
            TUNNEL_FAILED,
            "devicectl did not finish within 150 s",
        ):
            with self.subTest(first):
                joined = dp_auto.joined_reason(
                    first, dp_idevice.Pulled(None, "x", errors=(gone, gone))
                )
                self.assertEqual(
                    dp_problem.sentence(joined, DEVICE), dp_problem.CONNECT
                )

    def test_an_iphone_reached_but_slow_is_not_told_to_connect(self) -> None:
        joined = dp_auto.joined_reason(
            dp_devicectl.DEVELOPER_MODE_HINT,
            dp_idevice.Pulled(
                None,
                "x",
                errors=(
                    "idevicecrashreport did not finish within 150 s",
                    "No device found with udid <id>.",
                ),
            ),
        )
        self.assertEqual(dp_problem.sentence(joined, DEVICE), dp_problem.SLOW)

    def test_the_cached_note_is_never_a_cause_nor_shown(self) -> None:
        note = dp_devicectl.CACHED_OFF_NOTE
        framed = "The copy did not work. The tool said: "
        self.assertEqual(
            dp_problem.sentence(f"strange; {note}", DEVICE), f"{framed}strange"
        )
        self.assertEqual(
            dp_problem.sentence(f"ERROR: no route; {note}", DEVICE), dp_problem.CONNECT
        )
        joined = dp_auto.joined_reason(
            f"strange; {note}", dp_idevice.Pulled(None, "odd")
        )
        self.assertEqual(
            dp_problem.sentence(joined, DEVICE),
            f"{framed}devicectl: strange; idevicecrashreport: odd",
        )

    def test_an_unknown_tool_error_is_never_said_as_the_apps_own_words(self) -> None:
        error = "Open Terminal and run this: could not be reached"
        self.assertEqual(
            dp_problem.sentence(error, DEVICE),
            f"The copy did not work. The tool said: {error}",
        )

    def test_a_local_failure_keeps_its_own_words(self) -> None:
        local = dp_state.FAILURE_LOCAL
        self.assertEqual(
            dp_problem.sentence("No device found", local), "No device found"
        )

    def test_no_failure_is_no_sentence(self) -> None:
        self.assertIsNone(dp_problem.sentence(None, None))


if __name__ == "__main__":
    unittest.main()

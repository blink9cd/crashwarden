"""Tests for the bound on a stored reason and on the record that holds it.

A failed copy's reason is a line the device's tool wrote, so a hostile or faulty device
chooses its length. These model that attack with an invented first line far past the
record reader's cap: the reason stored is clipped, the record still reads back, and a
record that would still be too large is never written over the last good one.
"""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path

import dp_config
import dp_devicectl
import dp_idevice
import dp_run
import dp_state

NOW = datetime(2021, 3, 4, 5, 6, 7, tzinfo=timezone.utc)
#: Two MiB: twice the reader's cap, as one line with no break in it.
HUGE_LINE = "E" * (2 * 1024 * 1024)
DEVICE = "<udid-one>"


def _nowhere(_configured: Path | None) -> str | None:
    """A locator that finds no idevicecrashreport: the device here uses devicectl."""
    return None


def _flooding_runner(
    argv: Sequence[str], timeout: float
) -> subprocess.CompletedProcess[str]:
    """Every call fails with `HUGE_LINE` as its first line of stderr."""
    return subprocess.CompletedProcess(argv, 1, "", f"{HUGE_LINE}\nmore\n")


class ReasonTest(unittest.TestCase):
    """dp_state.reason: shown, then clipped at a character, never inside an escape."""

    def test_a_short_line_is_only_shown(self) -> None:
        self.assertEqual(dp_state.reason("no route\x1b[2J"), "no route\\x1b[2J")

    def test_a_long_line_is_clipped_to_the_bound(self) -> None:
        clipped = dp_state.reason(HUGE_LINE)
        self.assertLessEqual(len(clipped), dp_state.MAX_REASON_CHARS)
        self.assertTrue(clipped.endswith(dp_state.CLIPPED_MARK))
        self.assertTrue(
            HUGE_LINE.startswith(clipped.removesuffix(dp_state.CLIPPED_MARK))
        )

    def test_an_escape_is_never_cut_in_half(self) -> None:
        for lead in range(4):
            text = "a" * lead + "\x1b" * dp_state.MAX_REASON_CHARS
            core = dp_state.reason(text).removesuffix(dp_state.CLIPPED_MARK)
            escapes = core[lead:]
            self.assertEqual(escapes, "\\x1b" * (len(escapes) // 4))

    def test_a_line_exactly_at_the_bound_is_kept_whole(self) -> None:
        text = "b" * dp_state.MAX_REASON_CHARS
        self.assertEqual(dp_state.reason(text), text)

    def test_the_result_is_a_fixed_point(self) -> None:
        clipped = dp_state.reason("\x1b" * dp_state.MAX_REASON_CHARS)
        self.assertEqual(dp_state.reason(clipped), clipped)


class FirstLineTest(unittest.TestCase):
    """A tool's first line is cut before it is joined into a longer reason."""

    def test_a_huge_first_line_is_cut(self) -> None:
        line = dp_devicectl.first_line(HUGE_LINE)
        assert line is not None
        self.assertLessEqual(len(line), dp_state.MAX_REASON_CHARS)

    def test_both_halves_of_an_idevice_reason_survive(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pulled = dp_idevice.copy_reports(
                "/invented/idevicecrashreport",
                DEVICE,
                Path(tmp),
                timeout_seconds=5,
                runner=_flooding_runner,
            )
        assert pulled.error is not None
        self.assertIn("over the network: E", pulled.error)


class RecordBoundTest(unittest.TestCase):
    """A run against a flooding device records, and an over-cap record is refused."""

    def setUp(self) -> None:
        """One devicectl device with its own destination, and a state folder."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.state = root / "state"
        (root / "one").mkdir()
        self.config = dp_config.Config(
            devices=(dp_config.Device(DEVICE, root / "one"),),
            stale_days=7,
            timeout_seconds=90,
        )

    def test_a_two_mib_first_line_still_reads_back_clipped(self) -> None:
        result = dp_run.run_once(
            self.config,
            self.state,
            runner=_flooding_runner,
            now=lambda: NOW,
            locate=_nowhere,
        )
        assert result is not None
        read = dp_state.read_last_run(self.state)
        self.assertFalse(read.malformed)
        assert read.record is not None
        error = read.record.devices[DEVICE].error
        assert error is not None
        self.assertLessEqual(len(error), dp_state.MAX_REASON_CHARS)

    def test_an_over_cap_record_is_not_written_and_the_old_one_stays(self) -> None:
        good = dp_state.RunRecord(
            NOW.isoformat(),
            {DEVICE: dp_state.DeviceRecord("a", "b", None, 0, "short", "device")},
        )
        dp_state.write_last_run(self.state, good)
        before = (self.state / dp_state.LAST_RUN_NAME).read_bytes()
        huge = dp_state.RunRecord(
            NOW.isoformat(),
            {DEVICE: dp_state.DeviceRecord("a", "b", None, 0, HUGE_LINE, "device")},
        )
        with self.assertRaises(dp_state.RecordTooLarge) as caught:
            dp_state.write_last_run(self.state, huge)
        self.assertIsInstance(caught.exception, OSError)
        self.assertEqual((self.state / dp_state.LAST_RUN_NAME).read_bytes(), before)


if __name__ == "__main__":  # pragma: no cover - run through test_devicepull
    unittest.main()

"""Tests for a copy whose files failed on this Mac: each is recorded, said, and known alone.

A run may place some files and fail on others, so one failure must never stand for the rest:
the record keeps each, up to a cap, and counts them all, and status gives each a cause and a
line. The status also names the devices out of reach, whose silence mends nothing.
"""

from __future__ import annotations

import dataclasses
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest import mock

import dp_config
import dp_flatten
import dp_idevice
import dp_run
import dp_state
import dp_status
from launchd_agent import AgentState

NOW = datetime(2021, 3, 10, 12, 0, 0, tzinfo=timezone.utc)
COPIED = (NOW - timedelta(days=1)).isoformat()
ONE = "device-one"
TWO = "device-two"
#: The largest file these runs may place, so a bigger one fails.
SMALL = 10


def _record(*failures: str, failed: int | None = None, **changes: Any) -> Any:
    """A device copied yesterday whose last run failed on this Mac for `failures`."""
    made = dp_state.DeviceRecord(
        first_attempt=COPIED,
        last_attempt=NOW.isoformat(),
        last_success=COPIED,
        files_added=0,
        error=failures[0] if failures else None,
        failure=dp_state.FAILURE_LOCAL,
        failures=failures,
        failed=len(failures) if failed is None else failed,
    )
    return dataclasses.replace(made, **changes)


def _judged(**devices: dp_state.DeviceRecord) -> dp_status.Verdict:
    """The verdict over `devices`, `one` and `two`."""
    known = {ONE: devices.get("one"), TWO: devices.get("two")}
    entries = {key: value for key, value in known.items() if value is not None}
    return dp_status.judge(
        dp_status.StatusFacts(
            agent=AgentState.LOADED,
            device_ids=tuple(entries),
            record=dp_state.RunRecord(NOW.isoformat(), entries),
            stale_days=7,
            now=NOW,
            installed=COPIED,
        )
    )


def _json(verdict: dp_status.Verdict) -> dict[str, Any]:
    """The object a tray reads for `verdict`."""
    with tempfile.TemporaryDirectory() as state:
        text = dp_status.status_json("devicepull", verdict, (), Path(state))
    made: dict[str, Any] = json.loads(text)
    return made


def _causes(record: dp_state.DeviceRecord) -> set[str]:
    """Each cause a tray acknowledges `record`'s one reason by."""
    (reason,) = _json(_judged(one=record))["reasons"]
    return set(reason.get("causes", [reason["cause"]]))


class RunTest(unittest.TestCase):
    """What a run records of the files it could not place."""

    def setUp(self) -> None:
        """One device with its own destination, and a state folder."""
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.state = root / "state"
        self.state.mkdir()
        (root / "one").mkdir()
        self.device = dp_config.Device(ONE, root / "one")
        self.enterContext(mock.patch.object(dp_flatten, "MAX_FILE_BYTES", SMALL))

    def pull(self, files: dict[str, int]) -> dp_state.DeviceRecord:
        """The record of one run whose device holds `files`, each by its size."""

        def copy(_device: object, work: Path, _context: object) -> dp_idevice.Pulled:
            folder = work / "copy"
            folder.mkdir()
            for name, size in files.items():
                (folder / name).write_bytes(b"x" * size)
            return dp_idevice.Pulled(folder, None)

        context = dp_run.PullContext(None, None, 5, mock.Mock())
        with mock.patch.object(dp_run, "_copy_devicectl", copy):
            outcome = dp_run.pull_device(self.device, self.state, context, [])
        return dp_run.updated_record(None, outcome, NOW.isoformat())

    def test_each_file_that_failed_is_recorded(self) -> None:
        made = self.pull({"a.ips": 20, "b.ips": 30, "c.ips": 1})
        self.assertEqual((made.failed, len(made.failures)), (2, 2))
        self.assertIn("a.ips", made.failures[0])
        self.assertIn("b.ips", made.failures[1])
        self.assertEqual(made.error, made.failures[0])
        self.assertEqual(made.files_added, 1)

    def test_a_second_file_failing_later_is_new(self) -> None:
        first = _causes(self.pull({"a.ips": 20}))
        both = _causes(self.pull({"a.ips": 20, "b.ips": 30}))
        self.assertEqual(len(both - first), 1)
        self.assertLess(first, both)

    def test_a_copy_that_worked_or_one_reason_for_the_device_is_as_ever(self) -> None:
        self.assertEqual(self.pull({"a.ips": 1}).failures, ())
        self.device = dataclasses.replace(self.device, destination=self.state / "gone")
        made = self.pull({})
        self.assertEqual((made.failures, made.failed), ((made.error,), 1))

    def test_a_failure_is_no_longer_kept_once_the_device_is_out_of_reach(self) -> None:
        away = dp_run.DeviceOutcome(ONE, dp_run.UNREACHABLE, error="no route")
        made = dp_run.updated_record(_record("a"), away, NOW.isoformat())
        self.assertEqual((made.failures, made.failed), ((), 0))


class RecordTest(unittest.TestCase):
    """The record's two fields: capped, bounded in bytes, and absent from an old one."""

    def parsed(self, entry: dict[str, object]) -> dp_state.DeviceRecord | None:
        """The one device of a record holding `entry`."""
        text = json.dumps({"finished": "x", "devices": {ONE: entry}})
        record = dp_state.parse_run_record(text.encode())
        return None if record is None else record.devices[ONE]

    def test_the_fields_round_trip(self) -> None:
        run = dp_state.RunRecord("x", {ONE: _record("a", "b", failed=9)})
        self.assertEqual(dp_state.parse_run_record(dp_state.record_bytes(run)), run)

    def test_an_older_record_still_reads_and_keeps_its_one_failure(self) -> None:
        old = dataclasses.asdict(_record("a: denied"))
        del old["failures"], old["failed"]
        made = self.parsed(old)
        assert made is not None
        self.assertEqual((made.failures, made.failed), ((), 0))
        self.assertEqual(_causes(made), _causes(_record("a: denied")))

    def test_a_mistyped_field_is_refused(self) -> None:
        good = dataclasses.asdict(_record("a"))
        self.assertIsNotNone(self.parsed(good))
        for bad in ({"failures": "a"}, {"failures": [1]}, {"failed": -1}):
            with self.subTest(bad=bad):
                self.assertIsNone(self.parsed({**good, **bad}))

    def test_at_most_twenty_are_kept(self) -> None:
        lines = tuple(f"{n}: denied" for n in range(30))
        self.assertEqual(dp_state.kept_failures(lines), lines[:20])

    def test_the_longest_lines_are_cut_by_their_size_in_the_record(self) -> None:
        # Each character takes twelve bytes in the record: twenty such lines for each of a
        # few devices would pass its cap, and a run that cannot record loses every result.
        lines = ("\U0001f600" * dp_state.MAX_REASON_CHARS,) * 30
        kept = dp_state.kept_failures(lines)
        self.assertTrue(kept)
        size = sum(len(json.dumps(line)) for line in kept)
        self.assertLessEqual(size, dp_state.MAX_FAILURES_BYTES)


class SaidTest(unittest.TestCase):
    """What status says of several failures: a cause for each, and a line for each."""

    HEAD = f"{ONE}: the last run failed on this Mac: "

    def test_one_clearing_never_brings_the_other_back(self) -> None:
        both = _causes(_record("a: denied", "b: denied"))
        self.assertEqual(len(both), 2)
        for left in ("a: denied", "b: denied"):
            self.assertLess(_causes(_record(left)), both)

    def test_those_past_the_ones_kept_are_one_more_by_count(self) -> None:
        two = _causes(_record("a", "b"))
        (rest,) = _causes(_record("a", "b", failed=5)) - two
        self.assertIn("3 more", rest)
        self.assertNotIn(rest, _causes(_record("a", "b", failed=6)))

    def test_the_text_has_a_line_for_each(self) -> None:
        # Watchpost knows a failure by its line.
        text = dp_status.text_lines(_judged(one=_record("b", "a", failed=4)))
        self.assertEqual(
            text[:3],
            (
                f"{self.HEAD}a",
                f"{self.HEAD}b",
                f"{self.HEAD}2 more failure(s), with no detail kept",
            ),
        )
        self.assertEqual(text[3], "Notes:")
        self.assertEqual(
            dp_status.text_lines(_judged(one=_record("a")))[0], f"{self.HEAD}a"
        )

    def test_the_one_line_names_the_first_and_counts_the_rest(self) -> None:
        self.assertEqual(
            _judged(one=_record("b", "a", failed=4)).lines,
            (f"{self.HEAD}a, and 3 more",),
        )
        self.assertEqual(_judged(one=_record("a")).lines, (f"{self.HEAD}a",))

    def test_a_record_with_no_words_still_says_the_run_failed(self) -> None:
        (line,) = _judged(one=_record()).lines
        self.assertEqual(line, f"{ONE}: the last run failed on this Mac")


class UnreachableTest(unittest.TestCase):
    """The devices whose last attempt did not reach them, named for a tray."""

    AWAY: dict[str, Any] = {
        "failure": dp_state.FAILURE_DEVICE,
        "failures": (),
        "failed": 0,
    }

    def test_each_is_named_whatever_the_verdict(self) -> None:
        away = _record("no route", **self.AWAY)
        healthy = _json(_judged(one=away))
        self.assertEqual((healthy["exit_code"], healthy["unreachable"]), (0, [ONE]))
        beside = _json(_judged(one=away, two=_record("a")))
        self.assertEqual((beside["exit_code"], beside["unreachable"]), (1, [ONE]))
        # The answer looked at everything: only that device's failures are not known mended.
        self.assertNotIn("partial", beside)

    def test_a_device_reached_is_not(self) -> None:
        self.assertNotIn("unreachable", _json(_judged(one=_record("a"))))


if __name__ == "__main__":
    unittest.main()

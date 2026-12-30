"""Tests for dp_snooze: the snooze file, its parser, its lock, and when a snooze holds."""

from __future__ import annotations

import json
import os
import stat
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import _dp_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import dp_snooze
import hypothesis.strategies as st
from hypothesis import given

import run_lock  # findable only once dp_snooze is imported

NOW = datetime(2021, 3, 10, 12, 0, 0, tzinfo=timezone.utc)


def _at(days: float) -> str:
    """The ISO time `days` after NOW (before it when negative)."""
    return (NOW + timedelta(days=days)).isoformat(timespec="seconds")


class ParseTest(unittest.TestCase):
    """The parser takes only a well-formed snooze file, and round-trips what it takes."""

    def test_a_written_file_parses_back(self) -> None:
        snoozes = {"device-one": dp_snooze.Snooze(since=_at(0), until=_at(14))}
        data = dp_snooze.snoozes_bytes(snoozes)
        self.assertEqual(dp_snooze.parse_snoozes(data), snoozes)

    def test_malformed_files_are_refused(self) -> None:
        good = {"since": _at(0), "until": _at(1)}
        cases: dict[str, object] = {
            "not an object": [],
            "no devices": {},
            "devices not an object": {"devices": []},
            "entry not an object": {"devices": {"d": 3}},
            "since missing": {"devices": {"d": {"until": _at(1)}}},
            "until not a string": {"devices": {"d": {**good, "until": 3}}},
        }
        for label, obj in cases.items():
            with self.subTest(label):
                self.assertIsNone(dp_snooze.parse_snoozes(json.dumps(obj).encode()))
        self.assertIsNone(dp_snooze.parse_snoozes(b"{not json"))
        self.assertIsNone(dp_snooze.parse_snoozes(b"[" * 100000))
        self.assertIsNone(
            dp_snooze.parse_snoozes(b" " * (dp_snooze.MAX_SNOOZE_BYTES + 1))
        )

    @given(st.binary(max_size=400))
    def test_fuzz_parse_snoozes(self, data: bytes) -> None:
        """Any bytes parse to snoozes or None, never an exception."""
        snoozes = dp_snooze.parse_snoozes(data)
        if snoozes is not None:
            self.assertEqual(
                dp_snooze.parse_snoozes(dp_snooze.snoozes_bytes(snoozes)), snoozes
            )


class DiskTest(unittest.TestCase):
    """Reading, writing and changing the file in a temporary state folder."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name) / "state"

    def test_no_file_reads_as_no_snoozes(self) -> None:
        self.assertEqual(dp_snooze.read_snoozes(self.state), dp_snooze.SnoozeRead({}))

    def test_a_malformed_file_reads_as_malformed(self) -> None:
        self.state.mkdir()
        (self.state / dp_snooze.SNOOZE_NAME).write_bytes(b"{")
        self.assertEqual(
            dp_snooze.read_snoozes(self.state), dp_snooze.SnoozeRead({}, malformed=True)
        )

    def test_snooze_writes_a_private_file_and_reads_back(self) -> None:
        made = dp_snooze.snooze(self.state, "device-one", 14, NOW, last_success=None)
        self.assertEqual(made, dp_snooze.Snooze(since=_at(0), until=_at(14)))
        path = self.state / dp_snooze.SNOOZE_NAME
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(
            dp_snooze.read_snoozes(self.state).snoozes, {"device-one": made}
        )

    def test_a_second_snooze_keeps_the_first_since(self) -> None:
        dp_snooze.snooze(self.state, "device-one", 1, NOW, last_success=None)
        later = NOW + timedelta(days=3)
        made = dp_snooze.snooze(self.state, "device-one", 7, later, last_success=None)
        self.assertEqual(made.since, _at(0))
        self.assertEqual(made.until, _at(10))

    def test_a_snooze_a_copy_voided_starts_afresh(self) -> None:
        dp_snooze.snooze(self.state, "device-one", 1, NOW, last_success=None)
        later = NOW + timedelta(days=3)
        made = dp_snooze.snooze(self.state, "device-one", 7, later, last_success=_at(2))
        self.assertEqual(made.since, _at(3))

    def test_snooze_over_a_malformed_file_replaces_it(self) -> None:
        self.state.mkdir()
        (self.state / dp_snooze.SNOOZE_NAME).write_bytes(b"{")
        dp_snooze.snooze(self.state, "device-one", 2, NOW, last_success=None)
        self.assertFalse(dp_snooze.read_snoozes(self.state).malformed)

    def test_unsnooze_removes_only_that_device(self) -> None:
        dp_snooze.snooze(self.state, "device-one", 2, NOW, last_success=None)
        dp_snooze.snooze(self.state, "device-two", 2, NOW, last_success=None)
        self.assertEqual(
            dp_snooze.unsnooze(self.state, "device-one"), dp_snooze.UNSNOOZED
        )
        self.assertEqual(
            set(dp_snooze.read_snoozes(self.state).snoozes), {"device-two"}
        )
        self.assertEqual(
            dp_snooze.unsnooze(self.state, "device-one"), dp_snooze.NOT_SNOOZED
        )

    def test_unsnooze_with_no_file_writes_nothing(self) -> None:
        self.assertEqual(
            dp_snooze.unsnooze(self.state, "device-one"), dp_snooze.NOT_SNOOZED
        )
        self.assertFalse((self.state / dp_snooze.SNOOZE_NAME).exists())

    def test_unsnooze_replaces_a_malformed_file(self) -> None:
        self.state.mkdir()
        (self.state / dp_snooze.SNOOZE_NAME).write_bytes(b"{")
        self.assertEqual(
            dp_snooze.unsnooze(self.state, "device-one"), dp_snooze.REPLACED
        )
        self.assertEqual(dp_snooze.read_snoozes(self.state), dp_snooze.SnoozeRead({}))

    def test_an_unreadable_file_is_refused_by_both(self) -> None:
        (self.state / dp_snooze.SNOOZE_NAME).mkdir(parents=True)
        with self.assertRaises(OSError):
            dp_snooze.unsnooze(self.state, "device-one")
        with self.assertRaises(OSError):
            dp_snooze.snooze(self.state, "device-one", 2, NOW, last_success=None)

    def test_clear_drops_the_copied_devices_snoozes(self) -> None:
        dp_snooze.snooze(self.state, "device-one", 2, NOW, last_success=None)
        dp_snooze.snooze(self.state, "device-two", 2, NOW, last_success=None)
        dp_snooze.clear(self.state, ("device-one", "device-three"))
        self.assertEqual(
            set(dp_snooze.read_snoozes(self.state).snoozes), {"device-two"}
        )

    def test_clear_with_nothing_to_clear_leaves_the_file_alone(self) -> None:
        dp_snooze.snooze(self.state, "device-two", 2, NOW, last_success=None)
        path = self.state / dp_snooze.SNOOZE_NAME
        before = os.stat(path).st_mtime_ns
        with mock.patch.object(dp_snooze, "write_snoozes") as write:
            dp_snooze.clear(self.state, ("device-one",))
        write.assert_not_called()
        self.assertEqual(os.stat(path).st_mtime_ns, before)

    def test_clear_with_no_file_does_nothing(self) -> None:
        dp_snooze.clear(self.state, ("device-one",))
        self.assertFalse(self.state.exists())

    def test_clear_leaves_a_malformed_file_alone_after_acquiring_the_lock(self) -> None:
        existing = dp_snooze.SnoozeRead(
            {"device-one": dp_snooze.Snooze(since=_at(0), until=_at(2))}
        )
        malformed = dp_snooze.SnoozeRead({}, malformed=True)
        with (
            mock.patch.object(
                dp_snooze, "read_snoozes", side_effect=[existing, malformed]
            ) as read,
            mock.patch.object(dp_snooze, "write_snoozes") as write,
        ):
            dp_snooze.clear(self.state, ("device-one",))
        self.assertEqual(read.call_count, 2)
        write.assert_not_called()

    def test_a_held_lock_is_refused_as_busy_and_writes_nothing(self) -> None:
        path = self.state / dp_snooze.SNOOZE_LOCK_NAME
        held = run_lock.acquire(path, private=True)
        assert held is not None
        with held, self.assertRaisesRegex(dp_snooze.SnoozeBusy, "try again"):
            dp_snooze.snooze(
                self.state, "d", 2, NOW, last_success=None, sleep=lambda _s: None
            )
        self.assertFalse((self.state / dp_snooze.SNOOZE_NAME).exists())


class StandingTest(unittest.TestCase):
    """`standing`: whether a snooze is in effect, lapsed, or voided by a later copy."""

    SNOOZE = dp_snooze.Snooze(since=_at(-2), until=_at(5))

    def test_before_its_end_it_is_active(self) -> None:
        self.assertEqual(dp_snooze.standing(self.SNOOZE, None, NOW), dp_snooze.ACTIVE)

    def test_from_its_end_it_has_lapsed(self) -> None:
        later = NOW + timedelta(days=5)
        self.assertEqual(
            dp_snooze.standing(self.SNOOZE, _at(-9), later), dp_snooze.LAPSED
        )

    def test_a_copy_after_its_start_voids_it(self) -> None:
        self.assertIsNone(dp_snooze.standing(self.SNOOZE, _at(-1), NOW))

    def test_a_copy_before_its_start_does_not(self) -> None:
        self.assertEqual(
            dp_snooze.standing(self.SNOOZE, _at(-3), NOW), dp_snooze.ACTIVE
        )

    def test_times_that_are_not_times_void_it(self) -> None:
        bad = dp_snooze.Snooze(since="soon", until="later")
        self.assertIsNone(dp_snooze.standing(bad, None, NOW))
        naive = dp_snooze.Snooze(since="2021-03-01T00:00:00", until=_at(5))
        self.assertIsNone(dp_snooze.standing(naive, None, NOW))

    def test_an_end_past_the_cap_from_now_voids_it(self) -> None:
        far = dp_snooze.Snooze(since=_at(-1), until=_at(dp_snooze.MAX_DAYS + 1))
        self.assertIsNone(dp_snooze.standing(far, None, NOW))
        edge = dp_snooze.Snooze(since=_at(-1), until=_at(dp_snooze.MAX_DAYS))
        self.assertEqual(dp_snooze.standing(edge, None, NOW), dp_snooze.ACTIVE)

    def test_a_long_stretch_of_resnoozes_stays_active(self) -> None:
        # Kept since snoozing again keeps `since`: only the end's distance from now counts.
        long = dp_snooze.Snooze(since=_at(-200), until=_at(30))
        self.assertEqual(dp_snooze.standing(long, None, NOW), dp_snooze.ACTIVE)

    def test_an_unreadable_last_success_does_not_void_it(self) -> None:
        self.assertEqual(
            dp_snooze.standing(self.SNOOZE, "garbled", NOW), dp_snooze.ACTIVE
        )


if __name__ == "__main__":
    unittest.main()

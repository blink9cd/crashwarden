"""Tests for dp_added: when a device was added, and what status then counts it from."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

import _dp_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import dp_added
import dp_lock
import dp_state
import dp_status
import run_lock
from _dp_cli_case import NOW, FakeDevicectl
from _dp_manage_case import LISTED, PHONE, TABLET, ManageCase

import launchd_agent  # findable only once dp_added is imported

STAMP = NOW.isoformat(timespec="seconds")
LONG_AGO = (NOW - timedelta(days=30)).isoformat(timespec="seconds")


class FileTest(unittest.TestCase):
    """The file: written privately, read as untrusted, and never needed."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name) / "state"
        self.path = self.state / dp_added.ADDED_NAME

    def test_a_time_is_kept_until_the_device_is_forgotten(self) -> None:
        self.assertEqual(dp_added.read_added(self.state), {})
        dp_added.record(self.state, "a", STAMP, ["a"])
        dp_added.record(self.state, "b", LONG_AGO, ["a", "b"])
        self.assertEqual(dp_added.read_added(self.state), {"a": STAMP, "b": LONG_AGO})
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        dp_added.forget(self.state, "a")
        self.assertEqual(dp_added.read_added(self.state), {"b": LONG_AGO})

    def test_a_device_no_longer_configured_is_dropped_by_the_next_add(self) -> None:
        dp_added.record(self.state, "gone", STAMP, ["gone"])
        dp_added.record(self.state, "a", STAMP, ["a"])
        self.assertEqual(dp_added.read_added(self.state), {"a": STAMP})

    def test_forgetting_a_device_never_recorded_writes_nothing(self) -> None:
        dp_added.forget(self.state, "a")
        self.assertFalse(self.state.exists())

    def test_a_held_lock_is_refused(self) -> None:
        self.state.mkdir()
        held = run_lock.acquire(self.state / dp_added.ADDED_LOCK_NAME, private=True)
        assert held is not None
        with (
            held,
            mock.patch.object(dp_lock, "LOCK_WAITS", ()),
            self.assertRaisesRegex(OSError, "try again"),
        ):
            dp_added.record(self.state, "a", STAMP, ["a"])

    def test_a_file_that_is_no_record_reads_as_none(self) -> None:
        self.state.mkdir()
        for data in (
            b"{",
            b"[" * 100_000,
            b"[]",
            b'{"devices": []}',
            b'{"devices": {"a": 3}}',
            b" " * (dp_added.MAX_ADDED_BYTES + 1),
        ):
            with self.subTest(data[:20]):
                self.assertIsNone(dp_added.parse_added(data))
                self.path.write_bytes(data)
                self.assertEqual(dp_added.read_added(self.state), {})
        self.path.unlink()
        self.path.mkdir()
        self.assertEqual(dp_added.read_added(self.state), {})

    # Property: whatever the bytes, parsing returns times by id, or None.
    @given(st.binary(max_size=300) | st.text(max_size=300).map(str.encode))
    def test_fuzz_parse_added(self, data: bytes) -> None:
        parsed = dp_added.parse_added(data)
        if parsed is not None:
            self.assertTrue(all(isinstance(value, str) for value in parsed.values()))

    # Property: whatever ids and times are written read back unchanged.
    @given(st.dictionaries(st.text(max_size=20), st.text(max_size=20), max_size=5))
    def test_every_written_file_round_trips(self, added: dict[str, str]) -> None:
        data = json.dumps({"devices": added}).encode()
        self.assertEqual(dp_added.parse_added(data), added)


class StatusAfterAddTest(ManageCase):
    """An agent installed long ago raises no alarm about a device added today."""

    def setUp(self) -> None:
        super().setUp()
        self.found(devices=[LISTED])
        self.loaded()
        dp_state.write_install_time(self.state, LONG_AGO)
        with mock.patch("dp_agent.drift", return_value=()):
            self.assertEqual(
                self.said("--mode", "add-device", "--format", "json")[0], 0
            )

    def status(self) -> tuple[int, str]:
        with (
            mock.patch("dp_agent.drift", return_value=()),
            mock.patch("launchd_agent.installed_plist", return_value=None),
        ):
            return self.said("--mode", "status")

    def test_a_device_added_today_is_pending_not_overdue(self) -> None:
        code, text = self.status()
        self.assertEqual(code, 0, text)
        self.assertIn(f"pending, no copy attempted since it was added, {STAMP}", text)

    def test_a_run_carries_the_time_over_and_remove_drops_it(self) -> None:
        self.host = type(self.host)(
            **{**vars(self.host), "runner": FakeDevicectl(reachable=False)}
        )
        self.assertEqual(self.said("--mode", "run")[0], 0)
        self.assertEqual(dp_added.read_added(self.state), {PHONE: STAMP})
        self.said("--mode", "remove-device", "--id", PHONE)
        self.assertEqual(dp_added.read_added(self.state), {})

    def test_another_device_never_copied_still_counts_from_the_install(self) -> None:
        self.dest.mkdir()
        table = f'\n[[devices]]\nid = "{TABLET}"\ndestination = "{self.dest}"\n'
        self.config.write_text(self.text() + table, encoding="utf-8", newline="\n")
        code, text = self.status()
        self.assertEqual(code, 1)
        self.assertIn(f"{TABLET}: no copy attempted since install, {LONG_AGO}", text)
        self.assertNotIn(PHONE, text)


class JudgeAddedTest(unittest.TestCase):
    """What a never-copied device counts from: the latest of the times known for it."""

    def line(
        self,
        added: str,
        *,
        installed: str | None = LONG_AGO,
        first: str | None = None,
    ) -> tuple[int, str]:
        """The verdict on one device never copied, first attempted at `first`."""
        devices = {}
        if first is not None:
            failed = dp_state.FAILURE_DEVICE
            entry = dp_state.DeviceRecord(first, STAMP, None, 0, "no route", failed)
            devices["a"] = entry
        verdict = dp_status.judge(
            dp_status.StatusFacts(
                agent=launchd_agent.AgentState.LOADED,
                device_ids=("a",),
                record=dp_state.RunRecord(STAMP, devices),
                stale_days=7,
                now=NOW,
                installed=installed,
                added={"a": added},
            )
        )
        return verdict.code, verdict.lines[0]

    def test_the_later_of_the_two_starts_the_clock(self) -> None:
        self.assertEqual(self.line(STAMP)[0], 0)
        code, line = self.line(LONG_AGO, installed=STAMP)
        self.assertEqual(code, 0)
        self.assertIn(f"since install, {STAMP}", line)
        self.assertEqual(self.line(STAMP, installed=None)[0], 0)

    def test_an_old_attempt_from_before_the_add_does_not_count(self) -> None:
        code, line = self.line(STAMP, first=LONG_AGO)
        self.assertEqual(code, 0)
        self.assertIn(f"counting since it was added, {STAMP}", line)

    def test_a_time_still_to_come_or_not_a_time_is_ignored(self) -> None:
        future = (NOW + timedelta(days=900)).isoformat()
        for added in (future, "soon"):
            with self.subTest(added):
                self.assertEqual(self.line(added)[0], 1)


class AddRecordTest(ManageCase):
    """What add-device does when the time cannot be kept."""

    def test_a_time_that_cannot_be_written_is_a_warning(self) -> None:
        self.found(devices=[LISTED])
        self.loaded()
        broken = OSError("disk full")
        with mock.patch.object(dp_added, "record", side_effect=broken):
            code, reply = self.answer("--mode", "add-device")
        self.assertEqual(
            (code, reply["outcome"], reply["pull"]), (0, "added", "started")
        )
        self.assertIn("devicepull: warning: ", self.err.getvalue())
        self.assertIn(PHONE, self.text())


if __name__ == "__main__":
    unittest.main()

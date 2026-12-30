"""Tests for dp_run: one locked run over every configured device, recorded per device.

A fake runner stands in for devicectl: it writes an invented nested copy into the folder the
command names, or fails, so no test reaches a device or runs xcrun.
"""

from __future__ import annotations

import dataclasses
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import dp_config
import dp_flatten
import dp_run
import dp_state
import dp_tree
import run_lock

import atomic_write  # findable once dp_run has put the shared libraries on sys.path

#: Checked off Windows only, where `os.geteuid` exists; mypy narrows on the platform test.
_IS_ROOT = sys.platform != "win32" and os.geteuid() == 0

NOW = datetime(2021, 3, 4, 5, 6, 7, tzinfo=timezone.utc)
EARLIER = (NOW - timedelta(days=2)).isoformat(timespec="seconds")
READ_ONLY = 0o555


def _nowhere(_configured: Path | None) -> str | None:
    """A locator that finds no idevicecrashreport: these devices all use devicectl."""
    return None


def _argument(argv: Sequence[str], option: str) -> str:
    """The value following `option` in `argv`."""
    return argv[list(argv).index(option) + 1]


class FakeDevicectl:
    """Copies `tree` into the named destination for reachable devices; fails the rest."""

    def __init__(
        self,
        tree: dict[str, bytes],
        unreachable: Sequence[str] = (),
        listing: bytes | None = None,
        read_only: Sequence[str] = (),
    ) -> None:
        self.tree = tree
        #: Folders of the copy made read-only (0o555) once written, as a device can send.
        self.read_only = tuple(read_only)
        self.unreachable = set(unreachable)
        #: The list call's JSON; None makes the list call fail, so every device is tried.
        self.listing = listing
        self.calls: list[list[str]] = []

    def __call__(
        self, argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """Answer one devicectl call."""
        self.calls.append(list(argv))
        if argv[2] == "list":
            if self.listing is None:
                return subprocess.CompletedProcess(argv, 1, "", "ERROR: no list\n")
            Path(_argument(argv, "--json-output")).write_bytes(self.listing)
            return subprocess.CompletedProcess(argv, 0, "", "")
        if _argument(argv, "--device") in self.unreachable:
            return subprocess.CompletedProcess(argv, 1, "", "ERROR: no route\nmore\n")
        destination = Path(_argument(argv, "--destination"))
        for relative, data in self.tree.items():
            path = destination / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
        for folder in self.read_only:
            (destination / folder).chmod(READ_ONLY)
        Path(_argument(argv, "--json-output")).write_text(
            "{}", encoding="utf-8", newline="\n"
        )
        return subprocess.CompletedProcess(argv, 0, "", "")


class RunOnceTest(unittest.TestCase):
    """run_once against temporary destinations and state."""

    def setUp(self) -> None:
        """Two devices, each with its own destination folder, and a state folder."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = self.root / "state"
        self.one = self.root / "one"
        self.two = self.root / "two"
        self.one.mkdir()
        self.two.mkdir()
        self.config = dp_config.Config(
            devices=(
                dp_config.Device("device-one", self.one),
                dp_config.Device("device-two", self.two),
            ),
            stale_days=7,
            timeout_seconds=90,
        )

    def run_once(self, runner: FakeDevicectl) -> dp_run.RunResult:
        """Run once; the lock is free in every test that calls this."""
        result = dp_run.run_once(
            self.config, self.state, runner=runner, now=lambda: NOW, locate=_nowhere
        )
        assert result is not None
        return result

    def work_dirs(self) -> list[Path]:
        """Temporary copy folders left in the state folder."""
        return [
            p for p in self.state.iterdir() if p.name.startswith(dp_tree.WORK_PREFIX)
        ]

    def test_each_device_is_copied_flattened_and_recorded(self) -> None:
        runner = FakeDevicectl({"a.ips": b"1", "Retired/b.ips": b"2"})
        result = self.run_once(runner)
        self.assertEqual([o.kind for o in result.outcomes], [dp_run.COPIED] * 2)
        self.assertEqual(sorted(p.name for p in self.one.iterdir()), ["a.ips", "b.ips"])
        record = dp_state.read_last_run(self.state).record
        assert record is not None
        stamp = NOW.isoformat(timespec="seconds")
        self.assertEqual(
            record.devices["device-one"],
            dp_state.DeviceRecord(stamp, stamp, stamp, 2, None, None),
        )
        self.assertEqual(self.work_dirs(), [])

    def test_the_preflight_never_skips_a_missing_or_cached_disabled_device(
        self,
    ) -> None:
        listing = json.dumps(
            {
                "result": {
                    "devices": [
                        {
                            "identifier": "<core-two>",
                            "hardwareProperties": {"udid": "device-two"},
                            "deviceProperties": {"developerModeStatus": "disabled"},
                        }
                    ]
                }
            }
        ).encode()
        runner = FakeDevicectl({"a.ips": b"1"}, listing=listing)
        result = self.run_once(runner)
        self.assertEqual([o.kind for o in result.outcomes], [dp_run.COPIED] * 2)
        # The list was asked once, and each device was still copied.
        self.assertEqual(
            [argv[3] for argv in runner.calls], ["devices", "copy", "copy"]
        )
        self.assertEqual(self.work_dirs(), [])

    def test_a_listed_device_with_developer_mode_on_is_copied(self) -> None:
        listing = json.dumps(
            {
                "result": {
                    "devices": [
                        {"identifier": "device-one"},
                        {"hardwareProperties": {"udid": "device-two"}},
                    ]
                }
            }
        ).encode()
        result = self.run_once(FakeDevicectl({"a.ips": b"1"}, listing=listing))
        self.assertEqual([o.kind for o in result.outcomes], [dp_run.COPIED] * 2)

    def test_the_command_copies_into_a_fresh_folder_under_the_state(self) -> None:
        runner = FakeDevicectl({})
        self.run_once(runner)
        argv = runner.calls[1]
        copy = Path(_argument(argv, "--destination"))
        self.assertEqual(copy.parent.parent, self.state)
        self.assertNotEqual(Path(_argument(argv, "--json-output")).parent, copy)
        self.assertEqual(_argument(argv, "--timeout"), "90")

    def test_an_unreachable_device_is_recorded_and_the_next_still_runs(self) -> None:
        dp_state.write_last_run(
            self.state,
            dp_state.RunRecord(
                EARLIER,
                {
                    "device-one": dp_state.DeviceRecord(
                        EARLIER, EARLIER, EARLIER, 3, None, None
                    )
                },
            ),
        )
        runner = FakeDevicectl({"a.ips": b"1"}, unreachable=["device-one"])
        result = self.run_once(runner)
        self.assertEqual(
            [(o.device_id, o.kind) for o in result.outcomes],
            # The device never copied goes first.
            [("device-two", dp_run.COPIED), ("device-one", dp_run.UNREACHABLE)],
        )
        one = result.record.devices["device-one"]
        self.assertEqual(one.first_attempt, EARLIER)
        self.assertEqual(one.last_success, EARLIER)
        self.assertEqual(one.last_attempt, NOW.isoformat(timespec="seconds"))
        self.assertEqual(one.error, "ERROR: no route")
        self.assertEqual(one.failure, dp_state.FAILURE_DEVICE)
        self.assertEqual(one.files_added, 0)
        self.assertFalse(result.failed)
        self.assertEqual(self.work_dirs(), [])

    def test_a_local_failure_is_recorded_as_one(self) -> None:
        runner = FakeDevicectl({"a.ips": b"1"})
        failing = dp_flatten.FlattenResult(0, 0, 0, ("/x: boom", "/y: bang"))
        with mock.patch.object(dp_flatten, "flatten_tree", return_value=failing):
            result = self.run_once(runner)
        self.assertTrue(result.failed)
        one = result.record.devices["device-one"]
        self.assertEqual((one.failure, one.error), (dp_state.FAILURE_LOCAL, "/x: boom"))
        self.assertIsNone(one.last_success)

    def test_an_os_error_fails_only_that_device(self) -> None:
        runner = FakeDevicectl({"a.ips": b"1"})
        good = dp_flatten.FlattenResult(1, 0, 0, ())
        effects = [PermissionError(13, "Permission denied", "/d"), good]
        with mock.patch.object(dp_flatten, "flatten_tree", side_effect=effects):
            result = self.run_once(runner)
        self.assertEqual(
            [o.kind for o in result.outcomes], [dp_run.FAILED, dp_run.COPIED]
        )
        self.assertIn("Permission denied", result.outcomes[0].error or "")
        self.assertEqual(self.work_dirs(), [])

    def test_no_folder_for_the_device_list_is_a_warning_and_the_run_goes_on(
        self,
    ) -> None:
        runner = FakeDevicectl({"a.ips": b"1"})
        real = dp_tree.new_work
        full = OSError(28, "No space left on device")
        # The first temporary folder is the device list's; the devices' own are made.
        effects = iter([full])

        def new_work(state: Path) -> Path:
            failure = next(effects, None)
            if failure is not None:
                raise failure
            return real(state)

        with mock.patch.object(dp_tree, "new_work", side_effect=new_work):
            result = self.run_once(runner)
        self.assertEqual(
            [o.kind for o in result.outcomes], [dp_run.COPIED, dp_run.COPIED]
        )
        self.assertEqual(len(result.warnings), 1)
        self.assertIn("device list", result.warnings[0])
        self.assertIn("No space left on device", result.warnings[0])
        self.assertNotIn("list", [call[2] for call in runner.calls])
        self.assertEqual(dp_state.read_last_run(self.state).record, result.record)

    def test_no_temporary_folder_at_all_fails_each_device_and_still_records(
        self,
    ) -> None:
        runner = FakeDevicectl({"a.ips": b"1"})
        full = OSError(28, "No space left on device")
        with mock.patch.object(dp_tree, "new_work", side_effect=full):
            result = self.run_once(runner)
        self.assertEqual(
            [o.kind for o in result.outcomes], [dp_run.FAILED, dp_run.FAILED]
        )
        self.assertIn("device list", result.warnings[0])
        self.assertEqual(runner.calls, [])
        self.assertEqual(dp_state.read_last_run(self.state).record, result.record)

    def test_a_temporary_folder_has_no_random_name_and_is_private(self) -> None:
        # An error quotes its path, and one lasting failure must read the same every run.
        self.state.mkdir(parents=True)
        (self.state / f"{dp_tree.WORK_PREFIX}1").mkdir()
        work = dp_tree.new_work(self.state)
        self.assertEqual(work, self.state / f"{dp_tree.WORK_PREFIX}2")
        if os.name == "posix":
            self.assertEqual(work.stat().st_mode & 0o777, 0o700)

    def test_a_left_over_copy_is_removed_before_the_run(self) -> None:
        stale = self.state / f"{dp_tree.WORK_PREFIX}old"
        (stale / "copy").mkdir(parents=True)
        self.run_once(FakeDevicectl({}))
        self.assertFalse(stale.exists())

    @unittest.skipIf(_IS_ROOT, "root removes from a read-only folder")
    def test_a_read_only_folder_in_the_copy_is_removed_and_the_copy_stands(
        self,
    ) -> None:
        runner = FakeDevicectl({"Retired/a.ips": b"1"}, read_only=["Retired"])
        result = self.run_once(runner)
        self.assertEqual([o.kind for o in result.outcomes], [dp_run.COPIED] * 2)
        self.assertEqual(result.warnings, ())
        self.assertEqual(self.work_dirs(), [])

    @unittest.skipIf(_IS_ROOT, "root removes from a read-only folder")
    def test_a_read_only_leftover_from_a_killed_run_is_removed(self) -> None:
        stale = self.state / f"{dp_tree.WORK_PREFIX}old"
        locked = stale / "copy" / "Retired"
        locked.mkdir(parents=True)
        (locked / "a.ips").write_bytes(b"1")
        deeper = locked / "deeper"
        (deeper / "inner").mkdir(parents=True)
        (deeper / "inner" / "b.ips").write_bytes(b"2")
        (deeper / "inner").chmod(READ_ONLY)
        outside = self.root / "outside"
        outside.mkdir(mode=0o750)
        outside.chmod(0o750)
        (deeper / "link").symlink_to(outside, target_is_directory=True)
        deeper.chmod(0)
        locked.chmod(READ_ONLY)
        result = self.run_once(FakeDevicectl({"a.ips": b"1"}))
        self.assertFalse(stale.exists())
        # The link was removed, never followed: what it named keeps its mode.
        self.assertEqual(outside.stat().st_mode & 0o777, 0o750)
        self.assertEqual([o.kind for o in result.outcomes], [dp_run.COPIED] * 2)

    def test_a_folder_that_cannot_be_removed_is_a_warning_only(self) -> None:
        stale = self.state / f"{dp_tree.WORK_PREFIX}old"
        stale.mkdir(parents=True)
        refused = PermissionError(1, "Operation not permitted")
        with mock.patch.object(shutil, "rmtree", side_effect=refused):
            result = self.run_once(FakeDevicectl({"a.ips": b"1"}))
        # Every device was still tried and copied: a removal never changes an outcome.
        self.assertEqual([o.kind for o in result.outcomes], [dp_run.COPIED] * 2)
        self.assertFalse(result.failed)
        # The leftover, the listing's folder, and each device's folder.
        self.assertEqual(len(result.warnings), 4)
        self.assertTrue(all("could not be removed" in line for line in result.warnings))
        self.assertIn("Operation not permitted", result.warnings[0])

    def test_a_link_in_place_of_a_work_folder_is_a_warning_not_a_silent_skip(
        self,
    ) -> None:
        # rmtree refuses a link and hands it to the handler; skipping it in silence
        # would hide a state folder someone tampered with.
        outside = Path(self.enterContext(tempfile.TemporaryDirectory()))
        (outside / "keep").write_bytes(b"1")
        self.state.mkdir(parents=True, exist_ok=True)
        link = self.state / f"{dp_tree.WORK_PREFIX}linked"
        link.symlink_to(outside, target_is_directory=True)
        warning = dp_tree.remove_tree(link)
        self.assertIsNotNone(warning)
        self.assertIn("could not be removed", str(warning))
        # The link's target is never touched.
        self.assertTrue((outside / "keep").exists())

    def test_a_removal_that_fails_after_the_retry_is_a_warning(self) -> None:
        if _IS_ROOT:
            self.skipTest("root removes from a read-only folder")
        stale = self.state / f"{dp_tree.WORK_PREFIX}old"
        (stale / "sub").mkdir(parents=True)
        (stale / "sub" / "f").write_bytes(b"1")
        (stale / "sub").chmod(READ_ONLY)
        self.addCleanup((stale / "sub").chmod, 0o700)
        refused = PermissionError(1, "Operation not permitted")
        with mock.patch.object(os, "chmod", side_effect=refused):
            warning = dp_tree.remove_tree(stale)
        self.assertIsNotNone(warning)
        self.assertIn("could not be removed", warning or "")

    def test_an_entry_already_gone_is_no_error_for_the_retry(self) -> None:
        gone = self.root / "gone"
        refused = FileNotFoundError(2, "No such file or directory", str(gone))
        # Nothing to make writable and nothing to retry: the handler returns quietly.
        dp_tree._make_writable_and_retry(os.unlink, str(gone), refused)
        self.assertFalse(gone.exists())

    def test_a_staging_leftover_in_a_destination_is_reported_never_deleted(
        self,
    ) -> None:
        leftover = self.one / atomic_write.staging_name("a.ips", "0123abcd")
        leftover.write_bytes(b"half")
        (self.one / "not-ours.partial").write_bytes(b"x")
        result = self.run_once(FakeDevicectl({}))
        self.assertEqual(len(result.warnings), 1)
        self.assertIn(str(leftover), result.warnings[0])
        self.assertTrue(leftover.exists())

    @unittest.skipIf(_IS_ROOT, "root lists a mode-000 folder")
    def test_a_destination_that_cannot_be_listed_is_a_warning(self) -> None:
        self.one.chmod(0)
        self.addCleanup(self.one.chmod, 0o700)
        result = self.run_once(FakeDevicectl({}))
        self.assertEqual([o.kind for o in result.outcomes], [dp_run.COPIED] * 2)
        self.assertEqual(len(result.warnings), 1)
        self.assertIn("could not be checked", result.warnings[0])

    def test_a_switched_off_device_is_skipped_and_keeps_its_record(self) -> None:
        kept = dp_state.DeviceRecord(EARLIER, EARLIER, EARLIER, 3, None, None)
        dp_state.write_last_run(
            self.state, dp_state.RunRecord(EARLIER, {"device-two": kept})
        )
        one, two = self.config.devices
        self.config = dataclasses.replace(
            self.config, devices=(one, dataclasses.replace(two, enabled=False))
        )
        runner = FakeDevicectl({"a.ips": b"1"})
        result = self.run_once(runner)
        self.assertEqual(
            [(o.device_id, o.kind) for o in result.outcomes],
            [("device-one", dp_run.COPIED), ("device-two", dp_run.SWITCHED_OFF)],
        )
        self.assertEqual(
            [_argument(argv, "--device") for argv in runner.calls[1:]], ["device-one"]
        )
        self.assertEqual(list(self.two.iterdir()), [])
        self.assertEqual(result.record.devices["device-two"], kept)
        self.assertFalse(result.failed)

    def test_a_switched_off_device_never_attempted_gets_no_record(self) -> None:
        one, two = self.config.devices
        self.config = dataclasses.replace(
            self.config, devices=(one, dataclasses.replace(two, enabled=False))
        )
        result = self.run_once(FakeDevicectl({}))
        self.assertEqual(sorted(result.record.devices), ["device-one"])

    def test_a_device_no_longer_configured_is_dropped_from_the_record(self) -> None:
        gone = dp_state.DeviceRecord(EARLIER, EARLIER, EARLIER, 1, None, None)
        dp_state.write_last_run(self.state, dp_state.RunRecord(EARLIER, {"gone": gone}))
        result = self.run_once(FakeDevicectl({}))
        self.assertEqual(sorted(result.record.devices), ["device-one", "device-two"])

    def test_a_malformed_previous_record_starts_afresh(self) -> None:
        self.state.mkdir()
        (self.state / dp_state.LAST_RUN_NAME).write_text(
            "nope", encoding="utf-8", newline="\n"
        )
        result = self.run_once(FakeDevicectl({}))
        self.assertEqual(
            result.record.devices["device-one"].first_attempt,
            NOW.isoformat(timespec="seconds"),
        )

    def test_a_held_lock_steps_aside(self) -> None:
        lock = run_lock.acquire(self.state / dp_state.LOCK_NAME, private=True)
        assert lock is not None
        with lock:
            outcome = dp_run.run_once(
                self.config,
                self.state,
                runner=FakeDevicectl({}),
                now=lambda: NOW,
                locate=_nowhere,
            )
        self.assertIsNone(outcome)


if __name__ == "__main__":
    unittest.main()

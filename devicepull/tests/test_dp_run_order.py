"""Tests for a run's order and its record: new devices first, each result kept at once."""

from __future__ import annotations

import dataclasses
import subprocess
import tempfile
import unittest
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import dp_config
import dp_run
import dp_state

import cw_devices

NOW = datetime(2021, 3, 4, 5, 6, 7, tzinfo=timezone.utc)
COPIED = dp_state.DeviceRecord("t0", "t0", "t0", 0, None, None)


class OrderTest(unittest.TestCase):
    """One run over an old and a new device."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.state = self.home / "state"
        root = cw_devices.ensure_root(self.home)
        self.config = dp_config.Config(
            devices=tuple(
                dp_config.Device(name, root / name) for name in ("old", "new")
            ),
            stale_days=7,
            timeout_seconds=90,
        )
        for device in self.config.devices:
            device.destination.mkdir()
        dp_state.write_last_run(self.state, dp_state.RunRecord("t0", {"old": COPIED}))
        self.asked: list[str] = []
        #: The record as it stood when each device's copy began.
        self.seen: dict[str, dict[str, str]] = {}

    def runner(
        self, argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """Answer one devicectl call: no list, and one report from each device."""
        del timeout
        args = list(argv)
        if args[2] == "list":
            return subprocess.CompletedProcess(args, 1, "", "")
        device = args[args.index("--device") + 1]
        self.asked.append(device)
        record = dp_state.read_last_run(self.state).record
        assert record is not None
        self.seen[device] = {k: v.last_attempt for k, v in record.devices.items()}
        (Path(args[args.index("--destination") + 1]) / "a.ips").write_bytes(b"x")
        return subprocess.CompletedProcess(args, 0, "", "")

    def run_once(self, config: dp_config.Config) -> dp_run.RunResult:
        """Run `config` once under this test's home; nothing else holds the lock."""
        result = dp_run.run_once(
            config,
            self.state,
            runner=self.runner,
            now=lambda: NOW,
            locate=lambda _configured: None,
            home=self.home,
        )
        assert result is not None
        return result

    def test_new_first_each_recorded_before_the_next_and_crashkeep_woken(self) -> None:
        result = self.run_once(self.config)
        self.assertEqual(self.asked, ["new", "old"])
        stamp = NOW.isoformat(timespec="seconds")
        self.assertEqual(self.seen["old"], {"old": "t0", "new": stamp})
        self.assertTrue(cw_devices.marker_path(self.home).is_file())
        self.assertEqual(result.warnings, ())

    def test_no_devices_is_a_run_that_does_nothing(self) -> None:
        config = dp_config.Config(devices=(), stale_days=7, timeout_seconds=90)
        result = self.run_once(config)
        self.assertEqual((result.outcomes, self.asked), ((), []))

    def test_a_result_not_recorded_part_way_is_a_warning_and_the_next_still_runs(
        self,
    ) -> None:
        real = dp_state.write_last_run
        # The first device's own write fails; the second's, and the run's last, succeed.
        failures = iter([OSError("full")])

        def write(state: Path, record: dp_state.RunRecord) -> None:
            failure = next(failures, None)
            if failure is not None:
                raise failure
            real(state, record)

        with mock.patch.object(dp_state, "write_last_run", side_effect=write):
            result = self.run_once(self.config)
        self.assertEqual(self.asked, ["new", "old"])
        self.assertEqual(len(result.warnings), 1)
        self.assertIn("full", result.warnings[0])
        self.assertEqual(dp_state.read_last_run(self.state).record, result.record)

    def test_a_record_that_cannot_be_written_at_all_still_fails_the_run(self) -> None:
        with (
            mock.patch.object(dp_state, "write_last_run", side_effect=OSError("full")),
            self.assertRaisesRegex(OSError, "full"),
        ):
            self.run_once(self.config)
        self.assertEqual(self.asked, ["new", "old"])

    def test_a_pull_that_adds_nothing_leaves_crashkeep_alone(self) -> None:
        for device in self.config.devices:
            (device.destination / "a.ips").write_bytes(b"x")
        self.run_once(self.config)
        self.assertEqual(self.asked, ["new", "old"])
        self.assertFalse(cw_devices.marker_path(self.home).exists())

    def test_a_device_tried_but_never_copied_still_leads(self) -> None:
        tried = dataclasses.replace(COPIED, last_success=None)
        dp_state.write_last_run(
            self.state, dp_state.RunRecord("t0", {"old": COPIED, "new": tried})
        )
        self.run_once(self.config)
        self.assertEqual(self.asked, ["new", "old"])

    def test_a_marker_that_cannot_be_written_is_a_warning_and_the_next_still_runs(
        self,
    ) -> None:
        # A folder in the marker's place refuses the replacement, whoever runs the test.
        cw_devices.marker_path(self.home).mkdir()
        result = self.run_once(self.config)
        self.assertEqual(self.asked, ["new", "old"])
        self.assertEqual([o.kind for o in result.outcomes], [dp_run.COPIED] * 2)
        self.assertFalse(result.failed)
        self.assertEqual(len(result.warnings), 2)
        for line in result.warnings:
            self.assertIn("crashkeep could not be told of new reports", line)


if __name__ == "__main__":
    unittest.main()

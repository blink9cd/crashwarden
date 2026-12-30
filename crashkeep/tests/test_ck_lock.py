"""Tests for the run lock crashkeep takes on each system: private on macOS, ordinary on Windows.

`run_lock`'s private lock opens with `O_NOFOLLOW`, which Windows lacks, so there it refuses.
The platform is handed in, so both choices are checked on either host.
"""

from __future__ import annotations

import dataclasses
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import ck_run
import ck_state
import run_lock
from _ck_cli_case import CliCase, crashkeep
from _ck_fixtures import plenty_free, write_file
from ck_config import Config

NOW = datetime(2021, 3, 4, 5, 6, 7, tzinfo=timezone.utc)


class RunLockTest(unittest.TestCase):
    """run_once takes the lock its platform has, and steps aside when it is held."""

    def setUp(self) -> None:
        """A state folder that does not exist yet, and a config with no source."""
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.state = self.root / "state"
        self.config = Config(self.root / "archive", (), 500)

    def run_on(self, platform: str) -> ck_state.RunRecord | None:
        """One run as `platform`, at a fixed time."""
        return ck_run.run_once(
            self.config, self.state, now=lambda: NOW, platform=platform
        )

    def test_each_platform_asks_for_its_own_lock(self) -> None:
        path = self.state / ck_state.LOCK_NAME
        for platform, wanted in (
            ("win32", mock.call(path)),
            ("darwin", mock.call(path, private=True)),
            ("linux", mock.call(path, private=True)),
        ):
            with (
                self.subTest(platform=platform),
                mock.patch.object(run_lock, "acquire", return_value=None) as acquire,
            ):
                self.assertIsNone(self.run_on(platform))
                self.assertEqual([wanted], acquire.call_args_list)

    def test_a_windows_run_records_and_a_second_one_steps_aside(self) -> None:
        # The ordinary lock works on every host, so this is the real one.
        record = self.run_on("win32")
        self.assertIsNotNone(record)
        self.assertEqual(ck_state.read_last_run(self.state).record, record)
        lock = run_lock.acquire(self.state / ck_state.LOCK_NAME)
        assert lock is not None
        with lock:
            self.assertIsNone(self.run_on("win32"))


class HostPlatformTest(CliCase):
    """The entry point hands a run the host's platform."""

    def test_the_real_host_names_this_process_s_platform(self) -> None:
        self.assertEqual(crashkeep.real_host().platform, sys.platform)

    def test_a_windows_host_runs_under_the_ordinary_lock(self) -> None:
        plenty_free(self)
        self.archive = self.home / "archive"  # Windows keeps it in the profile
        self.write_config()
        write_file(self.src, "a.dmp", b"invented minidump")
        data = self.home / "AppData"
        env = {
            "LOCALAPPDATA": str(data / "Local"),
            "APPDATA": str(data / "Roaming"),
            "SystemRoot": str(self.root / "Windows"),
        }
        self.host = dataclasses.replace(self.host, platform="win32", env=env)
        with mock.patch.object(run_lock, "acquire", wraps=run_lock.acquire) as acquire:
            self.assertEqual(self.main("--mode", "run"), 0, self.err.getvalue())
        acquire.assert_called_once_with(self.state / ck_state.LOCK_NAME)
        self.assertIn("1 new,", self.out.getvalue())


if __name__ == "__main__":
    unittest.main()

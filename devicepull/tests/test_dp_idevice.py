"""Tests for dp_idevice: finding idevicecrashreport, its command line, and its two tries.

A fake runner stands in for every call and every executable is an invented file in a
temporary folder, so no test runs the real idevicecrashreport or reaches a device. The
Homebrew folders are replaced in every search, so a real install on this Mac is never found.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path

import dp_devicectl
import dp_idevice

DEVICE = "<udid-one>"


def _executable(folder: Path, name: str = dp_idevice.NAME) -> Path:
    """An invented executable file named `name` in `folder`."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8", newline="\n")
    path.chmod(0o700)
    return path


class FindExecutableTest(unittest.TestCase):
    """find_executable: the configured path, else PATH plus the Homebrew folders."""

    def setUp(self) -> None:
        """A temporary folder standing in for every bin folder."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.empty = self.root / "empty"
        self.empty.mkdir()

    def find(
        self, configured: Path | None, path_env: str | None, extra: Sequence[str]
    ) -> str | None:
        """Search with `path_env` and `extra` in place of the real folders."""
        return dp_idevice.find_executable(
            configured, path_env=path_env, extra_dirs=extra
        )

    def test_the_homebrew_folders_are_the_standard_prefixes(self) -> None:
        self.assertEqual(
            dp_idevice.HOMEBREW_DIRS, ("/opt/homebrew/bin", "/usr/local/bin")
        )

    def test_a_configured_executable_is_used_as_is(self) -> None:
        tool = _executable(self.root / "chosen")
        other = _executable(self.root / "onpath")
        self.assertEqual(self.find(tool, str(other.parent), ()), str(tool))

    def test_a_configured_path_that_is_not_an_executable_is_not_found(self) -> None:
        # The configured path is the answer: PATH is not searched in its place.
        on_path = _executable(self.root / "onpath")
        missing = self.root / "missing" / dp_idevice.NAME
        self.assertIsNone(self.find(missing, str(on_path.parent), ()))

    def test_path_is_searched_first(self) -> None:
        first = _executable(self.root / "first")
        brew = _executable(self.root / "brew")
        self.assertEqual(
            self.find(None, str(first.parent), (str(brew.parent),)), str(first)
        )

    def test_a_homebrew_folder_is_found_with_a_minimal_path(self) -> None:
        brew = _executable(self.root / "brew")
        for path_env in (None, "", str(self.empty)):
            with self.subTest(path_env=path_env):
                self.assertEqual(
                    self.find(None, path_env, (str(self.empty), str(brew.parent))),
                    str(brew),
                )

    def test_a_relative_path_entry_is_never_searched(self) -> None:
        # Resolved against the working directory, a relative entry would make the
        # answer depend on where the run was started.
        _executable(self.root / "rel")
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.root)
        self.assertIsNone(self.find(None, "rel", ()))

    def test_nowhere_is_not_found(self) -> None:
        self.assertIsNone(self.find(None, str(self.empty), (str(self.empty),)))

    def test_the_real_locator_takes_a_configured_path(self) -> None:
        # A configured path is checked directly, so nothing on this Mac's PATH is read.
        tool = _executable(self.root / "chosen")
        self.assertEqual(dp_idevice.real_locator(tool), str(tool))


class RecordingRunner:
    """Answers each call in turn from `answers`, writing a report for each success."""

    def __init__(
        self, *answers: subprocess.CompletedProcess[str] | BaseException
    ) -> None:
        self.answers = list(answers)
        self.calls: list[tuple[list[str], float]] = []

    def __call__(
        self, argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """Record the call, then answer; a success leaves a nested report."""
        self.calls.append((list(argv), timeout))
        answer = self.answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        if answer.returncode == 0:
            report = Path(argv[-1]) / "Retired" / "a.ips"
            report.parent.mkdir(parents=True)
            report.write_bytes(b"invented")
        return answer


def _done(code: int, out: str = "", err: str = "") -> subprocess.CompletedProcess[str]:
    """A finished idevicecrashreport process."""
    return subprocess.CompletedProcess(["idevicecrashreport"], code, out, err)


class CopyReportsTest(unittest.TestCase):
    """copy_argv and copy_reports: USB first, the network once, never a removal."""

    def setUp(self) -> None:
        """A temporary work folder, as a run makes under its state folder."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.work = Path(tmp.name)

    def copy(self, runner: RecordingRunner) -> dp_idevice.Pulled:
        """Copy the invented device's reports through `runner`."""
        return dp_idevice.copy_reports(
            "/opt/x/bin/idevicecrashreport",
            DEVICE,
            self.work,
            timeout_seconds=90,
            runner=runner,
        )

    def assert_keeps_everything(self, runner: RecordingRunner) -> None:
        """Every argv the runner saw keeps the device's reports and removes nothing."""
        self.assertTrue(runner.calls)
        for argv, _timeout in runner.calls:
            self.assertIn("-k", argv)
            self.assertNotIn("--remove-all", argv)
            self.assertNotIn("-r", argv)

    def test_the_usb_command(self) -> None:
        self.assertEqual(
            dp_idevice.copy_argv("/x/tool", DEVICE, Path("/w/usb"), network=False),
            ["/x/tool", "-k", "-u", DEVICE, "/w/usb"],
        )

    def test_the_network_command(self) -> None:
        self.assertEqual(
            dp_idevice.copy_argv("/x/tool", DEVICE, Path("/w/net"), network=True),
            ["/x/tool", "-k", "-u", DEVICE, "-n", "/w/net"],
        )

    def test_usb_success_is_one_call_into_a_fresh_folder(self) -> None:
        runner = RecordingRunner(_done(0))
        pulled = self.copy(runner)
        self.assertIsNone(pulled.error)
        assert pulled.folder is not None
        self.assertEqual(pulled.folder.parent, self.work)
        self.assertTrue((pulled.folder / "Retired" / "a.ips").is_file())
        self.assertEqual(len(runner.calls), 1)
        self.assertNotIn("-n", runner.calls[0][0])
        self.assertEqual(runner.calls[0][1], dp_devicectl.process_timeout(90))
        self.assertEqual(os.stat(pulled.folder).st_mode & 0o777, 0o700)
        self.assert_keeps_everything(runner)

    def test_a_usb_failure_is_tried_once_over_the_network_into_its_own_folder(
        self,
    ) -> None:
        runner = RecordingRunner(_done(1, "", "No device found.\n"), _done(0))
        pulled = self.copy(runner)
        self.assertIsNone(pulled.error)
        assert pulled.folder is not None
        usb, network = (Path(argv[-1]) for argv, _ in runner.calls)
        self.assertNotEqual(usb, network)
        self.assertEqual(pulled.folder, network)
        self.assertIn("-n", runner.calls[1][0])
        self.assert_keeps_everything(runner)

    def test_both_failing_records_each_first_line(self) -> None:
        runner = RecordingRunner(
            _done(1, "", "\n No device found.\nmore\n"), _done(2, "said this\n", "")
        )
        pulled = self.copy(runner)
        self.assertIsNone(pulled.folder)
        self.assertEqual(
            pulled.error, "over USB: No device found.; over the network: said this"
        )
        self.assert_keeps_everything(runner)

    def test_a_silent_failure_names_the_exit_code(self) -> None:
        pulled = self.copy(RecordingRunner(_done(3), _done(4)))
        self.assertIn("idevicecrashreport exited with code 3", pulled.error or "")
        self.assertIn("idevicecrashreport exited with code 4", pulled.error or "")

    def test_a_timeout_and_a_start_failure_are_reasons(self) -> None:
        runner = RecordingRunner(
            subprocess.TimeoutExpired(["idevicecrashreport"], 120),
            PermissionError(13, "Permission denied"),
        )
        pulled = self.copy(runner)
        self.assertIsNone(pulled.folder)
        self.assertIn("did not finish within 120 s", pulled.error or "")
        self.assertIn("could not start: Permission denied", pulled.error or "")
        self.assert_keeps_everything(runner)


if __name__ == "__main__":
    unittest.main()

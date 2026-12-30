"""Tests for devicepull.py: modes, exit codes and messages, through a fake Host.

devicectl is a fake runner on the Host, launchd is replaced at `launchd_agent`'s own calls,
and every path is under a temporary folder, so no test reaches a device, the real launchd,
or the real home folder.
"""

from __future__ import annotations

import dataclasses
import plistlib
import subprocess
import sys
import unittest
from collections.abc import Sequence
from datetime import timedelta
from unittest import mock

import dp_agent  # puts the shared libraries on sys.path, so it comes before them
import dp_flatten
import dp_idevice
import dp_state
from _dp_cli_case import (
    LOADED,
    NOW,
    PYTHON,
    SCRIPT,
    CliCase,
    FakeDevicectl,
    answers,
    devicepull,
)

import cw_devices  # this and the three below are findable only once dp_agent is imported
import cw_launcher
import launchd_agent
import run_lock

LAUNCHER = "/opt/example/Example Launcher.app/Contents/MacOS/launcher"


def fake_launchctl() -> launchd_agent.Launchctl:
    """A Launchctl whose run answers every call exit 0 with the launcher's path."""
    return launchd_agent.Launchctl(
        run=lambda argv, timeout: subprocess.CompletedProcess(argv, 0, LAUNCHER, ""),
        uid=501,
        clock=lambda: 0.0,
        sleep=lambda _: None,
    )


class FakeClient:
    """A stand-in launcher client: no launcher, a launcher path, or a refusal."""

    class LauncherRefused(Exception):
        """The client's refusal."""

    def __init__(self, answer: str | Exception | None) -> None:
        self.answer = answer

    @staticmethod
    def venv_python(executable: str, prefix: str, base_prefix: str) -> str:
        """The real client's rule: a venv's bin/python, else the executable."""
        return executable if prefix == base_prefix else f"{prefix}/bin/python"

    def launcher_program(
        self,
        script: str,
        script_args: Sequence[str],
        *,
        run: cw_launcher.LocateRun,
        python: str,
        platform: str,
        profile: str,
    ) -> list[str] | None:
        """Ask ``run`` once, as the real client asks ``locate``, then answer."""
        run(["locate"], 10.0)
        if isinstance(self.answer, Exception):
            raise self.answer
        if self.answer is None:
            return None
        return [self.answer, "--python", python, "--script", script, "--", *script_args]


class CliTest(CliCase):
    """main() against temporary folders, a fake Host and a replaced launchd."""

    # --- run ---------------------------------------------------------------------------

    def test_run_copies_and_prints_a_line_per_device(self) -> None:
        self.write_config()
        self.assertEqual(self.main("--mode", "run"), 0, self.err.getvalue())
        self.assertEqual((self.dest / "a.ips").read_bytes(), b"invented")
        self.assertIn("device-one: copied, 1 new", self.out.getvalue())

    def test_run_wakes_crashkeep_for_a_device_in_the_shared_folder(self) -> None:
        self.dest = cw_devices.ensure_root(self.home) / "one"
        self.write_config()
        self.assertEqual(self.main("--mode", "run"), 0, self.err.getvalue())
        self.assertTrue(cw_devices.marker_path(self.home).is_file())

    def test_a_config_with_no_device_runs_and_is_healthy(self) -> None:
        self.config.parent.mkdir(parents=True)
        self.config.write_text("stale_days = 7\n", encoding="utf-8", newline="\n")
        self.assertEqual(self.main("--mode", "run"), 0)
        self.assertEqual((self.out.getvalue(), self.err.getvalue()), ("", ""))
        self.assertEqual(self.status(), 0)
        self.assertEqual(self.out.getvalue(), "devicepull: no devices are set up\n")

    def test_an_unreachable_device_is_not_a_failure(self) -> None:
        self.write_config()
        self.host = dataclasses.replace(
            self.host, runner=FakeDevicectl(reachable=False)
        )
        self.assertEqual(self.main("--mode", "run"), 0)
        self.assertIn("not reached: ERROR: no route", self.out.getvalue())

    def test_an_idevicecrashreport_device_not_found_is_not_a_failure(self) -> None:
        self.write_config()
        text = self.config.read_text(encoding="utf-8")
        self.config.write_text(
            text + 'route = "idevicecrashreport"\n', encoding="utf-8", newline="\n"
        )
        self.assertEqual(self.main("--mode", "run"), 0, self.err.getvalue())
        self.assertIn("not reached: idevicecrashreport not found", self.out.getvalue())

    def test_a_local_failure_is_exit_1(self) -> None:
        self.write_config()
        with mock.patch.object(dp_flatten, "MAX_FILE_BYTES", 1):
            self.assertEqual(self.main("--mode", "run"), 1)
        self.assertIn("failed", self.err.getvalue())

    def test_run_without_a_config_is_exit_2(self) -> None:
        self.assertEqual(self.main("--mode", "run"), 2)
        self.assertIn("no config at", self.err.getvalue())

    def test_run_with_a_missing_destination_fails_that_device(self) -> None:
        self.write_config(make_dest=False)
        self.assertEqual(self.main("--mode", "run"), 1)
        self.assertIn(f"{self.dest}, is missing", self.err.getvalue())
        self.assertFalse(self.dest.exists())

    def test_a_run_finding_the_lock_held_exits_0(self) -> None:
        self.write_config()
        lock = run_lock.acquire(self.state / dp_state.LOCK_NAME, private=True)
        assert lock is not None
        with lock:
            self.assertEqual(self.main("--mode", "run"), 0)
        self.assertIn("another run is in progress", self.out.getvalue())

    def test_an_unwritable_state_is_exit_1(self) -> None:
        self.write_config()
        self.state.parent.mkdir(parents=True, exist_ok=True)
        self.state.write_text("a file, not a folder", encoding="utf-8", newline="\n")
        self.assertEqual(self.main("--mode", "run"), 1)
        self.assertIn("devicepull:", self.err.getvalue())

    def test_the_default_paths_follow_xdg(self) -> None:
        env = {
            "XDG_CONFIG_HOME": str(self.root / "xdg"),
            "XDG_STATE_HOME": str(self.root / "xdgs"),
        }
        self.host = dataclasses.replace(self.host, env=env)
        code = devicepull.main(["--mode", "run"], self.host)
        self.assertEqual(code, 2)
        self.assertIn(str(self.root / "xdg" / "crashwarden"), self.err.getvalue())

    # --- install -----------------------------------------------------------------------

    def install_with(self, client: FakeClient | None) -> tuple[int, mock.MagicMock]:
        """Install with `client` as the tree's launcher client (None: no launcher)."""
        self.host = dataclasses.replace(self.host, launchctl=fake_launchctl)
        with (
            mock.patch.object(cw_launcher, "launcher_client", return_value=client),
            mock.patch.object(cw_launcher, "_PLATFORM", "darwin"),
            mock.patch.object(launchd_agent, "install_agent") as install,
        ):
            code = self.main("--mode", "install")
        return code, install

    def test_install_loads_the_direct_form(self) -> None:
        self.write_config()
        code, install = self.install_with(None)
        self.assertEqual(code, 0, self.err.getvalue())
        plist = plistlib.loads(install.call_args.kwargs["plist"])
        self.assertEqual(
            plist["ProgramArguments"],
            [PYTHON, str(SCRIPT), *dp_agent.script_args(self.config, self.state)],
        )
        self.assertTrue(self.state.is_dir())
        self.assertIn("installed local.devicepull", self.out.getvalue())
        self.assertEqual(
            dp_state.read_install_time(self.state), NOW.isoformat(timespec="seconds")
        )

    def test_install_bakes_the_config_s_daily_time(self) -> None:
        self.write_config('daily_at = "06:30"\n')
        code, install = self.install_with(None)
        self.assertEqual(code, 0, self.err.getvalue())
        plist = plistlib.loads(install.call_args.kwargs["plist"])
        self.assertEqual(plist["StartCalendarInterval"], {"Hour": 6, "Minute": 30})

    def test_a_healthy_launcher_installs_the_launcher_form(self) -> None:
        self.write_config()
        code, install = self.install_with(FakeClient(LAUNCHER))
        self.assertEqual(code, 0, self.err.getvalue())
        plist = plistlib.loads(install.call_args.kwargs["plist"])
        self.assertEqual(plist["ProgramArguments"][0], LAUNCHER)

    def test_an_unhealthy_launcher_refuses_and_writes_nothing(self) -> None:
        self.write_config()
        refusal = FakeClient.LauncherRefused("not healthy")
        code, install = self.install_with(FakeClient(refusal))
        self.assertEqual(code, 2)
        self.assertEqual(self.err.getvalue(), "ERROR: not healthy\n")
        install.assert_not_called()
        self.assertFalse(self.state.exists())

    def test_install_routes_tmpdir_where_the_scratch_volume_is_configured(self) -> None:
        self.write_config()
        root = self.home / "workspace_files" / "scratch"
        self.host.fstab.write_text(
            f"UUID=0000-1111 {root} apfs rw\n", encoding="utf-8", newline="\n"
        )
        code, install = self.install_with(None)
        self.assertEqual(code, 0, self.err.getvalue())
        plist = plistlib.loads(install.call_args.kwargs["plist"])
        self.assertEqual(plist["EnvironmentVariables"], {"TMPDIR": str(root / "tmp")})

    def test_install_without_a_config_is_refused(self) -> None:
        code, install = self.install_with(None)
        self.assertEqual(code, 2)
        install.assert_not_called()

    def test_install_with_a_missing_destination_is_refused(self) -> None:
        self.write_config(make_dest=False)
        code, install = self.install_with(None)
        self.assertEqual(code, 2)
        install.assert_not_called()

    def test_launchd_not_settling_is_exit_2(self) -> None:
        self.write_config()
        failure = launchd_agent.LaunchdError("launchd did not settle")
        with mock.patch.object(launchd_agent, "install_agent", side_effect=failure):
            self.assertEqual(self.main("--mode", "install"), 2)
        self.assertIn("launchd did not settle", self.err.getvalue())

    def test_the_real_host_is_this_process(self) -> None:
        # Construction only: nothing runs, so nothing on the host is touched.
        host = devicepull.real_host()
        self.assertEqual(host.prefix, sys.prefix)
        self.assertEqual(host.fstab, dp_agent.LIVE_FSTAB)
        self.assertIs(host.locate, dp_idevice.real_locator)

    # --- uninstall ---------------------------------------------------------------------

    def test_uninstall_keeps_the_config_and_the_pulled_files(self) -> None:
        self.write_config()
        with mock.patch.object(launchd_agent, "uninstall_agent") as uninstall:
            self.assertEqual(self.main("--mode", "uninstall"), 0)
        self.assertEqual(uninstall.call_args.kwargs["label"], dp_agent.LABEL)
        self.assertTrue(self.config.is_file())
        self.assertIn("kept", self.out.getvalue())

    # --- status ------------------------------------------------------------------------

    def status(self, agent: launchd_agent.AgentState = LOADED) -> int:
        """Run status with launchd answering `agent`."""
        with answers(agent):
            return self.main("--mode", "status")

    def test_status_without_a_config_cannot_judge(self) -> None:
        self.assertEqual(self.status(), 2)
        self.assertIn("not set up", self.out.getvalue())

    def test_status_with_an_invalid_config_needs_attention(self) -> None:
        self.write_config(extra="surprise = 1\n")
        self.assertEqual(self.status(), 1)
        self.assertIn("unknown key", self.out.getvalue())

    def test_status_before_any_run_is_healthy_pending(self) -> None:
        self.write_config()
        dp_state.write_install_time(self.state, NOW.isoformat(timespec="seconds"))
        self.assertEqual(self.status(), 0)
        self.assertIn("pending", self.out.getvalue())

    def test_status_long_after_install_with_no_run_needs_attention(self) -> None:
        self.write_config()
        old = (NOW - timedelta(days=8)).isoformat(timespec="seconds")
        dp_state.write_install_time(self.state, old)
        self.assertEqual(self.status(), 1)
        self.assertIn("no copy attempted since install", self.out.getvalue())

    def test_status_with_an_unreadable_install_time_cannot_judge(self) -> None:
        self.write_config()
        (self.state / dp_state.INSTALLED_NAME).mkdir(parents=True)
        self.assertEqual(self.status(), 2)
        self.assertIn("install time cannot be read", self.out.getvalue())

    def test_run_prints_each_warning_on_stderr_and_still_exits_0(self) -> None:
        self.write_config()
        self.dest.mkdir(exist_ok=True)
        (self.dest / ".a.ips.0123abcd.partial").write_bytes(b"half")
        self.assertEqual(self.main("--mode", "run"), 0)
        self.assertIn("devicepull: warning: ", self.err.getvalue())
        self.assertIn(".a.ips.0123abcd.partial", self.err.getvalue())

    def test_status_with_the_agent_absent_cannot_judge(self) -> None:
        self.write_config()
        self.assertEqual(self.status(launchd_agent.AgentState.ABSENT), 2)

    def test_status_of_a_stale_device_needs_attention(self) -> None:
        self.write_config("stale_days = 2\n")
        old = (NOW - timedelta(days=3)).isoformat(timespec="seconds")
        self.write_record(
            dp_state.DeviceRecord(old, old, old, 0, "ERROR: away", "device")
        )
        self.assertEqual(self.status(), 1)
        self.assertIn("no successful copy since", self.out.getvalue())

    def test_status_with_a_missing_destination_needs_attention(self) -> None:
        self.write_config(make_dest=False)
        self.assertEqual(self.status(), 1)
        self.assertIn("not a folder", self.out.getvalue())

    def test_status_with_an_unreadable_record_needs_attention(self) -> None:
        self.write_config()
        (self.state / dp_state.LAST_RUN_NAME).mkdir(parents=True)
        self.assertEqual(self.status(), 1)
        self.assertIn("cannot be read", self.out.getvalue())

    def test_status_with_a_malformed_record_needs_attention(self) -> None:
        self.write_config()
        self.state.mkdir(parents=True)
        (self.state / dp_state.LAST_RUN_NAME).write_text(
            "not json", encoding="utf-8", newline="\n"
        )
        self.assertEqual(self.status(), 1)
        self.assertIn("malformed", self.out.getvalue())

    def test_help_shows_the_prerequisites(self) -> None:
        self.assertIn("Prerequisites", devicepull.build_parser().format_help())

    def test_help_names_each_route_s_prerequisite(self) -> None:
        # Joined first: argparse wraps the epilog at the terminal's width.
        text = " ".join(devicepull.build_parser().format_help().split())
        self.assertIn("brew install libimobiledevice", text)
        self.assertIn("Developer Mode", text)


if __name__ == "__main__":
    unittest.main()

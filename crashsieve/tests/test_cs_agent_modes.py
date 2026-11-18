"""Tests for the install, uninstall and status modes, through crashsieve.main.

launchd is replaced at `launchd_agent`'s own calls, so no test touches the real launchd,
and every path is under the harness's temporary folder.
"""

from __future__ import annotations

import dataclasses
import io
import plistlib
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_alert_record  # noqa: E402 - needs the library path installed above
import cs_config  # noqa: E402 - as above
import launchd_agent  # noqa: E402 - as above
from _cs_alert_fixtures import write_store  # noqa: E402 - as above
from _cs_cli_harness import NOW, PYTHON, SCRIPT, CliCase, crashsieve  # noqa: E402 - as above
from cs_alert_record import AlertRecord  # noqa: E402 - as above

LOADED = launchd_agent.AgentState.LOADED


class InstallTest(CliCase):
    """--mode install and --mode uninstall."""

    def write_crashkeep_config(self, *, ran: bool = True) -> None:
        """Configure crashkeep with the invented report folder as its archive.

        `ran` also writes crashkeep's run record in its default state folder, as its
        first run would.
        """
        config = self.xdg / "crashkeep" / "config.toml"
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(
            f'archive = "{self.reports}"\n', encoding="utf-8", newline="\n"
        )
        if ran:
            record = self.state_home / "crashkeep" / "last.json"
            record.parent.mkdir(parents=True, exist_ok=True)
            record.write_text("{}\n", encoding="utf-8", newline="\n")

    def install(self, *extra: str) -> tuple[int, mock.MagicMock]:
        """Run install with launchd's install replaced; return the exit and the mock."""
        with mock.patch.object(launchd_agent, "install_agent") as install:
            code = self.main("--mode", "install", *extra)
        return code, install

    def test_install_loads_an_agent_running_alert_on_crashkeeps_record(self) -> None:
        write_store(self.store)
        self.write_crashkeep_config()
        code, install = self.install("--store", str(self.store))
        self.assertEqual(code, 0)
        plist = plistlib.loads(install.call_args.kwargs["plist"])
        args = plist["ProgramArguments"]
        self.assertEqual(args[:4], [PYTHON, str(SCRIPT), "--mode", "alert"])
        self.assertEqual(args[args.index("--store") + 1], str(self.store.absolute()))
        self.assertEqual(args[args.index("--state") + 1], str(self.state))
        self.assertEqual(
            plist["WatchPaths"], [str(self.state_home / "crashkeep" / "last.json")]
        )
        self.assertEqual(
            plist["EnvironmentVariables"],
            {"XDG_CONFIG_HOME": str(self.xdg), "XDG_STATE_HOME": str(self.state_home)},
        )
        self.assertTrue(self.state.is_dir())
        self.assertIn("installed local.crashsieve.alert", self.out.getvalue())

    def test_install_without_a_store_is_refused(self) -> None:
        self.write_crashkeep_config()
        code, install = self.install()
        self.assertEqual(code, 2)
        self.assertIn("install needs --store", self.err.getvalue())
        install.assert_not_called()

    def test_install_with_a_missing_or_invalid_store_is_refused(self) -> None:
        self.write_crashkeep_config()
        code, _ = self.install("--store", str(self.store))
        self.assertEqual(code, 2)
        self.assertIn("no store at", self.err.getvalue())
        self.store.write_text("[[entry]\n", encoding="utf-8", newline="\n")
        code, install = self.install("--store", str(self.store))
        self.assertEqual(code, 2)
        install.assert_not_called()

    def test_install_without_crashkeep_is_refused(self) -> None:
        write_store(self.store)
        code, install = self.install("--store", str(self.store))
        self.assertEqual(code, 2)
        self.assertIn("crashkeep is not set up", self.err.getvalue())
        install.assert_not_called()

    def test_install_before_crashkeep_has_run_is_refused(self) -> None:
        write_store(self.store)
        self.write_crashkeep_config(ran=False)
        code, install = self.install("--store", str(self.store))
        self.assertEqual(code, 2)
        message = self.err.getvalue()
        self.assertIn(str(self.state_home / "crashkeep" / "last.json"), message)
        self.assertIn("run once", message)
        self.assertIn("default state folder", message)
        install.assert_not_called()
        self.assertFalse(self.state.exists())

    def test_an_unsafe_path_is_a_usage_error(self) -> None:
        write_store(self.store)
        self.write_crashkeep_config()
        bad_store = self.root / "a\nb.toml"
        write_store(bad_store)
        code, install = self.install("--store", str(bad_store))
        self.assertEqual(code, 2)
        self.assertIn("control character", self.err.getvalue())
        install.assert_not_called()

    def test_a_relative_xdg_home_at_install_is_a_usage_error(self) -> None:
        write_store(self.store)
        self.write_crashkeep_config()
        self.host = dataclasses.replace(
            self.host, env={**self.host.env, "XDG_CONFIG_HOME": "relative-config"}
        )
        # The relative config home is not looked up: crashkeep's archive is answered here.
        with mock.patch.object(
            cs_config, "crashkeep_archive", return_value=self.reports
        ):
            code, install = self.install("--store", str(self.store))
        self.assertEqual(code, 2)
        self.assertIn("relative-config is not absolute", self.err.getvalue())
        install.assert_not_called()

    def test_launchd_not_settling_is_exit_2(self) -> None:
        write_store(self.store)
        self.write_crashkeep_config()
        failure = launchd_agent.LaunchdError("launchd did not settle")
        with mock.patch.object(launchd_agent, "install_agent", side_effect=failure):
            self.assertEqual(
                self.main("--mode", "install", "--store", str(self.store)), 2
            )
        self.assertIn("launchd did not settle", self.err.getvalue())

    def test_uninstall_removes_the_agent_and_keeps_the_record(self) -> None:
        cs_alert_record.write_alert_record(self.state, AlertRecord())
        with mock.patch.object(launchd_agent, "uninstall_agent") as uninstall:
            self.assertEqual(self.main("--mode", "uninstall"), 0)
        self.assertEqual(uninstall.call_args.kwargs["label"], "local.crashsieve.alert")
        self.assertTrue((self.state / cs_alert_record.RECORD_NAME).exists())
        self.assertIn("removed the alert agent", self.out.getvalue())


class StatusTest(CliCase):
    """--mode status."""

    def status(self, agent: launchd_agent.AgentState = LOADED) -> int:
        """Run status with launchd answering `agent`."""
        with mock.patch.object(launchd_agent, "agent_state", return_value=agent):
            return self.main("--mode", "status")

    def test_status_of_an_absent_agent_cannot_judge(self) -> None:
        self.assertEqual(self.status(launchd_agent.AgentState.ABSENT), 2)
        self.assertIn("not installed", self.out.getvalue())

    def test_status_before_any_run_cannot_judge(self) -> None:
        self.assertEqual(self.status(), 2)
        self.assertIn("no recorded alert run yet", self.out.getvalue())

    def test_status_after_a_good_run_is_healthy(self) -> None:
        cs_alert_record.write_alert_record(
            self.state, AlertRecord(finished=NOW.isoformat(timespec="seconds"))
        )
        self.assertEqual(self.status(), 0)
        self.assertIn("crashsieve: healthy: last run", self.out.getvalue())

    def test_status_names_a_recorded_problem(self) -> None:
        cs_alert_record.write_alert_record(
            self.state,
            AlertRecord(
                finished=NOW.isoformat(timespec="seconds"),
                problem=f"the store {self.store} is missing",
            ),
        )
        self.assertEqual(self.status(), 1)
        self.assertIn(str(self.store), self.out.getvalue())

    def test_status_with_an_unreadable_record_needs_attention(self) -> None:
        (self.state / cs_alert_record.RECORD_NAME).mkdir(parents=True)
        self.assertEqual(self.status(), 1)
        self.assertIn("the alert record cannot be read", self.out.getvalue())

    def test_help_names_the_agent_modes(self) -> None:
        stdout = io.StringIO()
        with redirect_stdout(stdout), self.assertRaises(SystemExit):
            crashsieve.main(["--help"], self.host)
        for mode in ("install", "uninstall", "status"):
            self.assertIn(mode, stdout.getvalue())


if __name__ == "__main__":
    unittest.main()

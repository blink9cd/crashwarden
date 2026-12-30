"""Tests for the install, uninstall and status modes, through crashsieve.main.

launchd is replaced at `launchd_agent`'s own calls, so no test touches the real launchd,
and every path is under the harness's temporary folder.
"""

from __future__ import annotations

import argparse
import dataclasses
import io
import json
import os
import plistlib
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_agent  # noqa: E402 - needs the library path installed above
import cs_agent_modes  # noqa: E402 - as above
import cs_alert_record  # noqa: E402 - as above
import cs_config  # noqa: E402 - as above
import launchd_agent  # noqa: E402 - as above
from _cs_alert_fixtures import write_store  # noqa: E402 - as above
from _cs_cli_harness import NOW, PYTHON, SCRIPT, CliCase, crashsieve, answers  # noqa: E402 - as above
from cs_alert_record import AlertRecord  # noqa: E402 - as above
from cs_host import UsageError  # noqa: E402 - as above

#: A terminal width past the epilog's length, so argparse never wraps it.
_WIDE_COLUMNS = 10_000

LOADED = launchd_agent.AgentState.LOADED


class RealHostTest(unittest.TestCase):
    """The real host names the fstab a live install routes from."""

    def test_the_real_host_hands_install_the_live_fstab(self) -> None:
        # Construction only: nothing is installed, so no fstab is read.
        self.assertEqual(crashsieve.real_host().fstab, cs_agent.LIVE_FSTAB)

    def test_the_real_host_hands_install_this_process_s_prefixes(self) -> None:
        host = crashsieve.real_host()
        self.assertEqual(host.prefix, sys.prefix)
        self.assertEqual(host.base_prefix, sys.base_prefix)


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
            f'archive = "{self.reports.as_posix()}"\n', encoding="utf-8", newline="\n"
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

    def test_install_routes_tmpdir_where_the_scratch_volume_is_configured(
        self,
    ) -> None:
        write_store(self.store)
        self.write_crashkeep_config()
        root = self.home / "workspace_files" / "scratch"
        (self.root / "fstab").write_text(
            f"UUID=0000-1111 {root} apfs rw\n", encoding="utf-8", newline="\n"
        )
        code, install = self.install("--store", str(self.store))
        self.assertEqual(code, 0, self.err.getvalue())
        plist = plistlib.loads(install.call_args.kwargs["plist"])
        # The XDG homes survive beside the routing.
        self.assertEqual(
            plist["EnvironmentVariables"],
            {
                "XDG_CONFIG_HOME": str(self.xdg),
                "XDG_STATE_HOME": str(self.state_home),
                "TMPDIR": str(root / "tmp"),
            },
        )

    def test_relative_xdg_homes_are_ignored_in_agent_env(self) -> None:
        self.assertIsNone(
            cs_agent_modes._xdg_home(
                {"XDG_CONFIG_HOME": "relative/cfg"}, "XDG_CONFIG_HOME"
            )
        )
        self.assertIsNone(
            cs_agent_modes._xdg_home(
                {"XDG_STATE_HOME": "relative/state"}, "XDG_STATE_HOME"
            )
        )
        self.assertEqual(
            cs_agent_modes._xdg_home(
                {"XDG_CONFIG_HOME": str(self.xdg)}, "XDG_CONFIG_HOME"
            ),
            self.xdg,
        )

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
        self.host = dataclasses.replace(self.host, python=str(self.root / "py\n3"))
        code, install = self.install("--store", str(self.store))
        self.assertEqual(code, 2)
        self.assertIn("control character", self.err.getvalue())
        install.assert_not_called()

    def test_a_relative_xdg_home_at_install_is_ignored(self) -> None:
        write_store(self.store)
        self.write_crashkeep_config()
        self.host = dataclasses.replace(
            self.host, env={**self.host.env, "XDG_CONFIG_HOME": "relative-config"}
        )
        # The relative config home is ignored per XDG spec: crashkeep's archive is answered here.
        with mock.patch.object(
            cs_config, "crashkeep_archive", return_value=self.reports
        ):
            code, install = self.install("--store", str(self.store))
        self.assertEqual(code, 0, self.err.getvalue())
        plist = plistlib.loads(install.call_args.kwargs["plist"])
        self.assertEqual(
            plist["EnvironmentVariables"], {"XDG_STATE_HOME": str(self.state_home)}
        )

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
        with answers(agent):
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

    def test_the_text_form_is_unchanged_by_an_explicit_table_format(self) -> None:
        with answers(LOADED):
            code = self.main("--mode", "status", "--format", "table")
        self.assertEqual(code, 2)
        self.assertEqual(self.out.getvalue(), "crashsieve: no recorded alert run yet\n")

    def test_help_names_the_agent_modes(self) -> None:
        stdout = io.StringIO()
        with redirect_stdout(stdout), self.assertRaises(SystemExit):
            crashsieve.main(["--help"], self.host)
        for mode in ("install", "uninstall", "status"):
            self.assertIn(mode, stdout.getvalue())


#: The text form's prefix, which the JSON form's reasons and rows leave out.
PREFIX = "crashsieve: "


class StatusJsonTest(CliCase):
    """--mode status --format json: the text verdict as one JSON object."""

    def run_both(
        self, agent: launchd_agent.AgentState = LOADED
    ) -> tuple[int, list[str], int, dict[str, object]]:
        """Status as text then as JSON: each exit, the text lines, the parsed JSON."""
        with answers(agent):
            text_code = self.main("--mode", "status")
            lines = [
                line.removeprefix(PREFIX) for line in self.out.getvalue().splitlines()
            ]
            self.out.seek(0)
            self.out.truncate()
            json_code = self.main("--mode", "status", "--format", "json")
        printed = self.out.getvalue()
        self.assertEqual(printed.count("\n"), 1, printed)
        parsed = json.loads(printed)
        self.assertIsInstance(parsed, dict)
        self.assertEqual(parsed["exit_code"], json_code)
        return text_code, lines, json_code, parsed

    def expected(
        self, code: int, verdict: str, lines: list[str], *, partial: bool = False
    ) -> dict[str, object]:
        """The JSON object a failing verdict's `lines` give, each a reason of `verdict`."""
        ending: dict[str, object] = {"partial": True} if partial else {}
        return {
            "format": 1,
            "tool": "crashsieve",
            "exit_code": code,
            "verdict": verdict,
            "summary": lines[0],
            "rows": [],
            "reasons": [
                {"kind": verdict, "text": line, "cause": line} for line in lines
            ],
            **ending,
        }

    def test_healthy_is_exit_0_with_each_line_a_status_row(self) -> None:
        cs_alert_record.write_alert_record(
            self.state, AlertRecord(finished=NOW.isoformat(timespec="seconds"))
        )
        text_code, lines, code, parsed = self.run_both()
        self.assertEqual((text_code, code), (0, 0))
        self.assertTrue(lines)
        self.assertEqual(
            parsed,
            {
                "format": 1,
                "tool": "crashsieve",
                "exit_code": 0,
                "verdict": "healthy",
                "summary": "healthy",
                "rows": [["status", line] for line in lines],
                "reasons": [],
            },
        )

    def test_a_recorded_problem_is_exit_1_with_its_reason(self) -> None:
        cs_alert_record.write_alert_record(
            self.state,
            AlertRecord(
                finished=NOW.isoformat(timespec="seconds"),
                problem="the store is missing",
            ),
        )
        text_code, lines, code, parsed = self.run_both()
        self.assertEqual((text_code, code), (1, 1))
        # The text gives the run's time under its heading; the JSON gives it a row.
        reason, heading, note = lines
        self.assertEqual(heading, "Notes:")
        wanted = self.expected(1, "needs attention", [reason])
        wanted["rows"] = [["note", note]]
        wanted["reasons"][0]["cause"] = "the store is missing"  # type: ignore[index]  # built above
        self.assertEqual(parsed, wanted)

    def test_an_absent_agent_is_exit_2_cannot_judge(self) -> None:
        text_code, lines, code, parsed = self.run_both(launchd_agent.AgentState.ABSENT)
        self.assertEqual((text_code, code), (2, 2))
        self.assertIn("not installed", str(parsed["summary"]))
        self.assertEqual(parsed, self.expected(2, "cannot judge", lines, partial=True))

    def test_an_unreadable_record_is_exit_1_naming_it(self) -> None:
        (self.state / cs_alert_record.RECORD_NAME).mkdir(parents=True)
        text_code, lines, code, parsed = self.run_both()
        self.assertEqual((text_code, code), (1, 1))
        self.assertEqual(len(lines), 1)
        self.assertIn("the alert record cannot be read", lines[0])
        self.assertEqual(
            parsed, self.expected(1, "needs attention", lines, partial=True)
        )


class FormatCheckTest(CliCase):
    """`--format json` is refused, exit 2, for every mode but sweep and status."""

    def test_json_is_refused_for_page_install_and_session_check(self) -> None:
        for mode in ("page", "install", "session-check"):
            with self.subTest(mode=mode):
                self.out.seek(0)
                self.out.truncate()
                self.err.seek(0)
                self.err.truncate()
                with mock.patch.object(launchd_agent, "install_agent") as install:
                    code = self.main("--mode", mode, "--format", "json")
                self.assertEqual(code, 2)
                install.assert_not_called()
                self.assertEqual(self.out.getvalue(), "")
                self.assertEqual(
                    self.err.getvalue(),
                    f"crashsieve: --format json is for sweep, status, plugins, init, doctor, show-config, and set-config, not {mode}\n",
                )
        self.assertFalse(self.state.exists())

    def test_check_format_passes_sweep_status_and_the_table_form(self) -> None:
        for mode, form in (
            ("sweep", "json"),
            ("status", "json"),
            ("page", "table"),
            ("session-check", "table"),
        ):
            with self.subTest(mode=mode, form=form):
                args = argparse.Namespace(mode=mode, format=form)
                # Returns, raising nothing: the mode goes on to its handler.
                cs_agent_modes.check_format(args)

    def test_check_format_raises_the_usage_error(self) -> None:
        args = argparse.Namespace(mode="record", format="json")
        with self.assertRaisesRegex(UsageError, "not record"):
            cs_agent_modes.check_format(args)

    def test_help_names_the_status_format(self) -> None:
        stdout = io.StringIO()
        # argparse wraps at the terminal's width and breaks after a hyphen, so a narrow
        # one could split "session-check"; a wide one keeps the test off the wrap points.
        wide = mock.patch.dict(os.environ, {"COLUMNS": str(_WIDE_COLUMNS)})
        with wide, redirect_stdout(stdout), self.assertRaises(SystemExit):
            crashsieve.main(["--help"], self.host)
        self.assertIn(
            "sweep, status, plugins, init, doctor, show-config, and set-config: the output's form",
            stdout.getvalue(),
        )
        # Whitespace runs are folded, so the check reads the words, not the layout.
        flat = " ".join(stdout.getvalue().split())
        self.assertIn("session-check exits 0 once its options parse", flat)
        self.assertNotIn("session-check always exits 0", flat)

    def test_switched_off_catches_scheduler_error(self) -> None:
        with mock.patch.object(
            cs_agent_modes.cs_alert_gather,
            "switched_off",
            side_effect=cs_agent_modes.SchedulerError("schtasks failed"),
        ):
            self.assertFalse(cs_agent_modes._switched_off(self.host))


if __name__ == "__main__":
    unittest.main()

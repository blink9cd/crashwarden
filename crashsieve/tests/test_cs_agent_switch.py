"""Tests for switching the alert agent on and off, and what status says of it, via main.

The switch and off-status cases hand the Host a scripted launchctl, so the real
`launchd_agent` sequence runs against it and no test touches the real launchd; the drift
cases replace launchd's loaded answer, as test_cs_agent_modes does. Every path, the
installed plist's included, is under the harness's temporary folder.
"""

from __future__ import annotations

import dataclasses
import io
import json
import plistlib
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
from _cs_cli_harness import NOW, CliCase, crashsieve, answers  # noqa: E402 - as above
from _cs_launchctl_fixture import ScriptedLaunchctl  # noqa: E402 - as above
from cs_alert_record import AlertRecord  # noqa: E402 - as above

LOADED = launchd_agent.AgentState.LOADED
#: The one drift line a 06:30 config gives against an agent installed at the default.
DRIFT = "the installed agent runs daily at 12:15, the config says 06:30; reinstall it"
#: The attention line of a switch launchctl would not report.
UNREAD_SWITCH = (
    "launchd's switch for the alert agent cannot be read: "
    "local.crashsieve.alert: launchctl print-disabled failed"
)


class ModesTest(CliCase):
    """The two switch modes are agent modes, named in --help."""

    def test_the_agent_modes_are_five_in_order(self) -> None:
        self.assertEqual(
            cs_agent_modes.MODES,
            ("install", "uninstall", "status", "enable", "disable"),
        )
        self.assertEqual(
            (cs_agent_modes.ENABLE, cs_agent_modes.DISABLE), ("enable", "disable")
        )

    def test_help_names_the_switch_modes(self) -> None:
        stdout = io.StringIO()
        with redirect_stdout(stdout), self.assertRaises(SystemExit):
            crashsieve.main(["--help"], self.host)
        flat = " ".join(stdout.getvalue().split())
        self.assertIn("--mode enable and --mode disable switch the alert agent", flat)


class ScriptedCase(CliCase):
    """A CliCase whose Host asks a scripted launchctl, the switch read through it."""

    def use(self, launchd: ScriptedLaunchctl) -> ScriptedLaunchctl:
        """Hand the Host `launchd`, and stop the harness's switched-on stand-in."""
        self.switched_on.stop()
        self.host = dataclasses.replace(self.host, launchctl=launchd.ctl)
        return launchd

    def write_plist(self) -> None:
        """Install a plist for the agent in this test's home, as install would.

        It runs at the config's default daily time, so it adds no drift line.
        """
        target = cs_agent.plist_path(self.home)
        target.parent.mkdir(parents=True)
        plist = {
            "Label": cs_agent.LABEL,
            "StartCalendarInterval": cs_config.DEFAULT_DAILY_AT,
        }
        target.write_bytes(plistlib.dumps(plist))


class SwitchTest(ScriptedCase):
    """--mode enable and --mode disable: one stdout line either way, exit 0 or 2."""

    def test_disable_switches_the_agent_off_and_unloads_it(self) -> None:
        self.write_plist()
        launchd = self.use(ScriptedLaunchctl())
        self.assertEqual(self.main("--mode", "disable"), 0)
        self.assertEqual((launchd.disabled, launchd.loaded), (True, False))
        self.assertEqual(launchd.verbs[:2], ["disable", "bootout"])
        self.assertEqual(self.out.getvalue(), "crashsieve: switched off\n")
        self.assertEqual(self.err.getvalue(), "")

    def test_enable_switches_the_installed_agent_on_and_loads_it(self) -> None:
        self.write_plist()
        launchd = self.use(ScriptedLaunchctl(loaded=False, disabled=True))
        self.assertEqual(self.main("--mode", "enable"), 0)
        self.assertEqual((launchd.disabled, launchd.loaded), (False, True))
        self.assertIn("bootstrap", launchd.verbs)
        self.assertEqual(self.out.getvalue(), "crashsieve: switched on\n")
        self.assertEqual(self.err.getvalue(), "")

    def test_enable_without_an_installed_plist_could_not(self) -> None:
        launchd = self.use(ScriptedLaunchctl(loaded=False, disabled=True))
        self.assertEqual(self.main("--mode", "enable"), 2)
        self.assertEqual(launchd.verbs, [])
        out = self.out.getvalue()
        self.assertTrue(out.startswith("crashsieve: could not switch on: "), out)
        self.assertIn("install it first", out)

    def test_disable_without_an_installed_plist_could_not(self) -> None:
        # Switching off a label never installed would leave a switch no uninstall clears.
        launchd = self.use(ScriptedLaunchctl(loaded=False))
        self.assertEqual(self.main("--mode", "disable"), 2)
        self.assertEqual(launchd.verbs, [])
        self.assertFalse(launchd.disabled)
        out = self.out.getvalue()
        self.assertTrue(out.startswith("crashsieve: could not switch off: "), out)
        self.assertIn("install it first", out)
        self.assertIn("install it first", self.err.getvalue())

    def test_a_refused_switch_is_exit_2_with_its_reason_on_both_streams(self) -> None:
        self.write_plist()
        for mode, word in (("disable", "off"), ("enable", "on")):
            with self.subTest(mode=mode):
                self.out.seek(0)
                self.out.truncate()
                self.err.seek(0)
                self.err.truncate()
                self.use(ScriptedLaunchctl(fail=(mode,)))
                self.assertEqual(self.main("--mode", mode), 2)
                reason = f"local.crashsieve.alert: launchctl {mode} failed"
                self.assertEqual(
                    self.out.getvalue(),
                    f"crashsieve: could not switch {word}: {reason}\n",
                )
                self.assertEqual(self.err.getvalue(), f"crashsieve: {reason}\n")

    def test_a_broken_config_does_not_block_switching_off(self) -> None:
        self.write_plist()
        self.write_config('daily_at = "6:30"\n')
        launchd = self.use(ScriptedLaunchctl())
        self.assertEqual(self.main("--mode", "disable"), 0)
        self.assertTrue(launchd.disabled)
        self.assertEqual(self.out.getvalue(), "crashsieve: switched off\n")

    def test_a_launchctl_that_cannot_start_is_a_stdout_line(self) -> None:
        def unavailable() -> launchd_agent.Launchctl:
            raise launchd_agent.LaunchdError("launchd exists only on macOS")

        self.switched_on.stop()
        self.host = dataclasses.replace(self.host, launchctl=unavailable)
        self.assertEqual(self.main("--mode", "disable"), 2)
        self.assertEqual(
            self.out.getvalue(),
            "crashsieve: could not switch off: launchd exists only on macOS\n",
        )

    def test_a_launchctl_that_cannot_start_is_a_stdout_line_with_a_plist(self) -> None:
        def unavailable() -> launchd_agent.Launchctl:
            raise launchd_agent.LaunchdError("launchd exists only on macOS")

        self.write_plist()
        self.switched_on.stop()
        self.host = dataclasses.replace(self.host, launchctl=unavailable)
        self.assertEqual(self.main("--mode", "disable"), 2)
        self.assertEqual(
            self.out.getvalue(),
            "crashsieve: could not switch off: launchd exists only on macOS\n",
        )

    def test_json_is_refused_for_the_switch_modes(self) -> None:
        launchd = self.use(ScriptedLaunchctl())
        self.assertEqual(self.main("--mode", "disable", "--format", "json"), 2)
        self.assertEqual(launchd.verbs, [])


class OffStatusTest(ScriptedCase):
    """--mode status of a switched-off agent: off, exit 0, before any other fact."""

    def status(self, *extra: str) -> int:
        """Status with the agent installed and switched off; only the switch is asked."""
        self.write_plist()
        launchd = self.use(ScriptedLaunchctl(loaded=False, disabled=True))
        code = self.main("--mode", "status", *extra)
        self.assertEqual(launchd.verbs, ["print-disabled"])
        return code

    def test_the_text_form_prints_off_and_exits_0(self) -> None:
        self.assertEqual(self.status(), 0)
        self.assertEqual(self.out.getvalue(), "crashsieve: off (switched off)\n")

    def test_the_json_form_is_the_off_report(self) -> None:
        self.assertEqual(self.status("--format", "json"), 0)
        self.assertEqual(
            json.loads(self.out.getvalue()),
            {
                "format": 1,
                "tool": "crashsieve",
                "exit_code": 0,
                "verdict": "off",
                "summary": "off (switched off)",
                "rows": [],
                "reasons": [],
            },
        )

    def test_off_wins_over_a_broken_config_in_the_text_form(self) -> None:
        # The switch is read before the config is trusted, as crashkeep and devicepull do.
        self.write_config('daily_at = "6:30"\n')
        self.assertEqual(self.status(), 0)
        self.assertEqual(self.out.getvalue(), "crashsieve: off (switched off)\n")
        self.assertEqual(self.err.getvalue(), "")

    def test_off_wins_over_a_broken_config_in_the_json_form(self) -> None:
        self.write_config('daily_at = "6:30"\n')
        self.assertEqual(self.status("--format", "json"), 0)
        parsed = json.loads(self.out.getvalue())
        self.assertEqual((parsed["exit_code"], parsed["verdict"]), (0, "off"))

    def test_a_broken_config_with_no_launchd_still_names_the_config(self) -> None:
        def unavailable() -> launchd_agent.Launchctl:
            raise launchd_agent.LaunchdError("launchd exists only on macOS")

        self.switched_on.stop()
        self.host = dataclasses.replace(self.host, launchctl=unavailable)
        self.write_config('daily_at = "6:30"\n')
        self.assertEqual(self.main("--mode", "status"), 2)
        self.assertIn("daily_at", self.err.getvalue())

    def test_a_switch_left_off_without_a_plist_is_not_installed(self) -> None:
        # Disable, then uninstall: launchd keeps the switch, but nothing is installed.
        launchd = self.use(ScriptedLaunchctl(loaded=False, disabled=True))
        self.assertEqual(self.main("--mode", "status"), 2)
        self.assertEqual(
            self.out.getvalue(), "crashsieve: the alert agent is not installed\n"
        )
        self.assertNotIn("print-disabled", launchd.verbs)

    def test_a_switch_left_off_without_a_plist_is_not_off_in_json(self) -> None:
        self.use(ScriptedLaunchctl(loaded=False, disabled=True))
        self.assertEqual(self.main("--mode", "status", "--format", "json"), 2)
        parsed = json.loads(self.out.getvalue())
        self.assertEqual(parsed["verdict"], "cannot judge")

    def test_a_broken_config_without_a_plist_is_not_off(self) -> None:
        self.use(ScriptedLaunchctl(loaded=False, disabled=True))
        self.write_config('daily_at = "6:30"\n')
        self.assertEqual(self.main("--mode", "status"), 2)
        self.assertEqual(self.out.getvalue(), "")
        self.assertIn("daily_at", self.err.getvalue())

    def test_a_switched_on_agent_is_judged_as_before(self) -> None:
        self.write_plist()
        launchd = self.use(ScriptedLaunchctl())
        self.assertEqual(self.main("--mode", "status"), 2)
        self.assertEqual(self.out.getvalue(), "crashsieve: no recorded alert run yet\n")
        self.assertEqual(launchd.verbs, ["print-disabled", "print"])

    def test_an_unread_switch_needs_attention_and_judging_goes_on(self) -> None:
        self.write_plist()
        launchd = self.use(ScriptedLaunchctl(fail=("print-disabled",)))
        cs_alert_record.write_alert_record(
            self.state, AlertRecord(finished=NOW.isoformat(timespec="seconds"))
        )
        self.assertEqual(self.main("--mode", "status", "--format", "json"), 1)
        # Taken as on: launchd's loaded answer is still asked.
        self.assertEqual(launchd.verbs, ["print-disabled", "print"])
        parsed = json.loads(self.out.getvalue())
        self.assertEqual(parsed["verdict"], "needs attention")
        self.assertEqual(
            [reason["text"] for reason in parsed["reasons"]],
            [UNREAD_SWITCH],
        )

    def test_an_unread_switch_is_kept_beside_an_absent_agent(self) -> None:
        self.write_plist()
        self.use(ScriptedLaunchctl(loaded=False, fail=("print-disabled",)))
        self.assertEqual(self.main("--mode", "status"), 2)
        self.assertEqual(
            self.out.getvalue().splitlines(),
            [
                "crashsieve: the alert agent is not installed",
                "crashsieve: Could not read:",
                f"crashsieve: {UNREAD_SWITCH}",
            ],
        )

    def test_an_unread_switch_is_kept_beside_a_missing_record(self) -> None:
        self.write_plist()
        self.use(ScriptedLaunchctl(fail=("print-disabled",)))
        self.assertEqual(self.main("--mode", "status", "--format", "json"), 2)
        parsed = json.loads(self.out.getvalue())
        self.assertEqual(
            [reason["text"] for reason in parsed["reasons"]],
            ["no recorded alert run yet", UNREAD_SWITCH],
        )

    def test_a_broken_config_is_a_cannot_judge_json_report(self) -> None:
        self.write_config('daily_at = "6:30"\n')
        self.assertEqual(self.main("--mode", "status", "--format", "json"), 2)
        parsed = json.loads(self.out.getvalue())
        self.assertEqual((parsed["exit_code"], parsed["verdict"]), (2, "cannot judge"))
        self.assertEqual(len(parsed["reasons"]), 1)
        summary = parsed["summary"]
        self.assertTrue(summary.startswith("the config cannot be used: "), summary)
        self.assertIn("daily_at", summary)

    def test_a_broken_config_stays_a_usage_error_in_the_text_form(self) -> None:
        self.write_config('daily_at = "6:30"\n')
        self.assertEqual(self.main("--mode", "status"), 2)
        self.assertEqual(self.out.getvalue(), "")
        self.assertIn("daily_at", self.err.getvalue())

    def test_an_unread_switch_joins_an_unreadable_record(self) -> None:
        self.write_plist()
        self.use(ScriptedLaunchctl(fail=("print-disabled",)))
        (self.state / cs_alert_record.RECORD_NAME).mkdir(parents=True)
        self.assertEqual(self.main("--mode", "status"), 1)
        lines = self.out.getvalue().splitlines()
        self.assertIn("the alert record cannot be read", lines[0])
        self.assertEqual(
            lines[1:], ["crashsieve: Could not read:", f"crashsieve: {UNREAD_SWITCH}"]
        )


class DriftStatusTest(CliCase):
    """--mode status names a daily time the installed agent no longer shares."""

    def install_plist(self, data: bytes) -> None:
        """Write `data` as the installed agent's plist in this test's home."""
        target = cs_agent.plist_path(self.home)
        target.parent.mkdir(parents=True)
        target.write_bytes(data)

    def status(self) -> int:
        """Status of a loaded agent after a good, recent run."""
        cs_alert_record.write_alert_record(
            self.state, AlertRecord(finished=NOW.isoformat(timespec="seconds"))
        )
        with answers(LOADED):
            return self.main("--mode", "status")

    def test_a_changed_daily_time_needs_attention(self) -> None:
        self.write_config('daily_at = "06:30"\n')
        self.install_plist(
            plistlib.dumps({"StartCalendarInterval": {"Hour": 12, "Minute": 15}})
        )
        self.assertEqual(self.status(), 1)
        self.assertEqual(self.out.getvalue(), f"crashsieve: {DRIFT}\n")

    def test_an_agreeing_daily_time_stays_healthy(self) -> None:
        self.install_plist(
            plistlib.dumps({"StartCalendarInterval": {"Hour": 12, "Minute": 15}})
        )
        self.assertEqual(self.status(), 0)

    def test_an_unreadable_installed_plist_needs_attention(self) -> None:
        self.install_plist(b"not a plist")
        self.assertEqual(self.status(), 1)
        out = self.out.getvalue()
        self.assertTrue(
            out.startswith("crashsieve: the installed plist cannot be read: "), out
        )
        self.assertIn("is unreadable", out)

    def test_a_plist_that_cannot_be_opened_is_one_line_in_the_json(self) -> None:
        cs_alert_record.write_alert_record(
            self.state, AlertRecord(finished=NOW.isoformat(timespec="seconds"))
        )
        denied = PermissionError("permission denied")
        with (
            answers(LOADED),
            mock.patch.object(launchd_agent, "installed_plist", side_effect=denied),
        ):
            code = self.main("--mode", "status", "--format", "json")
        self.assertEqual(code, 1)
        parsed = json.loads(self.out.getvalue())
        self.assertEqual(
            [reason["text"] for reason in parsed["reasons"]],
            [
                "the installed plist cannot be read: permission denied; "
                "open Setup in Crashwarden to reinstall it"
            ],
        )


class InstallTimeTest(CliCase):
    """--mode install bakes the config's daily time into the agent."""

    def test_install_runs_the_agent_at_the_configs_daily_time(self) -> None:
        write_store(self.store)
        self.write_config('daily_at = "06:30"\n')
        archive = self.xdg / "crashkeep" / "config.toml"
        archive.parent.mkdir(parents=True)
        archive.write_text(
            f'archive = "{self.reports.as_posix()}"\n', encoding="utf-8", newline="\n"
        )
        record = self.state_home / "crashkeep" / "last.json"
        record.parent.mkdir(parents=True)
        record.write_text("{}\n", encoding="utf-8", newline="\n")
        with mock.patch.object(launchd_agent, "install_agent") as install:
            code = self.main("--mode", "install", "--store", str(self.store))
        self.assertEqual(code, 0, self.err.getvalue())
        plist = plistlib.loads(install.call_args.kwargs["plist"])
        self.assertEqual(plist["StartCalendarInterval"], {"Hour": 6, "Minute": 30})


if __name__ == "__main__":
    unittest.main()

"""Tests for devicepull.py's agent switch: `--mode enable`, `--mode disable`, and `off`.

`ScriptedSwitchTest` drives the real `launchd_agent` functions against a scripted
launchctl; the rest replace launchd at `launchd_agent`'s own calls (`enable_agent`,
`disable_agent`, `is_disabled`, `agent_state`). No test reaches the real launchd; the installed plist
status compares against is written under the test's temporary home, never the real one.
"""

from __future__ import annotations

import json
import plistlib
import unittest
from unittest import mock

import dp_agent  # noqa: F401 - puts the shared libraries on sys.path, so it comes first
import dp_state
from _dp_cli_case import LOADED, NOW, CliCase, answers
from _dp_launchctl import ScriptedLaunchctl

import cw_status  # this and the one below are findable only once dp_agent is imported
import launchd_agent

FAILURE = "local.devicepull: launchctl disable failed"
#: The last pull row of `healthy_record`'s copy, made at NOW.
LAST_PULL = ["last pull", NOW.isoformat(timespec="seconds")]


class SwitchModeTest(CliCase):
    """`--mode enable` and `--mode disable`: one stdout line, exit 0 done and 2 not."""

    def test_disable_switches_the_agent_off(self) -> None:
        self.install_agent_plist()
        with mock.patch.object(launchd_agent, "disable_agent") as disable:
            self.assertEqual(self.main("--mode", "disable"), 0)
        disable.assert_called_once_with(mock.sentinel.ctl, label=dp_agent.LABEL)
        self.assertEqual(self.out.getvalue(), "devicepull: switched off\n")
        self.assertEqual(self.err.getvalue(), "")

    def test_enable_switches_the_installed_agent_on(self) -> None:
        with mock.patch.object(launchd_agent, "enable_agent") as enable:
            self.assertEqual(self.main("--mode", "enable"), 0)
        enable.assert_called_once_with(
            mock.sentinel.ctl,
            label=dp_agent.LABEL,
            plist_path=dp_agent.plist_path(self.home),
        )
        self.assertEqual(self.out.getvalue(), "devicepull: switched on\n")

    def test_a_switch_launchd_refuses_is_exit_2_on_both_streams(self) -> None:
        self.install_agent_plist()
        for mode, verb, name in (
            ("disable", "off", "disable_agent"),
            ("enable", "on", "enable_agent"),
        ):
            with self.subTest(mode=mode):
                self.out.seek(0)
                self.out.truncate()
                self.err.seek(0)
                self.err.truncate()
                failure = launchd_agent.LaunchdError(FAILURE)
                with mock.patch.object(launchd_agent, name, side_effect=failure):
                    self.assertEqual(self.main("--mode", mode), 2)
                self.assertEqual(
                    self.out.getvalue(),
                    f"devicepull: could not switch {verb}: {FAILURE}\n",
                )
                self.assertEqual(self.err.getvalue(), f"devicepull: {FAILURE}\n")

    def test_json_is_refused_for_a_switch(self) -> None:
        with mock.patch.object(launchd_agent, "disable_agent") as disable:
            self.assertEqual(self.main("--mode", "disable", "--format", "json"), 2)
        disable.assert_not_called()


class ScriptedSwitchTest(CliCase):
    """The switch end to end: the real launchd_agent against a scripted launchctl."""

    def scripted(
        self, *, loaded: bool, disabled: bool, refuse: tuple[str, ...] = ()
    ) -> ScriptedLaunchctl:
        """A scripted launchd for the agent's label, answering every call."""
        scripted = ScriptedLaunchctl(
            dp_agent.LABEL, loaded=loaded, disabled=disabled, refuse=refuse
        )
        self.script_launchd(scripted)
        return scripted

    def test_disable_marks_the_agent_disabled_and_unloads_it(self) -> None:
        self.install_agent_plist()
        launchd = self.scripted(loaded=True, disabled=False)
        self.assertEqual(self.main("--mode", "disable"), 0, self.err.getvalue())
        self.assertTrue(launchd.disabled)
        self.assertFalse(launchd.loaded)
        self.assertEqual(launchd.verbs[0], "disable")
        self.assertEqual(self.out.getvalue(), "devicepull: switched off\n")

    def test_enable_clears_the_mark_and_loads_the_installed_plist(self) -> None:
        self.install_agent_plist()
        launchd = self.scripted(loaded=False, disabled=True)
        self.assertEqual(self.main("--mode", "enable"), 0, self.err.getvalue())
        self.assertFalse(launchd.disabled)
        self.assertTrue(launchd.loaded)
        self.assertIn("bootstrap", launchd.verbs)
        self.assertEqual(self.out.getvalue(), "devicepull: switched on\n")

    def test_enable_with_no_installed_plist_asks_launchd_nothing(self) -> None:
        launchd = self.scripted(loaded=False, disabled=True)
        self.assertEqual(self.main("--mode", "enable"), 2)
        self.assertEqual(launchd.verbs, [])
        self.assertIn("devicepull: could not switch on: ", self.out.getvalue())
        self.assertIn("install it first", self.out.getvalue())

    def test_disable_with_no_installed_plist_asks_launchd_nothing(self) -> None:
        # A never-installed label must not read "switched off" on a fresh Mac.
        launchd = self.scripted(loaded=False, disabled=False)
        self.assertEqual(self.main("--mode", "disable"), 2)
        self.assertEqual(launchd.verbs, [])
        self.assertFalse(launchd.disabled)
        target = dp_agent.plist_path(self.home)
        self.assertEqual(
            self.out.getvalue(),
            f"devicepull: could not switch off: {dp_agent.LABEL}: no installed plist "
            f"at {target}; install it first\n",
        )

    def test_a_refused_disable_is_exit_2_and_changes_nothing(self) -> None:
        self.install_agent_plist()
        launchd = self.scripted(loaded=True, disabled=False, refuse=("disable",))
        self.assertEqual(self.main("--mode", "disable"), 2)
        self.assertFalse(launchd.disabled)
        self.assertEqual(
            self.out.getvalue(),
            f"devicepull: could not switch off: {dp_agent.LABEL}: "
            "launchctl disable failed\n",
        )

    def test_status_reads_the_switch_from_launchd(self) -> None:
        self.write_config()
        self.install_agent_plist()
        self.scripted(loaded=False, disabled=True)
        self.assertEqual(self.main("--mode", "status", "--format", "json"), 0)
        made = json.loads(self.out.getvalue())
        self.assertEqual(made["verdict"], cw_status.OFF_VERDICT)


class OffStatusTest(CliCase):
    """A switched-off agent reports `off`, exit 0; drift from the plist needs attention."""

    def status(self, *extra: str, agent: launchd_agent.AgentState = LOADED) -> int:
        """Run status with launchd answering `agent`."""
        with answers(agent):
            return self.main("--mode", "status", *extra)

    def test_a_switched_off_agent_is_off_in_text(self) -> None:
        self.write_config()
        self.switch_off()
        self.assertEqual(self.status(agent=launchd_agent.AgentState.ABSENT), 0)
        self.assertEqual(self.out.getvalue(), "devicepull: off (switched off)\n")
        self.disabled.assert_called_once_with(mock.sentinel.ctl, dp_agent.LABEL)

    def test_a_switched_off_agent_is_off_in_json(self) -> None:
        self.write_config()
        self.switch_off()
        self.assertEqual(self.status("--format", "json"), 0)
        made = json.loads(self.out.getvalue())
        self.assertEqual(made["verdict"], cw_status.OFF_VERDICT)
        self.assertEqual(made["summary"], cw_status.OFF_SUMMARY)
        self.assertEqual(made["exit_code"], 0)
        self.assertEqual(made["reasons"], [])

    def test_a_switch_left_off_with_no_plist_is_not_installed(self) -> None:
        # Uninstall keeps launchd's off switch, so only an installed plist makes it off.
        self.write_config()
        self.disabled.return_value = True
        self.assertEqual(self.status(agent=launchd_agent.AgentState.ABSENT), 2)
        self.assertEqual(
            self.out.getvalue(), "devicepull: the launchd agent is not installed\n"
        )

    def test_a_switch_left_off_with_no_plist_is_not_installed_in_json(self) -> None:
        self.write_config()
        self.disabled.return_value = True
        code = self.status("--format", "json", agent=launchd_agent.AgentState.ABSENT)
        self.assertEqual(code, 2)
        made = json.loads(self.out.getvalue())
        self.assertEqual(made["verdict"], cw_status.CANNOT_JUDGE)
        self.assertEqual(made["summary"], "the launchd agent is not installed")

    def test_an_unreadable_switch_needs_attention_and_judging_goes_on(self) -> None:
        self.write_config()
        self.healthy_record()
        self.disabled.side_effect = launchd_agent.LaunchdError("print-disabled failed")
        self.assertEqual(self.status("--format", "json"), 1)
        made = json.loads(self.out.getvalue())
        self.assertEqual(made["verdict"], cw_status.NEEDS_ATTENTION)
        self.assertEqual(
            made["rows"], [["device device-one", "on devicectl"], LAST_PULL]
        )
        self.assertEqual(
            [reason["text"] for reason in made["reasons"]],
            ["launchd's switch for the agent cannot be read: print-disabled failed"],
        )
        self.assertIs(made["partial"], True)

    def test_an_unreadable_switch_does_not_hide_an_absent_agent(self) -> None:
        self.write_config()
        self.disabled.side_effect = launchd_agent.LaunchdError("print-disabled failed")
        self.assertEqual(self.status(agent=launchd_agent.AgentState.ABSENT), 2)
        self.assertEqual(
            self.out.getvalue().splitlines(),
            [
                "devicepull: the launchd agent is not installed",
                "devicepull: Could not read:",
                "devicepull: launchd's switch for the agent cannot be read: "
                "print-disabled failed",
            ],
        )

    def install_plist(self, hour: int, minute: int) -> None:
        """Write an installed plist under the test's home, running daily at hour:minute."""
        target = dp_agent.plist_path(self.home)
        target.parent.mkdir(parents=True)
        calendar = {"Hour": hour, "Minute": minute}
        target.write_bytes(plistlib.dumps({"StartCalendarInterval": calendar}))

    def healthy_record(self) -> None:
        """Record a copy just now, so only drift can need attention."""
        stamp = NOW.isoformat(timespec="seconds")
        self.write_record(dp_state.DeviceRecord(stamp, stamp, stamp, 1, None, None))

    def test_a_plist_at_another_time_needs_attention(self) -> None:
        self.write_config('daily_at = "06:30"\n')
        self.healthy_record()
        self.install_plist(12, 40)
        self.assertEqual(self.status(), 1)
        self.assertIn(
            "the installed agent runs daily at 12:40, the config says 06:30; "
            "reinstall it",
            self.out.getvalue(),
        )

    def test_a_plist_at_the_config_s_time_is_healthy(self) -> None:
        self.write_config()
        self.healthy_record()
        self.install_plist(12, 40)
        self.assertEqual(self.status(), 0, self.out.getvalue())

    def test_an_unreadable_installed_plist_needs_attention(self) -> None:
        self.write_config()
        self.healthy_record()
        target = dp_agent.plist_path(self.home)
        target.parent.mkdir(parents=True)
        target.write_bytes(b"not a plist")
        self.assertEqual(self.status(), 1)
        self.assertIn("is unreadable", self.out.getvalue())

    def test_an_unreadable_installed_plist_still_prints_the_json_object(self) -> None:
        self.write_config()
        self.healthy_record()
        target = dp_agent.plist_path(self.home)
        target.parent.mkdir(parents=True)
        target.write_bytes(b"not a plist")
        self.assertEqual(self.status("--format", "json"), 1)
        made = json.loads(self.out.getvalue())
        self.assertEqual(
            made["rows"], [["device device-one", "on devicectl"], LAST_PULL]
        )
        self.assertIn("is unreadable", made["reasons"][0]["text"])

    def test_an_installed_plist_that_cannot_be_opened_needs_attention(self) -> None:
        self.write_config()
        self.healthy_record()
        self.install_plist(12, 40)
        target = dp_agent.plist_path(self.home)
        target.chmod(0)
        self.addCleanup(target.chmod, 0o600)
        self.assertEqual(self.status(), 1)
        out = self.out.getvalue()
        self.assertIn(f"the installed plist {target} is unreadable:", out)
        self.assertIn("reinstall it", out)


if __name__ == "__main__":
    unittest.main()

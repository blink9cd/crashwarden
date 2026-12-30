"""Tests for crashkeep.py's switch: `--mode enable`, `--mode disable`, and an off status.

Some cases replace `launchd_agent`'s switch calls to check what crashkeep hands them; the
rest script launchctl itself (`ScriptedLaunchctl`), answering each verb as launchd would,
so the whole path from the mode to the argv is proved. Neither reaches the real launchd.
Also here: the drift lines status adds when the installed plist disagrees with the config.
"""

from __future__ import annotations

import dataclasses
import json
import plistlib
import subprocess
import unittest
from collections.abc import Sequence
from unittest import mock

import ck_agent
import launchd_agent
from _ck_cli_case import LOADED, REAL_IS_DISABLED, CliCase, answers
from _ck_fixtures import write_file

UID = 501
TARGET = f"gui/{UID}/{ck_agent.LABEL}"


class ScriptedLaunchctl:
    """A launchctl that answers by verb: the override record, the service, the switches.

    ``disabled`` is what ``print-disabled`` lists for the label, flipped by ``disable``
    and ``enable``; ``loaded`` is whether ``print`` finds the service, cleared by
    ``bootout`` and set by ``bootstrap``. ``fail`` names verbs that exit 1.
    """

    def __init__(
        self, *, disabled: bool, loaded: bool = True, fail: tuple[str, ...] = ()
    ) -> None:
        self.disabled = disabled
        self.loaded = loaded
        self.fail = fail
        self.calls: list[list[str]] = []

    def _answer(self, verb: str) -> tuple[int, str]:
        """The exit code and stdout for `verb`, after its effect on the fake state."""
        if verb in self.fail:
            return 1, ""
        if verb == "print-disabled":
            value = "disabled" if self.disabled else "enabled"
            return 0, f'disabled services = {{\n\t"{ck_agent.LABEL}" => {value}\n}}\n'
        if verb == "print":
            return (0, "state = running\n") if self.loaded else (113, "")
        self.disabled = {"disable": True, "enable": False}.get(verb, self.disabled)
        self.loaded = {"bootout": False, "bootstrap": True}.get(verb, self.loaded)
        return 0, ""

    def run(
        self, argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """Record `argv` and answer its verb."""
        self.calls.append(list(argv))
        code, out = self._answer(argv[1])
        return subprocess.CompletedProcess(list(argv), code, out, "")

    def ctl(self) -> launchd_agent.Launchctl:
        """The Launchctl crashkeep is handed: this script, a fixed uid, no real waits."""
        return launchd_agent.Launchctl(
            run=self.run, uid=UID, clock=lambda: 0.0, sleep=lambda _: None
        )


class SwitchCase(CliCase):
    """CliCase with launchctl scripted and the library's own switch reader restored."""

    def script(self, launchctl: ScriptedLaunchctl) -> None:
        """Hand main `launchctl` and read the switch through the real library."""
        self.host = dataclasses.replace(self.host, launchctl=launchctl.ctl)
        real = mock.patch.object(launchd_agent, "is_disabled", REAL_IS_DISABLED)
        real.start()
        self.addCleanup(real.stop)


class OffStatusTest(SwitchCase):
    """A switched-off agent reports `off`, exit 0, before anything else is judged."""

    def test_a_disabled_agent_is_off_in_json_even_without_a_config(self) -> None:
        self.script(ScriptedLaunchctl(disabled=True, loaded=False))
        self.install_plist()
        self.assertEqual(self.main("--mode", "status", "--format", "json"), 0)
        made = json.loads(self.out.getvalue())
        self.assertEqual(
            (made["verdict"], made["summary"], made["exit_code"], made["reasons"]),
            ("off", "off (switched off)", 0, []),
        )

    def test_a_disabled_agent_is_off_in_text(self) -> None:
        self.script(ScriptedLaunchctl(disabled=True, loaded=False))
        self.install_plist()
        self.assertEqual(self.main("--mode", "status"), 0)
        self.assertEqual(self.out.getvalue(), "crashkeep: off (switched off)\n")

    def test_a_switch_left_off_with_no_plist_is_not_installed(self) -> None:
        # Uninstall keeps launchd's off switch, so only an installed plist makes it off.
        self.script(ScriptedLaunchctl(disabled=True, loaded=False))
        self.write_config()
        self.assertEqual(self.main("--mode", "status"), 2)
        self.assertEqual(
            self.out.getvalue(), "crashkeep: the launchd agent is not installed\n"
        )

    def test_a_switch_left_off_with_no_plist_is_not_installed_in_json(self) -> None:
        self.script(ScriptedLaunchctl(disabled=True, loaded=False))
        self.write_config()
        self.assertEqual(self.main("--mode", "status", "--format", "json"), 2)
        made = json.loads(self.out.getvalue())
        self.assertEqual(
            (made["verdict"], made["summary"]),
            ("cannot judge", "the launchd agent is not installed"),
        )

    def test_an_enabled_agent_is_judged_as_before(self) -> None:
        self.script(ScriptedLaunchctl(disabled=False, loaded=False))
        self.write_config()
        self.assertEqual(self.main("--mode", "status"), 2)
        self.assertIn("not installed", self.out.getvalue())

    def test_an_unreadable_switch_needs_attention_and_judging_goes_on(self) -> None:
        self.script(ScriptedLaunchctl(disabled=False, fail=("print-disabled",)))
        self.write_config()
        self.write_record(failed=1)
        self.assertEqual(self.main("--mode", "status"), 1)
        lines = self.out.getvalue().splitlines()
        self.assertIn(
            f"crashkeep: launchd's switch for the agent cannot be read: "
            f"{ck_agent.LABEL}: launchctl print-disabled failed",
            lines,
        )
        # Under its heading, which a reader of the text takes for a partial answer.
        self.assertIn("crashkeep: Could not read:", lines)
        # The other checks still ran: the failed run is its own line.
        self.assertTrue(any("failed to keep a report" in line for line in lines), lines)

    def test_an_unreadable_switch_is_kept_beside_an_exit_2_line(self) -> None:
        unread = ("print-disabled",)
        for loaded, last in ((False, "the launchd agent is not installed"), (True, "")):
            with self.subTest(loaded=loaded):
                self.out.seek(0), self.out.truncate()
                self.script(
                    ScriptedLaunchctl(disabled=False, loaded=loaded, fail=unread)
                )
                self.write_config()
                # Loaded but never run: the other exit-2 line, "no recorded run yet".
                self.assertEqual(self.main("--mode", "status"), 2)
                self.assertEqual(
                    self.out.getvalue().splitlines(),
                    [
                        f"crashkeep: {last or 'no recorded run yet'}",
                        "crashkeep: Could not read:",
                        "crashkeep: launchd's switch for the agent cannot be read: "
                        f"{ck_agent.LABEL}: launchctl print-disabled failed",
                    ],
                )

    def test_a_malformed_record_keeps_the_further_reasons_too(self) -> None:
        self.script(ScriptedLaunchctl(disabled=False, fail=("print-disabled",)))
        self.write_config()
        write_file(self.state, "last.json", b"not json")
        self.assertEqual(self.main("--mode", "status"), 1)
        self.assertEqual(len(self.out.getvalue().splitlines()), 3)


class DriftStatusTest(CliCase):
    """Status adds one attention line per way the installed plist disagrees."""

    def status(self) -> int:
        """Run status with launchd answering that the agent is loaded."""
        with answers(LOADED):
            return self.main("--mode", "status")

    def test_a_changed_time_needs_attention(self) -> None:
        self.src.mkdir()
        self.write_config('daily_at = "06:30"\n')
        self.write_record()
        installed = {
            "StartCalendarInterval": {"Hour": 12, "Minute": 0},
            "WatchPaths": [str(self.src)],
        }
        self.install_plist(plistlib.dumps(installed))
        self.assertEqual(self.status(), 1)
        self.assertEqual(
            self.out.getvalue(),
            "crashkeep: the installed agent runs daily at 12:00, the config says 06:30; "
            "reinstall it\n",
        )

    def test_a_matching_plist_stays_healthy(self) -> None:
        self.src.mkdir()
        self.write_config()
        self.write_record()
        installed = {
            "StartCalendarInterval": {"Hour": 12, "Minute": 0},
            "WatchPaths": [str(self.src)],
        }
        self.install_plist(plistlib.dumps(installed))
        self.assertEqual(self.status(), 0, self.out.getvalue())

    def test_an_unreadable_plist_needs_attention(self) -> None:
        self.write_config()
        self.write_record()
        self.install_plist(b"not a plist")
        self.assertEqual(self.status(), 1)
        self.assertIn("is unreadable", self.out.getvalue())

    def test_a_plist_the_system_refuses_is_one_line_and_json_still_prints(
        self,
    ) -> None:
        self.write_config()
        self.write_record()
        refused = PermissionError("denied")
        with (
            mock.patch.object(launchd_agent, "installed_plist", side_effect=refused),
            answers(LOADED),
        ):
            code = self.main("--mode", "status", "--format", "json")
        self.assertEqual(code, 1)
        made = json.loads(self.out.getvalue())
        at = ck_agent.plist_path(self.home)
        self.assertEqual(
            made["summary"], f"the installed plist {at} cannot be read: denied"
        )

    def test_a_crashpad_folder_appearing_after_install_is_no_drift(self) -> None:
        self.src.mkdir()
        self.write_config()
        self.write_record()
        installed = {
            "StartCalendarInterval": {"Hour": 12, "Minute": 0},
            "WatchPaths": [str(self.src)],
        }
        self.install_plist(plistlib.dumps(installed))
        crashpad = self.home / "Library" / "Application Support" / "App" / "Crashpad"
        write_file(crashpad / "completed", "a.dmp", b"invented minidump")
        self.assertEqual(self.status(), 0, self.out.getvalue())


class SwitchModeTest(SwitchCase):
    """`--mode enable` and `--mode disable`: what each hands the library, and its exits."""

    def test_disable_hands_the_library_the_label(self) -> None:
        self.install_plist()
        with mock.patch.object(launchd_agent, "disable_agent") as disable:
            self.assertEqual(self.main("--mode", "disable"), 0)
        disable.assert_called_once_with(mock.sentinel.ctl, label=ck_agent.LABEL)
        self.assertEqual(self.out.getvalue(), "crashkeep: switched off\n")

    def test_enable_hands_the_library_the_installed_plist(self) -> None:
        with mock.patch.object(launchd_agent, "enable_agent") as enable:
            self.assertEqual(self.main("--mode", "enable"), 0)
        enable.assert_called_once_with(
            mock.sentinel.ctl,
            label=ck_agent.LABEL,
            plist_path=ck_agent.plist_path(self.home),
        )
        self.assertEqual(self.out.getvalue(), "crashkeep: switched on\n")

    def test_a_refused_switch_exits_2_with_its_reason_on_both_streams(self) -> None:
        self.install_plist()
        refused = launchd_agent.LaunchdError("launchctl disable failed")
        for mode, name, word in (
            ("disable", "disable_agent", "off"),
            ("enable", "enable_agent", "on"),
        ):
            with self.subTest(mode=mode):
                self.out.seek(0), self.out.truncate()
                self.err.seek(0), self.err.truncate()
                with mock.patch.object(launchd_agent, name, side_effect=refused):
                    self.assertEqual(self.main("--mode", mode), 2)
                self.assertEqual(
                    self.out.getvalue(),
                    f"crashkeep: could not switch {word}: launchctl disable failed\n",
                )
                self.assertEqual(
                    self.err.getvalue(), "crashkeep: launchctl disable failed\n"
                )

    def test_disable_then_enable_through_a_scripted_launchctl(self) -> None:
        launchctl = ScriptedLaunchctl(disabled=False)
        self.script(launchctl)
        at = ck_agent.plist_path(self.home)
        self.install_plist()
        self.assertEqual(self.main("--mode", "disable"), 0, self.err.getvalue())
        self.assertTrue(launchctl.disabled)
        self.assertFalse(launchctl.loaded)
        self.assertEqual(self.main("--mode", "enable"), 0, self.err.getvalue())
        self.assertFalse(launchctl.disabled)
        self.assertTrue(launchctl.loaded)
        verbs = [call[1:] for call in launchctl.calls if call[1] != "print"]
        self.assertIn(["disable", TARGET], verbs)
        self.assertIn(["bootout", TARGET], verbs)
        self.assertIn(["enable", TARGET], verbs)
        self.assertIn(["bootstrap", f"gui/{UID}", str(at)], verbs)

    def test_enable_without_an_installed_plist_is_refused(self) -> None:
        launchctl = ScriptedLaunchctl(disabled=True, loaded=False)
        self.script(launchctl)
        self.assertEqual(self.main("--mode", "enable"), 2)
        self.assertIn("install it first", self.out.getvalue())
        self.assertEqual(launchctl.calls, [])

    def test_disable_without_an_installed_plist_is_refused(self) -> None:
        # A never-installed label must not read "switched off" on a fresh Mac.
        launchctl = ScriptedLaunchctl(disabled=False, loaded=False)
        self.script(launchctl)
        self.assertEqual(self.main("--mode", "disable"), 2)
        at = ck_agent.plist_path(self.home)
        self.assertEqual(
            self.out.getvalue(),
            f"crashkeep: could not switch off: {ck_agent.LABEL}: no installed plist "
            f"at {at}; install it first\n",
        )
        self.assertEqual(launchctl.calls, [])
        self.assertFalse(launchctl.disabled)

    def test_no_launchd_to_build_is_a_failed_switch_on_stdout(self) -> None:
        def no_launchd() -> launchd_agent.Launchctl:
            raise launchd_agent.LaunchdError("launchd exists only on macOS")

        self.host = dataclasses.replace(self.host, launchctl=no_launchd)
        for mode, word in (("disable", "off"), ("enable", "on")):
            with self.subTest(mode=mode):
                self.out.seek(0), self.out.truncate()
                self.assertEqual(self.main("--mode", mode), 2)
                self.assertEqual(
                    self.out.getvalue(),
                    f"crashkeep: could not switch {word}: launchd exists only on macOS\n",
                )

    def test_a_config_that_would_not_load_never_blocks_a_switch(self) -> None:
        self.write_config('daily_at = "6:30"\n')
        self.install_plist()
        with mock.patch.object(launchd_agent, "disable_agent"):
            self.assertEqual(self.main("--mode", "disable"), 0, self.err.getvalue())
        self.assertEqual(self.out.getvalue(), "crashkeep: switched off\n")


if __name__ == "__main__":
    unittest.main()

"""Tests for mb_triage_devices: the Devices panel's six bridge actions."""

from __future__ import annotations

import dataclasses
import json
import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_mb_triage import TriageCase, _cp  # noqa: E402 - puts src/ on sys.path too

import launchd_agent  # noqa: E402 - on sys.path once _mb_fixtures is imported
import mb_bundle  # noqa: E402 - as above
import mb_triage_devices  # noqa: E402 - as above

ID = "00000000-00000000000000AA"
LISTING = {"ok": True, "running": False, "agent": "on", "devices": []}


class DeviceActionsTest(TriageCase):
    """Each action's argument list, its validation, and its failures."""

    def reply(self, payload: object, *, code: int = 0) -> None:
        """Answer every command with `payload`, as JSON unless it is text already."""
        text = payload if isinstance(payload, str) else json.dumps(payload)
        self.set_runner(lambda argv: _cp(argv, returncode=code, stdout=text))

    def test_each_action_runs_one_devicepull_mode(self) -> None:
        cases: list[tuple[dict[str, object], list[str]]] = [
            ({"action": "devices"}, ["devices", "--format", "json"]),
            ({"action": "device-add"}, ["add-device", "--format", "json"]),
            (
                {"action": "device-add", "id": ID},
                ["add-device", "--format", "json", "--id", ID],
            ),
            ({"action": "device-pull"}, ["pull-now", "--format", "json"]),
            (
                {"action": "device-rename", "id": ID, "name": "My phone"},
                ["rename-device", "--id", ID, "--name=My phone"],
            ),
            ({"action": "device-remove", "id": ID}, ["remove-device", "--id", ID]),
            (
                {"action": "device-switch", "id": ID, "enabled": False},
                ["set-device", "--id", ID, "--enabled", "false"],
            ),
        ]
        for request, wanted in cases:
            with self.subTest(request):
                self.calls.clear()
                self.reply(LISTING)
                self.assertTrue(self.run_action(request)[1]["ok"])
                self.assertEqual(self.calls[0][2:], ["--mode", *wanted])
                self.assertTrue(self.calls[0][1].endswith("devicepull.py"))

    def test_bad_requests_run_nothing(self) -> None:
        bad: list[dict[str, object]] = [
            {"action": "device-remove"},
            {"action": "device-remove", "id": "-x"},
            {"action": "device-remove", "id": "a\nb"},
            {"action": "device-add", "id": 7},
            {"action": "device-rename", "id": ID, "name": "x" * 41},
            {"action": "device-rename", "id": ID},
            {"action": "device-rename", "id": ID, "name": "a\nb"},
            {"action": "device-remove", "id": ""},
            {"action": "device-remove", "id": "x" * 129},
            {"action": "device-switch", "id": ID, "enabled": "yes"},
            {"action": "device-switch", "id": ID},
        ]
        for request in bad:
            with self.subTest(request):
                self.calls.clear()
                self.reply(LISTING)
                self.assertFalse(self.run_action(request)[1]["ok"])
                self.assertEqual(self.calls, [])

    def test_choose_and_none_reach_the_page_whole(self) -> None:
        self.reply({"ok": False, "outcome": "choose", "choices": [{"id": ID}]}, code=3)
        reply = self.run_action({"action": "device-add"})[1]
        self.assertEqual((reply["outcome"], reply["choices"]), ("choose", [{"id": ID}]))

    def test_a_reply_that_is_not_ok_carries_its_message_as_the_error(self) -> None:
        self.reply({"ok": False, "outcome": "refused", "message": "invented"}, code=2)
        reply = self.run_action({"action": "device-add"})[1]
        self.assertEqual((reply["ok"], reply["error"]), (False, "invented"))

    def test_an_id_that_reads_as_json_is_still_an_id(self) -> None:
        # remove-device prints one line, never JSON, whatever the device is called.
        self.reply("json: removed")
        reply = self.run_action({"action": "device-remove", "id": "json"})[1]
        self.assertEqual(reply, {"schema": 1, "ok": True})

    def test_a_missing_devicepull_is_said(self) -> None:
        self.kit.devicepull.unlink()
        self.reply(LISTING)
        reply = self.run_action({"action": "devices"})[1]
        self.assertEqual(reply["error"], "devicepull.py was not found beside menubar")
        self.assertEqual(self.calls, [])

    def test_each_command_ends_before_the_app_gives_up_on_the_action(self) -> None:
        given: list[float] = []

        def slow(
            argv: Sequence[str], *, cwd: Path, timeout: float
        ) -> subprocess.CompletedProcess[str]:
            del cwd
            given.append(timeout)
            raise subprocess.TimeoutExpired(list(argv), timeout)

        self.kit.host = dataclasses.replace(self.kit.host, run=slow)
        baked = mb_bundle.page_app_settings(self.kit.host)["actions"]
        assert isinstance(baked, dict)
        for action in mb_triage_devices.ACTIONS:
            with self.subTest(action):
                request = {"action": action, "id": ID, "name": "a", "enabled": True}
                reply = self.run_action(request)[1]
                self.assertIn(f"timed out after {given[-1]:g}s", str(reply["error"]))
                # `devices` also asks launchd about crashkeep's switch, once.
                asked = launchd_agent.LAUNCHCTL_TIMEOUT_S if action == "devices" else 0
                self.assertLess(given[-1] + asked, baked[action]["timeout_seconds"])

    def test_devices_says_whether_reports_are_archived(self) -> None:
        self.reply(LISTING)
        self.assertIs(self.run_action({"action": "devices"})[1]["archiving"], False)
        agents = self.kit.host.home / "Library" / "LaunchAgents"
        agents.mkdir(parents=True, exist_ok=True)
        (agents / "local.crashkeep.plist").write_bytes(b"x")
        self.reply(LISTING)
        self.assertIs(self.run_action({"action": "devices"})[1]["archiving"], True)
        self.kit.disabled.add("local.crashkeep")
        self.assertIs(self.run_action({"action": "devices"})[1]["archiving"], False)

    def test_an_unread_switch_leaves_an_installed_agent_archiving(self) -> None:
        plist = self.kit.host.home / mb_triage_devices.CRASHKEEP_PLIST
        plist.parent.mkdir(parents=True, exist_ok=True)
        plist.write_bytes(b"x")
        self.reply(LISTING)

        def silent(
            argv: Sequence[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            raise subprocess.TimeoutExpired(list(argv), timeout)

        ctl = dataclasses.replace(self.kit.host.launchctl, run=silent)
        self.kit.host = dataclasses.replace(self.kit.host, launchctl=ctl)
        self.assertIs(self.run_action({"action": "devices"})[1]["archiving"], True)

    def test_adding_is_given_its_whole_worst_case(self) -> None:
        """Every bounded call an add makes, one after another, each at its limit."""
        call, settle = (
            launchd_agent.LAUNCHCTL_TIMEOUT_S,
            launchd_agent.DEFAULT_DEADLINE_S,
        )
        search = 45 + 15  # devicectl's list with its margin, then idevice_id
        locks = 2 * 3.15  # the config's, then the added time's
        looks = 2 * call  # the switch, then the agent's state
        launcher = 10
        # bootout and enable and bootstrap, then a wait each side with a last look.
        install = 3 * call + 2 * (settle + call)
        worst = search + locks + looks + launcher + install
        self.assertGreater(mb_triage_devices.ADD_TIMEOUT_S, worst)

    def test_a_tool_that_fails_or_answers_no_json_is_one_error(self) -> None:
        self.reply("not json", code=2)
        self.assertEqual(self.run_action({"action": "devices"})[1]["error"], "not json")
        self.reply("rename-device: no device has id x", code=2)
        reply = self.run_action({"action": "device-rename", "id": ID, "name": "a"})[1]
        self.assertEqual(reply["error"], "no device has id x")


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()

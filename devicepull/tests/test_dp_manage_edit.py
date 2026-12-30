"""Tests for rename-device, remove-device, pull-now and devices, and their options."""

from __future__ import annotations

import dataclasses
import json
import unittest
from datetime import timedelta
from unittest import mock

import dp_added  # puts the shared libraries on sys.path, so it comes first
import dp_agent
import dp_problem
import dp_snooze
import dp_state
from _dp_cli_case import LOADED, NOW, answers
from _dp_manage_case import ManageCase

import launchd_agent  # findable only once dp_agent is imported
import run_lock

STAMP = NOW.isoformat(timespec="seconds")
FAILED = dp_state.DeviceRecord(
    STAMP, STAMP, None, 0, "Password protected (-17)", dp_state.FAILURE_DEVICE, "iPhone"
)


class RenameTest(ManageCase):
    """`--mode rename-device`."""

    def rename(self, device_id: str, name: str) -> tuple[int, str]:
        return self.said("--mode", "rename-device", "--id", device_id, f"--name={name}")

    def test_it_sets_and_clears_the_name_alone(self) -> None:
        self.write_config("# mine\n")
        before = self.text()
        self.assertEqual(
            self.rename("device-one", "-Den"), (0, "device-one: renamed\n")
        )
        self.assertEqual(self.devices()[0].name, "-Den")
        self.assertEqual(
            self.rename("device-one", ""), (0, "device-one: name cleared\n")
        )
        self.assertEqual(self.text(), before)

    def test_an_unknown_id_a_bad_name_and_no_config_are_refused(self) -> None:
        self.write_config()
        before = self.text()
        self.assertEqual(
            self.rename("nobody", "Den"),
            (2, "rename-device: no device has id nobody\n"),
        )
        self.assertEqual(self.err.getvalue(), "devicepull: no device has id nobody\n")
        self.assertEqual(self.rename("device-one", "x" * 41)[0], 2)
        self.assertEqual(self.text(), before)
        self.config.unlink()
        self.assertIn("cannot read", self.rename("device-one", "Den")[1])
        self.assertFalse(self.config.exists())


class RemoveTest(ManageCase):
    """`--mode remove-device`."""

    def setUp(self) -> None:
        super().setUp()
        self.write_config("# mine\n\n")
        (self.dest / "a.ips").write_bytes(b"kept")
        self.write_record(FAILED)
        dp_snooze.snooze(self.state, "device-one", 14, NOW, last_success=None)

    def remove(self, device_id: str = "device-one") -> tuple[int, str]:
        return self.said("--mode", "remove-device", "--id", device_id)

    def recorded(self) -> list[str]:
        """The ids the record holds."""
        record = dp_state.read_last_run(self.state).record
        assert record is not None
        return list(record.devices)

    def test_the_last_device_goes_with_its_history_and_snooze_and_no_file(self) -> None:
        self.assertEqual(self.remove(), (0, "device-one: removed\n"))
        self.assertEqual(self.text(), "# mine\n\n")
        self.assertEqual((self.dest / "a.ips").read_bytes(), b"kept")
        self.assertEqual(self.recorded(), [])
        self.assertEqual(dp_snooze.read_snoozes(self.state).snoozes, {})
        self.assertEqual(self.err.getvalue(), "")

    def test_status_then_says_no_devices_are_set_up(self) -> None:
        self.remove()
        code, made = self.answer("--mode", "status")
        self.assertEqual((code, made["exit_code"]), (0, 0))
        self.assertIn(["setup", "none"], made["rows"])
        self.assertEqual(
            self.said("--mode", "status"), (0, "devicepull: no devices are set up\n")
        )

    def test_another_devices_history_stays(self) -> None:
        dp_state.write_last_run(
            self.state,
            dp_state.RunRecord(STAMP, {"device-one": FAILED, "device-two": FAILED}),
        )
        self.remove()
        self.assertEqual(self.recorded(), ["device-two"])

    def test_a_device_with_no_history_is_removed(self) -> None:
        (self.state / dp_state.LAST_RUN_NAME).unlink()
        self.assertEqual(self.remove()[0], 0)
        self.assertFalse((self.state / dp_state.LAST_RUN_NAME).exists())

    def test_a_run_in_progress_keeps_its_record(self) -> None:
        held = run_lock.acquire(self.state / dp_state.LOCK_NAME, private=True)
        assert held is not None
        with held:
            self.assertEqual(self.remove()[0], 0)
        self.assertEqual(self.recorded(), ["device-one"])
        self.assertEqual(self.devices(), ())

    def test_what_cannot_be_forgotten_is_a_warning_since_the_device_is_gone(
        self,
    ) -> None:
        broken = OSError("disk full")
        with (
            mock.patch.object(dp_state, "write_last_run", side_effect=broken),
            mock.patch.object(dp_snooze, "clear", side_effect=broken),
            mock.patch.object(dp_added, "forget", side_effect=broken),
        ):
            self.assertEqual(self.remove(), (0, "device-one: removed\n"))
        self.assertEqual(self.err.getvalue().count("devicepull: warning: "), 3)
        self.assertEqual(self.devices(), ())

    def test_an_unknown_id_changes_nothing(self) -> None:
        before = self.text()
        self.assertEqual(self.remove("nobody")[0], 2)
        self.assertEqual((self.text(), self.recorded()), (before, ["device-one"]))


class PullNowTest(ManageCase):
    """`--mode pull-now`: each word, and its exit."""

    def test_each_word(self) -> None:
        self.write_config()
        cases: tuple[tuple[dict[str, object], str, int], ...] = (
            ({}, "started", 0),
            ({"running": True}, "running", 0),
            ({"disabled": True}, "off", 0),
            ({"refuse": ("kickstart",)}, "failed", 2),
        )
        for facts, word, wanted in cases:
            self.loaded(**facts)
            with self.subTest(word):
                code, reply = self.answer("--mode", "pull-now")
                self.assertEqual((code, reply["pull"]), (wanted, word))
                self.assertEqual(reply["ok"], wanted == 0)
                self.assertEqual(reply["since"], STAMP)
                self.assertEqual(set(reply), {"ok", "pull", "message", "since"})
        self.assertIn(
            "devicepull: The pull could not be started",
            self.said("--mode", "pull-now")[1],
        )

    def test_a_missing_agent_is_installed_and_with_no_config_it_says_why(self) -> None:
        code, reply = self.answer("--mode", "pull-now")
        self.assertEqual((code, reply["pull"]), (2, "failed"))
        self.assertIn("no config", reply["message"])
        self.write_config()
        with mock.patch.object(dp_agent, "install") as install:
            self.assertEqual(self.answer("--mode", "pull-now")[1]["pull"], "started")
        install.assert_called_once()


class DevicesTest(ManageCase):
    """`--mode devices`, which only reads."""

    def test_no_config_lists_none_and_writes_nothing(self) -> None:
        self.assertEqual(
            self.answer("--mode", "devices"),
            (0, {"ok": True, "running": False, "agent": "absent", "devices": []}),
        )
        self.assertEqual(
            self.said("--mode", "devices"), (0, "devicepull: no devices are set up\n")
        )
        self.assertEqual(list(self.root.iterdir()), [])

    def test_a_device_is_listed_with_its_problem_in_both_forms(self) -> None:
        self.write_config()
        self.loaded(running=True)
        code, reply = self.answer("--mode", "devices")
        self.assertEqual((code, reply["running"], reply["agent"]), (0, True, "on"))
        self.assertIsNone(reply["devices"][0]["problem"])
        self.assertIn(": on, last copied never\n", self.said("--mode", "devices")[1])
        self.write_record(FAILED)
        reply = self.answer("--mode", "devices")[1]
        self.assertEqual(reply["devices"][0]["problem"], dp_problem.LOCKED)
        self.main("--mode", "set-device", "--id", "device-one", "--enabled", "false")
        self.assertEqual(
            self.said("--mode", "devices")[1],
            f"devicepull: iPhone (device-one): off, {dp_problem.LOCKED}\n",
        )
        self.assertFalse({"kickstart", "bootout"} & set(self.launchd.verbs))

    def test_a_broken_config_is_refused_with_its_reason(self) -> None:
        self.write_config("surprise = 1\n")
        code, reply = self.answer("--mode", "devices")
        self.assertEqual((code, reply["ok"]), (2, False))
        self.assertIn("unknown key", reply["message"])
        self.assertTrue(self.said("--mode", "devices")[1].startswith("devices: "))

    def test_without_launchctl_the_devices_are_still_listed(self) -> None:
        def none_here() -> launchd_agent.Launchctl:
            raise launchd_agent.LaunchdError("no launchctl here")

        self.write_config()
        self.host = dataclasses.replace(self.host, launchctl=none_here)
        code, reply = self.answer("--mode", "devices")
        self.assertEqual((code, reply["running"], reply["agent"]), (0, None, "unknown"))
        self.assertEqual(len(reply["devices"]), 1)


class SetupRowTest(ManageCase):
    """`["setup", "none"]`: no config, or no device in it, on or off."""

    def rows(self) -> tuple[int, list[list[str]]]:
        with answers(LOADED):
            code, made = self.answer("--mode", "status")
        return code, made["rows"]

    def test_status_with_no_config_still_exits_2(self) -> None:
        self.assertEqual(self.rows(), (2, [["setup", "none"]]))

    def test_a_config_with_a_device_has_no_such_row(self) -> None:
        self.write_config()
        dp_state.write_install_time(
            self.state, (NOW - timedelta(days=1)).isoformat(timespec="seconds")
        )
        self.assertNotIn(["setup", "none"], self.rows()[1])

    def test_switched_off_keeps_the_row_with_no_config_and_with_no_device(self) -> None:
        self.switch_off()
        self.assertEqual(self.rows(), (0, [["setup", "none"]]))
        self.config.parent.mkdir()
        self.config.write_text("stale_days = 7\n", encoding="utf-8", newline="\n")
        self.assertEqual(self.rows(), (0, [["setup", "none"]]))
        self.assertEqual(json.loads(self.out.getvalue())["verdict"], "off")


class OptionTest(ManageCase):
    """Which mode takes which option."""

    def test_an_option_of_another_mode_is_refused_before_anything_runs(self) -> None:
        self.write_config()
        cases = (
            ("--name", ("devices", "--name", "x")),
            ("--name", ("set-device", "--id", "device-one", "--name", "x")),
            ("--id", ("pull-now", "--id", "device-one")),
            ("--id", ("devices", "--id", "device-one")),
            (
                "--format",
                ("rename-device", "--id", "x", "--name", "y", "--format", "json"),
            ),
            ("--format", ("remove-device", "--id", "x", "--format", "json")),
            ("--force", ("add-device", "--force")),
        )
        for option, argv in cases:
            with self.subTest(argv):
                code, text = self.said("--mode", *argv)
                self.assertEqual((code, text), (2, ""))
                self.assertIn(f"devicepull: {option}", self.err.getvalue())

    def test_a_missing_option_is_refused(self) -> None:
        self.write_config()
        both = "rename-device: needs --id and --name\n"
        for argv, wanted in (
            (("rename-device",), both),
            (("rename-device", "--id", "device-one"), both),
            (("rename-device", "--name", "Den"), both),
            (("remove-device",), "remove-device: needs --id\n"),
        ):
            with self.subTest(argv):
                self.assertEqual(self.said("--mode", *argv), (2, wanted))


if __name__ == "__main__":
    unittest.main()

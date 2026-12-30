"""Tests for `--mode add-device`: what it finds, writes, starts and answers."""

from __future__ import annotations

import unittest
from typing import Any
from unittest import mock

import dp_agent  # puts the shared libraries on sys.path, so it comes first
import dp_edit
import dp_lock
import dp_problem
from _dp_cli_case import NOW
from _dp_manage_case import CORE, LISTED, PHONE, TABLET, ManageCase

import cw_devices  # findable only once dp_agent is imported
import cw_launcher
import run_lock


class AddDeviceTest(ManageCase):
    """`--mode add-device --format json`, end to end against fakes."""

    def add(self, *extra: str) -> tuple[int, dict[str, Any]]:
        return self.answer("--mode", "add-device", *extra)

    def test_the_first_device_makes_the_config_its_folder_and_the_agent(self) -> None:
        self.found(devices=[LISTED])
        with mock.patch.object(dp_agent, "install") as install:
            code, reply = self.add()
        self.assertEqual(code, 0)
        self.assertEqual(
            reply,
            {
                "ok": True,
                "outcome": "added",
                "message": "iPhone 12 mini was added. Copying its crash reports now.",
                "device": {"id": PHONE, "model": "iPhone 12 mini"},
                "choices": [],
                "pull": "started",
                "since": NOW.isoformat(timespec="seconds"),
            },
        )
        install.assert_called_once()
        device = self.devices()[0]
        self.assertEqual((device.id, device.route), (PHONE, "auto"))
        self.assertEqual(device.destination, cw_devices.devices_root(self.home) / PHONE)
        self.assertEqual(device.destination.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.config.parent.stat().st_mode & 0o777, 0o700)

    def test_a_second_device_leaves_the_first_ones_lines_alone(self) -> None:
        self.write_config("# mine\nstale_days = 3\n")
        before = self.text()
        self.found(devices=[LISTED])
        self.loaded()
        self.assertEqual(self.add("--name", "Old phone")[0], 0)
        self.assertTrue(self.text().startswith(before))
        self.assertIn('name = "Old phone"', self.text())

    def test_an_apple_tv_uses_devicectl(self) -> None:
        tv = {"hardwareProperties": {"udid": TABLET, "marketingName": "Apple TV 4K"}}
        self.found(devices=[tv])
        self.loaded()
        self.assertEqual(self.add()[0], 0)
        self.assertEqual(self.devices()[0].route, "devicectl")

    def test_several_new_devices_change_nothing_and_ask(self) -> None:
        self.found(devices=[LISTED], udids=[PHONE, TABLET])
        code, reply = self.add()
        self.assertEqual((code, reply["outcome"], reply["ok"]), (3, "choose", False))
        self.assertEqual(
            reply["choices"],
            [{"id": PHONE, "model": "iPhone 12 mini"}, {"id": TABLET, "model": None}],
        )
        self.assertFalse(self.config.exists())
        self.assertFalse(self.home.exists())
        self.loaded()
        self.assertEqual(self.add("--id", TABLET.lower())[0], 0)
        self.assertEqual([device.id for device in self.devices()], [TABLET])

    def test_nothing_new_says_what_to_do(self) -> None:
        self.found()
        code, reply = self.add()
        self.assertEqual((code, reply["outcome"], reply["ok"]), (1, "none", False))
        self.assertIn("No device found.", reply["message"])
        self.assertIn("tap Trust", reply["message"])
        self.found(devices=[LISTED])
        self.loaded()
        self.add()
        code, reply = self.add()
        self.assertEqual((code, reply["outcome"]), (1, "none"))
        self.assertIn("already added", reply["message"])

    def test_nothing_found_names_each_missing_tool(self) -> None:
        self.found(devices=None, usb_tool=False)
        with mock.patch("dp_discover.find_idevice_id", return_value=None):
            _code, reply = self.add()
        self.assertIn(dp_problem.MISSING_TOOL, reply["message"])
        self.assertIn("An Apple TV also needs Xcode.", reply["message"])

    def test_a_device_configured_by_another_identifier_or_case_is_not_new(self) -> None:
        self.found(devices=[LISTED], udids=[PHONE])
        for known in (CORE, PHONE.lower()):
            self.write_config()
            text = self.text().replace("device-one", known)
            self.config.write_text(text, encoding="utf-8", newline="\n")
            with self.subTest(known):
                self.assertEqual(self.add()[1]["outcome"], "none")
                self.assertEqual(self.add("--id", PHONE)[0], 2)

    def test_a_simulator_is_never_added(self) -> None:
        simulator = {
            "identifier": CORE,
            "hardwareProperties": {
                "udid": CORE,
                "deviceType": "iPhone",
                "platform": "iOS",
                "reality": "simulated",
            },
        }
        self.found(devices=[simulator])
        code, reply = self.add()
        self.assertEqual((code, reply["outcome"]), (1, "none"))
        self.assertIn("No device found.", reply["message"])
        self.assertEqual(self.add("--id", CORE)[0], 2)
        self.assertFalse(self.config.exists())

    def test_a_phone_that_may_be_added_under_another_identifier_is_refused(
        self,
    ) -> None:
        """Without devicectl's list, nothing ties a configured UUID to a USB phone."""
        self.write_config()
        text = self.text().replace("device-one", CORE)
        self.config.write_text(text, encoding="utf-8", newline="\n")
        self.found(devices=None, udids=[PHONE])
        for extra in ((), ("--id", PHONE)):
            with self.subTest(extra):
                code, reply = self.add(*extra)
                self.assertEqual((code, reply["outcome"]), (2, "refused"))
                self.assertIn("may already be added", reply["message"])
                self.assertIn("try again", reply["message"])
                self.assertEqual(self.text(), text)
                self.assertFalse(cw_devices.devices_root(self.home).exists())

    def test_a_usb_phone_is_added_when_nothing_suggests_it_is_there_already(
        self,
    ) -> None:
        """devicectl failing, or a configured UUID, is no reason to refuse alone."""
        self.write_config()
        plain = self.text()
        self.loaded()
        for known, devices in (("device-one", None), (CORE, ())):
            text = plain.replace("device-one", known)
            self.config.write_text(text, encoding="utf-8", newline="\n")
            self.found(devices=devices, udids=[PHONE])
            with self.subTest(known):
                self.assertEqual(self.add()[1]["outcome"], "added")

    def test_an_inline_device_list_is_refused_in_plain_words(self) -> None:
        self.config.parent.mkdir()
        text = 'devices = [{id = "tv", destination = "/invented/tv"}]\n'
        self.config.write_text(text, encoding="utf-8", newline="\n")
        self.found(devices=[LISTED])
        code, reply = self.add()
        self.assertEqual((code, reply["outcome"]), (2, "refused"))
        self.assertIn("own `[[devices]]` table", reply["message"])
        self.assertNotIn("TOML", reply["message"])
        self.assertEqual(self.text(), text)

    def test_an_id_not_found_is_refused(self) -> None:
        self.found(devices=[LISTED])
        code, reply = self.add("--id", "nobody")
        self.assertEqual((code, reply["outcome"], reply["ok"]), (2, "refused", False))
        self.assertIn("not found", reply["message"])
        self.assertFalse(self.config.exists())

    def test_the_configured_tool_is_the_one_asked(self) -> None:
        self.config.parent.mkdir()
        self.config.write_text(
            'idevicecrashreport = "/invented/idevicecrashreport"\n',
            encoding="utf-8",
            newline="\n",
        )
        self.found()
        asked: list[object] = []

        def locate(configured: object) -> None:
            asked.append(configured)

        self.host = type(self.host)(**{**vars(self.host), "locate": locate})
        self.add()
        self.assertEqual(
            [str(path) for path in asked], ["/invented/idevicecrashreport"]
        )

    def test_a_config_that_does_not_parse_is_refused_untouched(self) -> None:
        self.write_config("surprise = 1\n")
        before = self.text()
        self.found(devices=[LISTED])
        code, reply = self.add()
        self.assertEqual((code, reply["outcome"]), (2, "refused"))
        self.assertIn("unknown key", reply["message"])
        self.assertEqual(self.text(), before)

    def test_a_refused_name_makes_no_folder_and_no_config(self) -> None:
        self.found(devices=[LISTED])
        code, reply = self.add("--name", "x" * 41)
        self.assertEqual((code, reply["outcome"]), (2, "refused"))
        self.assertIn("`name` must be", reply["message"])
        self.assertFalse(self.config.exists())
        self.assertFalse(self.home.exists())

    def test_a_link_in_the_folders_place_is_refused(self) -> None:
        self.found(devices=[LISTED])
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        (cw_devices.ensure_root(self.home) / PHONE).symlink_to(elsewhere)
        code, reply = self.add()
        self.assertEqual(code, 2)
        self.assertIn("is a link", reply["message"])
        self.assertFalse(self.config.exists())

    def test_a_dangling_config_link_is_refused(self) -> None:
        self.found(devices=[LISTED])
        self.config.parent.mkdir()
        self.config.symlink_to(self.root / "gone.toml")
        code, reply = self.add()
        self.assertEqual(code, 2)
        self.assertIn("cannot read", reply["message"])
        self.assertFalse((self.root / "gone.toml").exists())

    def test_a_config_another_edit_holds_is_refused_and_not_created(self) -> None:
        self.found(devices=[LISTED])
        self.state.mkdir()
        held = run_lock.acquire(self.state / dp_edit.CONFIG_LOCK_NAME, private=True)
        assert held is not None
        with held, mock.patch.object(dp_lock, "LOCK_WAITS", ()):
            code, reply = self.add()
        self.assertEqual(code, 2)
        self.assertIn("try again", reply["message"])
        self.assertFalse(self.config.exists())

    def test_an_agent_switched_off_stays_off_and_one_running_is_said(self) -> None:
        self.write_config()
        self.found(devices=[LISTED])
        self.loaded(disabled=True)
        reply = self.add()[1]
        self.assertEqual((reply["ok"], reply["pull"]), (True, "off"))
        self.assertIn(
            "Device pulls are switched off, so nothing is copied yet. Turn them on "
            "under Settings in the menu.",
            reply["message"],
        )
        self.assertTrue(self.launchd.disabled)
        self.assertNotIn("kickstart", self.launchd.verbs)
        self.said("--mode", "remove-device", "--id", PHONE)
        self.loaded(running=True)
        self.assertEqual(self.add()[1]["pull"], "running")

    def test_a_pull_that_cannot_start_keeps_the_device(self) -> None:
        self.write_config()
        self.found(devices=[LISTED])
        self.loaded(refuse=("kickstart",))
        code, reply = self.add()
        self.assertEqual((code, reply["pull"]), (0, "failed"))
        self.assertIn("could not be started", reply["message"])
        self.assertIn(PHONE, self.text())

    def test_an_unhealthy_launcher_is_a_pull_that_could_not_start(self) -> None:
        self.found(devices=[LISTED])
        refusal = cw_launcher.LauncherRefused("not healthy")
        with mock.patch.object(cw_launcher, "launcher_program", side_effect=refusal):
            code, reply = self.add()
        self.assertEqual((code, reply["pull"]), (0, "failed"))
        self.assertIn("not healthy", reply["message"])
        self.assertIn(PHONE, self.text())

    def test_a_hostile_model_is_cleaned_in_the_config_and_the_answer(self) -> None:
        hostile = {
            "hardwareProperties": {
                "udid": PHONE,
                "marketingName": 'x"\n[[devices]]\x1b[2J\u202e' + "y" * 60,
            }
        }
        self.found(devices=[hostile])
        self.loaded()
        code, reply = self.add()
        self.assertEqual(code, 0)
        name = self.devices()[0].name
        self.assertEqual(name, reply["device"]["model"])
        self.assertEqual(name, ('x"[[devices]][2J' + "y" * 60)[:40])

    def test_an_id_that_is_not_one_is_never_offered(self) -> None:
        hostile = [
            {"hardwareProperties": {"udid": udid}}
            for udid in ("--remove-all", "a\nb", "z" * 257)
        ]
        self.found(devices=hostile)
        self.assertEqual(self.add()[1]["outcome"], "none")

    def test_an_id_that_is_no_udid_or_that_names_no_folder_is_never_offered(
        self,
    ) -> None:
        names = ("../../escape", 'a"b', "Living room", f"{PHONE}-", "12345678-")
        for name in names:
            with self.subTest(name):
                entry = {"identifier": name, "hardwareProperties": {"udid": name}}
                self.found(devices=[entry], udids=[name])
                self.assertEqual(self.add()[1]["outcome"], "none")
                self.assertEqual(self.add("--id", name)[0], 2)
        self.assertFalse(self.config.exists())

    def test_a_folder_another_device_uses_is_refused_before_anything_is_written(
        self,
    ) -> None:
        folder = cw_devices.devices_root(self.home) / PHONE.lower()
        self.write_config()
        text = self.text().replace(str(self.dest), str(folder))
        self.config.write_text(text, encoding="utf-8", newline="\n")
        self.found(devices=[LISTED])
        code, reply = self.add()
        self.assertEqual((code, reply["outcome"]), (2, "refused"))
        self.assertIn("already keeps its reports in", reply["message"])
        self.assertEqual(self.text(), text)
        self.assertFalse(self.home.exists())


if __name__ == "__main__":
    unittest.main()

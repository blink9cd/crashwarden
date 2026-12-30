"""Tests for crashkeep's shared devices folder: read every run, watched from install."""

from __future__ import annotations

import json
import plistlib
import unittest
from unittest import mock

import ck_agent
import ck_devices
import ck_installed
import ck_presence
import cw_devices
import launchd_agent
from _ck_cli_case import LOADED, CliCase, answers
from _ck_fixtures import NEEDS_SYMLINKS, NO_SYMLINKS, toml_path, write_file

#: The smallest report crashkeep keeps: a header line naming a real crash, then a body.
REPORT = b'{"bug_type":"309","timestamp":"2021-03-04 05:06:07.00 +0000"}\n{}\n'


class DevicesFolderTest(CliCase):
    """The folder devicepull fills, through crashkeep's own command line."""

    def setUp(self) -> None:
        super().setUp()
        self.src.mkdir()
        self.write_config()
        self.device = cw_devices.devices_root(self.home) / "device-one"

    def archived(self) -> list[str]:
        return sorted(p.name for p in self.archive.rglob("*.ips"))

    def install_bytes(self) -> bytes:
        """Install against a replaced launchd; the plist's bytes it was handed."""
        with mock.patch.object(launchd_agent, "install_agent") as made:
            self.assertEqual(self.main("--mode", "install"), 0, self.err.getvalue())
        data: bytes = made.call_args.kwargs["plist"]
        return data

    def install(self) -> dict[str, object]:
        """Install against a replaced launchd; the plist it was handed."""
        plist: dict[str, object] = plistlib.loads(self.install_bytes())
        return plist

    def test_a_new_devices_report_is_archived_with_no_reinstall(self) -> None:
        self.install()
        write_file(self.device, "a.ips", REPORT)
        self.assertEqual(self.main("--mode", "run"), 0, self.err.getvalue())
        self.assertEqual(self.archived(), ["a.ips"])

    def test_install_makes_and_watches_the_folder_and_records_it(self) -> None:
        root = cw_devices.devices_root(self.home)
        watched = self.install()["WatchPaths"]
        assert isinstance(watched, list)
        self.assertEqual(watched.count(str(root)), 1)
        self.assertTrue(root.is_dir())
        record = json.loads(ck_installed.record_path(self.state).read_bytes())
        self.assertIs(record["devices"], True)

    def test_a_device_added_after_install_is_no_edit_since_install(self) -> None:
        self.install_plist(self.install_bytes())
        write_file(self.device, "a.ips", REPORT)
        self.assertEqual(self.main("--mode", "run"), 0, self.err.getvalue())
        with answers(LOADED):
            self.assertEqual(self.main("--mode", "status"), 0, self.out.getvalue())

    def test_folders_past_the_cap_are_counted_and_the_scan_is_incomplete(self) -> None:
        root = cw_devices.devices_root(self.home)
        for number in range(cw_devices.MAX_DEVICE_FOLDERS + 2):
            write_file(root / f"device-{number:03d}", f"{number:03d}.ips", REPORT)
        self.main("--mode", "run")
        self.assertEqual(len(self.archived()), cw_devices.MAX_DEVICE_FOLDERS)
        self.assertIn("2 more device folder(s) not read", self.err.getvalue())
        presence = json.loads((self.state / ck_presence.PRESENCE_NAME).read_bytes())
        self.assertIs(presence["complete"], False)

    @unittest.skipIf(NO_SYMLINKS, NEEDS_SYMLINKS)
    def test_a_linked_device_folder_is_never_read(self) -> None:
        write_file(self.root / "elsewhere", "a.ips", REPORT)
        cw_devices.ensure_root(self.home)
        self.device.symlink_to(self.root / "elsewhere", target_is_directory=True)
        self.assertEqual(self.main("--mode", "run"), 0, self.err.getvalue())
        self.assertEqual(self.archived(), [])

    @unittest.skipIf(NO_SYMLINKS, NEEDS_SYMLINKS)
    def test_install_refuses_a_link_in_the_folder_s_place(self) -> None:
        root = cw_devices.devices_root(self.home)
        root.parent.mkdir(parents=True)
        root.symlink_to(self.src, target_is_directory=True)
        with mock.patch.object(launchd_agent, "install_agent") as made:
            self.assertEqual(self.main("--mode", "install"), 2)
        made.assert_not_called()
        self.assertIn("is a link", self.err.getvalue())

    def test_the_shared_folder_already_watched_is_watched_once(self) -> None:
        root = cw_devices.ensure_root(self.home)
        self.assertEqual(ck_devices.watched((root,), home=self.home), (root,))

    def test_a_folder_already_configured_is_read_once(self) -> None:
        write_file(self.device, "a.ips", REPORT)
        self.config.write_text(
            f"archive = {toml_path(self.archive)}\n"
            f"sources = [{toml_path(self.device)}]\n",
            encoding="utf-8",
            newline="\n",
        )
        self.main("--mode", "run")
        self.assertIn("1 new, 0 already kept", self.out.getvalue())

    def test_a_folder_that_cannot_be_read_is_reported(self) -> None:
        cw_devices.ensure_root(self.home)
        found = cw_devices.Found((), "the devices\x1b folder: PermissionError")
        with mock.patch.object(cw_devices, "device_folders", return_value=found):
            self.main("--mode", "run")
        # Spelled out, as every line about a folder is, so no name acts on the terminal.
        self.assertIn(r"the devices\x1b folder: PermissionError", self.err.getvalue())

    def test_an_agent_from_before_the_folder_asks_for_a_reinstall(self) -> None:
        self.install()
        path = ck_installed.record_path(self.state)
        old = json.loads(path.read_bytes())
        del old["devices"]
        path.write_bytes(json.dumps(old).encode())
        self.write_record()
        self.install_plist(
            plistlib.dumps({"StartCalendarInterval": {"Hour": 12, "Minute": 0}})
        )
        with answers(LOADED):
            self.assertEqual(self.main("--mode", "status"), 1)
        self.assertIn(ck_agent.DEVICES_DRIFT, self.out.getvalue())

    def test_a_record_whose_devices_is_no_boolean_is_refused(self) -> None:
        data = {"sources": [], "daily_at": {"Hour": 1, "Minute": 2}, "devices": 1}
        with self.assertRaises(ck_installed.RecordError):
            ck_installed.parse_install_record(json.dumps(data).encode())


if __name__ == "__main__":
    unittest.main()

"""Tests for dp_folder: a device's folder judged, said in plain words, and made again."""

from __future__ import annotations

import dataclasses
import shutil
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import dp_folder
import dp_state
from _dp_cli_case import FakeDevicectl
from _dp_manage_case import PHONE, TABLET, ManageCase

import cw_devices


class ReadyTest(unittest.TestCase):
    """`ready` and `problem` over a temporary home."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "home"
        self.shared = cw_devices.devices_root(self.home) / "phone"
        self.custom = Path(tmp.name) / "disk" / "phone"

    def test_a_folder_that_is_there_is_no_problem(self) -> None:
        self.custom.mkdir(parents=True)
        self.assertIsNone(dp_folder.problem(self.custom, self.home))
        self.assertIsNone(dp_folder.ready(self.custom, self.home))

    def test_a_missing_shared_folder_is_made_again_privately(self) -> None:
        words = dp_folder.problem(self.shared, self.home)
        self.assertIn("The next pull makes it again", str(words))
        self.assertFalse(self.shared.exists())
        self.assertIsNone(dp_folder.ready(self.shared, self.home))
        self.assertEqual(self.shared.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.shared.parent.stat().st_mode & 0o777, 0o700)

    def test_a_missing_custom_folder_is_never_made(self) -> None:
        for home in (self.home, None):
            with self.subTest(home):
                words = dp_folder.ready(self.custom, home)
                self.assertIn("external disk", str(words))
                self.assertFalse(self.custom.parent.exists())

    def test_nothing_is_made_through_a_link_or_over_a_file(self) -> None:
        root = cw_devices.ensure_root(self.home)
        elsewhere = self.home / "elsewhere"
        self.shared.symlink_to(elsewhere)
        self.assertIn("is not a folder", str(dp_folder.ready(self.shared, self.home)))
        self.assertFalse(elsewhere.exists())
        self.shared.unlink()
        self.shared.write_bytes(b"a file")
        self.assertIn("is not a folder", str(dp_folder.ready(self.shared, self.home)))
        self.shared.unlink()
        root.rmdir()
        root.symlink_to(elsewhere)
        words = str(dp_folder.ready(self.shared, self.home))
        self.assertIn("could not be made", words)
        self.assertFalse(elsewhere.exists())


class OneBadFolderTest(ManageCase):
    """A missing folder is its own device's problem, and never another's."""

    def setUp(self) -> None:
        super().setUp()
        self.gone = self.root / "disk" / "phone"
        self.write_config(
            f'[[devices]]\nid = "{PHONE}"\ndestination = "{self.gone}"\n\n'
        )
        self.host = dataclasses.replace(self.host, runner=FakeDevicectl())

    def rows(self) -> list[dict[str, object]]:
        rows = self.answer("--mode", "devices")[1]["devices"]
        assert isinstance(rows, list)
        return rows

    def test_a_run_fails_that_device_alone_and_copies_the_rest(self) -> None:
        self.assertEqual(self.said("--mode", "run")[0], 1)
        self.assertEqual(self.err.getvalue().count("\n"), 1, self.err.getvalue())
        self.assertTrue((self.dest / "a.ips").is_file())
        self.assertFalse(self.gone.parent.exists())
        record = dp_state.read_last_run(self.state).record
        assert record is not None
        self.assertEqual(record.devices[PHONE].failure, dp_state.FAILURE_LOCAL)
        self.assertIsNone(record.devices["device-one"].error)

    def test_devices_says_which_folder_is_missing(self) -> None:
        self.loaded()
        phone, other = self.rows()
        self.assertIn(str(self.gone), str(phone["problem"]))
        self.assertIn("external disk", str(phone["problem"]))
        self.assertEqual((phone["detail"], other["problem"]), (None, None))
        self.said("--mode", "run")
        self.gone.mkdir(parents=True)
        self.assertIn("is missing", str(self.rows()[0]["problem"]))
        self.said("--mode", "run")
        self.assertIsNone(self.rows()[0]["problem"])

    def test_a_switched_off_devices_folder_is_not_judged(self) -> None:
        self.loaded()
        self.said("--mode", "set-device", "--id", PHONE, "--enabled", "false")
        self.assertIsNone(self.rows()[0]["problem"])

    def test_status_still_reports_it(self) -> None:
        self.loaded()
        dp_state.write_install_time(self.state, "2021-03-04T05:06:07+00:00")
        self.assertIn("is not a folder", self.said("--mode", "status")[1])

    def test_a_shared_folder_deleted_by_hand_is_filled_again(self) -> None:
        shared = cw_devices.ensure_root(self.home) / TABLET
        table = f'\n[[devices]]\nid = "{TABLET}"\ndestination = "{shared}"\n'
        self.config.write_text(self.text() + table, encoding="utf-8", newline="\n")
        shutil.rmtree(shared.parent)
        self.said("--mode", "run")
        self.assertTrue((shared / "a.ips").is_file())

    def test_a_first_pull_installs_the_agent_despite_another_devices_folder(
        self,
    ) -> None:
        with unittest.mock.patch("dp_agent.install") as install:
            reply = self.answer("--mode", "pull-now")[1]
        self.assertEqual(reply["pull"], "started", reply)
        install.assert_called_once()


if __name__ == "__main__":
    unittest.main()

"""Tests for cw_devices: where added devices' crash logs live, and which folders count."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import cw_devices  # noqa: E402 - import follows the sys.path bootstrap above


class _HomeCase(unittest.TestCase):
    """A temporary home, and where the shared folder sits in it."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.root = cw_devices.devices_root(self.home)


@unittest.skipUnless(os.name == "posix", "Windows has no POSIX modes to set")
class PrivateFolderTest(_HomeCase):
    """The shared folder is made, and kept, private."""

    def test_ensure_root_makes_a_private_folder_once(self) -> None:
        self.assertEqual(cw_devices.ensure_root(self.home), self.root)
        self.assertEqual(cw_devices.ensure_root(self.home), self.root)
        self.assertEqual(self.root.stat().st_mode & 0o777, 0o700)

    def test_ensure_root_tightens_a_looser_folder(self) -> None:
        self.root.mkdir(parents=True)
        self.root.chmod(0o755)
        self.assertEqual(cw_devices.ensure_root(self.home), self.root)
        self.assertEqual(self.root.stat().st_mode & 0o777, 0o700)

    def test_ensure_root_leaves_a_private_folder_alone(self) -> None:
        cw_devices.ensure_root(self.home)
        with mock.patch.object(cw_devices.os, "fchmod") as fchmod:
            cw_devices.ensure_root(self.home)
        fchmod.assert_not_called()

    def test_a_folder_that_cannot_be_tightened_is_refused_and_closed(self) -> None:
        self.root.mkdir(parents=True)
        self.root.chmod(0o755)
        with (
            mock.patch.object(cw_devices.os, "fchmod", side_effect=PermissionError),
            mock.patch.object(cw_devices.os, "close", wraps=os.close) as close,
            self.assertRaises(OSError),
        ):
            cw_devices.ensure_root(self.home)
        close.assert_called_once()

    def test_a_link_swapped_in_after_the_check_is_not_followed(self) -> None:
        elsewhere = self.home / "elsewhere"
        elsewhere.mkdir()
        elsewhere.chmod(0o755)
        self.root.parent.mkdir(parents=True)
        self.root.symlink_to(elsewhere)
        with (
            mock.patch.object(cw_devices.Path, "is_symlink", return_value=False),
            self.assertRaises(OSError),
        ):
            cw_devices.ensure_root(self.home)
        self.assertEqual(elsewhere.stat().st_mode & 0o777, 0o755)


@unittest.skipIf(os.name == "posix", "only Windows lacks the modes")
class WindowsRefusalTest(_HomeCase):
    """Without POSIX modes the folder cannot be made private, so it is refused."""

    def test_ensure_root_refuses_rather_than_leave_the_folder_open(self) -> None:
        with self.assertRaisesRegex(OSError, "Windows has no POSIX modes"):
            cw_devices.ensure_root(self.home)


class DevicesFolderTest(_HomeCase):
    """Which folders count, and what is refused in the shared folder's place."""

    def test_the_marker_sits_in_the_shared_folder(self) -> None:
        marker = cw_devices.marker_path(self.home)
        self.assertEqual(marker, self.root / cw_devices.MARKER_NAME)

    def test_ensure_root_refuses_a_link(self) -> None:
        elsewhere = self.home / "elsewhere"
        elsewhere.mkdir()
        self.root.parent.mkdir(parents=True)
        self.root.symlink_to(elsewhere)
        with self.assertRaises(OSError):
            cw_devices.ensure_root(self.home)
        found = cw_devices.device_folders(self.home)
        self.assertEqual(found.folders, ())
        self.assertIn("is a link", found.problem or "")

    def test_ancestor_symlink_is_refused(self) -> None:
        elsewhere = self.home / "elsewhere"
        elsewhere.mkdir()
        (self.home / "Library").symlink_to(elsewhere)
        with self.assertRaises(OSError):
            cw_devices.ensure_root(self.home)
        found = cw_devices.device_folders(self.home)
        self.assertEqual(found.folders, ())
        self.assertIn("is a link", found.problem or "")

    def test_ensure_root_refuses_a_file(self) -> None:
        self.root.parent.mkdir(parents=True)
        self.root.write_bytes(b"x")
        with self.assertRaises(OSError):
            cw_devices.ensure_root(self.home)

    def test_a_missing_folder_has_no_devices_and_no_problem(self) -> None:
        self.assertEqual(
            cw_devices.device_folders(self.home), cw_devices.Found((), None)
        )

    def test_only_real_visible_folders_count_in_name_order(self) -> None:
        self.root.mkdir(parents=True)
        for name in ("b", "a", ".hidden"):
            (self.root / name).mkdir()
        (self.root / cw_devices.MARKER_NAME).write_bytes(b"x")
        (self.root / "file").write_bytes(b"x")
        (self.root / "link").symlink_to(self.root / "a")
        found = cw_devices.device_folders(self.home)
        self.assertEqual(found.folders, (self.root / "a", self.root / "b"))
        self.assertIsNone(found.problem)

    def test_folders_past_the_cap_are_counted(self) -> None:
        self.root.mkdir(parents=True)
        for name in ("a", "b", "c"):
            (self.root / name).mkdir()
        with mock.patch.object(cw_devices, "MAX_DEVICE_FOLDERS", 2):
            found = cw_devices.device_folders(self.home)
        self.assertEqual(len(found.folders), 2)
        self.assertIn("1 more device folder(s)", found.problem or "")

    def test_a_folder_that_cannot_be_listed_is_a_problem(self) -> None:
        self.root.mkdir(parents=True)
        with mock.patch.object(cw_devices.os, "scandir", side_effect=PermissionError):
            found = cw_devices.device_folders(self.home)
        self.assertEqual(found.folders, ())
        self.assertIn("PermissionError", found.problem or "")


if __name__ == "__main__":
    unittest.main()

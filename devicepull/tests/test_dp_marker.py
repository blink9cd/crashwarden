"""Tests for dp_marker: the one file whose replacement wakes crashkeep."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import dp_marker

import cw_devices


class MarkerTest(unittest.TestCase):
    """`wake` under a temporary home."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.device = cw_devices.ensure_root(self.home) / "one"

    def test_a_device_in_the_shared_folder_replaces_the_marker(self) -> None:
        marker = cw_devices.marker_path(self.home)
        self.assertIsNone(dp_marker.wake(self.home, self.device, "t1"))
        first = marker.stat().st_ino
        self.assertIsNone(dp_marker.wake(self.home, self.device, "t2"))
        self.assertEqual(marker.read_bytes(), b"t2\n")
        self.assertNotEqual(marker.stat().st_ino, first)
        self.assertEqual(marker.stat().st_mode & 0o777, 0o600)

    def test_a_device_kept_elsewhere_writes_nothing(self) -> None:
        self.assertIsNone(dp_marker.wake(self.home, self.home / "own", "t"))
        self.assertFalse(cw_devices.marker_path(self.home).exists())

    def test_a_marker_that_cannot_be_written_is_a_warning(self) -> None:
        with mock.patch.object(
            dp_marker.atomic_write, "replace_bytes", side_effect=OSError("full")
        ):
            line = dp_marker.wake(self.home, self.device, "t")
        self.assertIn("full", line or "")


if __name__ == "__main__":
    unittest.main()

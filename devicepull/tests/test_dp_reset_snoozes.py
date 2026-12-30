"""Tests for `--mode reset-snoozes`: a bad snooze file is moved aside, never deleted."""

from __future__ import annotations

import json
import os
from unittest import mock

import dp_agent  # noqa: F401 - puts the shared libraries on sys.path, so it comes first
import dp_snooze
import dp_snooze_view
from _dp_cli_case import LOADED, NOW, CliCase, answers

#: The name a file set aside at NOW gets.
ASIDE = "snoozes.json.bad-20210304T050607"


class ResetSnoozesTest(CliCase):
    """The mode through main(), and what status says before and after."""

    def setUp(self) -> None:
        super().setUp()
        self.state.mkdir(parents=True)
        self.file = self.state / dp_snooze.SNOOZE_NAME

    def reset(self) -> tuple[int, str]:
        """Run the mode; its exit code and what it printed on stdout."""
        self.out.seek(0)
        self.out.truncate()
        return self.main("--mode", "reset-snoozes"), self.out.getvalue()

    def status(self) -> str:
        """Status as JSON, as printed."""
        self.out.seek(0)
        self.out.truncate()
        with answers(LOADED):
            self.main("--mode", "status", "--format", "json")
        return self.out.getvalue()

    def test_a_malformed_file_is_moved_aside_whole(self) -> None:
        self.write_config()
        self.file.write_bytes(b"{ not json")
        self.assertIn(["snoozes", "unusable"], json.loads(self.status())["rows"])
        self.assertEqual(
            self.reset(), (0, f"snoozes: reset; the old file is kept as {ASIDE}\n")
        )
        self.assertFalse(self.file.exists())
        self.assertEqual((self.state / ASIDE).read_bytes(), b"{ not json")
        self.assertNotIn("snooze file", self.status())

    def test_a_folder_in_its_place_is_moved_aside_with_what_it_holds(self) -> None:
        self.file.mkdir()
        (self.file / "kept").write_bytes(b"x")
        self.assertEqual(self.reset()[0], 0)
        self.assertEqual((self.state / ASIDE / "kept").read_bytes(), b"x")

    def test_a_second_reset_never_writes_over_the_first(self) -> None:
        for text in (b"{one", b"{two", b"{three"):
            self.file.write_bytes(text)
            self.assertEqual(self.reset()[0], 0)
        kept = sorted(self.state.glob("snoozes.json.bad-*"))
        self.assertEqual(
            [path.read_bytes() for path in kept], [b"{one", b"{two", b"{three"]
        )

    def test_a_file_that_reads_well_is_left_alone(self) -> None:
        made = dp_snooze.snooze(self.state, "device-one", 3, NOW, last_success=None)
        before = self.file.read_bytes()
        self.assertEqual(self.reset(), (0, "snoozes: nothing to reset\n"))
        self.assertEqual(self.file.read_bytes(), before)
        self.assertIn(made.until, before.decode())

    def test_a_file_mended_before_the_lock_is_left_alone(self) -> None:
        self.file.write_bytes(b"{")
        with mock.patch.object(dp_snooze, "_usable", side_effect=[False, True]):
            self.assertEqual(self.reset(), (0, "snoozes: nothing to reset\n"))
        self.assertTrue(self.file.exists())

    def test_with_no_file_there_is_nothing_to_reset(self) -> None:
        self.assertEqual(self.reset(), (0, "snoozes: nothing to reset\n"))

    def test_a_file_that_cannot_be_moved_is_said_on_both_streams(self) -> None:
        self.file.write_bytes(b"{")
        with mock.patch.object(os, "rename", side_effect=OSError("no")):
            self.assertEqual(self.reset(), (2, "reset-snoozes: no\n"))
        self.assertIn("devicepull: no", self.err.getvalue())
        self.assertEqual(self.file.read_bytes(), b"{")

    def test_it_takes_no_id(self) -> None:
        self.assertEqual(self.main("--mode", "reset-snoozes", "--id", "device-one"), 2)
        self.assertIn("--id is for", self.err.getvalue())

    def test_each_problem_line_names_the_way_out(self) -> None:
        for line in (
            dp_snooze_view.SNOOZE_MALFORMED,
            dp_snooze_view.snooze_unreadable(OSError("no")),
        ):
            self.assertIn("reset the snoozes", line)

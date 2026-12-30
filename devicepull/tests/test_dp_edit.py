"""Tests for dp_edit: one device's table added, renamed or removed, every other line kept."""

from __future__ import annotations

import dataclasses
import os
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest import mock

import _dp_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import dp_config
import dp_edit
from dp_switch import SwitchError
from hypothesis import given
from hypothesis import strategies as st

import launchd_agent  # this and run_lock are findable only once dp_edit is imported
import run_lock

HOME = Path("/invented-home")
TWO = """# My devices.
stale_days = 7

# The living room one.
[[devices]]
id = "tv"
destination = "/invented/tv"  # kept

# The phone.
[[devices]]
id = "phone"
destination = "/invented/phone"
route = "auto"
name = "Phone"
"""
NEW = dp_config.Device("new", Path("/invented/new"), "auto", True, 'A "b" \\ c')


def parsed(text: str) -> dp_config.Config:
    return dp_config.parse_config(text, home=HOME, base=HOME)


class EditTest(unittest.TestCase):
    """The three edits, on text alone."""

    def test_add_keeps_every_existing_byte_and_reads_back(self) -> None:
        edited = dp_edit.add_device(TWO, NEW)
        self.assertTrue(edited.startswith(TWO))
        self.assertEqual(parsed(edited).devices, (*parsed(TWO).devices, NEW))

    def test_add_to_an_empty_text_and_to_one_with_no_last_line_break(self) -> None:
        self.assertEqual(parsed(dp_edit.add_device("", NEW)).devices, (NEW,))
        self.assertEqual(
            len(parsed(dp_edit.add_device(TWO.rstrip("\n"), NEW)).devices), 3
        )

    def test_add_uses_the_files_own_line_ending(self) -> None:
        edited = dp_edit.add_device(TWO.replace("\n", "\r\n"), NEW)
        self.assertEqual(edited.count("\n"), edited.count("\r\n"))

    def test_add_replaces_an_empty_list_written_out(self) -> None:
        """`devices = []` is valid, but TOML lets no `[[devices]]` table follow it."""
        for line, kept in (
            ("devices = []\n", ""),
            ("  devices=[ ]  # none yet\r\n", "# none yet\r\n"),
        ):
            with self.subTest(line):
                edited = dp_edit.add_device(f"stale_days = 3\n{line}# end\n", NEW)
                self.assertTrue(
                    edited.startswith(f"stale_days = 3\n{kept}# end\n"), edited
                )
                self.assertEqual(parsed(edited).devices, (NEW,))
                self.assertEqual(parsed(edited).stale_days, 3)

    def test_add_says_which_line_to_delete_when_it_cannot_do_it(self) -> None:
        for text in ("devices = [\n]\n", '"devices" = []\n'):
            with (
                self.subTest(text),
                self.assertRaisesRegex(SwitchError, "delete the empty `devices` list"),
            ):
                dp_edit.add_device(text, NEW)

    def test_a_list_written_inline_is_refused_by_every_edit(self) -> None:
        """No table can follow one, and its devices have no lines of their own."""
        table = '{id = "tv", destination = "/invented/tv"}'
        edits: tuple[Callable[[str], str], ...] = (
            lambda text: dp_edit.add_device(text, NEW),
            lambda text: dp_edit.rename_device(text, "tv", "Den"),
            lambda text: dp_edit.remove_device(text, "tv"),
        )
        for text in (f"devices = [{table}]", f"devices = [\n  {table},\n]  # mine\n"):
            for edit in edits:
                with (
                    self.subTest(text, edit=edits.index(edit)),
                    self.assertRaisesRegex(
                        SwitchError, r"each device as its own `\[\[devices\]\]` table"
                    ),
                ):
                    edit(text)

    def test_add_refuses_an_id_already_there(self) -> None:
        same = dp_config.Device("tv", Path("/invented/x"))
        with self.assertRaises(SwitchError):
            dp_edit.add_device(TWO, same)

    def test_remove_takes_the_devices_own_comment_and_leaves_the_next_ones(
        self,
    ) -> None:
        edited = dp_edit.remove_device(TWO, "tv")
        self.assertNotIn("living room", edited)
        self.assertIn("# The phone.\n[[devices]]", edited)
        self.assertIn("# My devices.\nstale_days = 7\n", edited)
        self.assertEqual([d.id for d in parsed(edited).devices], ["phone"])

    def test_remove_keeps_a_note_set_apart_from_the_tables(self) -> None:
        """A comment past a blank line is the user's own, not the removed device's."""
        noted = TWO.replace("# The phone.", "# Both rooms.\n\n# The phone.")
        self.assertEqual(
            dp_edit.remove_device(noted, "tv"),
            "# My devices.\nstale_days = 7\n\n" + noted[noted.index("# Both rooms.") :],
        )
        ended = TWO + "# its own note\n\n# [[devices]] to come\n"
        edited = dp_edit.remove_device(ended, "phone")
        self.assertNotIn("its own note", edited)
        self.assertTrue(edited.endswith("# kept\n\n# [[devices]] to come\n"))

    def test_remove_never_joins_a_kept_note_to_the_table_above(self) -> None:
        """With no blank line above the removed table, the one below it stays."""
        tight = TWO.replace("# kept\n\n# The phone.\n", "# kept\n") + "\n# Mine.\n"
        edited = dp_edit.remove_device(tight, "phone")
        self.assertTrue(edited.endswith("# kept\n\n# Mine.\n"))

    def test_adding_and_removing_again_and_again_adds_no_blank_lines(self) -> None:
        once = dp_edit.remove_device(dp_edit.add_device(TWO, NEW), "new")
        again = dp_edit.remove_device(dp_edit.add_device(once, NEW), "new")
        self.assertEqual(again, once)
        self.assertEqual(once, TWO + "\n")

    def test_the_last_device_can_be_removed(self) -> None:
        edited = dp_edit.remove_device(dp_edit.remove_device(TWO, "tv"), "phone")
        self.assertEqual(parsed(edited).devices, ())
        self.assertEqual(parsed(edited).stale_days, 7)

    def test_rename_sets_replaces_and_clears(self) -> None:
        named = dp_edit.rename_device(TWO, "tv", 'Den "TV"')
        self.assertEqual(parsed(named).devices[0].name, 'Den "TV"')
        self.assertIn("# kept", named)
        again = dp_edit.rename_device(TWO, "phone", "Mini")
        self.assertEqual(again, TWO.replace('name = "Phone"', 'name = "Mini"'))
        cleared = dp_edit.rename_device(TWO, "phone", None)
        self.assertIsNone(parsed(cleared).devices[1].name)
        self.assertEqual(dp_edit.rename_device(TWO, "tv", None), TWO)

    def test_refusals_name_the_reason(self) -> None:
        cases: dict[str, Callable[[], str]] = {
            "no device has id nobody": lambda: dp_edit.remove_device(TWO, "nobody"),
            "does not parse": lambda: dp_edit.rename_device(TWO, "tv", "x" * 41),
            "the config does not parse": lambda: dp_edit.add_device("[", NEW),
            "may not start with '-'": lambda: dp_edit.add_device(
                TWO, dp_config.Device("-x", Path("/invented/x"))
            ),
            "does not read back as asked": lambda: dp_edit.add_device(
                TWO, dp_config.Device("x", Path("relative"))
            ),
        }
        for words, act in cases.items():
            with self.subTest(words), self.assertRaisesRegex(SwitchError, words):
                act()

    @given(st.text(max_size=60))
    def test_fuzz_add_device(self, name: str) -> None:
        """Any name is stored exactly, or refused; it never changes another device."""
        device = dp_config.Device("new", Path("/invented/new"), "auto", True, name)
        try:
            edited = dp_edit.add_device(TWO, device)
        except SwitchError:
            return
        self.assertEqual(parsed(edited).devices, (*parsed(TWO).devices, device))

    @given(st.text(max_size=200), st.sampled_from(["tv", "phone", "nobody"]))
    def test_fuzz_remove_device(self, tail: str, device_id: str) -> None:
        """Whatever follows the tables, a removal keeps the rest or is refused."""
        text = TWO + "# " + tail
        try:
            edited = dp_edit.remove_device(text, device_id)
        except SwitchError:
            return
        kept = tuple(d for d in parsed(text).devices if d.id != device_id)
        self.assertEqual(parsed(edited).devices, kept)

    @given(
        st.lists(
            st.lists(st.sampled_from(["", "# note", "  # [[devices]]"]), max_size=4),
            min_size=4,
            max_size=4,
        ),
        st.sampled_from(["a", "b", "c"]),
        st.sampled_from(["\n", "\r\n"]),
    )
    def test_fuzz_remove_device_cuts_one_run_of_its_own_lines(
        self, between: list[list[str]], device_id: str, eol: str
    ) -> None:
        """One run of lines goes: the table, its comments, and blank lines around them."""
        lines = [*between[0]]
        for name, notes in zip("abc", between[1:]):
            table = ["[[devices]]", f'id = "{name}"', "", "# in", 'destination = "/x"']
            lines += [*table, *notes]
        text = eol.join(lines) + eol
        edited = dp_edit.remove_device(text, device_id)
        kept = edited.split(eol)[:-1]
        cut = len(lines) - len(kept)
        starts = [
            i for i in range(len(kept) + 1) if lines[:i] + lines[i + cut :] == kept
        ]
        self.assertTrue(starts, edited)
        self.assertEqual(
            [device.id for device in parsed(edited).devices],
            [name for name in "abc" if name != device_id],
        )

    @given(st.none() | st.text(max_size=60))
    def test_fuzz_rename_device(self, name: str | None) -> None:
        """Any name is stored exactly, or refused."""
        try:
            edited = dp_edit.rename_device(TWO, "phone", name)
        except SwitchError:
            return
        self.assertEqual(parsed(edited).devices[1].name, name)

    def test_set_daily_at_updates_existing_line_preserving_layout_and_comments(
        self,
    ) -> None:
        text = (
            "# Header.\n"
            '  daily_at  =  "12:40"  # noonish\n'
            "stale_days = 7\n"
            "\n"
            "[[devices]]\n"
            'id = "tv"\n'
            'destination = "/invented/tv"\n'
        )
        edited = dp_edit.set_daily_at(text, "06:30")
        self.assertEqual(edited, text.replace('"12:40"', '"06:30"'))
        self.assertEqual(parsed(edited).daily_at, {"Hour": 6, "Minute": 30})

        literal = "daily_at = '01:02'  # early\r\n" + TWO.replace("\n", "\r\n")
        edited_crlf = dp_edit.set_daily_at(literal, "23:59")
        self.assertIn('daily_at = "23:59"  # early\r\n', edited_crlf)
        self.assertEqual(edited_crlf.count("\n"), edited_crlf.count("\r\n"))

    def test_set_daily_at_inserts_before_first_device_table_and_its_comment(
        self,
    ) -> None:
        edited = dp_edit.set_daily_at(TWO, "05:15")
        expected = TWO.replace(
            "stale_days = 7\n", 'stale_days = 7\ndaily_at = "05:15"\n'
        )
        self.assertEqual(edited, expected)
        self.assertEqual(parsed(edited).daily_at, {"Hour": 5, "Minute": 15})
        self.assertEqual(parsed(edited).devices, parsed(TWO).devices)

    def test_set_daily_at_handles_table_first_empty_and_no_trailing_newline(
        self,
    ) -> None:
        cases = (
            ("", 'daily_at = "08:00"\n'),
            ("\n\n", 'daily_at = "08:00"\n\n\n'),
            ("stale_days = 7", 'stale_days = 7\ndaily_at = "08:00"\n'),
            (
                '[[devices]]\nid = "tv"\ndestination = "/invented/tv"\n',
                'daily_at = "08:00"\n\n[[devices]]\nid = "tv"\ndestination = "/invented/tv"\n',
            ),
            (
                '# Living room.\n[[devices]]\nid = "tv"\ndestination = "/invented/tv"\n',
                'daily_at = "08:00"\n\n# Living room.\n[[devices]]\nid = "tv"\ndestination = "/invented/tv"\n',
            ),
        )
        for source, expected in cases:
            with self.subTest(source=source):
                edited = dp_edit.set_daily_at(source, "08:00")
                self.assertEqual(edited, expected)
                self.assertEqual(parsed(edited).daily_at, {"Hour": 8, "Minute": 0})

    def test_set_daily_at_refuses_bad_time_bad_toml_and_quoted_key(self) -> None:
        cases: dict[str, Callable[[], str]] = {
            "24-hour clock": lambda: dp_edit.set_daily_at(TWO, "24:00"),
            "the config does not parse": lambda: dp_edit.set_daily_at("[", "08:00"),
            "the edited config does not parse": lambda: dp_edit.set_daily_at(
                '"daily_at" = "12:40"\n', "08:00"
            ),
        }
        for words, act in cases.items():
            with self.subTest(words), self.assertRaisesRegex(SwitchError, words):
                act()

    @given(
        st.lists(
            st.sampled_from(["", "# note", "stale_days = 7", 'daily_at = "12:40"']),
            max_size=4,
        ),
        st.booleans(),
        st.sampled_from(["\n", "\r\n"]),
        st.one_of(
            st.builds(
                lambda h, m: f"{h:02d}:{m:02d}",
                st.integers(0, 23),
                st.integers(0, 59),
            ),
            st.text(max_size=12),
        ),
    )
    def test_fuzz_set_daily_at(
        self, header: list[str], has_device: bool, eol: str, value: str
    ) -> None:
        """Any `daily_at` edit either parses with the exact new time or is refused."""
        lines = list(header)
        if has_device:
            lines += ["# dev", "[[devices]]", 'id = "tv"', 'destination = "/x"']
        text = eol.join(lines) + (eol if lines else "")
        try:
            edited = dp_edit.set_daily_at(text, value)
        except SwitchError:
            return
        wanted = launchd_agent.parse_daily_at(value)
        self.assertEqual(
            parsed(edited), dataclasses.replace(parsed(text), daily_at=wanted)
        )


class ApplyTest(unittest.TestCase):
    """`apply` on a real file: private, atomic, locked."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "devicepull.toml"
        self.state = self.root / "state"

    def apply(self, name: str = "Mini") -> None:
        dp_edit.apply(
            self.path,
            self.state,
            lambda text: dp_edit.rename_device(text, "phone", name),
            home=HOME,
            sleep=lambda _seconds: None,
        )

    def test_it_writes_privately_and_through_a_link(self) -> None:
        real = self.root / "real.toml"
        real.write_text(TWO, encoding="utf-8", newline="\n")
        self.path.symlink_to(real)
        self.apply()
        self.assertTrue(self.path.is_symlink())
        self.assertIn('name = "Mini"', real.read_text(encoding="utf-8"))
        self.assertEqual(real.stat().st_mode & 0o777, 0o600)

    def test_a_refused_edit_leaves_the_file_alone(self) -> None:
        self.path.write_text(TWO, encoding="utf-8", newline="\n")
        with self.assertRaises(SwitchError):
            self.apply("x" * 41)
        self.assertEqual(self.path.read_text(encoding="utf-8"), TWO)

    def test_a_name_that_cannot_be_encoded_leaves_the_file_alone(self) -> None:
        self.path.write_text(TWO, encoding="utf-8", newline="\n")
        with self.assertRaisesRegex(SwitchError, "cannot write"):
            self.apply("\ud800")
        self.assertEqual(self.path.read_text(encoding="utf-8"), TWO)

    def test_a_config_that_is_not_utf_8_is_refused(self) -> None:
        self.path.write_bytes(b"\xff")
        with self.assertRaisesRegex(SwitchError, "cannot read"):
            self.apply()

    def test_an_oversized_config_is_refused(self) -> None:
        self.path.write_text(TWO, encoding="utf-8", newline="\n")
        with (
            mock.patch.object(dp_config, "MAX_CONFIG_BYTES", 8),
            self.assertRaisesRegex(SwitchError, "cannot read"),
        ):
            self.apply()

    def test_a_symlink_loop_is_refused(self) -> None:
        with (
            mock.patch.object(
                Path, "resolve", side_effect=RuntimeError("Symlink loop")
            ),
            self.assertRaisesRegex(SwitchError, "cannot read.*Symlink loop"),
        ):
            self.apply()

    def test_a_failed_write_leaves_the_file_alone(self) -> None:
        self.path.write_text(TWO, encoding="utf-8", newline="\n")
        with (
            mock.patch.object(os, "replace", side_effect=OSError("disk full")),
            self.assertRaisesRegex(SwitchError, "^cannot write: disk full$"),
        ):
            self.apply()
        self.assertEqual(self.path.read_text(encoding="utf-8"), TWO)

    def test_a_read_back_that_fails_or_differs_is_said(self) -> None:
        self.path.write_text(TWO, encoding="utf-8", newline="\n")
        gone = mock.patch.object(
            dp_config, "load_config", side_effect=dp_config.ConfigError("vanished")
        )
        other = mock.patch.object(dp_config, "load_config", return_value=parsed(TWO))
        for patch, words in ((gone, "vanished"), (other, "it is not what was written")):
            with (
                self.subTest(words),
                patch,
                self.assertRaisesRegex(
                    SwitchError, f"^the config did not read back: {words}$"
                ),
            ):
                self.apply()

    def test_a_relative_destination_reads_back_from_the_configs_own_folder(
        self,
    ) -> None:
        text = TWO.replace("/invented/tv", "tv")
        self.path.write_text(text, encoding="utf-8", newline="\n")
        self.apply()
        self.assertIn('destination = "tv"', self.path.read_text(encoding="utf-8"))

    def test_a_state_folder_that_cannot_hold_the_lock_is_refused(self) -> None:
        self.path.write_text(TWO, encoding="utf-8", newline="\n")
        self.state.write_text("in the way", encoding="utf-8", newline="\n")
        with self.assertRaisesRegex(SwitchError, "^cannot lock the config: "):
            self.apply()
        self.assertEqual(self.path.read_text(encoding="utf-8"), TWO)

    def test_a_missing_file_is_made_privately_only_when_asked(self) -> None:
        self.path = self.root / "conf" / "devicepull.toml"

        def add(text: str) -> str:
            return dp_edit.add_device(text, NEW)

        with self.assertRaisesRegex(SwitchError, "cannot read"):
            dp_edit.apply(self.path, self.state, add, home=HOME)
        self.assertFalse(self.path.parent.exists())
        dp_edit.apply(self.path, self.state, add, home=HOME, create=True)
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.path.parent.stat().st_mode & 0o777, 0o700)
        dp_edit.apply(
            self.path,
            self.state,
            lambda text: dp_edit.rename_device(text, NEW.id, "Kept"),
            home=HOME,
            create=True,
        )
        self.assertIn('name = "Kept"', self.path.read_text(encoding="utf-8"))

    def test_a_folder_that_cannot_be_made_is_refused(self) -> None:
        self.root.joinpath("conf").write_bytes(b"in the way")
        self.path = self.root / "conf" / "devicepull.toml"
        with self.assertRaisesRegex(SwitchError, "^cannot write: "):
            dp_edit.apply(
                self.path, self.state, lambda text: text, home=HOME, create=True
            )

    def test_a_missing_file_and_a_held_lock_are_refused(self) -> None:
        with self.assertRaisesRegex(SwitchError, "cannot read"):
            self.apply()
        self.path.write_text(TWO, encoding="utf-8", newline="\n")
        held = run_lock.acquire(self.state / dp_edit.CONFIG_LOCK_NAME, private=True)
        assert held is not None
        with held, self.assertRaisesRegex(SwitchError, "try again"):
            self.apply()


if __name__ == "__main__":
    unittest.main()

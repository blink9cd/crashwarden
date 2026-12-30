"""Tests for ck_winsetup: the record, what may enter a script, and status's problems."""

from __future__ import annotations

import dataclasses
import json
import unittest
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

import _ck_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import ck_config
import ck_winsetup
from _ck_winsetup_case import (
    BEFORE,
    FOLDERS,
    SERVICES,
    SID,
    lab_key,
    parent_key,
    scripts,
    unread_key,
)
from ck_windows import DumpKey, WindowsFolders, kernel_folders, service_folders
from ck_winsetup import Before, SetupError

#: Text that would end, or act inside, a badly quoted PowerShell string.
HOSTILE = (
    "",
    "a'; calc; '.exe",
    'a"; calc; ".exe',
    "a$(calc).exe",
    "a`calc.exe",
    "a\u2019; calc; \u2018.exe",
    "a.exe\ncalc",
    "a.exe\n",
    "a.exe'; calc; '",
    "a.exe.txt",
    r"a.exe\below",
    "a.exe\0",
    r"..\a.exe",
    r"x\a.exe",
    "*.exe",
    ".exe",
    "a.EXE ",
    "a.dll",
    "\u0430.exe",
    "a" * 61 + ".exe",
)
HOSTILE_SIDS = (
    "",
    "S-1-1-0",
    "S-1-5-18",
    "S-1-5-32-545",
    "S-1-5-21",
    "S-1-5-21-1-2-3",
    "S-1-5-21-1-2-3-4-5",
    "S-1-5-21-1-2-3-4294967296",
    "S-1-5-21-1-2-3-\u0661",
    SID + "\n",
    " " + SID,
    SID + ":(F)",
    SID + "' ; calc ; '",
)


class RecordTest(unittest.TestCase):
    """Before: taken from the registry's answer, written, and read back."""

    def test_a_record_holds_the_parent_s_values_and_the_other_programs(self) -> None:
        keys = (parent_key(None, 10), DumpKey("vendor.exe", None, 3, 1))
        self.assertEqual(BEFORE, ck_winsetup.before_from_keys(keys))

    def test_no_key_at_all_is_recorded_as_none(self) -> None:
        self.assertEqual(
            Before(False, None, None, ()), ck_winsetup.before_from_keys(())
        )

    def test_a_key_crashkeep_itself_made_is_not_recorded_as_another_s(self) -> None:
        keys = (parent_key(), lab_key("lab_one.exe"))
        self.assertEqual((), ck_winsetup.before_from_keys(keys).programs)

    def test_a_value_the_undo_cannot_write_back_is_refused(self) -> None:
        for value in (2**32, -1):
            for key in (parent_key(kind=value), parent_key(count=value)):
                with self.subTest(key=key), self.assertRaises(SetupError):
                    ck_winsetup.before_from_keys((key,))

    def test_an_unread_parent_key_is_never_recorded_as_holding_nothing(self) -> None:
        with self.assertRaisesRegex(SetupError, "cannot be read: invented"):
            ck_winsetup.before_from_keys((unread_key(None),))

    def test_another_program_s_unread_key_is_recorded_as_there(self) -> None:
        keys = (parent_key(), unread_key("vendor.exe"))
        before = ck_winsetup.before_from_keys(keys)
        self.assertEqual(("vendor.exe",), before.programs)

    def test_a_malformed_record_is_refused(self) -> None:
        good = json.loads(ck_winsetup.render_before(BEFORE))
        for field, value in (
            ("version", 2),
            ("key_existed", 1),
            ("dump_type", "1"),
            ("dump_type", True),
            ("dump_count", 1.5),
            ("dump_count", 2**32),
            ("programs", "vendor.exe"),
            ("programs", [1]),
            ("version", True),
            ("key_existed", False),
            ("programs", ["x'; calc; '.exe"]),
            ("programs", ["vendor.exe\n"]),
            ("programs", ["\u212aernel.exe"]),
            ("more", 1),
        ):
            with self.subTest(field=field, value=value), self.assertRaises(SetupError):
                ck_winsetup.parse_before(json.dumps({**good, field: value}))
        for text in ("", "[]", "{}", "[" * 100_000):
            with self.subTest(text=text[:5]), self.assertRaises(SetupError):
                ck_winsetup.parse_before(text)

    # Property: any text is a record or a SetupError, never another exception.
    @given(
        st.one_of(
            st.text(max_size=60),
            st.dictionaries(
                st.sampled_from(
                    ["version", "key_existed", "dump_type", "dump_count", "programs"]
                ),
                st.one_of(st.none(), st.booleans(), st.integers(), st.lists(st.text())),
            ).map(json.dumps),
        )
    )
    def test_fuzz_parse_before(self, text: str) -> None:
        try:
            ck_winsetup.parse_before(text)
        except SetupError:
            pass

    def test_a_key_no_lab_program_could_be_named_as_is_not_recorded(self) -> None:
        names = ("Vendor.EXE", "x'; calc; '.exe", "vendor", "\u212aernel.exe")
        keys = (parent_key(), *(DumpKey(name, None, 3, 1) for name in names))
        self.assertEqual(("Vendor.EXE",), ck_winsetup.before_from_keys(keys).programs)

    # Property: a record reads back as it was written.
    @given(
        st.booleans(),
        st.none() | st.integers(0, 2**32 - 1),
        st.none() | st.integers(0, 2**32 - 1),
        st.lists(
            st.from_regex(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,59}\.exe", fullmatch=True)
        ),
    )
    def test_a_record_reads_back_as_written(
        self, existed: bool, kind: int | None, count: int | None, names: list[str]
    ) -> None:
        if existed:
            before = Before(True, kind, count, tuple(names))
        else:
            before = Before(False, None, None, ())
        text = ck_winsetup.render_before(before)
        self.assertEqual(before, ck_winsetup.parse_before(text))


class HostileInputTest(unittest.TestCase):
    """No value reaches a script unless it passes its own pattern."""

    def test_a_hostile_program_name_makes_no_script(self) -> None:
        for name in HOSTILE:
            with self.subTest(name=name):
                with self.assertRaises(SetupError):
                    scripts(lab_programs=("ok.exe", name))
                with self.assertRaises(SetupError):
                    scripts(dropped=("ok.exe", name))

    def test_a_sid_that_is_not_one_ordinary_account_s_makes_no_script(self) -> None:
        for sid in HOSTILE_SIDS:
            with self.subTest(sid=sid), self.assertRaises(SetupError):
                scripts(sid=sid)

    def test_a_windows_folder_that_is_not_a_plain_one_makes_no_script(self) -> None:
        for text in (
            "Windows",
            "C:",
            r"\\server\share\Windows",
            r"\\?\C:\Windows",
            r"C:\Win'dows",
            r"C:\$(calc)",
            r"C:\Win`dows",
            "C:\\Win\ndows",
            r"C:\Windows\..\other",
            r"C:\Windows:stream",
            "C:\\W\u00efndows",
            "C:\\Windows.",
        ):
            folders = dataclasses.replace(FOLDERS, windows=Path(text))
            with self.subTest(text=text), self.assertRaises(SetupError):
                scripts(folders=folders)

    def test_a_program_the_registry_names_never_enters_a_script(self) -> None:
        name = "x'; calc; '.exe"
        before = dataclasses.replace(BEFORE, programs=(name,))
        dropped = ck_winsetup.dropped_programs(before, (lab_key(name),), ())
        dropped += ck_winsetup.dropped_programs(BEFORE, (lab_key(name),), ())
        self.assertEqual((), dropped)
        for text in scripts(before):
            self.assertNotIn("calc", text)

    def test_a_bad_recorded_value_makes_no_undo(self) -> None:
        for value in ("1; calc", True, 2**32, -1):
            before = Before(True, value, None, ())  # type: ignore[arg-type] # hostile
            with self.subTest(value=value), self.assertRaises(SetupError):
                scripts(before)

    def test_the_name_pattern_is_the_config_s(self) -> None:
        self.assertEqual(
            ck_config._LAB_PROGRAM.pattern, ck_winsetup._LAB_PROGRAM.pattern
        )

    # Property: a quoted string is one PowerShell token holding exactly the text.
    @given(st.text(max_size=30) | st.text("a'\"$`\u2018\u2019", max_size=10))
    def test_a_quoted_string_cannot_be_ended_from_inside(self, text: str) -> None:
        try:
            quoted = ck_winsetup._quoted(text)
        except SetupError:
            self.assertFalse(text.isascii() and text.isprintable())
            return
        self.assertRegex(quoted, r"\A'(?:[^'\u2018-\u201b]|'')*'\Z")
        self.assertEqual(text, quoted[1:-1].replace("''", "'"))


class DroppedAndForeignTest(unittest.TestCase):
    """Which keys are crashkeep's own, and which are another program's."""

    def test_a_program_taken_off_the_list_is_dropped(self) -> None:
        keys = (parent_key(), lab_key("a.exe"), lab_key("b.exe"))
        self.assertEqual(
            ("b.exe",), ck_winsetup.dropped_programs(BEFORE, keys, ("A.exe",))
        )

    def test_a_key_with_any_other_value_is_never_dropped(self) -> None:
        own = lab_key("a.exe")
        for change in (
            {"folder": None},
            {"folder": r"C:\x"},
            {"count": 9},
            {"type": 1},
        ):
            key = dataclasses.replace(own, **change)
            with self.subTest(change=change):
                self.assertEqual((), ck_winsetup.dropped_programs(BEFORE, (key,), ()))

    def test_a_key_recorded_before_the_first_setup_is_never_dropped(self) -> None:
        keys = (lab_key("Vendor.exe"),)
        self.assertEqual((), ck_winsetup.dropped_programs(BEFORE, keys, ()))

    def test_a_lab_program_with_an_earlier_key_is_left_alone(self) -> None:
        names = ("VENDOR.exe", "a.exe")
        self.assertEqual(("VENDOR.exe",), ck_winsetup.left_alone(BEFORE, names))

    def test_a_recorded_key_is_someone_else_s_only_while_it_is_there(self) -> None:
        for keys, programs in (
            ((DumpKey("Vendor.exe", None, 3, 1),), ("vendor.exe",)),
            ((unread_key("vendor.exe"),), ("vendor.exe",)),
            # Gone, then made by the setup.
            ((parent_key(),), ()),
            ((lab_key("vendor.exe"),), ()),
        ):
            with self.subTest(keys=keys):
                held = ck_winsetup.without_gone_keys(BEFORE, keys)
                self.assertEqual(dataclasses.replace(BEFORE, programs=programs), held)


class ProblemsTest(unittest.TestCase):
    """setup_problems: each missing setting named once, and what to do about it."""

    def problems(
        self,
        keys: tuple[DumpKey, ...],
        *,
        lab_programs: tuple[str, ...] = (),
        folders: WindowsFolders = FOLDERS,
        unreadable: dict[Path, bool | None] | None = None,
    ) -> tuple[str, ...]:
        """The lines for `keys`, every folder readable but those named."""
        held = unreadable or {}
        return ck_winsetup.setup_problems(
            keys,
            lab_programs=lab_programs,
            folders=folders,
            readable=lambda folder: held.get(folder, True),
        )

    def test_everything_in_place_is_no_line(self) -> None:
        keys = (parent_key(), lab_key("LAB_ONE.exe"))
        self.assertEqual((), self.problems(keys, lab_programs=("lab_one.exe",)))

    def test_a_missing_parent_key_is_one_line_and_the_hint(self) -> None:
        line, hint = self.problems(())
        self.assertIn("LocalDumps key is missing", line)
        self.assertEqual(ck_winsetup.HINT, hint)

    def test_each_wrong_value_is_named(self) -> None:
        kind, count, _ = self.problems((parent_key(None, 10),))
        self.assertIn("DumpType is not set, not 1", kind)
        self.assertIn("DumpCount is 10, not 100", count)

    def test_a_lab_program_added_or_dropped_since_is_named(self) -> None:
        keys = (parent_key(), lab_key("old.exe"))
        added, dropped, _ = self.problems(keys, lab_programs=("new.exe",))
        self.assertIn("new.exe has no key", added)
        self.assertIn("old.exe still has a key", dropped)

    def test_another_program_s_key_is_named_without_the_hint(self) -> None:
        keys = (parent_key(), DumpKey("a.exe", None, None, None))
        (line,) = self.problems(keys, lab_programs=("a.exe",))
        self.assertIn("a.exe has a LocalDumps key crashkeep did not set", line)
        # Both ways out, since no run of the mode settles it.
        self.assertIn("remove a.exe from lab_programs", line)
        self.assertIn(r"or remove the LocalDumps\a.exe key", line)

    def test_the_hint_names_the_command_that_makes_the_changes(self) -> None:
        # The mode prints the undo's command as well.
        self.assertIn("run --mode windows-setup", ck_winsetup.HINT)
        self.assertIn('"to make the changes"', ck_winsetup.HINT)
        self.assertNotIn("the command it prints", ck_winsetup.HINT)

    def test_an_unread_key_is_reported_as_unread_and_never_as_missing(self) -> None:
        good = (parent_key(), lab_key("a.exe"))
        for program, others in (
            (None, good[1:]),
            ("A.exe", good[:1]),
            ("vendor.exe", good),
        ):
            key = unread_key(program)
            with self.subTest(program=program):
                lines = self.problems((*others, key), lab_programs=("a.exe",))
                self.assertEqual((key.problem,), lines)

    def test_a_folder_refused_or_missing_is_named(self) -> None:
        first, second, *_ = service_folders(FOLDERS)
        lines = self.problems((parent_key(),), unreadable={first: False, second: None})
        self.assertEqual(
            (f"{first} cannot be read by this account", f"{second} does not exist"),
            lines[:2],
        )

    def test_the_folders_asked_are_the_scripts_service_and_kernel_folders(self) -> None:
        asked: list[Path] = []

        def readable(folder: Path) -> bool:
            asked.append(folder)
            return True

        ck_winsetup.setup_problems(
            (), lab_programs=(), folders=FOLDERS, readable=readable
        )
        expected = [*service_folders(FOLDERS), *kernel_folders(FOLDERS.windows)]
        self.assertEqual(expected, asked)
        shown = [str(p).replace("/", "\\") for p in asked[: len(SERVICES)]]
        self.assertEqual(list(SERVICES), shown)


if __name__ == "__main__":
    unittest.main()

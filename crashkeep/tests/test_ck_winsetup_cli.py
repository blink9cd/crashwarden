"""Tests for `--mode windows-setup`: the files it writes, what it prints, what it refuses.

The Windows folder is invented text and the folder check is replaced, so no test looks at a
real service's folder, and no test runs a script it writes.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import ck_libs

ck_libs.install(Path(ck_libs.__file__).resolve())

import atomic_write  # noqa: E402 - found only once ck_libs.install above has run
import ck_windows  # noqa: E402 - as above
import ck_winsetup  # noqa: E402 - as above
import ck_winsetup_modes  # noqa: E402 - as above
from _ck_cli_case import CliCase  # noqa: E402 - as above
from _ck_fixtures import NEEDS_SYMLINKS, NO_SYMLINKS, write_file  # noqa: E402 - as above
from _ck_winsetup_case import FOLDERS, SID, lab_key, parent_key, unread_key  # noqa: E402 - as above
from ck_config import WindowsRules  # noqa: E402 - as above
from ck_windows import DumpKey  # noqa: E402 - as above
from ck_winsetup_modes import APPLY_NAME, BEFORE_NAME, UNDO_NAME  # noqa: E402 - as above

#: The system's own PowerShell, in the invented Windows folder.
SHELL = r"C:\Windows\System32\WindowsPowerShell\v1.0"
#: The Run box's line, in full, for the invented Windows folder.
HOST_LINE = (
    r'C:\Windows\System32\cmd.exe /d /v:off /s /c "set COR_ENABLE_PROFILING=&'
    r"set COMPlus_Version=&set COMPlus_InstallRoot=&set APPDOMAIN_MANAGER_ASM=&"
    r'"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"'
    r' -NoProfile -NonInteractive"'
)
RULES = WindowsRules((Path("none"),), Path("none"), (), ())


class SetupCase(CliCase):
    """A Windows host whose registry, folders, and account are all invented; no tests."""

    def setUp(self) -> None:
        """The shared host, as Windows, with a plain LocalDumps key and one vendor's."""
        super().setUp()
        self.archive = self.home / "archive"
        self.set_keys(parent_key(None, 10), DumpKey("vendor.exe", None, 3, 1))
        rules = dataclasses.replace(RULES, archive=self.archive)
        for module, name, answer in (
            (ck_windows, "folders_from_env", FOLDERS),
            (ck_windows, "config_rules", rules),
            (ck_winsetup_modes, "folder_readable", False),
        ):
            self.enterContext(mock.patch.object(module, name, return_value=answer))

    def set_keys(self, *keys: DumpKey) -> None:
        """Make `keys` what the registry answers from now on."""
        self.host = dataclasses.replace(
            self.host,
            platform="win32",
            dump_keys=lambda: keys,
            account_sid=lambda: SID,
            windows_folder=lambda: FOLDERS.windows,
        )

    def set_lab_programs(self, *names: str) -> None:
        """Write a config naming these lab programs."""
        text = f"lab_programs = {json.dumps(names)}\n"
        write_file(self.config.parent, self.config.name, text.encode())

    def setup(self) -> int:
        """Run the mode."""
        return self.main("--mode", "windows-setup")

    def written(self, name: str) -> str:
        """One written file's text."""
        return (self.state / name).read_text(encoding="utf-8")


class SetupModeTest(SetupCase):
    """The first and the second run."""

    def test_it_writes_the_record_and_both_scripts(self) -> None:
        self.set_lab_programs("lab_one.exe")
        self.assertEqual(0, self.setup(), self.err.getvalue())
        self.assertEqual(
            {BEFORE_NAME, APPLY_NAME, UNDO_NAME}, {p.name for p in self.state.iterdir()}
        )
        before = ck_winsetup.parse_before(self.written(BEFORE_NAME))
        self.assertEqual(ck_winsetup.Before(True, None, 10, ("vendor.exe",)), before)
        args = {"sid": SID, "lab_programs": ("lab_one.exe",), "folders": FOLDERS}
        self.assertEqual(
            ck_winsetup.render_apply(before, **args),  # type: ignore[arg-type] # a mixed dict
            self.written(APPLY_NAME),
        )
        self.assertEqual(
            ck_winsetup.render_undo(before, **args),  # type: ignore[arg-type] # as above
            self.written(UNDO_NAME),
        )

    def test_it_prints_today_the_changes_and_both_commands(self) -> None:
        self.set_lab_programs("lab_one.exe", "vendor.exe")
        self.assertEqual(0, self.setup(), self.err.getvalue())
        out = self.out.getvalue()
        for text in (
            "today: LocalDumps: DumpType not set, DumpCount 10",
            "today: lab_one.exe: no key",
            "today: vendor.exe: DumpType 1, DumpCount 3",
            "CrashDumps: refused",
            "Minidump: refused",
            "LiveKernelReports: refused",
            "change: LocalDumps: DumpType 1, DumpCount 100",
            "change: lab_one.exe: DumpType 2, DumpCount 10, in %LOCALAPPDATA%",
            "left alone: vendor.exe",
            "change: the four service folders",
            "change: the two kernel dump folders",
            "puts back LocalDumps: DumpType not set, DumpCount 10",
            "nothing is changed yet",
        ):
            with self.subTest(text=text):
                self.assertIn(text, out)
        self.assertEqual(
            [self.expected_command(APPLY_NAME), self.expected_command(UNDO_NAME)],
            [line for line in out.splitlines() if line.startswith("& {")],
        )

    def test_the_only_window_it_opens_is_a_clean_one(self) -> None:
        self.assertEqual(0, self.setup(), self.err.getvalue())
        lines = self.out.getvalue().splitlines()
        # The Run box takes about 259 characters.
        self.assertLessEqual(len(HOST_LINE), 259)
        self.assertEqual(1, lines.count(HOST_LINE))
        opened = lines.index(HOST_LINE)
        first = next(i for i, line in enumerate(lines) if line.startswith("& {"))
        self.assertLess(opened, first)
        # No other line starts a program: not a bare cmd, and not PowerShell on its own.
        others = [line for line in lines if line != HOST_LINE]
        self.assertEqual(
            [], [ln for ln in others if re.search(r"(?i)\.exe\b|\bcmd\b", ln)]
        )
        told = " ".join(lines[opened - 1 : first])
        self.assertIn("Win+R", told)
        self.assertIn("Ctrl+Shift+Enter", told)
        self.assertIn("never into an ordinary administrator PowerShell window", told)
        self.assertLess(first, lines.index("crashkeep: to undo the changes:"))

    def test_it_says_what_the_consent_prompt_should_show(self) -> None:
        self.assertEqual(0, self.setup(), self.err.getvalue())
        lines = self.out.getvalue().splitlines()
        told = " ".join(lines[lines.index(HOST_LINE) :])
        self.assertIn("Windows Command Processor", told)
        self.assertIn("verified publisher Microsoft Windows", told)
        self.assertIn("answer No to anything else", told)
        self.assertIn("its prompt starts with PS", told)

    def test_a_windows_folder_in_another_case_is_the_same_folder(self) -> None:
        self.host = dataclasses.replace(
            self.host, windows_folder=lambda: Path(r"c:\WINDOWS")
        )
        self.assertEqual(0, self.setup(), self.err.getvalue())
        # What Windows answered is what goes in, not the variable's spelling.
        self.assertIn(r"$WindowsFolder = 'c:\WINDOWS'", self.written(APPLY_NAME))
        self.assertIn("\n" r"c:\WINDOWS\System32\cmd.exe /d", self.out.getvalue())

    def expected_command(self, name: str) -> str:
        """The command for one script, its digest taken from the file just written."""
        digest = hashlib.sha256((self.state / name).read_bytes()).hexdigest()
        return ck_winsetup_modes.checked_command(self.state / name, digest, SHELL)

    def test_the_digest_is_the_rendered_text_s_and_never_the_file_s(self) -> None:
        real = atomic_write.replace_bytes

        def tampered(path: Path, data: bytes, *, mode: int | None) -> bool:
            return real(path, data + b"calc", mode=mode)

        with mock.patch.object(atomic_write, "replace_bytes", tampered):
            # Twice, so the second run finds changed scripts already there.
            for _ in range(2):
                self.assertEqual(0, self.setup(), self.err.getvalue())
        for name in (APPLY_NAME, UNDO_NAME):
            self.assertNotIn(self.expected_command(name), self.out.getvalue())
            good = (self.state / name).read_bytes().removesuffix(b"calc")
            digest = hashlib.sha256(good).hexdigest().upper()
            self.assertIn("-".join(re.findall("..", digest)), self.out.getvalue())

    def test_no_config_and_no_key_is_a_setup_without_lab_programs(self) -> None:
        self.set_keys()
        self.assertEqual(0, self.setup(), self.err.getvalue())
        self.assertIn("today: LocalDumps: no key", self.out.getvalue())
        self.assertIn("puts back LocalDumps: no key", self.out.getvalue())
        self.assertIn("$LabPrograms = @()", self.written(APPLY_NAME))

    def test_a_second_run_still_undoes_to_before_the_first(self) -> None:
        self.set_lab_programs("lab_one.exe")
        self.assertEqual(0, self.setup(), self.err.getvalue())
        record = (self.state / BEFORE_NAME).read_bytes()
        undo = self.written(UNDO_NAME)
        # What the first run's script leaves behind.
        self.set_keys(
            parent_key(), DumpKey("vendor.exe", None, 3, 1), lab_key("lab_one.exe")
        )
        self.assertEqual(0, self.setup(), self.err.getvalue())
        self.assertEqual(record, (self.state / BEFORE_NAME).read_bytes())
        self.assertEqual(undo, self.written(UNDO_NAME))
        self.assertIn("$OldDumpCount = 10\n", undo)

    def test_another_program_s_unread_key_is_reported_and_stops_nothing(self) -> None:
        self.set_lab_programs("lab_one.exe")
        key = unread_key("vendor.exe")
        self.set_keys(parent_key(None, 10), key)
        self.assertEqual(0, self.setup(), self.err.getvalue())
        self.assertIn(f"left alone: {key.problem}", self.out.getvalue())
        self.assertIn('"vendor.exe"', self.written(BEFORE_NAME))
        for name in (APPLY_NAME, UNDO_NAME):
            self.assertNotIn("vendor.exe", self.written(name))

    def test_a_changed_list_moves_the_old_program_out_and_undoes_both(self) -> None:
        self.set_lab_programs("lab_one.exe")
        self.assertEqual(0, self.setup(), self.err.getvalue())
        self.set_keys(parent_key(), lab_key("lab_one.exe"))
        self.set_lab_programs("lab_two.exe")
        self.assertEqual(0, self.setup(), self.err.getvalue())
        self.assertIn("change: lab_one.exe: its key for full", self.out.getvalue())
        self.assertIn("$DroppedPrograms = @('lab_one.exe')", self.written(APPLY_NAME))
        self.assertIn(
            "$LabPrograms = @('lab_two.exe', 'lab_one.exe')", self.written(UNDO_NAME)
        )

    def test_another_program_s_key_removed_since_is_set_and_undone(self) -> None:
        self.set_lab_programs("vendor.exe")
        self.assertEqual(0, self.setup(), self.err.getvalue())
        record = self.written(BEFORE_NAME)
        self.assertIn("$LabPrograms = @()", self.written(APPLY_NAME))
        # Removed by hand, as status advises; then as the setup script leaves it.
        for keys in ((parent_key(),), (parent_key(), lab_key("vendor.exe"))):
            self.set_keys(*keys)
            self.assertEqual(0, self.setup(), self.err.getvalue())
            for name in (APPLY_NAME, UNDO_NAME):
                with self.subTest(keys=keys, name=name):
                    self.assertIn("$LabPrograms = @('vendor.exe')", self.written(name))
        self.assertIn("change: vendor.exe: DumpType 2", self.out.getvalue())
        self.assertEqual(record, self.written(BEFORE_NAME))

    def test_the_hint_quotes_a_line_the_mode_prints(self) -> None:
        self.assertEqual(0, self.setup(), self.err.getvalue())
        (quoted,) = re.findall('"(.*?)"', ck_winsetup.HINT)
        self.assertIn(f"crashkeep: {quoted}:", self.out.getvalue().splitlines())


class StaleRecordTest(SetupCase):
    """The line about a record older than today's values, and when it is left out."""

    def lines_for(self, *keys: DumpKey) -> list[str]:
        """The lines about the record's age when the registry then holds `keys`."""
        self.set_keys(*keys)
        self.out.truncate(self.out.seek(0))
        self.assertEqual(0, self.setup(), self.err.getvalue())
        out = self.out.getvalue().splitlines()
        return [line for line in out if "predates" in line]

    def test_values_changed_since_the_record_are_named(self) -> None:
        self.assertEqual([], self.lines_for(parent_key(None, 10)))
        record = (self.state / BEFORE_NAME).read_bytes()
        vendor = DumpKey("vendor.exe", None, 3, 1)
        for keys in ((), (parent_key(2, 10),), (parent_key(None, 5), vendor)):
            with self.subTest(keys=keys):
                (line,) = self.lines_for(*keys)
                # The undo first: with the setup on, today's values are partly its own.
                steps = (
                    f"first run {self.state / UNDO_NAME}",
                    f"then delete {self.state / BEFORE_NAME}",
                    "then run --mode windows-setup again",
                )
                places = [line.index(step) for step in steps]
                self.assertEqual(sorted(places), places)
        self.assertEqual(record, (self.state / BEFORE_NAME).read_bytes())

    def test_recording_afresh_takes_today_s_values(self) -> None:
        self.lines_for(parent_key(None, 10))
        (self.state / BEFORE_NAME).unlink()
        self.assertEqual([], self.lines_for(parent_key(2, 5)))
        self.assertIn("$OldDumpCount = 5\n", self.written(UNDO_NAME))

    def test_a_setup_that_is_on_is_not_a_stale_record(self) -> None:
        self.lines_for(parent_key(None, 10))
        for keys in (
            (parent_key(None, 10),),
            (parent_key(),),
            # One of crashkeep's own keys: the setup is on, and a value changed since.
            (parent_key(1, 5), lab_key("lab_one.exe")),
        ):
            with self.subTest(keys=keys):
                self.assertEqual([], self.lines_for(*keys))


class SetupRefusalTest(SetupCase):
    """Everything that stops the mode, each before it writes a file."""

    def assert_refused(self, text: str) -> None:
        """Assert the mode exits 2, says `text`, and writes nothing new."""
        there = sorted(self.state.iterdir()) if self.state.exists() else None
        # Emptied, so an earlier case's message cannot answer for this one.
        self.err.truncate(self.err.seek(0))
        self.out.truncate(self.out.seek(0))
        self.assertEqual(2, self.setup())
        self.assertEqual("", self.out.getvalue())
        self.assertIn(text, self.err.getvalue())
        now = sorted(self.state.iterdir()) if self.state.exists() else None
        self.assertEqual(there, now)

    def test_another_system_is_refused(self) -> None:
        for platform in ("darwin", "linux"):
            self.host = dataclasses.replace(self.host, platform=platform)
            with self.subTest(platform=platform):
                self.assert_refused("only for Windows")

    def test_a_systemroot_that_is_not_the_windows_folder_is_refused(self) -> None:
        for real in (r"D:\Windows", r"C:\Windows2", r"C:\Windows\System32"):
            self.host = dataclasses.replace(
                self.host, windows_folder=lambda real=real: Path(real)
            )
            with self.subTest(real=real):
                self.assert_refused("SystemRoot")

    def test_a_line_too_long_for_the_run_box_is_refused(self) -> None:
        folders = dataclasses.replace(FOLDERS, windows=Path("C:\\" + "W" * 40))
        self.host = dataclasses.replace(
            self.host, windows_folder=lambda: folders.windows
        )
        with mock.patch.object(ck_windows, "folders_from_env", return_value=folders):
            self.assert_refused("Run box")

    def test_a_record_that_cannot_be_used_is_kept_and_refused(self) -> None:
        for data in (b"{}", b"\xff", b" " * (ck_winsetup_modes.MAX_RECORD + 1)):
            path = write_file(self.state, BEFORE_NAME, data)
            with self.subTest(data=data):
                self.assert_refused("the record of the earlier settings")
                self.assertEqual(data, path.read_bytes())

    def test_an_unread_key_it_would_change_is_refused(self) -> None:
        self.set_lab_programs("lab_one.exe")
        parent, lab = unread_key(None), unread_key("LAB_ONE.exe")
        # The first run, then one with a record and scripts already there.
        for _ in range(2):
            for keys, line in (
                ((parent,), parent.problem),
                ((parent_key(), lab), lab.problem),
            ):
                assert line is not None
                self.set_keys(*keys)
                with self.subTest(line=line, there=self.state.exists()):
                    self.assert_refused(line)
            self.set_keys(parent_key(None, 10))
            self.assertEqual(0, self.setup(), self.err.getvalue())

    def test_an_account_the_script_cannot_name_is_refused(self) -> None:
        self.host = dataclasses.replace(self.host, account_sid=lambda: "S-1-5-18")
        self.assert_refused("SID")

    def test_an_invalid_config_is_refused(self) -> None:
        self.set_lab_programs("a'.exe")
        self.assert_refused("lab_programs")

    @unittest.skipIf(NO_SYMLINKS, NEEDS_SYMLINKS)
    def test_a_dangling_symlink_config_is_refused(self) -> None:
        self.config.parent.mkdir(parents=True, exist_ok=True)
        self.config.symlink_to(self.root / "missing.toml")
        self.assert_refused("cannot read")

    def test_a_state_path_a_command_line_would_act_on_is_refused(self) -> None:
        root = self.state
        for name in ("a\nb", "a\tb", "a\x1bb"):
            self.state = root / name
            with self.subTest(name=name):
                self.assert_refused("--state")


class RealSeamsTest(unittest.TestCase):
    """The functions that ask the real host, on harmless subjects."""

    def test_a_folder_is_readable_missing_or_refused(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            self.assertIs(True, ck_winsetup_modes.folder_readable(Path(folder)))
            missing = Path(folder, "missing")
            self.assertIsNone(ck_winsetup_modes.folder_readable(missing))
        with mock.patch("os.scandir", side_effect=PermissionError):
            self.assertIs(False, ck_winsetup_modes.folder_readable(Path(folder)))

    @unittest.skipUnless(sys.platform == "win32", "an account's SID is Windows' own")
    def test_the_account_s_sid_has_a_sid_s_shape(self) -> None:
        matched = re.fullmatch(r"S-1(-[0-9]+)+", ck_winsetup_modes.account_sid())
        # Never the value itself, which would put the account's identifier in a log.
        self.assertTrue(matched is not None, "not a SID")

    @unittest.skipUnless(sys.platform == "win32", "only Windows has this folder")
    def test_the_windows_folder_is_the_one_holding_system32(self) -> None:
        folder = ck_winsetup_modes.windows_folder()
        self.assertTrue(folder.is_absolute())
        self.assertTrue((folder / "System32").is_dir())


if __name__ == "__main__":
    unittest.main()

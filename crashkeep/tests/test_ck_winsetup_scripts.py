"""Tests for the two generated scripts, as text and through PowerShell's own parser.

No test runs a script: they change permissions and the registry. The parser and the linter
read a file without executing it.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

import ck_libs

ck_libs.install(Path(ck_libs.__file__).resolve())

import bounded_run  # noqa: E402 - found only once ck_libs.install above has run
import ck_winsetup_folders  # noqa: E402 - as above
from _ck_winsetup_case import (  # noqa: E402 - as above
    ADMINISTRATORS,
    BEFORE,
    SERVICES,
    SID,
    scripts,
)
from ck_winsetup import Before  # noqa: E402 - as above

#: Asked on Windows alone: a Linux guest can start the host's and hand it no path it can read.
POWERSHELL = shutil.which("powershell.exe") if sys.platform == "win32" else None
#: The repository's linter, None in a copy of this tool that comes without it.
LINTER = next(
    (
        path
        for base in Path(__file__).resolve().parents[:5]
        if (path := base / "utilities/powershell_lint/powershell_lint.py").is_file()
    ),
    None,
)
#: The linter's answer when it cannot run at all.
LINTER_ABSENT = 2
#: Parses the file `CK_SCRIPT` names; prints each error, and each command the script calls,
#: named or not. The path goes by variable so no quoting stands between it and the parser.
PARSE = """
$tokens = $null; $errors = $null
$ast = [System.Management.Automation.Language.Parser]::ParseFile(
    $env:CK_SCRIPT, [ref] $tokens, [ref] $errors)
foreach ($e in $errors) { 'error ' + $e.Message }
$commands = $ast.FindAll(
    { $args[0] -is [System.Management.Automation.Language.CommandAst] }, $true)
foreach ($c in $commands) { 'command ' + $c.CommandElements[0].Extent.Text }
"""
#: Commands in PowerShell itself rather than in a module it would go looking for.
BUILT_IN = {"Set-StrictMode"}


def value(script: str, name: str) -> str:
    """The text `script` assigns to the variable `name`, which it must do exactly once."""
    found = re.findall(rf"(?m)^\${name} = (.*)$", script)
    assert len(found) == 1, (name, found)
    return str(found[0])


class ApplyTextTest(unittest.TestCase):
    """What the setup script holds, and in what order."""

    def setUp(self) -> None:
        """The setup script for the shared settings."""
        self.script, _ = scripts()

    def assert_in_order(self, *parts: str) -> None:
        """Assert each part follows the one before it in the script's main part."""
        main = self.script[self.script.index("# Every check comes before") :]
        places = [main.index(part) for part in parts]
        self.assertEqual(sorted(places), places)

    def test_the_variables_are_quoted_values(self) -> None:
        self.assertEqual(f"'{SID}'", value(self.script, "Account"))
        self.assertEqual(r"'C:\Windows'", value(self.script, "WindowsFolder"))
        self.assertEqual(
            r"'%LOCALAPPDATA%\CrashDumps\lab'", value(self.script, "LabFolder")
        )
        self.assertEqual(
            "@('lab_one.exe', 'lab_two.exe')", value(self.script, "LabPrograms")
        )
        self.assertEqual("@('lab_old.exe')", value(self.script, "DroppedPrograms"))
        self.assertEqual("@()", value(self.script, "LeftAlone"))
        self.assertEqual(f"'{ADMINISTRATORS}'", value(self.script, "FolderOwner"))
        folders = "; ".join(
            f"'{folder}' = @({', '.join(map(repr, writers))})"
            for folder, writers in SERVICES.items()
        )
        self.assertEqual(
            f"[ordered] @{{ {folders} }}", value(self.script, "ServiceFolders")
        )
        kernels = (
            r"'C:\Windows\Minidump' = @('S-1-5-18', 'S-1-5-32-544'); "
            r"'C:\Windows\LiveKernelReports' = @('S-1-5-18', 'S-1-5-32-544')"
        )
        self.assertEqual(
            f"[ordered] @{{ {kernels} }}", value(self.script, "KernelFolders")
        )

    def test_only_the_variables_differ_between_two_pcs(self) -> None:
        other, _ = scripts(Before(False, None, None, ()), lab_programs=(), dropped=())
        lines = zip(self.script.splitlines(), other.splitlines(), strict=True)
        changed = [line for line, again in lines if line != again]
        self.assertEqual(
            ["$LabPrograms", "$DroppedPrograms"], [ln.split(" =")[0] for ln in changed]
        )

    def test_the_design_s_values_are_set(self) -> None:
        dword = "[Microsoft.Win32.RegistryValueKind]::DWord"
        expand = "[Microsoft.Win32.RegistryValueKind]::ExpandString"
        for line in (
            f"$parent.SetValue('DumpType', 1, {dword})",
            f"$parent.SetValue('DumpCount', 100, {dword})",
            f"$key.SetValue('DumpType', 2, {dword})",
            f"$key.SetValue('DumpCount', 10, {dword})",
            f"$key.SetValue('DumpFolder', $LabFolder, {expand})",
            "[System.Security.AccessControl.FileSystemRights]::ReadAndExecute,",
        ):
            with self.subTest(line=line):
                self.assertEqual(1, self.script.count(line))

    def test_every_check_comes_before_the_first_change(self) -> None:
        self.assert_in_order(
            "Assert-Host",
            "Assert-DumpValue",
            # The folder steps can refuse, so no registry value is set before them.
            "Grant-ServiceRead -Folders $ServiceFolders",
            "Grant-ServiceRead -Folders $KernelFolders",
            "CreateSubKey",
            "SetValue",
            "Unregister-LabProgram",
            "Register-LabProgram",
            "Assert-EveryFolder",
            "'Done.",
        )

    def test_a_program_with_an_earlier_key_is_named_and_never_set(self) -> None:
        for name in ("vendor.exe", "Vendor.exe"):
            apply, undo = scripts(lab_programs=("a.exe", name), dropped=())
            with self.subTest(name=name):
                self.assertEqual("@('a.exe')", value(apply, "LabPrograms"))
                self.assertEqual(f"@('{name}')", value(apply, "LeftAlone"))
                self.assertEqual("@('a.exe')", value(undo, "LabPrograms"))

    def test_a_key_that_is_not_crashkeep_s_is_checked_before_it_is_written(
        self,
    ) -> None:
        body = self.script[self.script.index("function Register-LabProgram") :]
        self.assertLess(body.index("Test-LabKey"), body.index("CreateSubKey"))


class UndoTextTest(unittest.TestCase):
    """What the undo script holds."""

    def test_the_recorded_values_come_back(self) -> None:
        for before, existed, kind, count in (
            (BEFORE, "$true", "$null", "10"),
            (Before(False, None, None, ()), "$false", "$null", "$null"),
            (Before(True, 0, 2**31 - 1, ()), "$true", "0", "2147483647"),
            # The same 32 bits, as .NET takes them.
            (Before(True, 2**31, 2**32 - 1, ()), "$true", "-2147483648", "-1"),
        ):
            _, undo = scripts(before)
            with self.subTest(before=before):
                self.assertEqual(existed, value(undo, "KeyExisted"))
                self.assertEqual(kind, value(undo, "OldDumpType"))
                self.assertEqual(count, value(undo, "OldDumpCount"))

    def test_only_a_value_the_setup_wrote_is_put_back(self) -> None:
        apply, undo = scripts()
        for name in ("DumpType", "DumpCount"):
            written = value(undo, f"Set{name}")
            self.assertIn(f"$parent.SetValue('{name}', {written}, ", apply)
            self.assertIn(
                f"Restore-DumpValue -Key $parent -Name '{name}' "
                f"-Written $Set{name} -Value $Old{name}\n",
                undo,
            )
        body = undo[undo.index("function Restore-DumpValue") :]
        body = body[: body.index("\n}\n")]
        # The kind is asked too: PowerShell calls the text '1' equal to the number.
        check = "if (($held -isnot [int]) -or ($held -ne $Written)) {"
        kept = body[body.index(check) :]
        told = kept.index("another program changed it since the setup, so it is left")
        self.assertLess(told, kept.index("return"))
        self.assertLess(kept.index("return"), kept.index("$Key.DeleteValue("))
        self.assertLess(kept.index("return"), kept.index("$Key.SetValue("))
        for change in ("DeleteValue(", "SetValue("):
            self.assertNotIn(change, body[: body.index(check)])

    def test_a_key_another_program_removed_is_not_made_again(self) -> None:
        _, undo = scripts()
        self.assertNotIn("CreateSubKey", undo)
        self.assertIn("LocalDumps: another program removed it since the setup", undo)

    def test_it_undoes_every_lab_program_a_dropped_one_too(self) -> None:
        _, undo = scripts()
        self.assertEqual(
            "@('lab_one.exe', 'lab_two.exe', 'lab_old.exe')", value(undo, "LabPrograms")
        )

    def test_a_failed_folder_is_told_last(self) -> None:
        _, undo = scripts()
        main = undo[undo.rindex("\nAssert-Host\n") :]
        parts = (
            "Unregister-LabProgram",
            "Restore-DumpValue",
            "Revoke-ServiceRead -Folders $ServiceFolders",
            "Revoke-ServiceRead -Folders $KernelFolders",
        )
        places = [main.index(p) for p in (*parts, "Assert-EveryFolder", "'Done.")]
        self.assertEqual(sorted(places), places)

    def test_a_key_is_removed_only_when_it_holds_nothing_else(self) -> None:
        _, undo = scripts()
        self.assertNotIn("DeleteSubKeyTree", undo)
        deletes = re.findall(r"if \((.*)\) \{\n\s+\$Machine\.DeleteSubKey\(", undo)
        self.assertEqual(["$empty", "$empty -and (-not $KeyExisted)"], deletes)


class BothTextTest(unittest.TestCase):
    """What neither script may do, and what both check."""

    def test_they_stop_on_the_first_error(self) -> None:
        for script in scripts():
            self.assertIn("$ErrorActionPreference = 'Stop'", script)

    def test_the_module_path_is_the_system_s_before_anything_else(self) -> None:
        wanted = (
            "$env:PSModulePath = "
            r"'C:\Windows\System32\WindowsPowerShell\v1.0\Modules'"
        )
        for script in scripts():
            code = [ln for ln in script.splitlines() if ln and not ln.startswith("#")]
            self.assertEqual(wanted, code[0])

    def test_they_start_no_program(self) -> None:
        # The parser test reads every command as well, where PowerShell is there to ask.
        for script in scripts():
            self.assertNotRegex(script, r"(?i)\.exe\b(?!')|Process\]|Start-Process")

    def test_they_are_ascii_and_name_no_home_folder(self) -> None:
        for script in scripts():
            self.assertTrue(script.isascii())
            self.assertNotIn("invented", script)

    def test_no_folder_that_holds_a_file_can_be_deleted(self) -> None:
        # Without a second argument, Windows refuses to delete a folder that is not empty.
        for script in scripts():
            deletes = re.findall(r"Directory\]::Delete\(.*", script)
            self.assertEqual(1, len(set(deletes)), deletes)
            self.assertIn("Directory]::Delete($Folder)", deletes[0])

    def test_the_link_check_starts_at_the_drive_and_covers_every_part(self) -> None:
        body = ck_winsetup_folders.SHARED
        self.assertIn("$current = $Folder.Substring(0, 3)\n", body)
        self.assertIn("in $Folder.Substring(3).Split('\\')", body)

    def test_no_permission_of_anything_that_exists_is_ever_changed(self) -> None:
        for script in scripts():
            for text in ("SetAccessControl", "Set-Acl", "SetAccessRule", "icacls"):
                self.assertNotIn(text, script)
            self.assertNotIn("& ", script)

    def test_the_path_is_held_and_checked_again_before_a_folder_moves(self) -> None:
        for script, name, move in zip(
            scripts(),
            ("Grant", "Undo"),
            ("Directory]::Move(", "Revoke-FolderRead"),
            strict=True,
        ):
            body = script[script.index(f"function {name}-FolderRead") :]
            order = ("Hold -Folder", "Test-PlainFolder", move)
            held = body[body.index("Hold -Folder") :]
            places = [held.index(part) for part in order]
            self.assertEqual(sorted(places), places)

    def test_a_new_folder_s_rules_are_compared_before_the_old_one_moves(self) -> None:
        body = scripts()[0]
        made = body[body.index("function Add-ReadableFolder") :]
        made = made[: made.index("\n}\n")]
        self.assertLess(made.index("CreateDirectory"), made.index("Test-SetupFolder"))
        self.assertLess(
            made.index("Test-SetupFolder"), made.index("Assert-ServiceWrite")
        )
        grant = body[body.index("function Grant-FolderRead") :]
        self.assertLess(
            grant.index("Add-ReadableFolder"), grant.index("Directory]::Move(")
        )


@unittest.skipIf(POWERSHELL is None, "powershell.exe is part of Windows only")
class ParserTest(unittest.TestCase):
    """Windows PowerShell 5.1's own parser reads both scripts, and runs neither."""

    def parse(self, script: str) -> list[str]:
        """The parser's errors and the commands `script` calls, one line each."""
        assert POWERSHELL is not None
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, "script.ps1")
            path.write_bytes(script.encode("ascii"))
            done = bounded_run.run_bounded(
                [POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", PARSE],
                env={**os.environ, "CK_SCRIPT": str(path)},
                timeout=120,
            )
        self.assertEqual((0, ""), (done.returncode, done.stderr))
        return done.stdout.splitlines()

    def test_both_scripts_parse_and_call_nothing_from_a_module(self) -> None:
        for script in scripts():
            own = set(re.findall(r"(?m)^function (\S+)", script))
            lines = self.parse(script)
            self.assertEqual([], [ln for ln in lines if ln.startswith("error ")])
            called = {ln.removeprefix("command ") for ln in lines}
            self.assertEqual(own | BUILT_IN, called)

    def test_the_parser_reports_a_broken_script(self) -> None:
        self.assertTrue(self.parse("function {")[0].startswith("error "))


class LinterTest(unittest.TestCase):
    """PSScriptAnalyzer, through the repository's own linter, finds nothing."""

    def test_both_scripts_are_clean(self) -> None:
        if LINTER is None:
            self.skipTest("powershell_lint is not in this copy of the tool")
        with tempfile.TemporaryDirectory() as folder:
            for name, script in zip(("apply.ps1", "undo.ps1"), scripts(), strict=True):
                Path(folder, name).write_bytes(script.encode("ascii"))
            done = bounded_run.run_bounded(
                [sys.executable, str(LINTER), "--path", folder],
                timeout=300,
            )
        if done.returncode == LINTER_ABSENT:
            self.skipTest("PSScriptAnalyzer is not installed on this host")
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main()

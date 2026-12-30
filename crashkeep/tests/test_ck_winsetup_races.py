"""Tests for a folder that changes while a setup or undo step runs, and for steps that fail.

A wrapper around one of the script's own functions makes the change at a known moment, so
the functions under test stay the shipped ones. `_ck_winsetup_folder_case` says what may run.
"""

from __future__ import annotations

import os
import unittest
from pathlib import Path

from _ck_windows_case import plant_junction
from _ck_winsetup_folder_case import GRANT, REVOKE, FolderCase

UNIQUE = "0123456789abcdef" * 2
#: Notes each folder a hold is opened in, and runs `CHANGE` before the first one.
WATCH_HOLDS = """
$held = [System.Collections.Generic.List[string]]::new()
$base = [System.IO.Path]::GetDirectoryName($env:CK_ROOT)
$openHold = ${function:Open-FolderHold}
function Open-FolderHold {
    param([string] $Folder)
    $held.Add($Folder)
    if ($held.Count -eq 1) {
        CHANGE
    }
    & $openHold -Folder $Folder
}
"""
#: Puts the junction the test planted at `base/link` in the place of the folder to be held.
SWAP = """[System.IO.Directory]::Move($Folder, "$Folder-away")
        [System.IO.Directory]::Move("$base\\link", $Folder)"""
#: The folder to be held goes away, and what is handed back holds nothing.
VANISH = """[System.IO.Directory]::Move($Folder, "$Folder-away")
        return [System.IO.MemoryStream]::new()"""
SHOW_HELD = "$held | ForEach-Object { 'held ' + $_ }\n"


def watched(change: str = "") -> str:
    """The wrapper that makes `change` just before the first hold is opened."""
    return WATCH_HOLDS.replace("CHANGE", change)


class HoldTest(FolderCase):
    """What the open file prevents, and the checks on either side of opening it."""

    def setUp(self) -> None:
        """A target folder, which nothing may reach by way of a junction."""
        super().setUp()
        self.target = self.base / "target"
        self.target.mkdir()

    def assert_target_holds(self, *names: str) -> None:
        """Assert that nothing was made in, or taken from, the junction's target."""
        self.assertEqual(sorted(names), sorted(p.name for p in self.target.iterdir()))

    def test_a_held_folder_and_the_one_above_it_cannot_be_renamed(self) -> None:
        body = """
$hold = Open-FolderHold -Folder $folder
foreach ($round in 'held', 'let go') {
    foreach ($path in $folder, $env:CK_ROOT) {
        try {
            [System.IO.Directory]::Move($path, "$path-away")
            [System.IO.Directory]::Move("$path-away", $path)
            "${round}: renamed"
        }
        catch [System.IO.IOException], [System.UnauthorizedAccessException] {
            "${round}: refused"
        }
    }
    $hold.Dispose()
}
"""
        self.assertEqual(
            ["held: refused"] * 2 + ["let go: renamed"] * 2, self.run_functions(body)
        )
        self.assertEqual(["old.dmp"], [p.name for p in self.dumps.iterdir()])

    def test_a_link_still_there_after_the_hold_is_refused(self) -> None:
        plant_junction(self.base / "link", self.target)
        self.dumps = self.root / "AppData" / "CrashDumps"
        out = self.step(watched(SWAP) + GRANT, 1)
        self.assertIn("junction or a link", out)
        self.assertTrue(self.root.is_junction())
        # The next folder down was not made through it.
        self.assert_target_holds()
        os.rmdir(self.root)

    def test_the_undo_refuses_a_link_still_there_after_the_hold(self) -> None:
        kept = f"CrashDumps-kept-{UNIQUE}"
        (self.target / kept).mkdir()
        plant_junction(self.base / "link", self.target)
        out = self.step(watched(SWAP) + REVOKE, 1)
        self.assertIn("junction or a link", out)
        # Nor was anything looked for through it.
        self.assertNotIn(kept, out)
        self.assert_target_holds(kept)
        os.rmdir(self.root)

    def test_a_folder_that_goes_away_before_the_hold_is_refused_after_it(self) -> None:
        for step in (GRANT, REVOKE):
            with self.subTest(step=step):
                self.assertIn("went away", self.step(watched(VANISH) + step, 1))
                self.assertFalse(self.root.exists())
            (self.base / "Local-away").rename(self.root)

    def test_no_hold_is_opened_through_a_junction(self) -> None:
        above = self.root / "AppData"
        plant_junction(above, self.target)
        self.dumps = above / "CrashDumps"
        for step in (GRANT, REVOKE):
            with self.subTest(step=step):
                out = self.step(watched() + step + SHOW_HELD, 1)
                self.assertIn("junction or a link", out)
                self.assertNotIn("held ", out)
        os.rmdir(above)

    def test_a_junction_where_a_folder_is_about_to_be_made_is_not_held(self) -> None:
        plant_junction(self.base / "link", self.target)
        above = self.root / "AppData"
        self.dumps = above / "CrashDumps"
        change = '[System.IO.Directory]::Move("$base\\link", "$Folder\\AppData")'
        out = self.step(watched(change) + GRANT + SHOW_HELD, 1)
        self.assertIn("junction or a link", out)
        self.assertIn(f"held {self.root}", out.splitlines())
        self.assertNotIn(f"held {above}", out.splitlines())
        self.assert_target_holds()
        os.rmdir(above)


class NewFolderTest(FolderCase):
    """What the new folder is made with, and is checked for once it is there."""

    def new_folders(self) -> list[Path]:
        """Every folder left under a new one's name."""
        return list(self.root.glob("CrashDumps-new-*"))

    def plant(self, then: str = "") -> str:
        """A wrapper after which a folder already sits at the new one's name."""
        return (
            "$newSecurity = ${function:Get-NewSecurity}\n"
            "function Get-NewSecurity {\n"
            "    param([string] $Folder, [string] $Account, [string] $Owner)\n"
            "    & $newSecurity -Folder $Folder -Account $Account -Owner $Owner\n"
            "    [void][System.IO.Directory]::CreateDirectory($Folder)\n"
            f"    {then}\n"
            "}\n"
        )

    def test_a_folder_already_at_the_new_name_is_not_used(self) -> None:
        out = self.step(self.plant() + GRANT, 1)
        self.assertIn("did not get its owner and the permissions", out)
        self.assertEqual(["CrashDumps"], self.names())
        self.assertEqual(b"old", (self.dumps / "old.dmp").read_bytes())

    def test_a_new_folder_that_cannot_be_removed_is_named(self) -> None:
        fill = "[System.IO.File]::WriteAllText(\"$Folder\\theirs\", 'theirs')"
        out = self.step(self.plant(fill) + GRANT, 1)
        (new,) = self.new_folders()
        self.assertIn(f"{self.dumps}: {new} could not be removed.", out)
        self.assertTrue((new / "theirs").exists())
        self.assertEqual(b"old", (self.dumps / "old.dmp").read_bytes())

    def test_a_rule_added_to_the_plain_folder_is_not_copied(self) -> None:
        body = """
$folderSecurity = ${function:Get-FolderSecurity}
$added = [System.Collections.Generic.List[string]]::new()
function Get-FolderSecurity {
    param([string] $Folder)
    if (($Folder -match '-new-') -and ($added.Count -eq 0)) {
        $added.Add($Folder)
        $security = & $folderSecurity -Folder $Folder
        $security.AddAccessRule(@(Get-SetupRule -Account 'S-1-5-19')[0])
        [System.IO.DirectoryInfo]::new($Folder).SetAccessControl($security)
    }
    & $folderSecurity -Folder $Folder
}
"""
        out = self.step(body + GRANT + "'added ' + $added.Count\n", 0)
        self.assertIn("added 1", out)
        self.assertIn("is now in", out)

    def test_a_folder_a_service_makes_inside_can_be_read_too(self) -> None:
        self.grant()
        (self.dumps / "inside").mkdir()
        body = """
foreach ($rule in (Get-FolderSecurity -Folder "$folder\\inside").GetAccessRules(
        $true, $true, [System.Security.Principal.SecurityIdentifier])) {
    if ($rule.IdentityReference.Value -eq $reader) {
        "$($rule.FileSystemRights); $($rule.PropagationFlags)"
    }
}
"""
        self.assertEqual(
            ["ReadAndExecute, Synchronize; None"], self.run_functions(body)
        )

    def test_a_denial_in_general_terms_refuses(self) -> None:
        # Handed down for files alone, a rule keeps the general form on the folder.
        for right in ("GW", "GA"):
            self.first = (
                f'Set-Root @("(D;OIIO;{right};;;AN)", "(A;OICI;FA;;;$me)", '
                "'(A;OICI;FA;;;SY)', '(A;OICI;FA;;;BA)')\n"
            )
            with self.subTest(right=right):
                self.assertIn("denies S-1-5-7 writing", self.grant(failed=1))
                self.assertEqual(["CrashDumps"], self.names())


class WayBackTest(FolderCase):
    """What is kept under which name, and what is said when a folder cannot go back."""

    def test_a_second_kept_folder_gets_a_name_of_its_own(self) -> None:
        self.before.mkdir()
        (self.before / "older.dmp").write_bytes(b"older")
        out = self.grant()
        self.assertEqual(
            ["CrashDumps", "CrashDumps-before-crashkeep", "CrashDumps-kept-*"],
            self.names(),
        )
        (kept,) = self.root.glob("CrashDumps-kept-*")
        self.assertIn(f"is now in {kept},", out)
        self.assertEqual(b"old", (kept / "old.dmp").read_bytes())
        self.assertEqual(["older.dmp"], [p.name for p in self.before.iterdir()])
        self.assertIn(f"{kept}: still there", self.revoke())
        self.assertEqual(["older.dmp"], [p.name for p in self.dumps.iterdir()])
        self.assertEqual(b"old", (kept / "old.dmp").read_bytes())

    def test_an_old_folder_that_cannot_go_back_is_named(self) -> None:
        # Nothing is made, so the second move fails; then another folder takes the place.
        body = """
function Add-ReadableFolder { }
$clearEmpty = ${function:Clear-EmptyFolder}
function Clear-EmptyFolder {
    param([string] $Folder)
    [void][System.IO.Directory]::CreateDirectory($env:CK_DUMPS)
    & $clearEmpty -Folder $Folder
}
"""
        out = self.step(body + GRANT, 1)
        self.assertIn(f"the one from before stays in {self.before}.", out)
        self.assertEqual(b"old", (self.before / "old.dmp").read_bytes())
        self.assertEqual([], list(self.dumps.iterdir()))

    def test_a_readable_folder_that_cannot_go_back_is_named(self) -> None:
        self.grant()
        (self.dumps / "new.dmp").write_bytes(b"new")
        # Between the failed move and the one back, no function is called to wrap. So the
        # debugger acts there, when the reason is noted, and puts a folder in the way.
        body = """
[void](Set-PSBreakpoint -Variable why -Mode Write -Action {
    [void][System.IO.Directory]::CreateDirectory($env:CK_DUMPS)
})
"""
        with (self.before / "old.dmp").open("rb"):
            out = self.step(body + REVOKE, 1)
        self.assertIn("the setup's could not be put back either.", out)
        (aside,) = self.root.glob("CrashDumps-from-crashkeep-*")
        self.assertIn(f"{aside}: still there", out)
        self.assertEqual(b"new", (aside / "new.dmp").read_bytes())
        self.assertEqual(b"old", (self.before / "old.dmp").read_bytes())


if __name__ == "__main__":
    unittest.main()

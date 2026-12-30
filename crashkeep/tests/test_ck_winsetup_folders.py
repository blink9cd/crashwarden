"""Tests that run the setup scripts' folder functions, on folders of the test's own.

`_ck_winsetup_folder_case` says what may run here. A change made while a step runs is in
`test_ck_winsetup_races`.
"""

from __future__ import annotations

import os
import re
import shutil
import unittest

import ck_winsetup_folders
import ck_winsetup_undo
from _ck_windows_case import plant_junction
from _ck_winsetup_case import SID, scripts
from _ck_winsetup_folder_case import (
    FORBIDDEN,
    FUNCTIONS,
    GRANT,
    ORDINARY,
    PREAMBLE,
    REVOKE,
    FolderCase,
)


class GrantTest(FolderCase):
    """The new folder is made, checked, and swapped in, or nothing changes."""

    def assert_untouched(self) -> None:
        """Assert the old folder is in its place, and nothing was left beside it."""
        self.assertEqual(["CrashDumps"], self.names())
        self.assertEqual(b"old", (self.dumps / "old.dmp").read_bytes())

    def test_the_new_folder_is_readable_and_the_old_one_is_kept(self) -> None:
        out = self.grant()
        self.assertIn("is now in", out)
        self.assertEqual(["CrashDumps", "CrashDumps-before-crashkeep"], self.names())
        self.assertEqual([], list(self.dumps.iterdir()))
        self.assertEqual(b"old", (self.before / "old.dmp").read_bytes())
        # A dump made there from now on is one the account may read, and never change.
        (self.dumps / "new.dmp").write_bytes(b"new")
        body = """
foreach ($path in @("$folder\\new.dmp", "$folder-before-crashkeep\\old.dmp")) {
    foreach ($rule in [System.IO.FileInfo]::new($path).GetAccessControl().GetAccessRules(
            $true, $true, [System.Security.Principal.SecurityIdentifier])) {
        if ($rule.IdentityReference.Value -eq $reader) { $rule.FileSystemRights }
    }
}
(Get-FolderSecurity -Folder $folder).GetOwner(
    [System.Security.Principal.SecurityIdentifier]).Value -eq $me
"""
        self.assertEqual(
            ["ReadAndExecute, Synchronize", "True"], self.run_functions(body)
        )

    def test_a_rule_handed_down_to_the_account_is_not_taken_over(self) -> None:
        self.first = ORDINARY.replace("@(", '@("(A;OICI;FA;;;$reader)", ')
        body = """
foreach ($rule in (Get-FolderSecurity -Folder $folder).GetAccessRules(
        $true, $true, [System.Security.Principal.SecurityIdentifier])) {
    if ($rule.IdentityReference.Value -eq $reader) { [string] $rule.FileSystemRights }
}
"""
        rights = self.run_functions(GRANT + body)[-2:]
        self.assertEqual(
            ["ReadAndExecute, Synchronize", "ReadAttributes, Synchronize"],
            sorted(rights),
        )

    def test_a_missing_folder_and_those_above_it_are_made(self) -> None:
        self.dumps = self.root / "AppData" / "Local" / "CrashDumps"
        self.grant()
        self.assertEqual(["CrashDumps"], [p.name for p in self.dumps.parent.iterdir()])
        self.assertIn("made already", self.grant())

    def test_a_second_run_changes_nothing(self) -> None:
        self.grant()
        (self.dumps / "new.dmp").write_bytes(b"new")
        there = self.names()
        self.assertIn("made already", self.grant())
        self.assertEqual(there, self.names())
        self.assertTrue((self.dumps / "new.dmp").exists())

    def test_a_missing_write_rule_refuses(self) -> None:
        body = "$folders[$folder] = @('S-1-5-18', 'S-1-5-19')\n"
        out = self.step(body + GRANT, 1)
        self.assertIn("S-1-5-19", out)
        self.assert_untouched()

    def test_a_write_rule_from_creator_owner_alone_does_not_count(self) -> None:
        self.first = (
            'Set-Root @("(A;;FA;;;$me)", "(A;OICIIO;FA;;;CO)", "(A;OICI;FA;;;SY)")\n'
        )
        body = "$folders[$folder] = @('S-1-5-18', $me)\n"
        self.step(body + GRANT, 1)
        self.assert_untouched()

    def test_a_writer_that_may_only_read_the_files_does_not_count(self) -> None:
        self.first = (
            'Set-Root @("(A;OICI;FA;;;$me)", "(A;CINPIO;FA;;;SY)", '
            '"(A;OICIIO;FR;;;SY)")\n'
        )
        self.step("$folders[$folder] = @('S-1-5-18', $me)\n" + GRANT, 1)
        self.assert_untouched()

    def test_generic_rights_split_over_two_rules_count(self) -> None:
        # How the Windows folder itself writes full control.
        self.first = (
            'Set-Root @("(A;OICI;FA;;;$me)", "(A;;FA;;;SY)", "(A;OICIIO;GA;;;SY)")\n'
        )
        self.step("$folders[$folder] = @('S-1-5-18', $me)\n" + GRANT, 0)
        self.assertTrue(self.before.is_dir())

    def test_a_rule_that_denies_writing_refuses(self) -> None:
        self.first = (
            'Set-Root @("(D;OICI;FW;;;AN)", "(A;OICI;FA;;;$me)", '
            "'(A;OICI;FA;;;SY)', '(A;OICI;FA;;;BA)')\n"
        )
        self.assertIn("denies", self.grant(failed=1))
        self.assert_untouched()

    def test_a_junction_at_the_folder_or_the_kept_name_is_left_alone(self) -> None:
        for link in (self.before, self.dumps):
            target = self.base / f"target of {link.name}"
            target.mkdir()
            (target / "theirs").write_bytes(b"theirs")
            if link == self.dumps:
                shutil.rmtree(self.dumps)
            plant_junction(link, target)
            with self.subTest(link=link.name):
                there = self.names()
                self.assertIn("junction or a link", self.grant(failed=1))
                self.assertEqual(there, self.names())
                self.assertTrue(link.is_junction())
                self.assertEqual(["theirs"], [p.name for p in target.iterdir()])
            os.rmdir(link)

    def test_a_junction_above_the_folder_is_refused(self) -> None:
        plant_junction(self.root / "AppData", self.base / "Local")
        self.dumps = self.root / "AppData" / "CrashDumps"
        self.assertIn("junction or a link", self.grant(failed=1))

    def test_an_open_file_in_the_old_folder_leaves_nothing_behind(self) -> None:
        with (self.dumps / "old.dmp").open("rb"):
            self.assertIn("NOT DONE", self.grant(failed=1))
        self.assert_untouched()

    def test_a_failed_second_move_puts_the_old_folder_back(self) -> None:
        # A stand-in that makes nothing, so there is nothing to move into place.
        body = "function Add-ReadableFolder { }\n"
        self.assertIn("is back", self.step(body + GRANT, 1))
        self.assert_untouched()

    def test_a_folder_the_owner_shared_by_hand_is_left_as_it_is(self) -> None:
        self.share_by_hand()
        self.assertIn("did not make", self.grant())
        self.assert_untouched()
        self.assertIn("did not make", self.revoke())
        self.assert_untouched()

    def test_a_folder_with_permissions_of_its_own_is_refused(self) -> None:
        # A service may write there by a rule that a new folder would not get.
        set_it = "[System.IO.DirectoryInfo]::new($folder).SetAccessControl($security)\n"
        rule = (
            "$security = Get-FolderSecurity -Folder $folder\n"
            "$security.AddAccessRule(@(Get-SetupRule -Account 'S-1-5-19')[0])\n"
        )
        # No rule at all, and none taken from above.
        alone = (
            "$security = [System.Security.AccessControl.DirectorySecurity]::new()\n"
            "$security.SetAccessRuleProtection($true, $false)\n"
        )
        # So that the test can look inside again.
        restore = "$security.SetAccessRuleProtection($false, $false)\n" + set_it
        for body, named in (
            (rule, "Allow ReadAndExecute, Synchronize to S-1-5-19"),
            (alone, "folder above"),
        ):
            with self.subTest(named=named):
                there = body + set_it + GRANT + (restore if body == alone else "")
                out = self.step(there, 1)
                self.assertIn("NOT DONE", out)
                self.assertIn("permissions of its own", out)
                self.assertIn(named, out)
                self.assert_untouched()
                self.first = ORDINARY
                self.run_functions(
                    "$security = Get-FolderSecurity -Folder $folder\n"
                    "$security.PurgeAccessRules("
                    "[System.Security.Principal.SecurityIdentifier]::new('S-1-5-19'))\n"
                    + set_it
                )

    def share_by_hand(self) -> None:
        """Give the old folder the read rule the setup gives, as an owner could."""
        self.run_functions(
            "$security = Get-FolderSecurity -Folder $folder\n"
            "$security.AddAccessRule(@(Get-SetupRule -Account $reader)[0])\n"
            "[System.IO.DirectoryInfo]::new($folder).SetAccessControl($security)\n"
        )

    def test_one_folder_that_refuses_does_not_stop_the_next(self) -> None:
        other = self.root / "Other"
        plant_junction(self.base / "Bad" / "CrashDumps", other.parent)
        body = (
            "$bad = [System.IO.Path]::GetDirectoryName($env:CK_ROOT) + '\\Bad\\CrashDumps'\n"
            "$folders = [ordered] @{ $bad = $writers; $folder = $writers }\n"
        )
        out = self.step(body + GRANT, 1)
        self.assertIn("NOT DONE", out)
        self.assertTrue(self.before.is_dir())
        # The undo goes on past it in the same way.
        self.step(body + REVOKE, 1)
        self.assertEqual(["CrashDumps"], self.names())


#: The capability of Windows' isolated desktop apps, and its rule as read from a real
#: LocalService folder: for the folder alone, and not handed down.
ISOLATED = (
    "S-1-15-3-65536-599108337-2355189375-1353122160-3480128286-3345335107-485756383"
    "-4087318168-230526575"
)
PASS_THROUGH = f"(A;;0x100020;;;{ISOLATED})"
#: Full control for each account that writes dumps, handed down, as read from that folder.
SEALED = "(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FA;;;$me)"


class KnownRuleTest(FolderCase):
    """Rules Windows itself gives a service's folder are copied; any other still refuses."""

    def own_rules(self, sddl: str) -> str:
        """The lines that give the old folder the rules in `sddl`."""
        return (
            "$security = [System.Security.AccessControl.DirectorySecurity]::new()\n"
            f"$security.SetSecurityDescriptorSddlForm(\"{sddl}\", 'Access')\n"
            "[System.IO.DirectoryInfo]::new($folder).SetAccessControl($security)\n"
        )

    def shown(self, path: str) -> list[str]:
        """Whether a folder is sealed, then each of its rules as text, sorted."""
        sealed, *rules = self.run_functions(
            f'$security = Get-FolderSecurity -Folder "{path}"\n'
            "$security.AreAccessRulesProtected\n"
            "Get-RuleText -Rule @($security.GetAccessRules($true, $true, "
            "[System.Security.Principal.SecurityIdentifier]))\n"
        )
        return [sealed, *sorted(rules)]

    def test_a_sealed_folder_is_replaced_by_one_with_the_same_rules(self) -> None:
        # Something the folder above hands down, which the sealed one never took.
        self.first = ORDINARY.replace("@(", "@('(A;OICI;FR;;;AN)', ")
        self.step(self.own_rules(f"D:P{SEALED}{PASS_THROUGH}") + GRANT, 0)
        old = self.shown("$folder-before-crashkeep")
        new = self.shown("$folder")
        self.assertEqual("True", old[0])
        self.assertTrue(any(ISOLATED in rule for rule in old), old)
        added = [rule for rule in new if rule not in old]
        self.assertEqual([], [rule for rule in old if rule not in new])
        self.assertEqual(2, len(added), added)
        self.assertTrue(all(SID in rule for rule in added), added)
        # It is known as the setup's own, by a second setup and by the undo.
        self.assertIn("made already", self.grant())
        self.assertIn("is back", self.revoke())
        self.assertEqual(old, self.shown("$folder"))

    def test_a_new_folder_that_did_not_get_what_was_asked_is_refused(self) -> None:
        known = self.own_rules(f"D:P{SEALED}{PASS_THROUGH}")
        real = "${function:Get-NewSecurity}"
        for name, change in (
            ("not sealed", "$Sealed = $false"),
            (
                "a rule missing",
                "$Carried = @($Carried | Where-Object { "
                "$_.IdentityReference.Value -notlike 'S-1-15-3-*' })",
            ),
        ):
            # The real function, told something other than what the step asked for.
            body = (
                f"$real = {real}\nfunction Get-NewSecurity {{\n"
                "    param([string] $Folder, [string] $Account, [string] $Owner, [bool] $Sealed,\n"
                "        $Carried)\n"
                f"    {change}\n"
                "    . $real -Folder $Folder -Account $Account -Owner $Owner -Sealed $Sealed "
                "-Carried $Carried\n}\n"
            )
            with self.subTest(name=name):
                self.first = ORDINARY
                out = self.step(known + body + GRANT, 1)
                self.assertIn("did not get", out)
                self.assertEqual(["CrashDumps"], self.names())

    def test_full_control_written_as_two_rules_is_copied(self) -> None:
        for child_rights in ("0x1f01ff", "GA"):
            with self.subTest(child_rights=child_rights):
                self.first = ORDINARY
                split = SEALED.replace(
                    "(A;OICI;FA;;;SY)", f"(A;;FA;;;SY)(A;OICIIO;{child_rights};;;SY)"
                )
                self.step(self.own_rules(f"D:P{split}{PASS_THROUGH}") + GRANT, 0)
                self.assertIn("made already", self.grant())
                self.assertIn("is back", self.revoke())

    def test_full_control_set_on_an_unsealed_folder_is_copied_and_undone(self) -> None:
        self.step(self.own_rules("D:(A;OICI;FA;;;SY)") + GRANT, 0)
        self.assertIn("made already", self.grant())
        self.assertIn("is back", self.revoke())
        self.assertTrue((self.dumps / "old.dmp").exists())

    def test_the_known_rule_is_copied_to_a_folder_that_is_not_sealed(self) -> None:
        self.first = ORDINARY
        self.step(self.own_rules(f"D:{PASS_THROUGH}") + GRANT, 0)
        new = self.shown("$folder")
        self.assertEqual("False", new[0])
        self.assertEqual(1, sum(ISOLATED in rule for rule in new), new)

    def test_anything_but_the_known_rules_refuses(self) -> None:
        other = PASS_THROUGH.replace("230526575", "230526576")
        unknown, unwritable = "does not know", "gets no rule that lets S-1-5-18"
        for name, sddl, why in (
            ("another capability", SEALED + other, unknown),
            ("more rights", SEALED + PASS_THROUGH.replace("20;;;", "21;;;"), unknown),
            ("denied", SEALED + PASS_THROUGH.replace("(A;", "(D;"), unknown),
            ("another account", SEALED + "(A;OICI;FA;;;AN)", unknown),
            ("a reading writer", SEALED.replace("FA;;;SY", "FR;;;SY"), unknown),
            ("no writer", SEALED.replace("(A;OICI;FA;;;SY)", ""), unwritable),
            ("no files", SEALED.replace("OICI;FA;;;SY", ";FA;;;SY"), unwritable),
        ):
            with self.subTest(name=name):
                self.first = ORDINARY
                out = self.step(self.own_rules(f"D:P{sddl}") + GRANT, 1)
                self.assertIn("NOT DONE", out)
                self.assertIn(why, out)
                self.assertEqual(["CrashDumps"], self.names())
                self.assertTrue((self.dumps / "old.dmp").exists())


class RevokeTest(FolderCase):
    """The old folder comes back, and nothing that holds a file is deleted."""

    def setUp(self) -> None:
        """The setup's folder step is done."""
        super().setUp()
        self.grant()

    def test_an_unused_folder_goes_and_the_old_one_is_back(self) -> None:
        self.assertIn("is back", self.revoke())
        self.assertEqual(["CrashDumps"], self.names())
        self.assertEqual(b"old", (self.dumps / "old.dmp").read_bytes())
        # Once more: what is there now is not the setup's.
        self.assertIn("did not make", self.revoke())
        self.assertEqual(b"old", (self.dumps / "old.dmp").read_bytes())

    def test_new_dumps_are_moved_aside_and_named(self) -> None:
        (self.dumps / "new.dmp").write_bytes(b"new")
        out = self.revoke()
        aside = "CrashDumps-from-crashkeep-*"
        self.assertEqual(["CrashDumps", aside], self.names())
        (kept,) = self.root.glob("CrashDumps-from-*")
        self.assertEqual(b"new", (kept / "new.dmp").read_bytes())
        self.assertIn(str(kept), out)
        self.assertEqual(b"old", (self.dumps / "old.dmp").read_bytes())

    def test_a_junction_at_the_kept_name_stops_only_that_folder(self) -> None:
        target = self.base / "target"
        self.before.rename(target)
        plant_junction(self.before, target)
        out = self.revoke(failed=1)
        self.assertIn("junction or a link, which is never followed", out)
        # What is left is named after a failure too.
        self.assertIn(f"{self.before}: a junction or a link the setup did not", out)
        # The readable folder was not moved first, and the link is as it was.
        self.assertEqual(["CrashDumps", "CrashDumps-before-crashkeep"], self.names())
        self.assertTrue(self.before.is_junction())
        self.assertEqual(["old.dmp"], [p.name for p in target.iterdir()])
        os.rmdir(self.before)

    def test_a_junction_at_the_folder_itself_is_left_alone(self) -> None:
        target = self.base / "target"
        self.dumps.rename(target)
        plant_junction(self.dumps, target)
        self.assertIn("junction or a link", self.revoke(failed=1))
        self.assertTrue(self.dumps.is_junction())
        os.rmdir(self.dumps)

    def test_a_folder_changed_since_is_not_taken_for_the_setup_s(self) -> None:
        # The mark taken off, then the mark back on beside a rule of someone else's.
        for change in (
            "[void] $security.RemoveAccessRuleSpecific($rules[1])\n",
            "$security.AddAccessRule($rules[1])\n"
            "$security.AddAccessRule(@(Get-SetupRule -Account 'S-1-5-19')[0])\n",
        ):
            self.first = (
                "$security = Get-FolderSecurity -Folder $folder\n"
                "$rules = @(Get-SetupRule -Account $reader)\n"
                f"{change}"
                "[System.IO.DirectoryInfo]::new($folder).SetAccessControl($security)\n"
            )
            with self.subTest(change=change):
                out = self.revoke()
                self.assertIn("did not make", out)
                self.assertIn(f"{self.before}: ", out)
                self.assertTrue(self.dumps.is_dir())

    def test_another_owner_is_not_the_setup(self) -> None:
        self.step(REVOKE.replace("-Owner $me", "-Owner 'S-1-5-32-544'"), 0)
        self.assertEqual(["CrashDumps", "CrashDumps-before-crashkeep"], self.names())

    def test_a_failed_way_back_puts_the_readable_folder_back(self) -> None:
        (self.dumps / "new.dmp").write_bytes(b"new")
        with (self.before / "old.dmp").open("rb"):
            self.assertIn("NOT DONE", self.revoke(failed=1))
        self.assertEqual(["CrashDumps", "CrashDumps-before-crashkeep"], self.names())
        self.assertTrue((self.dumps / "new.dmp").exists())

    def test_what_is_left_is_listed_and_only_an_empty_new_one_goes(self) -> None:
        unique = "0123456789abcdef" * 2
        full, empty, linked = (
            self.root / f"CrashDumps-new-{digit}{unique[1:]}" for digit in "abc"
        )
        kept = self.root / f"CrashDumps-kept-{unique}"
        # A service can choose a name, and the path printed is one to paste.
        mine = [
            self.root / f"CrashDumps-{name}"
            for name in (
                "of-mine",
                "before-crashkeep-mine",
                "kept-mine",
                f"kept-{unique}'; 'mine",
                f"a-kept-{unique}",
            )
        ]
        for folder in (full, empty, kept, *mine):
            folder.mkdir()
        (full / "a.dmp").write_bytes(b"a")
        target = self.base / "target"
        target.mkdir()
        plant_junction(linked, target)
        out = self.revoke()
        for path in (full, kept):
            self.assertIn(f"{path}: still there", out)
        self.assertIn(f"{empty}: removed, as it was empty", out)
        self.assertIn(f"{linked}: a junction or a link", out)
        self.assertNotIn("mine", out)
        self.assertNotIn("-a-kept-", out)
        self.assertFalse(empty.exists())
        self.assertTrue((full / "a.dmp").exists())
        self.assertTrue(
            kept.is_dir() and all(p.is_dir() for p in mine) and linked.is_junction()
        )
        os.rmdir(linked)

    def test_a_file_in_a_folder_about_to_be_removed_keeps_it(self) -> None:
        (self.dumps / "late.dmp").write_bytes(b"late")
        out = self.run_functions("Clear-EmptyFolder -Folder $folder\n")
        self.assertEqual(["False"], out)
        self.assertEqual(b"late", (self.dumps / "late.dmp").read_bytes())

    def test_a_folder_that_is_not_there_needs_nothing(self) -> None:
        self.dumps = self.root / "missing" / "CrashDumps"
        self.assertIn("not there", self.revoke())
        self.assertFalse(self.dumps.parent.exists())


class OutcomeTest(FolderCase):
    """The scripts end in an error when any folder was not done."""

    def test_only_a_failed_folder_ends_the_script_in_an_error(self) -> None:
        body = (
            "Assert-EveryFolder -Failed $failed\n'quiet'\n$failed.Add($folder)\n"
            "try { Assert-EveryFolder -Failed $failed } catch { $_.Exception.Message }\n"
        )
        quiet, error = self.run_functions(body)
        self.assertEqual("quiet", quiet)
        self.assertIn(str(self.dumps), error)


class SeparationTest(unittest.TestCase):
    """What runs here is what ships, and is definitions alone."""

    def test_the_scripts_hold_these_very_functions(self) -> None:
        apply, undo = scripts()
        for part in (ck_winsetup_folders.SHARED, ck_winsetup_folders.GRANT):
            self.assertIn(part, apply)
        for part in (ck_winsetup_folders.SHARED, ck_winsetup_undo.REVOKE):
            self.assertIn(part, undo)

    def test_nothing_outside_a_function_and_nothing_real_in_one(self) -> None:
        self.assertIsNone(FORBIDDEN.search(PREAMBLE + FUNCTIONS))
        self.assertIsNotNone(FORBIDDEN.search(scripts()[0]))
        # Each function starts and ends at the margin, so what is left is the main body.
        rest = re.sub(r"(?ms)^function \S+ \{$.*?^\}$", "", FUNCTIONS)
        loose = [ln for ln in rest.splitlines() if ln and not ln.startswith("#")]
        self.assertEqual([], loose)


if __name__ == "__main__":
    unittest.main()

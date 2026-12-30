"""What the suites that run the setup scripts' folder functions share.

Only the function definitions in `ck_winsetup_folders` and `ck_winsetup_undo` run, unelevated,
below the test's temporary folder. Neither script's main body, nor anything that reaches the registry or names
a real folder, is in the text that runs: `run_functions` checks that before each start.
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
import ck_winsetup_undo  # noqa: E402 - as above
from _ck_winsetup_case import SID  # noqa: E402 - as above

POWERSHELL = shutil.which("powershell.exe") if sys.platform == "win32" else None
FUNCTIONS = "\n".join(
    (
        ck_winsetup_folders.SHARED,
        ck_winsetup_folders.GRANT,
        ck_winsetup_undo.REVOKE,
    )
)
#: Text that only the main bodies, the registry code, or a real folder would bring in.
FORBIDDEN = re.compile(
    r"(?i)\$Machine|Registry|Assert-Host|\$ServiceFolders|\$DumpsKey|\$FolderOwner"
    r"|[a-z]:\\|SystemRoot|windir|System32|ServiceProfiles|systemprofile"
)
#: What a suite's own lines start from: the folder standing in for a service's, and the
#: account running the suite, which owns the new folders here as Administrators do for real.
PREAMBLE = """
Set-StrictMode -Version 3.0
$ErrorActionPreference = 'Stop'
$folder = $env:CK_DUMPS
$reader = $env:CK_READER
$me = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
$writers = @('S-1-5-18', 'S-1-5-32-544', $me)
$folders = [ordered] @{ $folder = $writers }
$failed = [System.Collections.Generic.List[string]]::new()
function Set-Root([string[]] $Rules) {
    $security = [System.Security.AccessControl.DirectorySecurity]::new()
    $security.SetSecurityDescriptorSddlForm('D:P' + ($Rules -join ''), 'Access')
    [System.IO.DirectoryInfo]::new($env:CK_ROOT).SetAccessControl($security)
}
"""
GRANT = (
    "Grant-ServiceRead -Folders $folders -Account $reader -Owner $me -Failed $failed\n"
)
REVOKE = (
    "Revoke-ServiceRead -Folders $folders -Account $reader -Owner $me -Failed $failed\n"
)
COUNT = "'failed ' + $failed.Count\n"
#: The rules a service's folder has for real: full control for SYSTEM, Administrators, and
#: the account itself, handed down to what is made below.
ORDINARY = "Set-Root @('(A;OICI;FA;;;SY)', '(A;OICI;FA;;;BA)', \"(A;OICI;FA;;;$me)\")\n"


@unittest.skipIf(POWERSHELL is None, "powershell.exe is part of Windows only")
class FolderCase(unittest.TestCase):
    """One stand-in for a service's folder, with an old dump in it; no tests."""

    def setUp(self) -> None:
        """A `Local` folder with ordinary rules, and a `CrashDumps` holding one dump."""
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.root = self.base / "Local"
        self.root.mkdir()
        self.dumps = self.root / "CrashDumps"
        self.before = self.root / "CrashDumps-before-crashkeep"
        #: Lines for the next start alone, so one start serves two steps.
        self.first = ORDINARY
        self.dumps.mkdir()
        (self.dumps / "old.dmp").write_bytes(b"old")

    def run_functions(self, body: str) -> list[str]:
        """What the functions print when `body` calls them; an error fails the test.

        Refused before it starts when the text could reach anything but this folder.
        """
        text = PREAMBLE + FUNCTIONS + self.first + body
        self.first = ""
        self.assertIsNone(FORBIDDEN.search(text))
        self.assertTrue(self.root.is_relative_to(Path(tempfile.gettempdir()).resolve()))
        assert POWERSHELL is not None
        script = self.base / "functions.ps1"
        script.write_bytes(text.encode("ascii"))
        done = bounded_run.run_bounded(
            [
                POWERSHELL,
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "& ([scriptblock]::Create([IO.File]::ReadAllText($env:CK_SCRIPT)))",
            ],
            env={
                **os.environ,
                "CK_SCRIPT": str(script),
                "CK_ROOT": str(self.root),
                "CK_DUMPS": str(self.dumps),
                "CK_READER": SID,
            },
            timeout=120,
        )
        self.assertEqual((0, ""), (done.returncode, done.stderr), done.stdout)
        return done.stdout.splitlines()

    def grant(self, failed: int = 0) -> str:
        """Run the setup's folder step, and return what it printed."""
        return self.step(GRANT, failed)

    def revoke(self, failed: int = 0) -> str:
        """Run the undo's folder step, and return what it printed."""
        return self.step(REVOKE, failed)

    def step(self, body: str, failed: int) -> str:
        """Run `body`, which must report `failed` folders as not done."""
        *lines, count = self.run_functions(body + COUNT)
        self.assertEqual(f"failed {failed}", count, lines)
        return "\n".join(lines)

    def names(self) -> list[str]:
        """The names in `Local`, sorted; a unique part is shown as `*`."""
        return sorted(
            re.sub(r"[0-9a-f]{32}", "*", path.name) for path in self.root.iterdir()
        )

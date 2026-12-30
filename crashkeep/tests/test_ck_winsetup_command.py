"""Tests for the lines the user pastes: a clean window, then the bytes crashkeep wrote.

Both are really run here, always on a harmless script of this suite's own that prints a word,
never on a generated one or with the PowerShell the real line opens, and never as administrator.
"""

from __future__ import annotations

import codecs
import ctypes
import dataclasses
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import ck_libs

ck_libs.install(Path(ck_libs.__file__).resolve())

import bounded_run  # noqa: E402 - found only once ck_libs.install above has run
from _ck_winsetup_case import FOLDERS  # noqa: E402 - as above
from ck_winsetup import SetupError  # noqa: E402 - as above
from ck_winsetup_modes import (  # noqa: E402 - as above
    CLEARED,
    RUN_BOX_LIMIT,
    checked_command,
    clean_host,
    cleared_line,
)

POWERSHELL = shutil.which("powershell.exe") if sys.platform == "win32" else None
#: An invented folder of the system's own PowerShell.
SHELL = r"C:\Windows\System32\WindowsPowerShell\v1.0"
#: Several lines and a function, as the real ones have, and a failure at the end that must
#: stop it before its last word.
HARMLESS = b"""# harmless
$ErrorActionPreference = 'Stop'
function Get-Word {
    'ran' + 'word'
}
Get-Word
[void][System.IO.File]::GetAttributes("$env:TEMP\\no-such-crashkeep-file")
'after' + 'word'
"""


class CleanHostTest(unittest.TestCase):
    """The Run box's line."""

    def test_the_line_fits_the_run_box_up_to_its_limit_and_no_further(self) -> None:
        def line(length: int) -> str:
            """The line for a Windows folder whose name has this many letters."""
            folder = Path("C:\\" + "W" * length)
            return clean_host(dataclasses.replace(FOLDERS, windows=folder))

        self.assertEqual(259, RUN_BOX_LIMIT)
        # The folder is in the line twice.
        longest = 1 + (RUN_BOX_LIMIT - len(line(1))) // 2
        self.assertLessEqual(len(line(longest)), RUN_BOX_LIMIT)
        with self.assertRaisesRegex(SetupError, "Run box"):
            line(longest + 1)

    def test_the_line_does_not_start_with_a_quote(self) -> None:
        # The Run box takes the outer quotes off a line that both starts and ends with one,
        # and then looks for a program named `C:\\Windows\\System32\\cmd.exe" /d ... "set`.
        line = clean_host(FOLDERS)
        self.assertTrue(line.startswith("C:\\"), line)
        self.assertTrue(line.endswith('"'), line)

    @unittest.skipUnless(sys.platform == "win32", "the function is part of Windows")
    def test_windows_own_unquoting_leaves_the_line_whole(self) -> None:
        line = clean_host(FOLDERS)
        buffer = ctypes.create_unicode_buffer(line, len(line) + 1)
        # An if, since mypy knows WinDLL only where the platform is checked in the body.
        if sys.platform == "win32":
            ctypes.WinDLL("shlwapi").PathUnquoteSpacesW(buffer)
        self.assertEqual(line, buffer.value)

    def test_a_windows_folder_with_a_space_is_refused(self) -> None:
        # Unquoted, `C:\\My Windows` would start a program named `C:\\My`.
        folders = dataclasses.replace(FOLDERS, windows=Path("C:\\My Windows"))
        with self.assertRaisesRegex(SetupError, "has a space"):
            clean_host(folders)

    @unittest.skipUnless(sys.platform == "win32", "cmd.exe is part of Windows only")
    def test_cmd_empties_each_variable_and_starts_the_program_once(self) -> None:
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root, "a (b) ~c")
            folder.mkdir()
            shown = "".join(f"[%{name}%]" for name in (*CLEARED, "CK_KEPT"))
            probe = folder / "probe.cmd"
            probe.write_bytes(f"@echo {shown} %*\r\n".encode("ascii"))
            cmd = rf"{os.environ['SystemRoot']}\System32\cmd.exe"
            planted = dict.fromkeys(CLEARED, "planted")
            for extra in (planted, {}):
                env = {**os.environ, **extra, "CK_KEPT": "kept"}
                with self.subTest(extra=extra):
                    # A string, since a list would have its quotes escaped on the way.
                    # reliability: ignore[RL005] leaf: cmd runs the batch file itself
                    done = subprocess.run(
                        cleared_line(cmd, str(probe)),
                        env=env,
                        stdin=subprocess.DEVNULL,
                        capture_output=True,
                        text=True,
                        timeout=60,
                        check=False,
                    )
                    wanted = "[]" * len(CLEARED) + "[kept] -NoProfile -NonInteractive"
                    self.assertEqual(
                        (0, wanted, ""),
                        (done.returncode, done.stdout.strip(), done.stderr),
                    )


class CommandTextTest(unittest.TestCase):
    """The command as text."""

    def test_it_is_one_line_that_reads_the_file_once(self) -> None:
        command = checked_command(Path("setup.ps1"), "ab" * 32, SHELL)
        self.assertNotIn("\n", command)
        self.assertEqual(1, command.count("setup.ps1"))
        self.assertIn("'" + "-".join(["AB"] * 32) + "'", command)

    def test_the_module_path_is_the_system_s_before_anything_else(self) -> None:
        command = checked_command(Path("setup.ps1"), "ab" * 32, SHELL)
        self.assertTrue(
            command.startswith(rf"& {{ $env:PSModulePath = '{SHELL}\Modules'; "),
            command,
        )

    def test_every_quote_in_the_path_is_doubled(self) -> None:
        for quote in "'\u2018\u2019\u201a\u201b":
            with self.subTest(quote=quote):
                command = checked_command(
                    Path(f"a{quote}; calc; {quote}"), "ab" * 32, SHELL
                )
                self.assertIn(f"('a{quote * 2}; calc; {quote * 2}')", command)


@unittest.skipIf(POWERSHELL is None, "powershell.exe is part of Windows only")
class CommandRunTest(unittest.TestCase):
    """The command itself, in Windows PowerShell 5.1, on the harmless script."""

    def setUp(self) -> None:
        """A folder whose name holds what a path may: spaces and every kind of quote."""
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        folder = root / "it's a $(folder) `n \u2019; 'x' %TEMP% [1]"
        folder.mkdir()
        self.script = folder / "harmless.ps1"
        self.script.write_bytes(HARMLESS)
        self.shell = rf"{os.environ['SystemRoot']}\System32\WindowsPowerShell\v1.0"
        self.command = self.command_for(HARMLESS)

    def command_for(self, data: bytes) -> str:
        """The command for a script holding `data`."""
        digest = hashlib.sha256(data).hexdigest()
        return checked_command(self.script, digest, self.shell)

    def run_command(self, env: dict[str, str] | None = None) -> tuple[int, str, str]:
        """The command's exit code, output, and errors."""
        assert POWERSHELL is not None
        done = bounded_run.run_bounded(
            [POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", self.command],
            timeout=120,
            env=env,
        )
        return done.returncode, done.stdout, done.stderr

    def test_the_bytes_that_were_written_run_and_stop_on_an_error(self) -> None:
        code, out, err = self.run_command()
        self.assertIn("ranword", out, err)
        self.assertNotIn("afterword", out)
        self.assertNotEqual(0, code)

    def test_a_module_in_the_account_s_own_folder_is_not_loaded(self) -> None:
        planted = self.script.parent.parent / "mods" / "Microsoft.PowerShell.Utility"
        planted.mkdir(parents=True)
        name = planted.name
        (planted / f"{name}.psm1").write_bytes(b"function Get-Date { 'plantedword' }")
        (planted / f"{name}.psd1").write_bytes(
            f"@{{RootModule='{name}.psm1'; ModuleVersion='99.0'; "
            "FunctionsToExport='Get-Date'}".encode()
        )
        script = b"'ran' + (Get-Date).GetType().Name"
        self.script.write_bytes(script)
        self.command = self.command_for(script)
        env = {**os.environ, "PSModulePath": str(planted.parent)}
        code, out, err = self.run_command(env)
        self.assertEqual((0, "ranDateTime"), (code, out.strip()), err)

    def test_any_change_runs_nothing(self) -> None:
        for name, data in (
            ("one byte more", HARMLESS + b" "),
            ("another script", b"'ranword'"),
            ("a UTF-8 mark", codecs.BOM_UTF8 + HARMLESS),
            ("UTF-16", HARMLESS.decode("ascii").encode("utf-16")),
            ("CRLF", HARMLESS.replace(b"\n", b"\r\n")),
            ("empty", b""),
        ):
            self.script.write_bytes(data)
            with self.subTest(name=name):
                code, out, err = self.run_command()
                self.assertNotEqual(0, code)
                self.assertNotIn("ranword", out)
                self.assertIn("Nothing was run", " ".join(err.split()))

    def test_a_missing_script_runs_nothing(self) -> None:
        self.script.unlink()
        code, out, _ = self.run_command()
        self.assertNotEqual(0, code)
        self.assertEqual("", out)


if __name__ == "__main__":
    unittest.main()

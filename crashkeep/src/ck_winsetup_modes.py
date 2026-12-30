"""crashkeep's `windows-setup` mode: write the setup script and its undo, and say how to run it.

The mode changes no Windows setting. It records the settings as they are, once, writes the two
scripts into the state folder, and prints today's values, the changes, and the command for
each script. Any program running as the user can change a file there, so a command holds its
script's digest and runs the very bytes it checked, or nothing.

Importing it puts the shared libraries on `sys.path` first, through `ck_libs`, so it imports
alone as well as from the entry point.
"""

from __future__ import annotations

import argparse
import dataclasses
import hashlib
import ntpath
import os
import re
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

import ck_libs

ck_libs.install(Path(__file__).resolve())

import atomic_write  # noqa: E402 - found only once ck_libs.install above has run
import ck_config  # noqa: E402 - as above
import ck_windows  # noqa: E402 - as above
import ck_winsetup  # noqa: E402 - as above
from ck_host import EXIT_OK, EXIT_USAGE, Handler, Host  # noqa: E402 - as above
from ck_winsetup import Before, SetupError  # noqa: E402 - as above

#: What the mode writes in the state folder: the settings before the first setup, which no
#: later run replaces, and the two scripts, which every run writes again.
BEFORE_NAME = "windows-setup.json"
APPLY_NAME = "windows-setup.ps1"
UNDO_NAME = "windows-setup-undo.ps1"
_FILE_MODE = 0o600
_DIR_MODE = 0o700
#: Far past any record this mode writes.
MAX_RECORD = 1024 * 1024
#: The longest path Windows itself allows, in characters.
_MAX_WINDOWS_PATH = 32768
#: The most characters the Run box takes, its MAX_PATH without the closing null.
RUN_BOX_LIMIT = 259
#: The variables the Run box's line empties, each of which can make the .NET Framework inside
#: PowerShell load a file its setter chose. APPDOMAIN_MANAGER_TYPE would be the next, but the
#: line would then be too long, and it does nothing without APPDOMAIN_MANAGER_ASM.
CLEARED = (
    "COR_ENABLE_PROFILING",
    "COMPlus_Version",
    "COMPlus_InstallRoot",
    "APPDOMAIN_MANAGER_ASM",
)
#: Every character PowerShell ends a single-quoted string at.
_SINGLE_QUOTE = re.compile("(['\u2018\u2019\u201a\u201b])")


def folder_readable(folder: Path) -> bool | None:
    """Whether this account can list `folder`; None when it is not there.

    It opens the listing and reads no name from it.
    """
    try:
        os.scandir(folder).close()
    except FileNotFoundError:
        return None
    except OSError:
        return False
    return True


def _lab_programs(config_path: Path, host: Host) -> tuple[str, ...]:
    """The config's lab programs; none when there is no config yet.

    :raises ck_config.ConfigError: the config is there and invalid.
    """
    if not config_path.exists() and not config_path.is_symlink():
        return ()
    rules = ck_windows.config_rules(host.platform, host.env)
    return ck_config.load_config(
        config_path, home=host.home, windows=rules
    ).lab_programs


def _recorded(path: Path) -> Before | None:
    """The record an earlier setup left at `path`, or None when there is none.

    :raises SetupError: it is there and cannot be used. It may be the only trace of the
        settings before the first setup, so it is never replaced.
    """
    try:
        data = atomic_write.read_bytes_nofollow(path, max_bytes=MAX_RECORD).data
        return ck_winsetup.parse_before(data.decode("utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise SetupError(
            f"the record of the earlier settings, {path}, cannot be used: {exc}"
        ) from exc


def _confirmed_folders(host: Host) -> ck_windows.WindowsFolders:
    """The folders the environment names, the Windows folder being Windows' own answer.

    :raises SetupError: SystemRoot names another folder. A program running as the user can
        set it, and what it names would then run as administrator.
    """
    folders = ck_windows.folders_from_env(host.env)
    real = host.windows_folder()
    if ntpath.normcase(folders.windows) != ntpath.normcase(real):
        raise SetupError(
            f"the environment variable SystemRoot names {folders.windows}, but Windows is "
            f"in {real}. Another program may have changed it, so nothing was written"
        )
    return dataclasses.replace(folders, windows=real)


def cleared_line(cmd: str, program: str) -> str:
    """The line that starts `program` from `cmd`, both full paths, without `CLEARED`.

    `/d` skips the account's own AutoRun command, `/v:off` keeps `!` an ordinary character,
    and `/s` makes cmd take off the outer quotes alone. There is no pipe and no `for /f`:
    each starts a second cmd, which would run AutoRun after all. `cmd` is not quoted, so it
    may hold no space: the Run box takes the outer quotes off a line that both starts and ends
    with one, and then finds no such program.
    """
    cleared = "".join(f"set {name}=&" for name in CLEARED)
    return f'{cmd} /d /v:off /s /c "{cleared}"{program}" -NoProfile -NonInteractive"'


def clean_host(folders: ck_windows.WindowsFolders) -> str:
    """The Run box's line for a PowerShell window kept clear of the account's own files.

    `-NoProfile` skips the profile script, and
    `-NonInteractive` skips PSReadLine, which PowerShell would otherwise look for in the
    account's module folder first, before any line could be pasted.

    :raises SetupError: the line is longer than the Run box takes, which would cut it short,
        or the Windows folder's path has a space, where the unquoted program would end.
    """
    windows = ck_winsetup.windows_path(folders)
    if " " in windows:
        raise SetupError(f"the Windows folder's path has a space: {windows}")
    line = cleared_line(
        rf"{windows}\System32\cmd.exe",
        rf"{ck_winsetup.powershell_folder(folders)}\powershell.exe",
    )
    if len(line) > RUN_BOX_LIMIT:
        raise SetupError(
            f"the line to paste is {len(line)} characters, and the Run box takes "
            f"{RUN_BOX_LIMIT}: the Windows folder's path is too long"
        )
    return line


def checked_command(script: Path, digest: str, shell: str) -> str:
    """The line that runs `script` in `clean_host`'s window if its SHA-256 is still `digest`.

    It reads the file once, and hashes and runs those same bytes, so a change made at any
    moment is either in what it refuses or too late to matter. Running from memory also asks
    nothing of the execution policy. The scripts are ASCII, so an encoding mark is a change
    like any other. The run is inside the branch the match takes, so no error can lead to it.

    :raises SetupError: the path holds a control character, which could end the line.
    """
    text = str(script)
    if ck_config.has_control_character(text):
        raise SetupError(
            "the state folder's path holds a control character: give another with --state"
        )
    path = _SINGLE_QUOTE.sub(r"\1\1", text)
    pairs = "-".join(re.findall("..", digest.upper()))
    return (
        f"& {{ $env:PSModulePath = '{shell}\\Modules'; "
        "$ErrorActionPreference = 'Stop'; "
        f"$bytes = [System.IO.File]::ReadAllBytes('{path}'); "
        "$sha = [System.Security.Cryptography.SHA256CryptoServiceProvider]::new(); "
        f"if ([System.BitConverter]::ToString($sha.ComputeHash($bytes)) -ceq '{pairs}') "
        "{ & ([scriptblock]::Create([System.Text.Encoding]::ASCII.GetString($bytes))) } "
        "else { throw 'Nothing was run: the script is not the one crashkeep wrote. "
        "Run --mode windows-setup again.' } }"
    )


def _values(kind: int | None, count: int | None) -> str:
    """A key's two values, for a person."""
    shown = ["not set" if value is None else str(value) for value in (kind, count)]
    return f"DumpType {shown[0]}, DumpCount {shown[1]}"


def _today(
    keys: Sequence[ck_windows.DumpKey],
    lab_programs: Sequence[str],
    folders: ck_windows.WindowsFolders,
) -> list[str]:
    """Today's settings, one line each."""
    held = {(key.program or "").casefold(): key for key in keys}
    parent = held.get("")
    lines = [
        f"today: LocalDumps: {_values(parent.type, parent.count) if parent else 'no key'}"
    ]
    for program in lab_programs:
        key = held.get(program.casefold())
        lines.append(
            f"today: {program}: {_values(key.type, key.count) if key else 'no key'}"
        )
    answers = {True: "readable", False: "refused", None: "not there"}
    for folder in (
        *ck_windows.service_folders(folders),
        *ck_windows.kernel_folders(folders.windows),
    ):
        lines.append(f"today: {folder}: {answers[folder_readable(folder)]}")
    return lines


def _changes(
    before: Before, lab_programs: Sequence[str], dropped: Sequence[str]
) -> list[str]:
    """What the setup script does, one line each."""
    small = _values(ck_winsetup.SMALL_DUMP, ck_winsetup.KEPT_DUMPS)
    full = _values(ck_winsetup.FULL_DUMP, ck_winsetup.KEPT_LAB_DUMPS)
    foreign = ck_winsetup.left_alone(before, lab_programs)
    return [
        f"change: LocalDumps: {small}",
        *(
            f"left alone: {program}: it had a key of its own before the first setup"
            if program in foreign
            else f"change: {program}: {full}, in {ck_winsetup.LAB_FOLDER}"
            for program in lab_programs
        ),
        *(f"change: {program}: its key for full dumps removed" for program in dropped),
        "change: the four service folders: replaced by new ones this account may read; what "
        "they hold now is kept beside each, without that access, and is not collected",
        "change: the two kernel dump folders (Minidump, LiveKernelReports): replaced by new "
        "ones this account may read; what they hold now is kept beside each, without that "
        "access, and is not collected",
    ]


def _undo_lines(
    before: Before, keys: Sequence[ck_windows.DumpKey], state: Path
) -> list[str]:
    """What the undo script puts back, and whether that may no longer be what is wanted."""
    was = (
        _values(before.dump_type, before.dump_count) if before.key_existed else "no key"
    )
    lines = [
        f"undo: {state / UNDO_NAME} puts back LocalDumps: {was}, recorded in "
        f"{BEFORE_NAME} beside it"
    ]
    if ck_winsetup.record_is_stale(before, keys):
        lines.append(
            "note: that record predates today's LocalDumps values, which differ from it and "
            "are not the setup's own. To have the undo put today's values back instead, "
            f"first run {state / UNDO_NAME} as below, in case the setup is on, then delete "
            f"{state / BEFORE_NAME}, then run --mode windows-setup again"
        )
    return lines


def _do_windows_setup(
    args: argparse.Namespace, config_path: Path, state: Path, host: Host
) -> int:
    """Write the record, once, and both scripts; print what they do and how to run them.

    Everything is read, checked, and rendered before the first file is written, and the
    record goes first, so no script is ever left without the values its undo needs.
    """
    if host.platform != "win32":
        print("crashkeep: --mode windows-setup is only for Windows", file=host.err)
        return EXIT_USAGE
    folders = _confirmed_folders(host)
    lab_programs = _lab_programs(config_path, host)
    keys = host.dump_keys()
    ck_winsetup.refuse_unread(keys, lab_programs)
    recorded = _recorded(state / BEFORE_NAME)
    first = recorded or ck_winsetup.before_from_keys(keys)
    before = ck_winsetup.without_gone_keys(first, keys)
    dropped = ck_winsetup.dropped_programs(before, keys, lab_programs)
    sid = host.account_sid()
    scripts = {
        name: render(
            before, sid=sid, lab_programs=lab_programs, folders=folders, dropped=dropped
        ).encode("ascii")
        for name, render in (
            (APPLY_NAME, ck_winsetup.render_apply),
            (UNDO_NAME, ck_winsetup.render_undo),
        )
    }
    # From the rendered bytes, never the files, which may already have been changed.
    shell = ck_winsetup.powershell_folder(folders)
    opener = clean_host(folders)
    commands = {
        name: checked_command(state / name, hashlib.sha256(script).hexdigest(), shell)
        for name, script in scripts.items()
    }

    state.mkdir(parents=True, exist_ok=True, mode=_DIR_MODE)
    if recorded is None:
        text = ck_winsetup.render_before(first)
        atomic_write.create_bytes(state / BEFORE_NAME, text.encode(), mode=_FILE_MODE)
    for name, script in scripts.items():
        atomic_write.replace_bytes(state / name, script, mode=_FILE_MODE)

    lines = [
        *_today(keys, lab_programs, folders),
        *_changes(before, lab_programs, dropped),
        *(f"left alone: {key.problem}" for key in keys if key.problem is not None),
        *_undo_lines(before, keys, state),
        "nothing is changed yet. To run either script, first press Win+R, paste the next "
        "line, and press Ctrl+Shift+Enter, which opens a window with administrator rights:",
    ]
    for line in lines:
        print(f"crashkeep: {line}", file=host.out)
    print(opener, file=host.out)
    print(
        "crashkeep: Windows then asks for consent. The prompt should show Windows Command "
        "Processor, verified publisher Microsoft Windows: answer No to anything else. The "
        "window's title may name the command processor too: it is the right one when its "
        "prompt starts with PS.",
        file=host.out,
    )
    print(
        "crashkeep: then paste one of these into that window, and never into an ordinary "
        "administrator PowerShell window: that one first runs your profile script, which "
        "any program you run can change. Each line checks its script before running it.",
        file=host.out,
    )
    for name, what in ((APPLY_NAME, "make"), (UNDO_NAME, "undo")):
        print(f"crashkeep: to {what} the changes:", file=host.out)
        print(commands[name], file=host.out)
    return EXIT_OK


def windows_folder() -> (
    Path
):  # pragma: no cover - asks the real Windows; a live test does so there
    """The Windows folder, from Windows itself and not from a variable a program can set.

    :raises OSError: Windows did not answer, or this is not Windows.
    """
    if sys.platform != "win32":
        raise OSError("there is a Windows folder only on Windows")
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    ask = kernel32.GetSystemWindowsDirectoryW
    ask.argtypes = [wintypes.LPWSTR, wintypes.UINT]
    ask.restype = wintypes.UINT
    held = ctypes.create_unicode_buffer(_MAX_WINDOWS_PATH)
    # The answer is the length, 0 on a failure, or the size wanted when the buffer is short.
    if not 0 < ask(held, len(held)) < len(held):
        raise ctypes.WinError(ctypes.get_last_error())
    return Path(held.value)


def account_sid() -> (
    str
):  # pragma: no cover - this process's own token; a live test asks on Windows
    """The signed-in account's security identifier, as Windows spells it (`S-1-...`).

    :raises OSError: Windows did not answer, or this is not Windows.
    """
    if sys.platform != "win32":
        raise OSError("an account's SID exists only on Windows")
    import ctypes
    from ctypes import wintypes

    token_query, token_user = 0x0008, 1
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    # Without these a 64-bit handle or pointer is cut to 32 bits.
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    kernel32.LocalFree.restype = ctypes.c_void_p
    advapi32.OpenProcessToken.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    ]
    advapi32.GetTokenInformation.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    advapi32.ConvertSidToStringSidW.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]

    def check(done: int) -> None:
        """Raise what Windows says went wrong when a call answers 0."""
        if not done:
            raise ctypes.WinError(ctypes.get_last_error())

    token = wintypes.HANDLE()
    this = kernel32.GetCurrentProcess()
    check(advapi32.OpenProcessToken(this, token_query, ctypes.byref(token)))
    try:
        # A TOKEN_USER is a pointer to the SID, then the SID itself, 68 bytes at most.
        held = ctypes.create_string_buffer(256)
        size = wintypes.DWORD()
        check(
            advapi32.GetTokenInformation(
                token, token_user, held, len(held), ctypes.byref(size)
            )
        )
        text = ctypes.c_void_p()
        sid = ctypes.c_void_p.from_buffer(held)
        check(advapi32.ConvertSidToStringSidW(sid, ctypes.byref(text)))
    finally:
        kernel32.CloseHandle(token)
    try:
        return ctypes.wstring_at(text)
    finally:
        kernel32.LocalFree(text)


#: The setup mode, by the name `--mode` gives it.
HANDLERS: Mapping[str, Handler] = {"windows-setup": _do_windows_setup}

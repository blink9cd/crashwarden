r"""The Windows settings crashkeep wants, and the two scripts that apply and undo them.

An administrator has to make these settings, so crashkeep only writes the scripts and never
runs them: `render_apply` sets Windows' LocalDumps values, one key per lab program, and the
account's read access to the service accounts' dump folders; `render_undo` puts the values in
`Before` back. `setup_problems` says which of the settings are missing.

Because the scripts run as administrator, nothing but the block of variables at their top
varies. Each value there passes its own strict pattern and is single-quoted; the rest is
constant text. That text calls no cmdlet that lives in a module, so a module planted in the
account's own module folder is never loaded, and it starts no
other program.
"""

from __future__ import annotations

import dataclasses
import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

import ck_winsetup_folders
import ck_winsetup_text
import ck_winsetup_undo
from ck_windows import (
    LOCAL_DUMPS_KEY,
    SERVICE_PROFILES,
    DumpKey,
    WindowsFolders,
    kernel_folders,
    service_folders,
)
from ck_winsetup_text import (
    FULL_DUMP,
    KEPT_DUMPS,
    KEPT_LAB_DUMPS,
    LAB_FOLDER,
    SMALL_DUMP,
)

#: What to do about a missing setting.
HINT = (
    "run --mode windows-setup and follow the setup steps it prints, pasting only the "
    'command below "to make the changes"'
)

#: The Administrators group, which owns each folder the setup makes, so that the account given
#: read access cannot change it from an ordinary window.
_ADMINISTRATORS = "S-1-5-32-544"
#: Who must be able to write in every service folder: SYSTEM and Administrators.
_WRITERS = ("S-1-5-18", _ADMINISTRATORS)
#: And who else must in some, by the name of the profile holding the folder.
_PROFILE_WRITERS = {"LocalService": "S-1-5-19", "NetworkService": "S-1-5-20"}
_BEFORE_VERSION = 1
_MAX_DWORD = 2**32 - 1
_SIGN_BIT = 2**31
_SID = re.compile(r"S-1-5-21((?:-[0-9]{1,10}){4})")
#: The config's own pattern for a lab program, held here too: this check is the one that
#: stands between a name and an administrator's script, whoever the caller is.
_LAB_PROGRAM = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,59}\.exe")
#: A recorded key's name. Windows takes one in any case, so a key ending `.EXE` counts too.
_RECORDED = re.compile(_LAB_PROGRAM.pattern, re.IGNORECASE | re.ASCII)
_FOLDER = re.compile(
    r"[A-Za-z]:(?:\\[A-Za-z0-9_](?:[A-Za-z0-9 ._~()-]*[A-Za-z0-9_~)-])?)+"
)


class SetupError(ValueError):
    """A value that may not go into a script, or a record that cannot be used."""


@dataclass(frozen=True)
class Before:
    """What the registry held before the first setup, which the undo script restores.

    A value the key did not hold is None. `programs` names each program's key that was
    there and could be a lab program's, but for one holding exactly what crashkeep sets.
    """

    key_existed: bool
    dump_type: int | None
    dump_count: int | None
    programs: tuple[str, ...]


def _parent(keys: Sequence[DumpKey]) -> DumpKey | None:
    """The LocalDumps key itself, or None when it does not exist."""
    return next((key for key in keys if key.program is None), None)


def _program_key(keys: Sequence[DumpKey], program: str) -> DumpKey | None:
    """`program`'s key, its name in any case, as Windows compares them."""
    wanted = program.casefold()
    return next((k for k in keys if k.program and k.program.casefold() == wanted), None)


def refuse_unread(keys: Sequence[DumpKey], lab_programs: Sequence[str]) -> None:
    """Refuse when a key the setup would change could not be read.

    Its values are unknown. Taken as unset, the undo script would delete what they are.

    :raises SetupError: the LocalDumps key or a lab program's has a problem.
    """
    changed = (_parent(keys), *(_program_key(keys, name) for name in lab_programs))
    lines = [key.problem for key in changed if key and key.problem is not None]
    if lines:
        raise SetupError("; ".join(lines))


def record_is_stale(before: Before, keys: Sequence[DumpKey]) -> bool:
    """Whether LocalDumps now holds values that are neither `before`'s nor the setup's.

    A lab key of crashkeep's own means the setup is on, so what differs changed since it ran
    and the record is still the one from before it.
    """
    parent = _parent(keys)
    today = (parent.type, parent.count) if parent else (None, None)
    known = ((before.dump_type, before.dump_count), (SMALL_DUMP, KEPT_DUMPS))
    return today not in known and not any(map(is_lab_key, keys))


def is_lab_key(key: DumpKey) -> bool:
    """Whether `key` holds exactly what crashkeep sets for a lab program."""
    return (
        (key.folder or "").casefold() == LAB_FOLDER.casefold()
        and key.type == FULL_DUMP
        and key.count == KEPT_LAB_DUMPS
    )


def before_from_keys(keys: Sequence[DumpKey]) -> Before:
    """The record of `keys` as they are now; a program's unread key is there all the same.

    :raises SetupError: the LocalDumps key could not be read, or holds a value the undo
        script could not write back.
    """
    refuse_unread(keys, ())
    parent = _parent(keys)
    before = Before(
        key_existed=parent is not None,
        dump_type=parent.type if parent else None,
        dump_count=parent.count if parent else None,
        programs=tuple(
            k.program
            for k in keys
            if k.program and _RECORDED.fullmatch(k.program) and not is_lab_key(k)
        ),
    )
    for value in (before.dump_type, before.dump_count):
        _number(value)
    return before


def render_before(before: Before) -> str:
    """The record as JSON text."""
    data = {
        "version": _BEFORE_VERSION,
        "key_existed": before.key_existed,
        "dump_type": before.dump_type,
        "dump_count": before.dump_count,
        "programs": list(before.programs),
    }
    return json.dumps(data, indent=2) + "\n"


# fuzz-target
def parse_before(text: str) -> Before:
    """The record `text` holds, which any program running as the user may have written.

    :raises SetupError: it is not a record `render_before` could have written.
    """
    try:
        data = json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise SetupError("it is not valid JSON") from exc
    fields = {"version", "key_existed", "dump_type", "dump_count", "programs"}
    if not isinstance(data, dict) or set(data) != fields:
        raise SetupError("it does not hold the fields of a setup record")
    existed, programs = data["key_existed"], data["programs"]
    if (
        type(data["version"]) is not int
        or data["version"] != _BEFORE_VERSION
        or not isinstance(existed, bool)
        or not isinstance(programs, list)
        or not all(isinstance(n, str) and _RECORDED.fullmatch(n) for n in programs)
    ):
        raise SetupError("a field of the setup record holds what it never could")
    if not existed and (data["dump_type"], data["dump_count"], programs) != (
        None,
        None,
        [],
    ):
        raise SetupError("the setup record has values for a key it says was not there")
    for value in (data["dump_type"], data["dump_count"]):
        _number(value)
    return Before(existed, data["dump_type"], data["dump_count"], tuple(programs))


def dropped_programs(
    before: Before, keys: Sequence[DumpKey], lab_programs: Sequence[str]
) -> tuple[str, ...]:
    """The programs crashkeep's own keys name and `lab_programs` no longer does."""
    kept = {name.casefold() for name in (*before.programs, *lab_programs)}
    return tuple(
        key.program
        for key in keys
        if key.program
        and is_lab_key(key)
        and key.program.casefold() not in kept
        and _LAB_PROGRAM.fullmatch(key.program)
    )


def without_gone_keys(before: Before, keys: Sequence[DumpKey]) -> Before:
    """`before`, its `programs` cut to those whose key is still someone else's.

    One that was removed since, or that holds exactly what crashkeep sets now, is no longer
    in the setup's way: without this, removing a key would change nothing for good.
    """
    theirs = {k.program.casefold() for k in keys if k.program and not is_lab_key(k)}
    held = tuple(name for name in before.programs if name.casefold() in theirs)
    return dataclasses.replace(before, programs=held)


def left_alone(before: Before, lab_programs: Sequence[str]) -> tuple[str, ...]:
    """The lab programs whose key was there before the first setup, so is not crashkeep's."""
    foreign = {name.casefold() for name in before.programs}
    return tuple(name for name in lab_programs if name.casefold() in foreign)


def _quoted(text: str) -> str:
    """`text` as a PowerShell single-quoted string, which nothing in it can end.

    PowerShell also ends such a string at a typographic quote, and Windows PowerShell 5.1
    reads a script without a byte order mark in the account's code page, so only printable
    ASCII is let in.

    :raises SetupError: `text` holds any other character.
    """
    if not (text.isascii() and text.isprintable()):
        raise SetupError("a value for the setup script is not printable ASCII")
    return "'" + text.replace("'", "''") + "'"


def _number(value: object) -> str:
    """A registry DWORD as PowerShell text, `$null` for None.

    .NET takes the value as a signed 32-bit number, so one from 2^31 up is written as the
    negative number with the same bits.

    :raises SetupError: `value` is not a whole number a DWORD can hold.
    """
    if value is None:
        return "$null"
    if type(value) is not int or not 0 <= value <= _MAX_DWORD:
        raise SetupError("a recorded LocalDumps value is not a 32-bit whole number")
    return str(value if value < _SIGN_BIT else value - 2 * _SIGN_BIT)


def _checked_sid(sid: str) -> str:
    """`sid`, when it is an ordinary account's.

    :raises SetupError: it is anything else, a group's or a built-in account's included.
    """
    match = _SID.fullmatch(sid)
    if match is None or any(int(n) > _MAX_DWORD for n in match[1][1:].split("-")):
        raise SetupError(
            "the account's SID is not of the form S-1-5-21-<digits>, which is the only "
            "kind the setup script grants access to"
        )
    return sid


def _checked_programs(programs: Sequence[str]) -> tuple[str, ...]:
    """`programs`, when each is one exact `.exe` file name.

    :raises SetupError: one is not.
    """
    if not all(_LAB_PROGRAM.fullmatch(name) for name in programs):
        raise SetupError("a lab program is not an exact file name ending .exe")
    return tuple(programs)


def windows_path(folders: WindowsFolders) -> str:
    """The Windows folder, written as Windows writes it.

    :raises SetupError: it is not a plain path on a lettered drive.
    """
    text = str(folders.windows)
    if not _FOLDER.fullmatch(text):
        raise SetupError("the Windows folder is not a plain path on a lettered drive")
    return text


def powershell_folder(folders: WindowsFolders) -> str:
    """The folder of Windows PowerShell 5.1, which also holds the system's own modules.

    :raises SetupError: the Windows folder is not a plain path on a lettered drive.
    """
    return rf"{windows_path(folders)}\System32\WindowsPowerShell\v1.0"


def _module_path(folders: WindowsFolders) -> str:
    """The first statement of either script: only the system's modules can be found."""
    return f"\n$env:PSModulePath = {_quoted(powershell_folder(folders) + chr(92) + 'Modules')}"


def _list(values: Sequence[str]) -> str:
    """`values` as a PowerShell array of single-quoted strings."""
    return "@(" + ", ".join(map(_quoted, values)) + ")"


def _writers(profile: Path) -> tuple[str, ...]:
    """The accounts that must be able to write in the dump folder of `profile`."""
    own = _PROFILE_WRITERS.get(profile.name)
    return (*_WRITERS, own) if own else _WRITERS


def _variables(sid: str, folders: WindowsFolders, programs: Sequence[str]) -> str:
    """The assignments both scripts start with, each value checked and quoted here.

    :raises SetupError: a value fails its check.
    """
    windows = windows_path(folders)
    services = "; ".join(
        f"{_quoted(str(PureWindowsPath(windows, *path.relative_to(folders.windows).parts)))}"
        f" = {_list(_writers(profile))}"
        for profile, path in zip(
            SERVICE_PROFILES, service_folders(folders), strict=True
        )
    )
    kernels = "; ".join(
        f"{_quoted(str(PureWindowsPath(windows, *path.relative_to(folders.windows).parts)))}"
        f" = {_list(_WRITERS)}"
        for path in kernel_folders(folders.windows)
    )
    return "\n".join(
        (
            f"$WindowsFolder = {_quoted(windows)}",
            f"$Account = {_quoted(_checked_sid(sid))}",
            f"$DumpsKey = {_quoted(LOCAL_DUMPS_KEY)}",
            f"$LabFolder = {_quoted(LAB_FOLDER)}",
            f"$LabPrograms = {_list(_checked_programs(programs))}",
            f"$FolderOwner = {_quoted(_ADMINISTRATORS)}",
            f"$ServiceFolders = [ordered] @{{ {services} }}",
            f"$KernelFolders = [ordered] @{{ {kernels} }}",
        )
    )


def render_apply(
    before: Before,
    *,
    sid: str,
    lab_programs: Sequence[str],
    folders: WindowsFolders,
    dropped: Sequence[str] = (),
) -> str:
    """The script that makes the settings.

    `dropped` is `dropped_programs`' answer: keys crashkeep made for programs the config no
    longer names, which the script removes.

    :raises SetupError: a value fails its check, so there is no script.
    """
    foreign = left_alone(before, _checked_programs(lab_programs))
    wanted = [name for name in lab_programs if name not in foreign]
    return "\n".join(
        (
            ck_winsetup_text.APPLY_ABOUT,
            _module_path(folders),
            ck_winsetup_text.STRICT,
            _variables(sid, folders, wanted),
            f"$DroppedPrograms = {_list(_checked_programs(dropped))}",
            f"$LeftAlone = {_list(foreign)}",
            ck_winsetup_text.COMMON,
            ck_winsetup_folders.SHARED,
            ck_winsetup_folders.GRANT,
            ck_winsetup_text.APPLY,
        )
    )


def render_undo(
    before: Before,
    *,
    sid: str,
    lab_programs: Sequence[str],
    folders: WindowsFolders,
    dropped: Sequence[str] = (),
) -> str:
    """The script that puts `before` back; the arguments are `render_apply`'s.

    :raises SetupError: a value fails its check, so there is no script.
    """
    foreign = left_alone(before, _checked_programs(lab_programs))
    ours = [name for name in (*lab_programs, *dropped) if name not in foreign]
    return "\n".join(
        (
            ck_winsetup_text.UNDO_ABOUT,
            _module_path(folders),
            ck_winsetup_text.STRICT,
            _variables(sid, folders, ours),
            f"$KeyExisted = {'$true' if before.key_existed else '$false'}",
            f"$SetDumpType = {SMALL_DUMP}",
            f"$SetDumpCount = {KEPT_DUMPS}",
            f"$OldDumpType = {_number(before.dump_type)}",
            f"$OldDumpCount = {_number(before.dump_count)}",
            ck_winsetup_text.COMMON,
            ck_winsetup_folders.SHARED,
            ck_winsetup_undo.REVOKE,
            ck_winsetup_text.UNDO,
        )
    )


def _parent_problems(parent: DumpKey | None) -> list[str]:
    """What is missing from the LocalDumps key itself."""
    if parent is None:
        return ["Windows' LocalDumps key is missing, so Windows keeps no dumps"]
    if parent.problem is not None:
        return []
    wanted = (
        ("DumpType", parent.type, SMALL_DUMP),
        ("DumpCount", parent.count, KEPT_DUMPS),
    )
    return [
        f"Windows' LocalDumps {name} is {'not set' if held is None else held}, not {value}"
        for name, held, value in wanted
        if held != value
    ]


def setup_problems(
    keys: Sequence[DumpKey],
    *,
    lab_programs: Sequence[str],
    folders: WindowsFolders,
    readable: Callable[[Path], bool | None],
) -> tuple[str, ...]:
    """The settings that are not as the setup script leaves them, one line each.

    `readable` says whether the account can list a folder, None when it is not there. The
    last line says what to do, unless no line is one the script would settle. A key that
    could not be read is reported as that alone, since what it holds is unknown.
    """
    problems = _parent_problems(_parent(keys))
    unread = [key.problem for key in keys if key.problem is not None]
    foreign = []
    for program in lab_programs:
        key = _program_key(keys, program)
        if key is None:
            problems.append(f"{program} has no key for full dumps")
        elif key.problem is None and not is_lab_key(key):
            foreign.append(
                f"{program} has a LocalDumps key crashkeep did not set, or one changed "
                "since, so its dumps are kept as that key says. To settle this, remove "
                f"{program} from lab_programs, or remove the LocalDumps\\{program} key if "
                "nothing needs it now"
            )
    nothing_before = Before(False, None, None, ())
    problems += [
        f"{program} still has a key for full dumps, and lab_programs no longer names it"
        for program in dropped_programs(nothing_before, keys, lab_programs)
    ]
    for folder in (*service_folders(folders), *kernel_folders(folders.windows)):
        can = readable(folder)
        if can is None:
            problems.append(f"{folder} does not exist")
        elif not can:
            problems.append(f"{folder} cannot be read by this account")
    return (*problems, *unread, *foreign, *((HINT,) if problems else ()))

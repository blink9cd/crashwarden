r"""What crashkeep knows of Windows: its dump folders, its LocalDumps keys, and its config rules.

Windows Error Reporting writes a crashed program's dump into the crashing account's own
`%LOCALAPPDATA%\CrashDumps`, so a service's dump lands in that service account's profile. A
registry key below `LocalDumps`, one per program, can name another folder.

Everything here takes the environment and the registry's answer as arguments, so it runs in
tests on any host. The registry is read in `_open_key` alone.

Importing it puts the shared libraries on `sys.path` first, through `ck_libs`, so it imports
alone as well as from the entry point.
"""

from __future__ import annotations

import ntpath
import os
import re
import sys
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

import ck_libs

ck_libs.install(Path(__file__).resolve())

import cw_windows  # noqa: E402 - found only once ck_libs.install above has run
from ck_config import ConfigError, WindowsRules  # noqa: E402 - as above

#: Where Windows puts an account's dumps, below its local application data.
CRASH_DUMPS = "CrashDumps"
#: The folder of full dumps from the lab programs, below `CRASH_DUMPS`.
LAB = "lab"
#: The service accounts' profiles, below the Windows folder: SYSTEM's 64-bit and 32-bit
#: ones, LocalService's, and NetworkService's.
SERVICE_PROFILES = (
    Path("System32", "config", "systemprofile"),
    Path("SysWOW64", "config", "systemprofile"),
    Path("ServiceProfiles", "LocalService"),
    Path("ServiceProfiles", "NetworkService"),
)
#: Windows' kernel dump folders below `%SystemRoot%`; `MEMORY.DMP` is never watched.
KERNEL_FOLDERS: tuple[tuple[str, ...], ...] = (("Minidump",), ("LiveKernelReports",))
#: Kernel dump source names whose dumps live in subdirectories (e.g. `WATCHDOG\`).
_RECURSIVE_SOURCES = frozenset({"livekernelreports"})
#: Maximum subdirectory depth walked below a recursive kernel source.
MAX_KERNEL_DEPTH = 2
#: The key under `HKEY_LOCAL_MACHINE` that turns Windows' dumps on; each program's settings
#: are in a key of its own below it.
LOCAL_DUMPS_KEY = r"SOFTWARE\Microsoft\Windows\Windows Error Reporting\LocalDumps"
#: The variables OneDrive sets to its folders.
ONEDRIVE_VARIABLES = ("OneDrive", "OneDriveConsumer", "OneDriveCommercial")
#: Other cloud-synced folders, by the name each has directly in the home folder.
SYNCED_AT_HOME = ("iCloudDrive", "Dropbox", "Google Drive")
#: The error code Windows gives for an index past a key's last item.
_NO_MORE_ITEMS = 259
#: How a full path in Windows' extended form starts: on a drive, or on the network.
_EXTENDED_DRIVE = re.compile(r"\\\\\?\\(?=[A-Za-z]:)")
_EXTENDED_NETWORK = re.compile(r"\\\\\?\\UNC\\", re.IGNORECASE)

#: Opens one registry key by its path: the names of the keys below it, and its values.
type OpenKey = Callable[[str], tuple[list[str], Mapping[str, object]]]


@dataclass(frozen=True)
class WindowsFolders:
    """The account's local and roaming application data, and the Windows folder."""

    local: Path
    roaming: Path
    windows: Path


@dataclass(frozen=True)
class DumpKey:
    """One LocalDumps key: a program's, or the parent key itself when `program` is None.

    A value the key does not hold is None; the parent's applies there, then Windows' default.
    A key that could not be read has a `problem` line, and its values are unknown, not unset.
    """

    program: str | None
    folder: str | None
    count: int | None
    type: int | None
    problem: str | None = None


def _folder_variable(env: Mapping[str, str], name: str) -> Path:
    """The folder `name` holds.

    :raises ConfigError: it is unset, empty, or not a full path.
    """
    path = Path(env.get(name) or "")
    if not path.is_absolute():
        raise ConfigError(f"the environment variable {name} does not name a folder")
    return path


def folders_from_env(env: Mapping[str, str]) -> WindowsFolders:
    """The folders Windows names in `env`.

    :raises ConfigError: a variable is unset, empty, or not a full path.
    """
    return WindowsFolders(
        local=_folder_variable(env, "LOCALAPPDATA"),
        roaming=_folder_variable(env, "APPDATA"),
        windows=_folder_variable(env, "SystemRoot"),
    )


def home_folder(env: Mapping[str, str]) -> Path:
    """The home folder Windows names in `env`.

    :raises ConfigError: its variable is unset, empty, or not a full path.
    """
    return _folder_variable(env, "USERPROFILE")


def onedrive_folders(env: Mapping[str, str]) -> tuple[Path, ...]:
    """The folders OneDrive's variables name in `env`."""
    return tuple(Path(env[n]) for n in ONEDRIVE_VARIABLES if env.get(n))


def lab_folder(folders: WindowsFolders) -> Path:
    """The folder of the lab programs' full dumps."""
    return folders.local / CRASH_DUMPS / LAB


def service_folders(folders: WindowsFolders) -> tuple[Path, ...]:
    """The four service accounts' dump folders."""
    return tuple(
        folders.windows / profile / "AppData" / "Local" / CRASH_DUMPS
        for profile in SERVICE_PROFILES
    )


def kernel_folders(system_root: Path) -> tuple[Path, ...]:
    """The kernel dump folders below `system_root`: Minidump and LiveKernelReports."""
    return tuple(system_root.joinpath(*parts) for parts in KERNEL_FOLDERS)


def recursive_depth(source: Path) -> int:
    """How many subdirectory levels below `source` to walk on Windows."""
    return MAX_KERNEL_DEPTH if source.name.casefold() in _RECURSIVE_SOURCES else 0


def plain_subdirs(folder: Path) -> list[Path]:
    """Plain subdirectories directly inside `folder`, sorted; links and junctions skipped."""
    subdirs: list[Path] = []
    with os.scandir(folder) as entries:
        for entry in entries:
            path = Path(entry.path)
            try:
                if entry.is_dir(follow_symlinks=False) and not is_link(path):
                    subdirs.append(path)
            except OSError:
                continue
    return sorted(subdirs)


def default_sources(folders: WindowsFolders) -> tuple[Path, ...]:
    """The account's own dump folder, its lab folder, the service accounts', and the kernel's."""
    own = folders.local / CRASH_DUMPS
    return (
        own,
        lab_folder(folders),
        *service_folders(folders),
        *kernel_folders(folders.windows),
    )


def config_rules(platform: str, env: Mapping[str, str]) -> WindowsRules | None:
    """How a config is read on Windows, or None on any other `platform`.

    :raises ConfigError: a folder's variable is missing on Windows.
    """
    if platform != "win32":
        return None
    folders = folders_from_env(env)
    return WindowsRules(
        sources=default_sources(folders),
        archive=cw_windows.default_archive(folders.local),
        synced=onedrive_folders(env),
        synced_at_home=SYNCED_AT_HOME,
        lab=lab_folder(folders),
    )


def without_prefix(text: str) -> str:
    r"""`text` without the `\\?\` of a full path; `\\?\UNC\` is a network path's `\\` again.

    Any other device path keeps its prefix: what follows it would read as a relative path.
    """
    if network := _EXTENDED_NETWORK.match(text):
        return "\\\\" + text[network.end() :]
    return _EXTENDED_DRIVE.sub("", text, count=1)


def resolved_path(path: Path, *, strict: bool = False) -> Path:
    r"""`path` as Windows resolves it, in the one form that compares with other paths.

    Python keeps the `\\?\` prefix on some answers, and a path with it is below nothing.

    :raises OSError: `strict`, and a part is missing or refuses.
    """
    return Path(without_prefix(os.path.realpath(path, strict=strict)))


def touches(path: Path, store: Path) -> bool:
    """Whether `path` is at, below, or above `store`, compared without case."""
    pairs = zip(path.parts, store.parts, strict=False)
    return all(ours.casefold() == theirs.casefold() for ours, theirs in pairs)


def is_inside(path: Path, folders: Iterable[Path]) -> bool:
    """Whether `path` is one of `folders` or below one, without case as Windows compares.

    This one lets a folder pass, so it may not call two names equal that Windows keeps
    apart. Case-folding does: it turns a sharp s into two letters.
    """
    ours = [ntpath.normcase(part) for part in path.parts]
    return any(
        ours[: len(folder.parts)] == [ntpath.normcase(part) for part in folder.parts]
        for folder in folders
    )


def is_same(path: Path, other: Path) -> bool:
    """Whether the two are one path, without case as Windows compares."""
    return len(path.parts) == len(other.parts) and is_inside(path, (other,))


def is_link(path: Path) -> bool:
    """Whether `path` is a symbolic link or a junction, which looks like a plain folder."""
    return path.is_symlink() or os.path.isjunction(path)


def _unread_part(path: Path, base: Path) -> bool | Path | None:
    """The first link from `base` down to `path`; else whether a part refused the check.

    None when a part is missing, so there is nothing to follow.
    """
    current, refused = base, False
    for part in path.relative_to(base).parts:
        current = current / part
        try:
            current.lstat()
        except FileNotFoundError:
            return None
        except OSError:
            refused = True
            continue
        if is_link(current):
            return current
    return refused


def link_problem(path: Path, base: Path) -> str | None:
    """Why `path` may not be listed, or None: a link, or a part that cannot be checked.

    Every part below `base` is checked; `base` and what is above it are the user's own
    arrangement. An account may read a service's dump folder and still be refused a look at
    the profile holding it, so then the path Windows resolves decides: a link anywhere on
    the way leads it somewhere else.
    """
    part = _unread_part(path, base)
    if isinstance(part, Path):
        return f"{path}: {part} is a link, and a link is never followed"
    if not part:
        return None
    try:
        resolved = resolved_path(path, strict=True)
    except OSError as exc:
        return f"{path}: {exc.strerror or exc}"
    if resolved != resolved_path(base) / path.relative_to(base):
        return f"{path}: there is a link on the way, and a link is never followed"
    return None


def dump_key(program: str | None, values: Mapping[str, object]) -> DumpKey:
    """The key's values by name, in any case; one of the wrong type reads as unset."""
    named = {name.casefold(): value for name, value in values.items()}
    folder, count, kind = (
        named.get(name) for name in ("dumpfolder", "dumpcount", "dumptype")
    )
    return DumpKey(
        program,
        folder if isinstance(folder, str) else None,
        count if isinstance(count, int) else None,
        kind if isinstance(kind, int) else None,
    )


def list_items[Item](item_at: Callable[[int], Item]) -> list[Item]:
    """`item_at(0)`, `item_at(1)`, and so on, until the registry says there are no more.

    Counting them first would fail when another program removes one in between.

    :raises OSError: an item could not be read.
    """
    items: list[Item] = []
    while True:
        try:
            items.append(item_at(len(items)))
        except OSError as exc:
            if getattr(exc, "winerror", None) == _NO_MORE_ITEMS:
                return items
            raise


def _program_key(program: str, open_key: OpenKey) -> DumpKey:
    """`program`'s key, or one with only its `problem` when it cannot be read."""
    try:
        _, values = open_key(rf"{LOCAL_DUMPS_KEY}\{program}")
    except OSError as exc:
        why = exc.strerror or exc
        line = f"the LocalDumps key for {program} cannot be read: {why}"
        return DumpKey(program, None, None, None, problem=line)
    return dump_key(program, values)


def dump_keys_from(open_key: OpenKey) -> tuple[DumpKey, ...]:
    """The LocalDumps key, then each program's below it; nothing when it does not exist.

    A program's key that is unreadable, or was deleted since it was listed, holds its
    `problem` and loses no other.

    :raises OSError: the LocalDumps key itself could not be read.
    """
    try:
        programs, values = open_key(LOCAL_DUMPS_KEY)
    except FileNotFoundError:
        return ()
    return (
        dump_key(None, values),
        *(_program_key(program, open_key) for program in programs),
    )


def _open_key(
    path: str,
) -> tuple[
    list[str], dict[str, object]
]:  # pragma: no cover - the real registry, which no test reads
    """The names of the keys below `path`, under `HKEY_LOCAL_MACHINE`, and its values.

    :raises OSError: the key does not exist, as on any other system, or cannot be read.
    """
    # The literal comparison is what mypy narrows on: typeshed gives `winreg` its members on
    # Windows only.
    if sys.platform != "win32":
        raise FileNotFoundError(path)
    import winreg

    # The 64-bit view, which Windows itself reads, whatever this Python is.
    access = winreg.KEY_READ | winreg.KEY_WOW64_64KEY
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0, access) as key:
        names = list_items(lambda index: winreg.EnumKey(key, index))
        values = list_items(lambda index: winreg.EnumValue(key, index))
    return names, {name: value for name, value, _ in values}


def read_dump_keys() -> tuple[
    DumpKey, ...
]:  # pragma: no cover - the real registry, which no test reads
    """This computer's LocalDumps keys, by `dump_keys_from`'s rules.

    A folder comes back as written, its `%NAME%` parts not filled in.

    :raises OSError: the LocalDumps key itself could not be read.
    """
    return dump_keys_from(_open_key)

"""Find the folders of minidumps on Windows: apps', browsers', and those a vendor's key names.

The walk is `ck_discover`'s, over `%LOCALAPPDATA%` and `%APPDATA%`, with its depth limit and
its privacy rule. Two things differ. Crashpad on Windows keeps its dumps in one folder,
`reports`. And a browser's folder is never listed at all, not even its top level: only the
fixed paths in `BROWSER_CRASH_FOLDERS` are looked up in it.

The accounts' private stores (`PASSED_OVER`) are neither listed nor looked into. A junction,
which Windows reports as a plain folder, counts as a link and is never followed.

A LocalDumps key can name a folder of a vendor's own. It is text another program wrote, so it
becomes a source only when it is a plain folder on a local drive, reached through no link, clear
of every folder in `private_stores` (this account's stores, every other account's profile, and
the Windows folder but for the services' dump folders), and not in a browser's folder unless it
is one of that browser's crash folders.
"""

from __future__ import annotations

import dataclasses
import ntpath
import os
import re
import sys
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

import ck_discover
import ck_windows
from ck_browsers_windows import (
    BROWSER_CRASH_FOLDERS,
    BROWSER_FOLDERS,
    is_browser,
    reads_a_browser,
    relative,
)
from ck_config import Config, has_control_character
from ck_windows import DumpKey, WindowsFolders

#: Folders below either root passed over unlisted, relative to it and case-folded: temporary
#: files, packaged apps' data, mail, and the stores of passwords and keys.
PASSED_OVER = frozenset(
    {
        "temp",
        "packages",
        "microsoft/windows",
        "microsoft/outlook",
        "microsoft/credentials",
        "microsoft/vault",
        "microsoft/protect",
        "microsoft/crypto",
    }
)
#: The one store a vendor's folder may be inside, below local application data only: vendors
#: do put dumps in a folder of their own there.
_TEMPORARY = "temp"
#: The account's documents, directly in the home folder.
_DOCUMENTS = "Documents"
_VARIABLE = re.compile(r"%([^%]+)%")
_LETTERED = re.compile(r"[A-Za-z]:")
#: `GetDriveTypeW`'s answers for a drive in or attached to this computer: removable, fixed,
#: and a RAM disk.
_LOCAL_DRIVE_TYPES = frozenset({2, 3, 6})


class _Refused(Exception):
    """A vendor's folder is not read; the message says why."""


@dataclass(frozen=True)
class WindowsDiscovery:
    """The crash folders found, each with the name the record gives it, and those unlisted.

    A name starts with its root's, `Local` or `Roaming`.
    """

    found: tuple[tuple[str, Path], ...]
    unlisted: tuple[str, ...]


_RULES = ck_discover.WalkRules(
    report_folders=(ck_discover.WINDOWS_REPORT_FOLDER,),
    passed_over=lambda child, root: relative(child, root) in PASSED_OVER,
    is_browser=lambda child, root: (
        relative(child, root) in BROWSER_FOLDERS or is_browser(child)
    ),
    browser_folders=lambda browser, _unlisted: ck_discover.crash_folders_in(
        browser, BROWSER_CRASH_FOLDERS
    ),
)


def discover(folders: WindowsFolders) -> WindowsDiscovery:
    """Every app's and browser's crash folder under the two roots, by the module's rules."""
    found: list[tuple[str, Path]] = []
    unlisted: list[str] = []
    for label, root in (("Local", folders.local), ("Roaming", folders.roaming)):

        def name(path: Path, label: str = label, root: Path = root) -> str:
            return (Path(label) / path.relative_to(root)).as_posix()

        got = ck_discover.walk(root, _RULES)
        found.extend((name(path), path) for path in got.found)
        unlisted.extend(name(path) for path in got.unlisted)
    return WindowsDiscovery(tuple(found), tuple(unlisted))


def is_local_drive(drive: str) -> bool:  # pragma: no cover - the real system's answer
    """Whether `drive` (`C:`) is in or attached to this computer, not a network one."""
    # The literal comparison is what mypy narrows on.
    if sys.platform != "win32":
        return False
    import ctypes

    kind = ctypes.windll.kernel32.GetDriveTypeW(drive + "\\")
    return kind in _LOCAL_DRIVE_TYPES


def _filled_in(text: str, env: Mapping[str, str]) -> str:
    """`text` with each `%NAME%` replaced by `env`'s value, the name in any case."""
    values = {name.casefold(): value for name, value in env.items()}

    def value(match: re.Match[str]) -> str:
        try:
            return values[match[1].casefold()]
        except KeyError:
            raise _Refused(f"it uses {match[0]}, which is not set") from None

    return _VARIABLE.sub(value, text)


def _plain_folder(text: str) -> PureWindowsPath:
    """`text` as a full path below a lettered drive, its `..` parts worked out.

    :raises _Refused: it is anything else, a network or device path included.
    """
    path = PureWindowsPath(ntpath.normpath(text))
    rest = str(path)[len(path.drive) :]
    unwritable = any("\ud800" <= c <= "\udfff" for c in text)
    # A colon past the drive names a stream, or the same folder under another spelling.
    if has_control_character(text) or unwritable or ":" in rest:
        raise _Refused("it holds a character no folder name holds")
    if not (_LETTERED.fullmatch(path.drive) and path.root):
        raise _Refused("it is not a full path on a lettered drive")
    if len(path.parts) == 1:
        raise _Refused("it is a whole drive")
    return path


@dataclass(frozen=True)
class PrivateStores:
    """The folders no vendor's folder may touch, each as written and as Windows resolves it.

    Each is refused at, below, and above, but for what its own line lets pass.
    """

    #: This account's stores, and the profile `USERPROFILE` names when it is another one.
    closed: frozenset[Path]
    #: Temporary files; a folder inside may be a vendor's.
    temporary: frozenset[Path]
    #: The folder that holds the accounts' profiles; a folder inside `own` passes.
    profiles: frozenset[Path]
    #: This account's home folder.
    own: frozenset[Path]
    #: The Windows folder; one of `services`, or a folder inside one, passes.
    windows: frozenset[Path]
    #: The service accounts' dump folders.
    services: frozenset[Path]

    def hold(self, path: Path) -> bool:
        """Whether `path` touches a store, decided from the names alone."""

        def touches(stores: Iterable[Path]) -> bool:
            return any(ck_windows.touches(path, store) for store in stores)

        return (
            touches(self.closed)
            or (touches(self.profiles) and not ck_windows.is_inside(path, self.own))
            or (touches(self.windows) and not ck_windows.is_inside(path, self.services))
            or any(
                ck_windows.touches(path, store) and len(path.parts) <= len(store.parts)
                for store in self.temporary
            )
        )


def _both_spellings(folders: Iterable[Path]) -> frozenset[Path]:
    """Each of `folders` as written, and as Windows resolves it."""
    return frozenset(
        spelling
        for folder in folders
        for spelling in (folder, ck_windows.resolved_path(folder))
    )


def _other_profile(env: Mapping[str, str], own: frozenset[Path]) -> list[Path]:
    """The profile `USERPROFILE` names, when it is a full path and not in `own`."""
    named = Path(env.get("USERPROFILE") or "")
    if not named.is_absolute() or _both_spellings([named]) & own:
        return []
    return [named]


def private_stores(
    env: Mapping[str, str], folders: WindowsFolders, home: Path
) -> PrivateStores:
    """The folders guarded for the account whose home folder is `home`.

    They are `PASSED_OVER` under either root, `home`'s documents and cloud-synced folders,
    every other account's profile, and the Windows folder.
    """
    own = _both_spellings([home])
    windows = _both_spellings([folders.windows])
    synced = [path for path in ck_windows.onedrive_folders(env) if path.is_absolute()]
    return PrivateStores(
        closed=_both_spellings(
            [
                *(folders.local / name for name in PASSED_OVER - {_TEMPORARY}),
                *(folders.roaming / name for name in PASSED_OVER),
                *(home / name for name in (_DOCUMENTS, *ck_windows.SYNCED_AT_HOME)),
                *synced,
                *_other_profile(env, own),
            ]
        ),
        temporary=_both_spellings([folders.local / _TEMPORARY]),
        profiles=_both_spellings([home.parent]),
        own=own,
        windows=windows,
        # Named, not resolved: a service's folder that is a link must not open its target.
        services=frozenset(
            dumps
            for spelling in windows
            for dumps in ck_windows.service_folders(
                dataclasses.replace(folders, windows=spelling)
            )
        ),
    )


def _resolved(path: Path) -> Path:
    """`path` as Windows resolves it, or as far as it exists.

    :raises _Refused: a part refuses, so nothing shows where it leads, or it leads off
        every lettered drive.
    """
    try:
        real = ck_windows.resolved_path(path, strict=True)
    except FileNotFoundError:
        real = ck_windows.resolved_path(path)
    except OSError as exc:
        raise _Refused(f"it cannot be resolved: {exc.strerror or exc}") from None
    # Off Windows no path has a drive at all, and there is nothing to judge.
    drive = PureWindowsPath(str(real)).drive
    if drive and not _LETTERED.fullmatch(drive):
        raise _Refused("it leads to a network or device path")
    return real


def _refuse_private(path: Path, stores: PrivateStores) -> None:
    """Refuse `path` when it touches a private store.

    :raises _Refused: it does.
    """
    if stores.hold(path):
        raise _Refused(
            "it is, is inside, or holds a private store, another account's folder, "
            "or the Windows folder"
        )


def _refuse_browser(path: Path, real: Path, bases: tuple[Path, ...]) -> None:
    """Refuse `path` when it reads a browser's folder, as written or resolved to `real`.

    A short name (`CHROME~1`) holds no marker word, and its resolved path does. The
    resolved path of a folder that does not exist says nothing, so it is not used.

    :raises _Refused: it does.
    """
    inside = reads_a_browser(path, bases)
    if not inside and os.path.lexists(path):
        inside = reads_a_browser(real, map(ck_windows.resolved_path, bases))
    if inside:
        raise _Refused("it is in a browser's folder and not one of its crash folders")


def _vendor_folder(
    text: str,
    env: Mapping[str, str],
    bases: tuple[Path, ...],
    stores: PrivateStores,
    is_local: Callable[[str], bool],
) -> Path:
    """The folder `text` names, once every rule for a vendor's folder holds.

    :raises _Refused: one does not.
    """
    plain = _plain_folder(_filled_in(text, env))
    if not is_local(plain.drive):
        raise _Refused("it is not on a local drive")
    path = Path(plain)
    # The names alone first, so nothing in a store is looked up. Then links and the
    # resolved path, because the browser check looks names up in the folder.
    _refuse_private(path, stores)
    problem = ck_windows.link_problem(path, Path(path.anchor))
    if problem is not None:
        raise _Refused(problem)
    real = _resolved(path)
    _refuse_private(real, stores)
    _refuse_browser(path, real, bases)
    return path


def _refused_line(key: DumpKey, why: object) -> str:
    """The problem line for `key`'s folder."""
    whose = "every program" if key.program is None else key.program
    return f"the LocalDumps folder for {whose} is not read: {key.folder}: {why}"


def vendor_folders(
    keys: Iterable[DumpKey],
    env: Mapping[str, str],
    *,
    home: Path | None = None,
    is_local: Callable[[str], bool] = is_local_drive,
) -> tuple[tuple[Path, ...], tuple[str, ...]]:
    """The folders `keys` name, none repeated, and one line for each refused or unread key.

    Without a `home` the one `env` names is used.

    :raises ConfigError: a folder's variable is missing from `env`.
    """
    folders = ck_windows.folders_from_env(env)
    home = home or ck_windows.home_folder(env)
    bases = (folders.local, folders.roaming, home)
    stores = private_stores(env, folders, home)
    found: dict[Path, None] = {}
    problems = []
    for key in keys:
        if key.problem is not None:
            problems.append(key.problem)
        if not key.folder:
            continue
        try:
            folder = _vendor_folder(key.folder, env, bases, stores, is_local)
        except _Refused as exc:
            problems.append(_refused_line(key, exc))
        else:
            found[folder] = None
    return tuple(found), tuple(problems)


def _checked_sources(
    config: Config, folders: WindowsFolders, home: Path
) -> tuple[list[Path], list[str]]:
    """The configured sources reached through no link, and a line for each other one."""
    kept, problems = [], []
    for source in config.sources:
        bases = (folders.local, folders.roaming, folders.windows, home)
        base = next((b for b in bases if source.is_relative_to(b)), None)
        problem = ck_windows.link_problem(source, base or Path(source.anchor))
        if problem is None:
            kept.append(source)
        else:
            problems.append(problem)
    return kept, problems


def _clear_of_archive(
    found: Iterable[Path], archive: Path
) -> tuple[list[Path], list[str]]:
    """The folders in `found` neither around nor inside `archive`, and a line for the rest."""
    kept, problems = [], []
    resolved = ck_windows.resolved_path(archive)
    for folder in found:
        real = ck_windows.resolved_path(folder)
        if resolved.is_relative_to(real) or real.is_relative_to(resolved):
            problems.append(f"{folder} is not read: it holds or is inside the archive")
        else:
            kept.append(folder)
    return kept, problems


def _read_vendors(
    config: Config,
    env: Mapping[str, str],
    home: Path,
    read_keys: Callable[[], tuple[DumpKey, ...]],
    is_local: Callable[[str], bool],
) -> tuple[list[Path], list[str]]:
    """The vendors' folders for a run, and its problem lines, an unread registry's included."""
    try:
        keys = read_keys()
    except OSError as exc:
        why = exc.strerror or exc
        return [], [f"the LocalDumps registry key cannot be read: {why}"]
    # Windows' own folders are configured already; a second mention is no refusal.
    named, refused = vendor_folders(keys, env, home=home, is_local=is_local)
    new = [folder for folder in named if folder not in config.sources]
    kept, near = _clear_of_archive(new, config.archive)
    return kept, [*refused, *near]


def with_windows(
    config: Config,
    *,
    env: Mapping[str, str],
    home: Path,
    read_keys: Callable[[], tuple[DumpKey, ...]],
    is_local: Callable[[str], bool] = is_local_drive,
) -> Config:
    """`config` with this run's folders: its own checked for links, vendors', and found ones.

    :raises ConfigError: a folder's variable is missing from `env`.
    """
    folders = ck_windows.folders_from_env(env)
    configured, linked = _checked_sources(config, folders, home)
    vendors, refused = _read_vendors(config, env, home, read_keys, is_local)
    sources = configured + vendors
    got = WindowsDiscovery((), ())
    if config.discover_crashpad:
        got = discover(folders)
    extra = tuple(path for _, path in got.found if path not in sources)
    return dataclasses.replace(
        config,
        sources=(*sources, *extra),
        discovered=config.discovered + extra,
        discovered_names=tuple(name for name, _ in got.found),
        unlisted_names=got.unlisted,
        source_problems=(*config.source_problems, *linked, *refused),
        link_bases=(folders.local, folders.roaming, folders.windows, home),
    )

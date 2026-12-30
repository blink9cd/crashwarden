"""Find the folders of minidumps apps keep under Application Support, browsers' included.

Crashpad, the reporter in Chromium and Electron apps, keeps its own minidumps in a folder
named Crashpad, in `completed` once written and in `pending` while waiting to upload; `new`
holds dumps still being written and is never a source. Each app picks where its Crashpad
folder lives, so crashkeep looks for them on every run rather than listing them. No link
is followed anywhere on the way: not `Library`, not Application Support, not a folder below
it, and not a report folder.

A browser's folder is never searched like an app's: its profiles hold browsing data, which
the suite never reads. A folder is a browser's by a known path, a word in its name, or its
layout (a profiles folder or Chromium's `Local State` directly inside it), checked before it
is listed. Its dumps are kept for the crashes alone, under the suite's own
privacy rule (crashkeep.md):

    crashkeep may copy the `.dmp` files from a browser's own crash folders, and crashsieve
    may read their header, exception record, and module list to sign them. Nothing else in
    the suite reads, opens, or uses them, in the browser's folder or in the archive.

So inside a browser's folder crashkeep checks only the crash folders in
`BROWSER_CRASH_FOLDERS`, in the browser's folder itself or, when that holds none, in each
of its immediate subfolders, and lists nothing deeper. Every discovered folder keeps only
`.dmp` files (`ck_run`), so a sidecar such as Firefox's `.extra`, which can hold URLs, is
never copied.

Apple's own data stores (`APPLE_DATA_STORES`, and any data vault) are passed over before
anything else is checked: neither listed, looked into, nor recorded.

A folder discovery cannot list is recorded by its path alone (`Discovery.unlisted`), so
status can name it; nothing inside it is read, and its contents are never recorded. A
folder gone between being found and being listed is not recorded as unlisted.

The walk itself (`walk`) takes its rules as an argument, since `ck_discover_windows` runs the
same one over Windows' folders.

A found folder whose name relative to Application Support holds a control character or DEL
is dropped, not kept: the run record and the agent's plist both refuse such a name, so one
folder any process could create as the user would otherwise make every record malformed.
"""

from __future__ import annotations

import dataclasses
import os
import stat
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ck_config import Config, has_control_character

APP_SUPPORT = Path("Library", "Application Support")
CRASHPAD = "crashpad"
#: Crashpad's folders of finished dumps; `new` is left out on purpose (see above).
REPORT_FOLDERS = ("completed", "pending")
#: Crashpad's one folder of finished dumps on Windows.
WINDOWS_REPORT_FOLDER = "reports"
#: How deep under Application Support a Crashpad folder may sit: three levels covers
#: `<vendor>/<app>/<version>/Crashpad`, the deepest layout seen in practice.
MAX_DEPTH = 3
#: Browser folders, relative to Application Support and case-folded: discovery checks only
#: their crash folders (`BROWSER_CRASH_FOLDERS`) and never searches them.
BROWSER_FOLDERS = frozenset(
    {
        "google/chrome",
        "google/chrome beta",
        "google/chrome dev",
        "google/chrome canary",
        "chromium",
        "bravesoftware",
        "microsoft edge",
        "microsoft edge beta",
        "microsoft edge dev",
        "microsoft edge canary",
        "google/chrome for testing",
        "firefox",
        "mozilla",
        "arc",
        "vivaldi",
        "vivaldi snapshot",
        "com.operasoftware.opera",
        "com.operasoftware.operagx",
        "com.operasoftware.operanext",
        "com.operasoftware.operadeveloper",
        "orion",
        "yandex",
        "thorium",
    }
)
#: Words that, inside any folder's own name (case-folded), mark it as a browser's, at any
#: level, so discovery checks only its crash folders rather than searching it. The words
#: err on purpose toward treating a folder as a browser's, because searching a browser's
#: profile is what the privacy rule above forbids. A browser whose name holds none of them
#: is caught by its layout instead (`BROWSER_LAYOUT_NAMES`), when it keeps one of those.
BROWSER_MARKER_WORDS = (
    "chrome",
    "chromium",
    "browser",
    "firefox",
    "mozilla",
    "opera",
    "vivaldi",
)


#: Names whose presence directly inside a folder marks it as a browser's, whatever the
#: folder is called, so a fork or a new browser is not searched like an app: Firefox and
#: the browsers built on it keep `Profiles` and `profiles.ini` there, and Chromium and the
#: browsers built on it keep `Local State` beside their profiles, or keep them under `User
#: Data`. Each name is only looked up, never opened or listed; an app keeping one of them
#: is checked as a browser is, which errs toward the privacy rule above.
BROWSER_LAYOUT_NAMES = ("Profiles", "profiles.ini", "Local State", "User Data")


#: The crash folders checked inside a browser's folder, relative to it or to one of its
#: immediate subfolders: Crashpad's finished and waiting dumps (Chromium browsers), and
#: Firefox's own reporter's waiting ones. Nothing else in a browser's folder is looked at.
BROWSER_CRASH_FOLDERS = (
    Path("Crashpad", "completed"),
    Path("Crashpad", "pending"),
    Path("Crash Reports", "pending"),
)


#: Apple's own data stores under Application Support, relative to it and case-folded:
#: Contacts, call history, FaceTime, usage history, device backups and the like. macOS
#: closes each to an app without Contacts or Full Disk Access, and none is a crash folder
#: (Apple's processes report through DiagnosticReports, a configured source), so discovery
#: passes over them without listing or looking into them. That keeps status naming only
#: folders nobody expected, and keeps these personal stores unsearched whatever grants the
#: agent is later given. Matched by path, so an app's own same-named folder is searched.
APPLE_DATA_STORES = frozenset(
    {
        "addressbook",
        "callhistorydb",
        "callhistorytransactions",
        "clouddocs",
        "differentialprivacy",
        "facetime",
        "fileprovider",
        "knowledge",
        "mobilesync",
        "com.apple.avfoundation/frecents",
        "com.apple.sharedfilelist",
    }
)
#: The name ending of a macOS data vault, a folder the system closes to every app without
#: a private Apple entitlement, Full Disk Access included; passed over at any level.
DATA_VAULT_SUFFIX = ".dv"


@dataclass(frozen=True)
class Discovery:
    """What one discovery saw: the crash folders it found, and the folders it could not list.

    Both are sorted. An unlisted folder is named by path only; nothing in it was read.
    """

    found: tuple[Path, ...]
    unlisted: tuple[Path, ...]


@dataclass(frozen=True)
class WalkRules:
    """What one system's folders look like to `walk`. Each check takes a folder and the root."""

    #: The folders of finished dumps directly inside a Crashpad folder.
    report_folders: tuple[str, ...]
    #: A private store to pass over, decided from names alone.
    passed_over: Callable[[Path, Path], bool]
    #: A browser's folder, which is never searched like an app's.
    is_browser: Callable[[Path, Path], bool]
    #: A browser folder's crash folders; one it could not list is added to the list given.
    browser_folders: Callable[[Path, list[Path]], list[Path]]


def _is_real_folder(path: Path) -> bool:
    """Whether `path` is a folder itself, not a link to one; False when it cannot be read.

    A Windows junction is a link too, though its mode says it is a plain folder.
    """
    try:
        return stat.S_ISDIR(path.lstat().st_mode) and not os.path.isjunction(path)
    except OSError:
        return False


def _is_apple_store(child: Path, root: Path) -> bool:
    """Whether `child`, a folder under `root`, is an Apple data store to pass over unlisted.

    By its path (`APPLE_DATA_STORES`) or a data vault's name ending (`DATA_VAULT_SUFFIX`),
    decided from names alone, so nothing inside `child` is listed or looked up.
    """
    if child.relative_to(root).as_posix().casefold() in APPLE_DATA_STORES:
        return True
    return child.name.casefold().endswith(DATA_VAULT_SUFFIX)


def _is_browser(child: Path, root: Path) -> bool:
    """Whether `child`, a folder under `root`, belongs to a browser and must not be searched.

    By its path (`BROWSER_FOLDERS`), a word in its name (`BROWSER_MARKER_WORDS`), or its
    layout (`BROWSER_LAYOUT_NAMES`), checked before `child` is ever listed.
    """
    if child.relative_to(root).as_posix().casefold() in BROWSER_FOLDERS:
        return True
    return is_marked(child)


def is_marked(child: Path) -> bool:
    """Whether `child`'s own name or layout marks it as a browser's, whatever its path."""
    name = child.name.casefold()
    if any(word in name for word in BROWSER_MARKER_WORDS):
        return True
    # lexists, not exists: a link at the name marks the layout too, and is not followed.
    return any(os.path.lexists(child / entry) for entry in BROWSER_LAYOUT_NAMES)


def _subfolders(folder: Path, unlisted: list[Path]) -> list[Path]:
    """`folder`'s real subfolders, links not followed; none when it cannot be listed.

    An app folder this user cannot list is another program's business, not a failure of
    crashkeep's: passing over it keeps one locked folder from stopping every run. Such a
    folder is recorded in `unlisted`, by its path, so status can name it; nothing in it is
    read. A folder gone since it was found is not recorded as unlisted: nothing refused it.
    """
    try:
        with os.scandir(folder) as entries:
            return sorted(
                Path(e.path)
                for e in entries
                if e.is_dir(follow_symlinks=False) and not e.is_junction()
            )
    except FileNotFoundError:
        return []
    except OSError:
        unlisted.append(folder)
        return []


def _real_chain(base: Path, relative: Path) -> Path | None:
    """`base / relative` when every component below `base` is a real folder, else None.

    Each component is checked with `lstat`, so a link is refused at every component along
    the way, the intermediate ones included.
    """
    path = base
    for part in relative.parts:
        path = path / part
        if not _is_real_folder(path):
            return None
    return path


def crash_folders_in(
    base: Path, known: tuple[Path, ...] = BROWSER_CRASH_FOLDERS
) -> list[Path]:
    """The `known` crash folders that exist as real folders under `base`, none listed."""
    chains = (_real_chain(base, relative) for relative in known)
    return [path for path in chains if path is not None]


def _browser_crash_folders(browser: Path, unlisted: list[Path]) -> list[Path]:
    """A browser folder's own crash folders, else those of its immediate subfolders.

    Only the browser folder's own names are ever listed. Its subfolders are checked only
    when it holds no crash folder itself (Brave keeps its under `Brave-Browser`, Arc under
    `User Data`), so a browser with its own, as Chrome has, never has its profile folders
    looked into.
    """
    own = crash_folders_in(browser)
    if own:
        return own
    children = _subfolders(browser, unlisted)
    return [path for child in children for path in crash_folders_in(child)]


_MACOS_RULES = WalkRules(
    REPORT_FOLDERS, _is_apple_store, _is_browser, _browser_crash_folders
)


def discover(home: Path) -> Discovery:
    """Every crash folder of minidumps under Application Support, browsers' searched narrowly.

    For an app: each `completed` and `pending` of a Crashpad folder up to `MAX_DEPTH` deep.
    For a browser: only its `BROWSER_CRASH_FOLDERS` (see `_browser_crash_folders`). Each
    folder on the way that could not be listed is named in `unlisted`.
    """
    return walk(home / APP_SUPPORT, _MACOS_RULES)


def walk(root: Path, rules: WalkRules) -> Discovery:
    """Every crash folder below `root` by `rules`, a Crashpad folder up to `MAX_DEPTH` deep.

    A found folder whose relative name holds a control character is dropped (see the module
    docstring).
    """
    # Checked one component at a time, so a linked `Library` is refused as well.
    if not (_is_real_folder(root.parent) and _is_real_folder(root)):
        return Discovery((), ())
    found: list[Path] = []
    unlisted: list[Path] = []
    frontier = [(root, 0)]
    while frontier:
        folder, depth = frontier.pop()
        for child in _subfolders(folder, unlisted):
            # Before the browser check, whose layout lookups would look inside the store.
            if rules.passed_over(child, root):
                continue
            if rules.is_browser(child, root):
                found.extend(rules.browser_folders(child, unlisted))
                continue
            if child.name.casefold() == CRASHPAD:
                found.extend(
                    child / name
                    for name in rules.report_folders
                    if _is_real_folder(child / name)
                )
            # A folder `MAX_DEPTH` levels down is still searched for a Crashpad child,
            # so `<vendor>/<app>/<version>/Crashpad` is found and one level more is not.
            elif depth + 1 <= MAX_DEPTH:
                frontier.append((child, depth + 1))
    # A name the record cannot carry is dropped here, so sources and names stay one set.
    kept = (
        p for p in found if not has_control_character(p.relative_to(root).as_posix())
    )
    return Discovery(tuple(sorted(kept)), tuple(sorted(unlisted)))


def crashpad_sources(home: Path) -> tuple[Path, ...]:
    """The crash folders `discover` finds under `home`'s Application Support."""
    return discover(home).found


def relative_name(path: Path, home: Path) -> str:
    """`path` as the records name it: POSIX, relative to `home`'s Application Support.

    Application Support itself is `.`, the one name a record takes that has no parts.
    """
    return path.relative_to(home / APP_SUPPORT).as_posix()


def with_discovered(config: Config, *, home: Path) -> Config:
    """`config` with each discovered folder appended to its sources, unless discovery is off.

    The appended folders are also recorded as `discovered`, which keeps only minidumps; a
    folder already configured is not repeated and keeps its configured behavior. Every
    folder found, configured or not, and every folder discovery could not list, is named
    relative to Application Support in `discovered_names` and `unlisted_names`, for the
    run record.
    """
    if not config.discover_crashpad:
        return config
    got = discover(home)
    extra = tuple(path for path in got.found if path not in config.sources)
    return dataclasses.replace(
        config,
        sources=config.sources + extra,
        discovered=config.discovered + extra,
        discovered_names=tuple(relative_name(p, home) for p in got.found),
        unlisted_names=tuple(relative_name(p, home) for p in got.unlisted),
    )

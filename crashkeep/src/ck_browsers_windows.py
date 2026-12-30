"""Which folders and dumps on Windows are a browser's, by the privacy rule in `ck_discover`.

A browser's folder is never listed: only the fixed paths in `BROWSER_CRASH_FOLDERS` are looked
up in it. A dump of a browser is copied whole or not at all: an excerpt would mean reading the
threads and the memory in it, which the rule allows nobody.
"""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

import ck_discover
import ck_windows

#: How the name of Edge's folder starts, case-folded, where packaged apps keep their data.
_PACKAGED_EDGE = "microsoft.microsoftedge"
#: Browser folders by path, relative to a root and case-folded: macOS's, plus those Windows
#: names differently that hold no marker word.
BROWSER_FOLDERS = ck_discover.BROWSER_FOLDERS | {
    "microsoft/edge",
    "microsoft/edge beta",
    "microsoft/edge dev",
    "microsoft/edge sxs",
    "microsoft/internet explorer",
}
#: Crash folders below one browser's own folder: Crashpad's, in it or in its `User Data`,
#: and Firefox's.
_CRASHES = (
    Path("Crashpad", ck_discover.WINDOWS_REPORT_FOLDER),
    Path("User Data", "Crashpad", ck_discover.WINDOWS_REPORT_FOLDER),
    Path("Crash Reports", "pending"),
)
#: Browsers that sit one level below their vendor's folder, which is itself never listed.
_PRODUCTS = (
    "Firefox",
    "Brave-Browser",
    "Brave-Browser-Beta",
    "Brave-Browser-Nightly",
    "Opera Stable",
    "Opera GX Stable",
    "YandexBrowser",
)
#: Every path looked up below a browser's folder; nothing else in it is.
BROWSER_CRASH_FOLDERS = (
    *_CRASHES,
    *(Path(product) / crashes for product in _PRODUCTS for crashes in _CRASHES),
)
#: Words in a dump's name, case-folded, that say its program is a browser: Windows names one
#: for its program (`chrome.exe.1234.dmp`) and keeps it with every other program's.
_PROGRAM_WORDS = (
    *ck_discover.BROWSER_MARKER_WORDS,
    "brave",
    "floorp",
    "iexplore",
    "librewolf",
    "microsoftedge",
    "msedge",
    "palemoon",
    "seamonkey",
    "thorium",
    "waterfox",
)
#: Browsers whose whole name is too short to look for inside another.
_PROGRAMS = frozenset({"arc", "zen"})


def relative(child: Path, root: Path) -> str:
    """`child`'s path below `root`, in the form the sets above are written in."""
    return child.relative_to(root).as_posix().casefold()


def is_browser(folder: Path) -> bool:
    """Whether `folder` is a browser's wherever it is: packaged Edge, or by its marks."""
    packaged = folder.parent.name.casefold() == "packages"
    if packaged and folder.name.casefold().startswith(_PACKAGED_EDGE):
        return True
    return ck_discover.is_marked(folder)


def _is_browser_anywhere(folder: Path) -> bool:
    """Whether `folder` is a browser's, wherever it is: its last parts match, or its marks.

    A vendor's folder need not be below a root discovery searches, so any ancestor may be
    the one the listed path is relative to.
    """
    listed = any(relative(folder, root) in BROWSER_FOLDERS for root in folder.parents)
    return listed or is_browser(folder)


def _browser_around(path: Path, bases: Iterable[Path]) -> Path | None:
    """The outermost browser's folder that is `path` or holds it, if there is one.

    The parts of a base are the account's own, not a browser's.
    """
    current = next((b for b in bases if path.is_relative_to(b)), Path(path.anchor))
    for part in path.relative_to(current).parts:
        current = current / part
        if _is_browser_anywhere(current):
            return current
    return None


def reads_a_browser(path: Path, bases: Iterable[Path]) -> bool:
    """Whether `path` is in a browser's folder and is not one of its known crash folders.

    A crash folder's name deep inside a profile does not pass.
    """
    browser = _browser_around(path, bases)
    if browser is None:
        return False
    return path not in {browser / known for known in BROWSER_CRASH_FOLDERS}


def is_browser_dump(dump: Path, bases: Iterable[Path]) -> bool:
    """Whether `dump` is a browser's, by its name or by a folder around it.

    Its folder is judged as written and as Windows resolves it, below one of `bases` as
    `reads_a_browser` is.

    :raises OSError: Windows does not say where the folder leads.
    """
    name = dump.name.casefold()
    if name.partition(".")[0] in _PROGRAMS or any(w in name for w in _PROGRAM_WORDS):
        return True
    known = tuple(bases)
    if _browser_around(dump.parent, known) is not None:
        return True
    real = ck_windows.resolved_path(dump.parent)
    return _browser_around(real, map(ck_windows.resolved_path, known)) is not None

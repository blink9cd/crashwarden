"""Where the sweep page may be written, and its atomic, private write.

The page holds report text, so it is written 0600 wherever it lands, and only through an
atomic replace: a link planted at the target is replaced, never followed. The default page
sits in crashsieve's private state folder, which is refused, like `--to`, when it lies in a
git work tree (a `--state` or XDG state home pointed into a checkout would otherwise put
report text where it could be committed). A `--to` target is checked first: never inside a
git work tree (a page there could be committed), never into a folder that does not exist
(nothing here creates one), and never over anything but a regular file that already starts
with the page's fixed opening, so `--to` cannot clobber someone else's file. That opening
is read without following a link or waiting on a pipe, so one swapped in after the type
check is refused too, never followed or hung on. Only the
opening's build-stable part is compared (`STABLE_OPENING`, up to the style hash), so a later
build with another style can still replace a page an earlier one wrote. A `--to` write runs
the same check again just before the atomic swap, so a target that changed while the page
was built is refused rather than replaced.

``cs_libs.install`` must run before this module is imported.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Final

import atomic_write
from cs_page_render import PAGE_OPENING
from cs_read import read_head

PAGE_NAME: Final = "sweep.html"
PAGE_MODE: Final = 0o600
#: A work tree's marker: a folder in a main checkout, a file in a linked worktree.
_GIT_MARKER: Final = ".git"
_HASH_LEAD: Final = "sha256-"
#: The page's opening up to and including `sha256-`: the part every build shares, since the
#: style hash after it changes whenever the style does.
STABLE_OPENING: Final = PAGE_OPENING[: PAGE_OPENING.index(_HASH_LEAD) + len(_HASH_LEAD)]
_OPENING_BYTES: Final = STABLE_OPENING.encode("utf-8")


class PageTargetError(OSError):
    """A `--to` target the page must not be written to; the message names the reason."""


def default_page(state: Path) -> Path:
    """The default page: `PAGE_NAME` in the state folder `state`."""
    return state / PAGE_NAME


def _holds_marker(folder: Path) -> bool:
    """True when `folder` or any ancestor holds a `.git` entry of any kind."""
    return any(
        os.path.lexists(place / _GIT_MARKER) for place in (folder, *folder.parents)
    )


def inside_work_tree(path: Path) -> bool:
    """True when `path` or any ancestor holds a `.git` folder or file.

    Both the path as given (made absolute) and its resolved form are checked, so a symlink
    into a work tree counts too.
    """
    given = path.absolute()
    return _holds_marker(given) or _holds_marker(given.resolve())


def _starts_with_opening(path: Path) -> bool:
    """True when the file at `path` begins with the page's build-stable opening.

    Read through `cs_read.read_head`, never through a link and never waiting on a FIFO:
    the type checks before it can be raced, so a link or a pipe swapped in after them is
    refused here like a foreign file rather than followed or waited on forever.
    """
    try:
        head = read_head(path, len(_OPENING_BYTES))
    except OSError:
        return False
    return head == _OPENING_BYTES


def _refuse_work_tree(path: Path) -> None:
    """Refuse *path* when its folder is in a git work tree, where it could be committed.

    :raises PageTargetError: the folder or an ancestor holds a `.git` entry.
    """
    if inside_work_tree(path.absolute().parent):
        raise PageTargetError(f"refusing {path}: it is inside a git work tree")


def check_default(path: Path) -> None:
    """Refuse the default page *path* when its state folder is in a git work tree.

    Run before the state folder is made, so a refusal creates nothing in the tree.

    :raises PageTargetError: the state folder or an ancestor holds a `.git` entry.
    """
    _refuse_work_tree(path)


def check_target(path: Path) -> None:
    """Refuse a `--to` target the page must not be written to.

    :raises PageTargetError: the target's folder is in a git work tree or is not an existing
        folder, or an existing target is a link, not a regular file, or not an earlier page.
    """
    _refuse_work_tree(path)
    parent = path.absolute().parent
    if not parent.is_dir():
        raise PageTargetError(f"refusing {path}: {parent} is not an existing folder")
    if not os.path.lexists(path):
        return
    if path.is_symlink() or not path.is_file():
        raise PageTargetError(f"refusing {path}: it exists and is not a regular file")
    if not _starts_with_opening(path):
        raise PageTargetError(
            f"refusing {path}: it does not begin with the sweep page's opening"
        )


def _recheck(path: Path) -> Callable[[Path], bool]:
    """A `before_rename` hook running `check_target(path)`; a refusal raises through it."""

    def check(staging: Path) -> bool:
        del staging  # the finished page is not in question, only the target
        check_target(path)
        return True

    return check


def write_page(path: Path, page: str, *, recheck: bool = False) -> None:
    """Replace `path` with `page` atomically, mode 0600; its folder must already exist.

    With `recheck`, `check_target(path)` runs again on the finished staging file, just
    before the swap, so the only window left is the rename itself.

    :raises PageTargetError: `recheck` found the target no longer allowed; it is unchanged.
    :raises OSError: the folder is missing or the write fails.
    """
    hook = _recheck(path) if recheck else None
    atomic_write.replace_text(path, page, mode=PAGE_MODE, before_rename=hook)

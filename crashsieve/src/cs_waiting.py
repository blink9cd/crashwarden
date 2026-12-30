"""The waiting list beside the sweep page: `waiting.json`, for a client to show.

It is built from the same page model as the page, at the same instant, and written after
the page, so a reader never sees a list newer than the page it points to. It holds each
group's count (but Simulated's, as a simulated dump is no crash, and the bucket groups',
as their runs need no look) and the newest waiting
signatures (bursts are counted, never listed), each with its process shown and clipped
exactly as the page shows it, so the file carries no control, bidi or invisible character
the page would have spelled out. Everything that waits is also named, listed or not: each
signature with its report count, and each burst's id, so a client that was told "seen" can
tell what is new. `newest` gives each signature's last report, since a count that drops and
rises says nothing. Past the byte cap the times go first, then the last names, bursts before
signatures, and the names then fall short of the waiting count. The JSON is ASCII
only, bounded in rows and in bytes, and written 0600 by an atomic replace, like the page.

A target is refused when it is a link or anything but a regular file, or an existing file
that does not open as an earlier waiting list does or is over the list's cap, so the list
never replaces someone else's file. The target is read without blocking, so a pipe put
in its place cannot hang the run.

``cs_libs.install`` must run before this module is imported.
"""

from __future__ import annotations

import itertools
import json
import os
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Final

import atomic_write
from cs_error import short_error
from cs_page_model import (
    BUCKET_GROUPS,
    SIMULATED,
    WAITING,
    Group,
    PageModel,
    SignatureView,
)
from cs_page_text import FIELD_CAP, shown_clipped
from cs_page_write import PAGE_MODE, PageTargetError
from cs_party import party_label

WAITING_NAME: Final = "waiting.json"
#: The most waiting signatures listed; the rest are only counted.
WAITING_ROWS: Final = 20
#: The whole file's bound; rows are dropped from the end until the document fits.
WAITING_MAX_BYTES: Final = 64 * 1024
#: How every document opens: `json.dumps(indent=2)` of a dict whose first key is format.
WAITING_OPENING: Final = '{\n  "format": 1,'
_FORMAT: Final = 1
_INDENT: Final = 2
_OPENING_BYTES: Final = WAITING_OPENING.encode("ascii")
#: The groups the list never counts: Simulated's dumps are no crash, and the bucket
#: groups hold runs their owners started, so the list stays "needs a look" alone.
_UNCOUNTED: Final = frozenset((SIMULATED, *(key for key, _ in BUCKET_GROUPS)))

#: One listed row, as JSON-ready values.
_Row = dict[str, str | int | None]
#: A named thing and its value in the file.
_Named = tuple[tuple[str, int | str], ...]
#: Each named signature with its report count, each named burst's id, and each named
#: signature's last report, as an ISO time.
_Names = tuple[_Named, tuple[str, ...], _Named]
_NO_NAMES: Final[_Names] = ((), (), ())
#: What a name's line adds around it: four spaces, a comma, and the line's end.
_NAME_EXTRA: Final = 2 * _INDENT + 2
#: What a list adds once it holds a name: a line end and its closing indent.
_LIST_EXTRA: Final = 1 + _INDENT


def waiting_path(page: Path) -> Path:
    """Where the waiting list for the page at `page` goes: beside it."""
    return page.with_name(WAITING_NAME)


def _row(view: SignatureView) -> _Row:
    """One waiting signature as a row, its process and error clipped as the page does."""
    process = shown_clipped(view.process, FIELD_CAP)
    error = shown_clipped(short_error(view.exception, view.signal), FIELD_CAP)
    last = None if view.last_instant is None else view.last_instant.isoformat()
    return {
        "signature": view.signature,
        "process": process,
        "reports": view.count,
        "grew_from": view.grown_from,
        "last": last,
        "size": view.size,
        "severity": view.size,
        "party": view.party,
        "party_label": party_label(view.party),
        "error": error,
    }


def _dumped(
    model: PageModel, built: datetime, rows: list[_Row], names: _Names = _NO_NAMES
) -> str:
    """The document for `model` listing `rows`, format first so it opens as expected."""
    signatures, bursts, newest = names
    document = {
        "format": _FORMAT,
        "built": built.isoformat(),
        "groups": {g.key: g.count for g in model.groups if g.key not in _UNCOUNTED},
        "waiting": rows,
        "signatures": dict(signatures),
        "bursts": list(bursts),
        "newest": dict(newest),
    }
    return json.dumps(document, indent=_INDENT, ensure_ascii=True) + "\n"


def _fitting(lines: list[str], room: int) -> tuple[int, int]:
    """How many of `lines` fit in `room` characters, in order, and the room they leave."""
    ends = [
        end
        for end in itertools.accumulate(len(line) + _NAME_EXTRA for line in lines)
        if end <= room
    ]
    return len(ends), room - (ends[-1] if ends else 0)


def _entries(named: _Named) -> list[str]:
    """Each of `named` as the file writes it, without its indent and comma."""
    return [f"{json.dumps(name)}: {json.dumps(value)}" for name, value in named]


def _names(waiting: Group, room: int) -> _Names:
    """Every waiting signature and burst, then the times, as many as `room` more characters hold.

    Each takes a line of its own, indented twice, with a comma; the lines that open and
    close the three lists are counted once.
    """
    known = [(v.signature, v.count, v.last_instant) for v in waiting.signatures]
    known += waiting.hidden_signatures
    counts: _Named = tuple((name, count) for name, count, _last in known)
    bursts = [burst.burst_id for burst in waiting.bursts] + [*waiting.hidden_bursts]
    lines = _entries(counts) + [json.dumps(burst) for burst in bursts]
    fitting, left = _fitting(lines, room - 3 * _LIST_EXTRA)
    newest: _Named = tuple(
        (name, last.isoformat())
        for name, _count, last in known[:fitting]
        if last is not None
    )
    return (
        counts[:fitting],
        tuple(bursts[: max(0, fitting - len(counts))]),
        newest[: _fitting(_entries(newest), left)[0]],
    )


def waiting_document(model: PageModel, *, built: datetime) -> str:
    """The waiting list for `model`, built at `built`: at most `WAITING_ROWS` newest rows.

    `built` is passed as an instant because the model keeps only its display text. When
    the document would pass `WAITING_MAX_BYTES`, rows go from the end, the oldest first,
    until it fits; the counts always stay. The names take what room the rows leave.
    """
    (waiting,) = [group for group in model.groups if group.key == WAITING]
    rows = [_row(view) for view in waiting.signatures[:WAITING_ROWS]]
    text = _dumped(model, built, rows)
    # ASCII only, so its length in characters is its length in bytes.
    while rows and len(text) > WAITING_MAX_BYTES:
        rows.pop()
        text = _dumped(model, built, rows)
    names = _names(waiting, WAITING_MAX_BYTES - len(text))
    return _dumped(model, built, rows, names)


def _starts_with_opening(path: Path) -> bool:
    """True when the file at `path` begins with the waiting list's opening.

    Read through `read_bytes_nofollow`, which opens nonblocking and without following a
    link, and checks the open descriptor: a pipe or link put in the file's place after
    the caller's type check is refused, never waited on. An earlier list is never over
    `WAITING_MAX_BYTES`, so a larger file is refused too.

    :raises PageTargetError: the path no longer names a plain file within the cap.
    """
    try:
        data = atomic_write.read_bytes_nofollow(path, max_bytes=WAITING_MAX_BYTES).data
    except atomic_write.ReadRefused as refusal:
        raise PageTargetError(f"refusing {path}: {refusal}") from None
    return data.startswith(_OPENING_BYTES)


def check_waiting_target(path: Path) -> None:
    """Refuse a waiting-list target that must not be replaced; a missing one is allowed.

    The folder is the page's, already checked with it, so only the file itself is judged.

    :raises PageTargetError: the target is a link or not a regular file, or an existing
        file that is not an earlier waiting list (over the list's cap included).
    """
    if not os.path.lexists(path):
        return
    if path.is_symlink() or not path.is_file():
        raise PageTargetError(f"refusing {path}: it exists and is not a regular file")
    if not _starts_with_opening(path):
        raise PageTargetError(
            f"refusing {path}: it does not begin with the waiting list's opening"
        )


def _recheck(path: Path) -> Callable[[Path], bool]:
    """A `before_rename` hook running `check_waiting_target(path)`; a refusal raises."""

    def check(staging: Path) -> bool:
        del staging  # the finished list is not in question, only the target
        check_waiting_target(path)
        return True

    return check


def write_waiting(path: Path, text: str, *, recheck: bool = False) -> None:
    """Replace `path` with `text` atomically, mode 0600; its folder must already exist.

    With `recheck`, `check_waiting_target(path)` runs again just before the swap.

    :raises PageTargetError: `recheck` found the target no longer allowed; it is unchanged.
    :raises OSError: the folder is missing or the write fails.
    """
    hook = _recheck(path) if recheck else None
    atomic_write.replace_text(path, text, mode=PAGE_MODE, before_rename=hook)

"""The tray state file beside the sweep page: `tray.json`, for `tray_kit` to show.

Built from the same `PageModel` and `Health` rows as `sweep.html` at the same instant,
and written after `sweep.html` and `waiting.json` in the default state folder so a tray
reader never sees a tray file newer than the page it opens. Emits format-1 ASCII JSON
matching `tray_kit/tray_contract.md`, written 0600 by an atomic replace.

A target is refused when it is a link or anything but a regular file, or an existing file
that does not open as an earlier tray file does or is over the cap, so the tray writer
never replaces someone else's file.

``cs_libs.install`` must run before this module is imported.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Final

import atomic_write
from cs_page_health import ATTENTION, HEALTHY, UNJUDGED, Health
from cs_page_model import UNREADABLE, WAITING, Group, PageModel
from cs_page_text import FIELD_CAP, shown_clipped
from cs_page_write import PAGE_MODE, PageTargetError

TRAY_NAME: Final = "tray.json"
#: The whole file's bound; an earlier tray file is never larger than this.
TRAY_MAX_BYTES: Final = 64 * 1024
#: How every document opens: `json.dumps(indent=2)` of a dict whose first key is format.
TRAY_OPENING: Final = '{\n  "format": 1,'
_FORMAT: Final = 1
_INDENT: Final = 2
_OPENING_BYTES: Final = TRAY_OPENING.encode("ascii")
#: Maximum waiting process names listed inline in the finding row before "+N more".
_MAX_WAITING_NAMES: Final = 3

#: One attention item in the tray contract: `{"severity": ..., "text": ...}` (with optional `"count"`).
_AttentionItem = dict[str, str | int]


def tray_path(page: Path) -> Path:
    """Where the tray file for the page at `page` goes: beside it."""
    return page.with_name(TRAY_NAME)


def _plural(count: int, singular: str, plural: str) -> str:
    """Return `singular` for 1, else `plural`."""
    return singular if count == 1 else plural


def _health_item(item: Health) -> _AttentionItem | None:
    """Map one agent `Health` row to a tray attention item, or None when healthy."""
    if item.off:
        return {"severity": "info", "text": f"{item.name}: {item.line}"}
    if item.code == HEALTHY:
        return None
    if item.code == UNJUDGED:
        severity = "failed"
    elif item.code == ATTENTION:
        severity = "attention"
    else:
        severity = "unknown"
    return {"severity": severity, "text": f"{item.name}: {item.line}"}


def _waiting_names(group: Group) -> list[str]:
    """Return unique sanitized, clipped process names from waiting signatures and bursts."""
    raw = [
        *(
            shown_clipped(sig.process.strip(), FIELD_CAP)
            for sig in group.signatures
            if sig.process.strip()
        ),
        *(
            shown_clipped(burst.process.strip(), FIELD_CAP)
            for burst in group.bursts
            if burst.process.strip()
        ),
    ]
    return list(dict.fromkeys(name for name in raw if name))


def _format_names(names: list[str], *, limit: int = _MAX_WAITING_NAMES) -> str:
    """Format up to `limit` process names as a parenthesized suffix."""
    if not names or limit <= 0:
        return ""
    shown = ", ".join(names[:limit])
    extra = len(names) - limit
    if extra > 0:
        return f" ({shown}, +{extra} more)"
    return f" ({shown})"


def _waiting_item(
    group: Group, *, name_limit: int = _MAX_WAITING_NAMES
) -> _AttentionItem | None:
    """Summarize waiting signatures and bursts as one finding item, or None when empty."""
    sigs = len(group.signatures) + len(group.hidden_signatures)
    bursts = len(group.bursts) + len(group.hidden_bursts)
    if sigs == 0 and bursts == 0:
        return None
    if sigs > 0 and bursts > 0:
        text = (
            f"{sigs} waiting {_plural(sigs, 'signature', 'signatures')}, "
            f"{bursts} {_plural(bursts, 'burst', 'bursts')}"
        )
    elif sigs > 0:
        text = f"{sigs} waiting {_plural(sigs, 'signature', 'signatures')}"
    else:
        text = f"{bursts} waiting {_plural(bursts, 'burst', 'bursts')}"
    text += _format_names(_waiting_names(group), limit=name_limit)
    return {"severity": "finding", "text": text, "count": sigs + bursts}


def _unreadable_item(group: Group) -> _AttentionItem | None:
    """Summarize unreadable files as one attention item, or None when empty."""
    if group.count == 0:
        return None
    return {
        "severity": "attention",
        "text": f"{group.count} unreadable {_plural(group.count, 'file', 'files')}",
        "count": group.count,
    }


def _build_attention(
    model: PageModel, health: tuple[Health, ...], *, name_limit: int
) -> list[_AttentionItem]:
    """Build the ordered attention list with at most `name_limit` waiting names."""
    attention: list[_AttentionItem] = []
    for item in health:
        mapped = _health_item(item)
        if mapped is not None:
            attention.append(mapped)
    for group in model.groups:
        if group.key == WAITING:
            row = _waiting_item(group, name_limit=name_limit)
            if row is not None:
                attention.append(row)
        elif group.key == UNREADABLE:
            row = _unreadable_item(group)
            if row is not None:
                attention.append(row)
    return attention


def _render_document(built: datetime, attention: list[_AttentionItem]) -> str:
    """Serialize the format-1 tray document as ASCII JSON."""
    document = {
        "format": _FORMAT,
        "built": built.isoformat(),
        "attention": attention,
    }
    return json.dumps(document, indent=_INDENT, ensure_ascii=True) + "\n"


def tray_document(
    model: PageModel, health: tuple[Health, ...], *, built: datetime
) -> str:
    """Build the format-1 `tray.json` string for `model` and `health`, built at `built`.

    `built` must be timezone-aware so its ISO 8601 form carries a UTC offset as required
    by `tray_contract.md`. Output is capped to `TRAY_MAX_BYTES` by dropping trailing
    waiting process names first, then trailing attention rows if still over the cap.
    """
    for name_limit in range(_MAX_WAITING_NAMES, -1, -1):
        attention = _build_attention(model, health, name_limit=name_limit)
        rendered = _render_document(built, attention)
        if len(rendered.encode("ascii")) <= TRAY_MAX_BYTES:
            return rendered
    while attention and len(rendered.encode("ascii")) > TRAY_MAX_BYTES:
        attention.pop()
        rendered = _render_document(built, attention)
    return rendered


def _starts_with_opening(path: Path) -> bool:
    """True when the file at `path` begins with the tray file's opening.

    Read through `read_bytes_nofollow`, which opens nonblocking and without following a
    link, and checks the open descriptor: a pipe or link put in the file's place after
    the caller's type check is refused, never waited on.

    :raises PageTargetError: the path no longer names a plain file within the cap.
    """
    try:
        data = atomic_write.read_bytes_nofollow(path, max_bytes=TRAY_MAX_BYTES).data
    except atomic_write.ReadRefused as refusal:
        raise PageTargetError(f"refusing {path}: {refusal}") from None
    return data.startswith(_OPENING_BYTES)


def check_tray_target(path: Path) -> None:
    """Refuse a tray target that must not be replaced; a missing one is allowed.

    :raises PageTargetError: the target is a link or not a regular file, or an existing
        file that is not an earlier tray file (over the cap included).
    """
    if not os.path.lexists(path):
        return
    if path.is_symlink() or not path.is_file():
        raise PageTargetError(f"refusing {path}: it exists and is not a regular file")
    if not _starts_with_opening(path):
        raise PageTargetError(
            f"refusing {path}: it does not begin with the tray file's opening"
        )


def _recheck(path: Path) -> Callable[[Path], bool]:
    """A `before_rename` hook running `check_tray_target(path)`; a refusal raises."""

    def check(staging: Path) -> bool:
        del staging  # the finished file is not in question, only the target
        check_tray_target(path)
        return True

    return check


def write_tray(path: Path, text: str, *, recheck: bool = False) -> None:
    """Replace `path` with `text` atomically, mode 0600; its folder must already exist.

    With `recheck`, `check_tray_target(path)` runs again just before the swap.

    :raises PageTargetError: `recheck` found the target no longer allowed; it is unchanged.
    :raises OSError: the folder is missing or the write fails.
    """
    hook = _recheck(path) if recheck else None
    atomic_write.replace_text(path, text, mode=PAGE_MODE, before_rename=hook)

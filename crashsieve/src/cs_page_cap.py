"""The sweep page fitted to its byte cap: details dropped first, then rows, Waiting's last.

Past ``PAGE_CAP``, report details go group by group in ``DROP_ORDER`` (each signature's
reports and sample stack, each entry row's sample stack and signature list, and the
unreadable files' and simulated dumps' rows), and each group that lost some says so.
Simulated is first in the order, since its dumps are no crash. If the page
is still over, rows go too: oldest first, in the same order, so Waiting's rows go only when
no other group has one left. Each group then says how many rows it does not show, and the
page says rows were left out; the session line and ``--mode sweep`` still list every finding.

The page is never rendered whole just to be measured. A page is its shell plus one panel per
group, joined by constants, so each group's panel is measured once per state (whole, details
dropped, rows dropped) part by part, stopping as soon as it passes the budget, and the page
is assembled once from the states chosen. A hostile flood therefore costs a small, fixed
number of passes, each bounded by the cap, not one whole render per group dropped.

``cs_libs.install`` must run before this module is imported.
"""

from __future__ import annotations

import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from typing import Final

import cs_page_render as render
from cs_page_health import Health
from cs_page_model import (
    GROUPS,
    LAB_AGENT,
    SILENT_BUCKETS,
    SIMULATED,
    UNREADABLE,
    WAITING,
    EntryView,
    Group,
    PageModel,
    SignatureView,
)
from cs_page_text import Markup

#: The most bytes the page may take, in UTF-8.
PAGE_CAP: Final = 4 * 1024 * 1024
#: The groups whose place in the drop order is fixed: Simulated goes first, as no crash,
#: then the bucket groups, as runs their owners started; Unreadable and then Waiting go
#: last, as what most needs a look.
_FIRST: Final = (SIMULATED, SILENT_BUCKETS, LAB_AGENT)
_LAST: Final = (UNREADABLE, WAITING)


def drop_order(keys: Sequence[str]) -> tuple[str, ...]:
    """The order the groups `keys` lose details, then rows: every key, each once.

    Simulated first, then Silent buckets and Lab and agent runs, then every other group in
    reverse page order (the least pressing verdict first), then Unreadable, then Waiting.
    Derived from the page's own groups, so a group added to the page is never missing
    from it.
    """
    middle = [key for key in reversed(keys) if key not in (*_FIRST, *_LAST)]
    return (
        *(k for k in _FIRST if k in keys),
        *middle,
        *(k for k in _LAST if k in keys),
    )


#: The order a page with no bucket rules drops its groups' report details, then rows.
DROP_ORDER: Final = drop_order(tuple(key for key, _ in GROUPS))
_SEPARATOR_BYTES: Final = len(render.PART_SEPARATOR.encode("utf-8"))
#: A limit no measurement reaches: for the small floor panels, which must be known exactly.
_UNBOUNDED: Final = sys.maxsize


@dataclass(frozen=True)
class _Choice:
    """A group in the state it would render in, and its parts' size in bytes.

    ``size`` is None when the measurement stopped past its budget, or was never needed.
    """

    group: Group
    dropped: bool
    size: int | None


def _size(markup: str) -> int:
    """*markup*'s length in UTF-8 bytes, the unit the cap is in."""
    return len(markup.encode("utf-8"))


def _measure(parts: Iterable[Markup], limit: int) -> int | None:
    """The bytes *parts* take joined by the separator, or None once past *limit*.

    It renders parts only until the total passes *limit*, so a huge group costs at most
    about *limit* bytes of rendering.
    """
    total = -_SEPARATOR_BYTES
    for part in parts:
        total += _size(part) + _SEPARATOR_BYTES
        if total > limit:
            return None
    return total


def _measured(group: Group, *, dropped: bool, limit: int) -> _Choice:
    """*group* in its given state, measured against *limit*."""
    size = _measure(render.panel_parts(group, dropped=dropped), limit)
    return _Choice(group, dropped, size)


def _bare(view: SignatureView) -> SignatureView:
    """*view* without its reports or sample stack; its reports are counted as not shown."""
    return replace(view, reports=(), earlier=view.count, stack=())


def _bare_entry(row: EntryView) -> EntryView:
    """*row* without its newest signature's stack or its signature list, which it counts."""
    return replace(
        row,
        newest=None if row.newest is None else _bare(row.newest),
        signatures=(),
        signatures_hidden=row.signature_count,
    )


def _stripped(group: Group) -> Group:
    """*group* without its details: reports, stacks, entry signature lists, files, dumps."""
    return replace(
        group,
        signatures=tuple(_bare(v) for v in group.signatures),
        entries=tuple(_bare_entry(row) for row in group.entries),
        unreadable=(),
        unreadable_hidden=group.unreadable_hidden + len(group.unreadable),
        simulated=(),
        simulated_hidden=group.simulated_hidden + len(group.simulated),
    )


def _strip(whole: _Choice, budget: int) -> _Choice:
    """*whole*'s group with its details dropped and measured; *whole* if nothing went."""
    stripped = _stripped(whole.group)
    if stripped == whole.group:
        return whole
    return _measured(stripped, dropped=True, limit=budget)


def _kept(group: Group, rows: int) -> Group:
    """*group* listing only its first *rows* rows, in the model's order, the rest counted.

    The order is ``render.row_costs``': signatures, then entries, then bursts. A group
    holds signatures and bursts, or entries, never both kinds.
    """
    signatures = group.signatures[:rows]
    entries = group.entries[: max(0, rows - len(signatures))]
    bursts = group.bursts[: max(0, rows - len(signatures) - len(entries))]
    listed = len(group.signatures) + len(group.entries) + len(group.bursts)
    gone = listed - len(signatures) - len(entries) - len(bursts)
    return replace(
        group,
        signatures=signatures,
        entries=entries,
        bursts=bursts,
        rows_hidden=group.rows_hidden + gone,
    )


def _fit_details(
    whole: Sequence[_Choice],
    stripped: Sequence[_Choice],
    budget: int,
    order: Sequence[str],
) -> list[_Choice] | None:
    """The fewest groups stripped, in *order*, that fit *budget*; None if none do."""
    rank = {key: index for index, key in enumerate(order)}
    for count in range(len(order) + 1):
        chosen = [
            s if rank[w.group.key] < count else w for w, s in zip(whole, stripped)
        ]
        sizes = [c.size for c in chosen]
        if None not in sizes and sum(s for s in sizes if s is not None) <= budget:
            return chosen
    return None


def _prefix(group: Group, room: int) -> tuple[int, int]:
    """How many of *group*'s listed rows fit in *room* bytes, in order, and their bytes."""
    rows = used = 0
    for row in render.row_costs(group):
        cost = _size(row) + _SEPARATOR_BYTES
        if used + cost > room:
            break
        rows += 1
        used += cost
    return rows, used


def _keep_rows(choice: _Choice, floor: _Choice, room: int) -> tuple[_Choice, int]:
    """*choice* with as many rows as fit in *room* bytes past its floor, and bytes used.

    Its whole stripped size is exact; a partial one is bounded by the floor plus the rows
    kept, since the floor's "N rows not shown" line is never shorter than "and N more".
    """
    if choice.size is not None and floor.size is not None:
        extra = choice.size - floor.size
        if extra <= room:
            return choice, extra
    rows, used = _prefix(choice.group, room)
    return _Choice(_kept(choice.group, rows), choice.dropped, None), used


def _fit_rows(
    stripped: Sequence[_Choice], budget: int, order: Sequence[str]
) -> list[_Choice]:
    """Every group stripped, keeping rows newest first, Waiting's first, within *budget*.

    Each group starts at its floor, every listed row dropped, so the room left is shared
    out in reverse *order*: the rows *order* would drop first are kept last.
    Once a group cannot keep every row, every group after it keeps none, even a row that
    would fit: otherwise Waiting could lose a row while Ignored kept a smaller one.
    """
    floors = {
        c.group.key: _measured(_kept(c.group, 0), dropped=c.dropped, limit=_UNBOUNDED)
        for c in stripped
    }
    room = budget - sum(f.size or 0 for f in floors.values())
    by_key = {c.group.key: c for c in stripped}
    kept: dict[str, _Choice] = {}
    for key in reversed(order):
        kept[key], used = _keep_rows(by_key[key], floors[key], room)
        # A group that lost a row closes the page to every later one.
        room = room - used if kept[key].group == by_key[key].group else 0
    return [kept[c.group.key] for c in stripped]


# fuzz-target
def render_page(
    model: PageModel, health: Sequence[Health], *, cap: int = PAGE_CAP
) -> str:
    """The page for *model* and *health*, at most *cap* bytes in UTF-8.

    The one exception is a *cap* below the page's floor (its shell and each group's
    heading and counts, a few KiB), which no dropping can reach; ``PAGE_CAP`` is far above.
    """
    frames = [render.panel(g.key, ()) for g in model.groups]
    shell = _size(render.page(model, health, frames, rows_dropped=False))
    budget = cap - shell
    whole = [_measured(g, dropped=False, limit=budget) for g in model.groups]
    stripped = [_strip(w, budget) for w in whole]
    order = drop_order(tuple(g.key for g in model.groups))
    chosen = _fit_details(whole, stripped, budget, order)
    rows_dropped = False
    if chosen is None:
        noticed = _size(render.page(model, health, frames, rows_dropped=True))
        chosen = _fit_rows(stripped, cap - noticed, order)
        # Below the floor a page with no rows to drop still cannot fit; it drops none,
        # so it says none were dropped.
        rows_dropped = any(c.group != s.group for c, s in zip(chosen, stripped))
    panels = [
        render.panel(c.group.key, render.panel_parts(c.group, dropped=c.dropped))
        for c in chosen
    ]
    return str(render.page(model, health, panels, rows_dropped=rows_dropped))

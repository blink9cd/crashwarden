"""The sweep page's markup: the grouped model and the agents' health as static HTML.

The page runs no script and loads nothing. Its policy allows only the one constant style
block, pinned by hash, and its groups switch through CSS alone (``cs_page_style``). Every
untrusted value reaches it through ``cs_page_text.text``, every constant through ``plain``,
and every element through ``element``, so a raw ``str`` cannot join the markup; the one
exception is the heading's mark, ``cs_page_mark.MARK``, built only from numeric constants. The only
attribute that carries outside text is a short ``http`` or ``https`` store link's ``href``,
percent-encoded first.

A panel is built from parts (``panel_parts``), so ``cs_page_cap``, which fits the page to
its byte cap, can measure a group part by part, stop early, and assemble the page once.
Each panel lists its rows under one heading per OS family (``cs_error.OS_FAMILIES``
order), and Waiting's suspect bursts under their own heading last. The rows themselves are
``cs_page_rows``'s, and the health list ``cs_page_health_view``'s.

``cs_libs.install`` must run before this module is imported.
"""

from __future__ import annotations

import base64
import hashlib
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from typing import Final

from cs_error import OS_FAMILIES, OTHER_OS
from cs_page_health import Health
from cs_page_health_view import health
from cs_page_mark import MARK, favicon_href
from cs_page_model import (
    BUCKET_GROUPS,
    LAB_AGENT,
    WAITING,
    BurstView,
    EntryView,
    Group,
    PageModel,
    SignatureView,
)
from cs_page_rows import (
    burst_row,
    entry_row,
    plural,
    signature_row,
    simulated_row,
    unreadable_row,
)
from cs_page_style import BUCKETED_STYLE, STYLE
from cs_page_text import Markup, element, join, plain, text
from cs_presence import ArchivePresence

TITLE: Final = "crashwarden sweep"
#: What joins a panel's parts, and the page's other blocks.
PART_SEPARATOR: Final = Markup("\n")
_NL: Final = PART_SEPARATOR
_SPACE: Final = Markup(" ")
_COMMA: Final = Markup(", ")
#: The middle dot an OS heading puts between the family and its row count.
_DOT: Final = f" {chr(0xB7)} "
_BURSTS: Final = "Suspect bursts"
#: Any one row's model: a signature, a store entry's row, or a suspect burst.
_Item = SignatureView | EntryView | BurstView
_DROPPED: Final = "Report details left out: the page passed its size cap."
#: The bucket groups' keys: a page holding them ships ``BUCKETED_STYLE``.
_BUCKET_KEYS: Final = frozenset(key for key, _ in BUCKET_GROUPS)
#: The groups whose unrecorded rows offer the next step, the record box.
_TRIAGED: Final = (WAITING, LAB_AGENT)
_ROWS_DROPPED: Final = (
    "Rows left out: the page passed its size cap. "
    "The session line and --mode sweep still list every finding."
)


def style_source(style: str = STYLE) -> str:
    """The policy's style source: the SHA-256 of *style*'s UTF-8 bytes, quoted."""
    digest = hashlib.sha256(style.encode("utf-8")).digest()
    return f"'sha256-{base64.b64encode(digest).decode('ascii')}'"


def policy(style: str = STYLE) -> str:
    """The page's whole content security policy, pinning *style*.

    Only the favicon's ``data:`` image may load. A directive added later goes after the
    style hash: everything before it is ``cs_page_write.STABLE_OPENING``, which a page an
    earlier build wrote must still start with for ``--to`` to replace it.
    """
    return (
        f"default-src 'none'; style-src {style_source(style)}; img-src data:; "
        "form-action 'none'; base-uri 'none'"
    )


def page_opening(style: str = STYLE) -> str:
    """Every byte up to and including the generator meta, for a page shipping *style*."""
    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        f'<meta http-equiv="Content-Security-Policy" content="{policy(style)}">\n'
        '<meta name="generator" content="crashsieve sweep page">\n'
    )


#: A page with no bucket rules opens with exactly this, as every earlier build's did.
PAGE_OPENING: Final[str] = page_opening()


def _span(cls: str, body: Markup) -> Markup:
    """A classed span."""
    return element("span", body, cls=cls)


def _style_of(groups: Sequence[Group]) -> str:
    """``BUCKETED_STYLE`` when the page holds the bucket groups, else ``STYLE``."""
    keys = {g.key for g in groups}
    return BUCKETED_STYLE if keys & _BUCKET_KEYS else STYLE


def _head(style: str) -> Markup:
    """The fixed opening, then the referrer, viewport, favicon, title and the style block."""
    rest = (
        '<meta name="referrer" content="no-referrer">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f'<link rel="icon" href="{favicon_href()}">\n'
        f"<title>{TITLE}</title>\n<style>{style}</style>\n</head>"
    )
    return Markup(page_opening(style) + rest)


def _saved_line(presence: ArchivePresence) -> Markup:
    """The header's pruned-report summary line from crashkeep's presence counts."""
    if presence.deleted is not None:
        summary = (
            f"{presence.deleted} deleted, {presence.retired} retired "
            f"of {presence.total} archived"
        )
    else:
        summary = f"{presence.retired} retired of {presence.total} archived"
    return element("p", plain(f"Saved from Mac pruning: {summary}"), cls="saved")


def _header(model: PageModel, *, rows_dropped: bool) -> Markup:
    """The page's heading: when it was built, prominent, then the archive folders swept.

    With *rows_dropped* it ends by saying the cap left rows out.
    """
    folders = join((text(path) for path in model.archive), _COMMA)
    built = join((plain("Built "), text(model.built)))
    swept = join((plain("Swept "), folders or plain("no archive")))
    parts = [
        element("h1", join((MARK, plain("crashwarden")))),
        element("p", built, cls="built"),
        element("p", swept, cls="swept"),
    ]
    if model.archive_presence is not None:
        parts.append(_saved_line(model.archive_presence))
    if rows_dropped:
        parts.append(element("p", plain(_ROWS_DROPPED), cls="dropped"))
    return element("header", join(parts), cls="top")


def _input(key: str, *, checked: bool) -> Markup:
    """Group *key*'s hidden radio input; *key* is a constant from the page model."""
    mark = " checked" if checked else ""
    return Markup(
        f'<input type="radio" name="group" id="g-{key}" class="tab-input"{mark}>'
    )


def _inputs(groups: Sequence[Group]) -> Markup:
    """One radio input per group, in the model's order; Waiting starts checked."""
    return join((_input(g.key, checked=g.key == WAITING) for g in groups), _NL)


def _tabs(groups: Sequence[Group]) -> Markup:
    """The triage heading and one label per group, with its row count; empty ones muted."""
    labels = (
        element(
            "label",
            join(
                (
                    _span("tname", plain(g.title)),
                    _SPACE,
                    _span("count", plain(str(g.count))),
                )
            ),
            cls="tab" if g.count else "tab zero",
            attrs={"for": f"g-{g.key}"},
        )
        for g in groups
    )
    tabs = element("div", join(labels, _NL), cls="tabs")
    return join((element("h2", plain("Triage")), tabs), _NL)


def _files(rows: Sequence[Markup], hidden: int, cls: str) -> list[Markup]:
    """A file list classed *cls* holding *rows*, then how many more were left out."""
    parts: list[Markup] = []
    if rows:
        parts.append(element("ul", join(rows), cls=cls))
    if hidden > 0:
        words = _hidden_files(hidden, listed=bool(rows))
        parts.append(element("p", plain(words), cls="earlier"))
    return parts


def _hidden_files(hidden: int, *, listed: bool) -> str:
    """How many files are not listed: "and N more" below listed rows, else "not shown"."""
    if listed:
        return f"and {hidden} more"
    # The cap emptied the list, so "more" would point at rows that are not there.
    return f"{plural(hidden, 'file')} not shown"


def _unreadable(group: Group) -> list[Markup]:
    """The group's unreadable files as a list, and how many more were left out."""
    rows = [unreadable_row(u.file, u.reason) for u in group.unreadable]
    return _files(rows, group.unreadable_hidden, "unreadable")


def _simulated(group: Group) -> list[Markup]:
    """The group's simulated dumps as a list, and how many more were left out."""
    rows = [simulated_row(view) for view in group.simulated]
    return _files(rows, group.simulated_hidden, "simulated")


def _bucket_counts(group: Group) -> list[Markup]:
    """Silent buckets' counts, one line per bucket, in a closed disclosure; none if empty.

    A bucket name is the rules file's, so it passes ``text`` like any outside value.
    """
    if not group.bucket_counts:
        return []
    total = sum(b.signatures for b in group.bucket_counts)
    buckets = plural(len(group.bucket_counts), "silent bucket")
    summary = element("summary", plain(f"{plural(total, 'signature')} in {buckets}"))
    lines = (
        element(
            "li",
            join(
                (
                    text(b.name),
                    plain(
                        f": {plural(b.signatures, 'signature')}, "
                        f"{plural(b.reports, 'report')}"
                    ),
                )
            ),
        )
        for b in group.bucket_counts
    )
    listed = element("ul", join(lines))
    return [element("details", join((summary, listed), _NL), cls="buckets")]


def _hidden_rows(group: Group) -> str:
    """How many signatures and bursts are not listed: "and N more", else "not shown"."""
    if group.signatures or group.bursts or group.entries:
        return f"and {group.rows_hidden} more"
    # Nothing is listed, so "more" would point at rows that are not there.
    return f"{plural(group.rows_hidden, 'row')} not shown"


def _heading(title: str, count: int) -> Markup:
    """An OS family's (or the bursts') heading over its rows, with how many it lists."""
    return element("h3", plain(f"{title}{_DOT}{count}"), cls="os")


def _family(os: str) -> str:
    """*os* when it is one of ``OS_FAMILIES``, else "Other"."""
    return os if os in OS_FAMILIES else OTHER_OS


def _items(group: Group) -> list[tuple[str, _Item]]:
    """Each listed row's model with its section's title, in the model's order."""
    items: list[tuple[str, _Item]] = [(_family(v.os), v) for v in group.signatures]
    items += [(_family(row.os), row) for row in group.entries]
    items += [(_BURSTS, burst) for burst in group.bursts]
    return items


def _row(item: _Item, *, waiting: bool, group: str) -> Markup:
    """One row's markup, whichever kind of row it is, as a row of group *group*."""
    if isinstance(item, SignatureView):
        return signature_row(item, waiting=waiting, group=group)
    if isinstance(item, EntryView):
        return entry_row(item)
    return burst_row(item)


def row_costs(group: Group) -> Iterator[Markup]:
    """Each listed row in the model's order, the first of each section with its heading.

    ``cs_page_cap`` keeps a prefix of a group's rows in this order, and charges each row
    what it adds to the page: itself, and its section's heading when it opens that
    section. The heading is charged with the whole section's count, never fewer digits
    than the count a kept prefix shows, so the charge bounds the page it renders. Rows are
    rendered lazily, so a caller can stop early.
    """
    waiting = group.key in _TRIAGED
    items = _items(group)
    totals = Counter(title for title, _ in items)
    opened: set[str] = set()
    for title, item in items:
        row = _row(item, waiting=waiting, group=group.key)
        if title in opened:
            yield row
        else:
            opened.add(title)
            yield join((_heading(title, totals[title]), row), PART_SEPARATOR)


def listed_rows(group: Group) -> Iterator[Markup]:
    """The group's rows by section, lazily: each section's heading, then its rows.

    The sections are the OS families in ``OS_FAMILIES`` order, then the bursts; each
    keeps the model's order, newest first.
    """
    waiting = group.key in _TRIAGED
    items = _items(group)
    for title in (*OS_FAMILIES, _BURSTS):
        held = [item for held_title, item in items if held_title == title]
        if held:
            yield _heading(title, len(held))
            yield from (_row(item, waiting=waiting, group=group.key) for item in held)


def _rows(group: Group) -> Iterator[Markup]:
    """Every row the group holds: signatures, bursts, the hidden count, files, dumps."""
    yield from listed_rows(group)
    if group.rows_hidden > 0:
        yield element("p", plain(_hidden_rows(group)), cls="earlier")
    yield from _unreadable(group)
    yield from _simulated(group)
    yield from _bucket_counts(group)


def panel_parts(group: Group, *, dropped: bool) -> Iterator[Markup]:
    """The group's panel, part by part: heading, dropped notice, rows or "Nothing here.".

    Lazy, so a caller measuring against a cap can stop before rendering every row.
    """
    yield element("h2", plain(group.title))
    if dropped:
        yield element("p", plain(_DROPPED), cls="dropped")
    empty = True
    for row in _rows(group):
        empty = False
        yield row
    if empty:
        yield element("p", plain("Nothing here."), cls="empty")


def panel(key: str, parts: Iterable[Markup]) -> Markup:
    """Group *key*'s section, its *parts* joined by ``PART_SEPARATOR``."""
    body = join(parts, PART_SEPARATOR)
    return element("section", body, cls="panel", attrs={"id": f"p-{key}"})


def page(
    model: PageModel,
    rows: Sequence[Health],
    panels: Sequence[Markup],
    *,
    rows_dropped: bool,
) -> Markup:
    """The whole page around *panels*, one per group in ``model.groups`` order.

    With *rows_dropped* the header says the cap left rows out.
    """
    nav = element(
        "nav",
        join((_NL, health(rows), _NL, _tabs(model.groups), _NL)),
        cls="side",
        attrs={"aria-label": "Crash groups"},
    )
    main = element("main", join((_NL, join(panels, _NL), _NL)))
    shell = element(
        "div", join((_NL, _inputs(model.groups), _NL, nav, _NL, main, _NL)), cls="shell"
    )
    header = _header(model, rows_dropped=rows_dropped)
    body = element("body", join((_NL, header, _NL, shell, _NL)))
    return join((_head(_style_of(model.groups)), body, Markup("</html>\n")), _NL)

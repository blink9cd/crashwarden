"""The page model's ordering and its store-entry rows: pure helpers ``cs_page_model`` uses.

A verdict group lists one row per store entry per OS family, standing for all that entry's
signatures last seen on that OS, rather than one row per signature: an entry is what a
reader triaged, so it is what the group is a list of. Rows sort newest last-seen first, by
capture time, never by display string, with no time last.

An open lead with no report in the sweep is a row of its own, after the leads that have
one: it holds no signature (a hang, say: `record --lead-only`), or none of its signatures'
reports is kept.
"""

from __future__ import annotations

from collections.abc import Container, Iterable, Sequence
from dataclasses import replace
from datetime import datetime

from cs_access import strongest
from cs_alert import OPEN_LEAD
from cs_page_views import EntryView, SignatureView
from cs_party import party_rank
from cs_size import largest
from cs_store import Entry, Store

#: A signature's view paired with its last-seen instant, the key it sorts by.
Keyed = tuple[datetime | None, SignatureView]
#: An entry row paired with its newest signature's last-seen instant.
KeyedEntry = tuple[datetime | None, EntryView]


def sort_key(when: datetime | None, tie: str) -> tuple[bool, float, str]:
    """Newest first, then no time; a tie breaks by *tie*."""
    newest_first = 0.0 if when is None else -when.timestamp()
    return when is None, newest_first, tie


def sorted_views(views: Iterable[Keyed]) -> list[Keyed]:
    """*views* newest last-seen first, a tie broken by signature."""
    return sorted(views, key=lambda keyed: sort_key(keyed[0], keyed[1].signature))


def sorted_entries(rows: Iterable[KeyedEntry]) -> tuple[EntryView, ...]:
    """Entry rows newest last-seen first, a tie broken by slug then OS; keys dropped."""

    def key(keyed: KeyedEntry) -> tuple[bool, float, str]:
        row = keyed[1]
        return sort_key(keyed[0], f"{row.entry.slug}\n{row.os}")

    return tuple(row for _, row in sorted(rows, key=key))


def _listed(view: SignatureView) -> SignatureView:
    """*view* as an entry row lists it: without its reports, which the row never shows."""
    return replace(view, reports=(), earlier=view.count)


def _entry_row(entry: Entry, keyed: Sequence[Keyed], cap: int) -> KeyedEntry:
    """*entry*'s row for one OS, from its signatures there, at least one."""
    ordered = sorted_views(keyed)
    views = [_listed(view) for _, view in ordered]
    newest = views[0]
    row = EntryView(
        entry=entry,
        os=newest.os,
        size=largest(view.size for view in views),
        access=strongest(view.access for view in views),
        party=min((view.party for view in views), key=party_rank),
        count=sum(view.count for view in views),
        newest=newest,
        signatures=tuple(views[:cap]),
        signatures_hidden=max(0, len(views) - cap),
    )
    return ordered[0][0], row


def entry_rows(held: Iterable[tuple[Entry, Keyed]], cap: int) -> list[KeyedEntry]:
    """One row per store entry per OS family, each listing at most *cap* signatures.

    *held* pairs each signature's view with its store entry.
    """
    entries: dict[str, Entry] = {}
    buckets: dict[tuple[str, str], list[Keyed]] = {}
    for entry, keyed in held:
        entries[entry.slug] = entry
        buckets.setdefault((entry.slug, keyed[1].os), []).append(keyed)
    return [
        _entry_row(entries[slug], bucket, cap) for (slug, _), bucket in buckets.items()
    ]


def unseen_leads(store: Store, seen: Container[str]) -> list[KeyedEntry]:
    """A row for each open lead in *store* whose slug is not in *seen*, in store order.

    *seen* holds the slugs that already have a row, from their reports in the sweep. Every
    other verdict is a decision, so such an entry waits for nothing and is no row.
    """
    return [
        (None, EntryView(entry, "", "", 0, newest=None, signatures=()))
        for entry in store.entries
        if entry.verdict == OPEN_LEAD and entry.slug not in seen
    ]

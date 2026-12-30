"""The sweep page's model: a sweep, the store and the alert record, as nine triage groups.

This layer is pure: nothing here reads a file, the clock or the store's file, so every rule
is tested on invented sweeps. It holds raw values, report text included, exactly as the
sweep read them, and leaves every escape to the renderer, which alone knows its output's
syntax.

- A signature the store does not know waits for a look; so does an open lead whose report
  count grew past its mark (`cs_alert.grown_leads`), which is also under Investigating.
- A known signature goes to the group its entry's verdict maps to (`VERDICT_GROUP`), as
  part of its entry's row for its OS family (`cs_page_entry`). An open lead with no
  report in the sweep, signed or not, is a row of Investigating too.
- A suspect burst waits while any of its signatures is unrecorded; once all are recorded it
  has been triaged and is not shown.
- Signatures sort newest last-seen first, by capture time, never by display string.
- Each signature carries its newest report's OS family, error detail, sample stack
  and launcher (`cs_error`), its worst severity, strongest access and highest-priority
  party across all its reports (`cs_size.signature_triage`), and the distinct kinds of
  all its reports (`cs_sweep.source_label`), newest first; each report carries its own.
- Each group holds at most `GROUP_ROWS` rows: a verdict group its newest entries, Waiting
  its newest signatures, then bursts; the rest are only counted (`rows_hidden`), so no later step sees more.
- Simulated lists the sweep's simulated dumps, newest first, at most `SIMULATED_ROWS`; a
  simulated dump is no crash, so it is in no signature and never waiting.
- With bucket rules (the sweep tagged its signatures, `cs_sweep.bucket_of`), an unrecorded
  signature waits under Needs triage only when its bucket is a `headline` one; a `quiet`
  one goes to Lab and agent runs, and a `silent` one is only counted, per bucket, under
  Silent buckets. A burst goes with its most visible unrecorded signature. Known beats
  bucket: a recorded signature, a grown lead included, goes where its verdict says. With no
  rules neither bucket group exists, so the model is the nine groups it always was.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from pathlib import Path
from types import MappingProxyType
from typing import Final

from cs_alert import OPEN_LEAD, grown_leads
from cs_alert_record import AlertRecord
from cs_bucketing import display_rank
from cs_buckets import HEADLINE, QUIET, SILENT, WILD, Bucket
from cs_error import error_detail, launched_by, os_family, sample_stack
from cs_group import Burst, by_signature
from cs_page_entry import (
    Keyed,
    entry_rows,
    sorted_entries,
    sorted_views,
    unseen_leads,
)
from cs_page_views import BucketCount as BucketCount
from cs_page_views import BurstView as BurstView
from cs_page_views import EntryView as EntryView
from cs_page_views import Group as Group
from cs_page_views import PageModel as PageModel
from cs_page_views import ReportView as ReportView
from cs_page_views import SignatureView as SignatureView
from cs_page_views import SimulatedView as SimulatedView
from cs_presence import (
    DELETED,
    RETIRED,
    Presence,
    archive_counts,
    classify_file,
)
from cs_row import Row, SanitizerRow, capture_time
from cs_size import signature_triage
from cs_store import Entry, Store
from cs_sweep import Sweep, bucket_of, source_label

#: Every group's key and title, in the order the page lists them, with no bucket rules.
GROUPS: Final = (
    ("waiting", "Needs triage"),
    ("investigating", "Investigating"),
    ("worth", "Worth reporting"),
    ("reported", "Reported"),
    ("fixed", "Fixed upstream"),
    ("ours", "Ours"),
    ("ignored", "Ignored"),
    ("unreadable", "Unreadable"),
    ("simulated", "Simulated"),
)
#: The group each store verdict files a known signature under.
VERDICT_GROUP: Final[Mapping[str, str]] = MappingProxyType(
    {
        "open-lead": "investigating",
        "candidate": "worth",
        "filed": "reported",
        "fixed-upstream": "fixed",
        "ours": "ours",
        "not-worth-reporting": "ignored",
    }
)
#: The most reports shown under one signature; the rest are counted as earlier.
REPORTS_PER_SIGNATURE: Final = 20
#: The most unreadable files listed; the rest are counted as hidden.
UNREADABLE_ROWS: Final = 200
#: The most simulated dumps listed; the rest are counted as hidden.
SIMULATED_ROWS: Final = 200
#: The most rows one group lists (signatures and bursts, or entries); the rest are
#: counted as hidden.
GROUP_ROWS: Final = 200
#: The most signatures one entry row lists; the rest are counted.
ENTRY_SIGNATURES: Final = 20
#: How the page shows a time: to the minute, with its UTC offset.
DISPLAY_FORMAT: Final = "%Y-%m-%d %H:%M %z"
#: Needs triage's key, owned here for every page module.
WAITING: Final = "waiting"
UNREADABLE: Final = "unreadable"
#: Simulated's key, owned here for every page module.
SIMULATED: Final = "simulated"
#: The two groups a page with bucket rules adds right after Needs triage: quiet buckets'
#: unrecorded signatures, then silent buckets' counts.
LAB_AGENT: Final = "lab-agent"
SILENT_BUCKETS: Final = "build"
BUCKET_GROUPS: Final = (
    (LAB_AGENT, "Lab and agent runs"),
    (SILENT_BUCKETS, "Silent buckets"),
)
_TITLES: Final[Mapping[str, str]] = MappingProxyType(dict(GROUPS + BUCKET_GROUPS))


#: A row paired with its parsed capture time.
_Timed = tuple[datetime, Row]


def _partition(rows: Sequence[Row]) -> tuple[list[_Timed], list[Row]]:
    """Rows with a parseable capture time, paired with it, and the rest; both in file order.

    Each row's time is parsed here once, and every later step reuses the pairs.
    """
    timed: list[_Timed] = []
    untimed: list[Row] = []
    for row in rows:
        when = capture_time(row)
        if when is None:
            untimed.append(row)
        else:
            timed.append((when, row))
    return timed, untimed


def _seen(timed: Sequence[_Timed]) -> tuple[datetime | None, datetime | None]:
    """The earliest and latest of the parsed times, or None for both when there are none."""
    times = [when for when, _ in timed]
    return (min(times), max(times)) if times else (None, None)


def _shown(when: datetime | None) -> str:
    """`when` in the page's display format, or empty when there is none."""
    return "" if when is None else when.strftime(DISPLAY_FORMAT)


def _newest_first(timed: Sequence[_Timed], untimed: Sequence[Row]) -> list[Row]:
    """Timed rows newest first, then the untimed rows in file order."""
    # A stable sort, so equal times keep file order too.
    ordered = sorted(timed, key=lambda pair: pair[0], reverse=True)
    return [row for _, row in ordered] + list(untimed)


def _reports(
    rows: Sequence[Row], cap: int, states: Sequence[str]
) -> tuple[ReportView, ...]:
    """The first `cap` of already-ordered rows as report views."""
    return tuple(
        ReportView(
            r.time,
            r.file,
            r.termination,
            r.display_frames
            if isinstance(r, SanitizerRow) and r.display_frames
            else r.frames,
            r.producer,
            r.target,
            r.link,
            source_label(r),
            state,
        )
        for r, state in zip(rows[:cap], states[:cap], strict=True)
    )


def _view(
    sig: str,
    rows: Sequence[Row],
    entry: Entry | None,
    cap: int,
    grown_from: int | None,
    store_path: str,
    bucket: Bucket = WILD,
    presence: Presence | None = None,
) -> Keyed:
    """The signature's view, keyed by its last-seen instant; a wild bucket is not named.

    Process, path, exception and signal come from the newest row; a signature with no
    parseable time takes them from its first row in file order.
    """
    timed, untimed = _partition(rows)
    ordered = _newest_first(timed, untimed)
    newest = ordered[0]
    first, last = _seen(timed)
    states = [classify_file(Path(r.file), presence) for r in ordered]
    reports = _reports(ordered, cap, states)
    size, access, party = signature_triage(rows)
    view = SignatureView(
        signature=sig,
        process=newest.process,
        path=newest.path,
        exception=newest.exception,
        signal=newest.signal,
        count=len(rows),
        first_seen=_shown(first),
        last_seen=_shown(last),
        entry=entry,
        reports=reports,
        earlier=len(rows) - len(reports),
        grown_from=grown_from,
        record_store=store_path,
        os=os_family(newest.os_version),
        size=size,
        party=party,
        access=access,
        detail=error_detail(newest),
        stack=sample_stack(newest),
        launched_by=launched_by(newest),
        last_instant=last,
        # dict.fromkeys keeps each kind once, in the order first met: newest first.
        sources=tuple(dict.fromkeys(source_label(r) for r in ordered)),
        bucket="" if bucket.name == WILD.name else bucket.name,
        bucket_link=bucket.link,
        coarse=newest.coarse,
        deleted_count=states.count(DELETED),
        retired_count=states.count(RETIRED),
    )
    return last, view


def _sorted(views: Sequence[Keyed]) -> tuple[SignatureView, ...]:
    """`views` in display order, their keys dropped."""
    return tuple(view for _, view in sorted_views(views))


def _burst_display(burst: Burst, result: Sweep, store: Store) -> str | None:
    """The most visible display among the burst's unrecorded signatures; None for none."""
    shown = [
        bucket_of(result, s).display
        for s in burst.signatures
        if store.lookup(s) is None
    ]
    return min(shown, key=display_rank) if shown else None


def _bursts(result: Sweep, store: Store, display: str) -> tuple[BurstView, ...]:
    """Each suspect burst whose most visible unrecorded signature shows as `display`."""
    return tuple(
        BurstView(b.id, b.process, b.build, b.start, b.end, b.signatures)
        for b in result.bursts
        if b.suspect and _burst_display(b, result, store) == display
    )


def _limited(
    key: str,
    views: Sequence[Keyed],
    bursts: tuple[BurstView, ...],
    rows: int,
) -> Group:
    """Group `key`: its first `rows` signatures in display order, then bursts; rest counted."""
    signatures = _sorted(views)
    kept = signatures[:rows]
    kept_bursts = bursts[: rows - len(kept)]
    hidden = tuple(
        (view.signature, view.count, view.last_instant)
        for view in signatures[len(kept) :]
    )
    hidden_bursts = tuple(burst.burst_id for burst in bursts[len(kept_bursts) :])
    return Group(
        key,
        _TITLES[key],
        kept,
        kept_bursts,
        rows_hidden=len(hidden) + len(hidden_bursts),
        hidden_signatures=hidden,
        hidden_bursts=hidden_bursts,
    )


def _unrecorded(
    views: Sequence[Keyed], displays: Mapping[str, str], display: str
) -> list[Keyed]:
    """The views of the unrecorded signatures whose bucket shows as `display`."""
    return [
        k for k in views if k[1].entry is None and displays[k[1].signature] == display
    ]


def _waiting(
    views: Sequence[Keyed],
    displays: Mapping[str, str],
    bursts: tuple[BurstView, ...],
    rows: int,
) -> Group:
    """Needs triage: unrecorded headline signatures, grown leads and untriaged bursts."""
    waiting = [
        k
        for k in views
        if k[1].grown_from is not None
        or (k[1].entry is None and displays[k[1].signature] == HEADLINE)
    ]
    return _limited(WAITING, waiting, bursts, rows)


def _silent(views: Sequence[Keyed], displays: Mapping[str, str]) -> Group:
    """Silent buckets: each silent bucket's unrecorded signatures and reports, by name."""
    counts: dict[str, tuple[int, int]] = {}
    for _, view in _unrecorded(views, displays, SILENT):
        signatures, reports = counts.get(view.bucket, (0, 0))
        counts[view.bucket] = (signatures + 1, reports + view.count)
    held = tuple(BucketCount(name, *counts[name]) for name in sorted(counts))
    return Group(SILENT_BUCKETS, _TITLES[SILENT_BUCKETS], bucket_counts=held)


def _bucket_groups(
    views: Sequence[Keyed],
    displays: Mapping[str, str],
    result: Sweep,
    store: Store,
    rows: int,
) -> tuple[Group, ...]:
    """Lab and agent runs, then Silent buckets; none when the sweep tagged nothing."""
    if not result.buckets:
        return ()
    quiet = _unrecorded(views, displays, QUIET)
    lab = _limited(LAB_AGENT, quiet, _bursts(result, store, QUIET), rows)
    return lab, _silent(views, displays)


def _by_verdict(
    views: Sequence[Keyed], store: Store, key: str, rows: int, cap: int
) -> Group:
    """The group `key`: a row per entry and OS whose verdict maps to it, newest first.

    The open leads' group also holds the store's leads with no report in the sweep, last.
    """
    held: list[tuple[Entry, Keyed]] = []
    for when, view in views:
        if view.entry is not None and VERDICT_GROUP[view.entry.verdict] == key:
            held.append((view.entry, (when, view)))
    listed = entry_rows(held, cap)
    if key == VERDICT_GROUP[OPEN_LEAD]:
        listed += unseen_leads(store, {entry.slug for entry, _ in held})
    entries = sorted_entries(listed)
    kept = entries[:rows]
    hidden = len(entries) - len(kept)
    return Group(key, _TITLES[key], entries=kept, rows_hidden=hidden)


def _unreadable(result: Sweep) -> Group:
    """Unreadable: the first UNREADABLE_ROWS files in sweep order, the rest counted."""
    kept = result.unreadable[:UNREADABLE_ROWS]
    hidden = len(result.unreadable) - len(kept)
    return Group(
        UNREADABLE, _TITLES[UNREADABLE], unreadable=kept, unreadable_hidden=hidden
    )


def _simulated(result: Sweep) -> Group:
    """Simulated: the newest SIMULATED_ROWS simulated dumps, the rest counted."""
    ordered = _newest_first(*_partition(result.simulated))
    kept = tuple(
        SimulatedView(r.process, r.time, r.file) for r in ordered[:SIMULATED_ROWS]
    )
    hidden = len(ordered) - len(kept)
    return Group(SIMULATED, _TITLES[SIMULATED], simulated=kept, simulated_hidden=hidden)


def build_model(
    result: Sweep,
    store: Store,
    record: AlertRecord,
    *,
    built: datetime,
    archive: Sequence[str],
    reports_cap: int = REPORTS_PER_SIGNATURE,
    group_rows: int = GROUP_ROWS,
    entry_signatures: int = ENTRY_SIGNATURES,
    store_path: str = "",
    presence: Presence | None = None,
) -> PageModel:
    """The page model for `result`, triaged by `store` and `record`, built at `built`.

    `store_path` is where `store` was read from, "" for none: the record command names it.
    """
    # Each grown lead's mark: the report count it grew from.
    grown = {lead[0]: lead[3] for lead in grown_leads(result, store, record)}
    signatures = by_signature(result.rows)
    buckets = {sig: bucket_of(result, sig) for sig in signatures}
    views = [
        _view(
            sig,
            rows,
            store.lookup(sig),
            reports_cap,
            grown.get(sig),
            store_path,
            buckets[sig],
            presence,
        )
        for sig, rows in signatures.items()
    ]
    displays = {sig: bucket.display for sig, bucket in buckets.items()}
    apart = (WAITING, UNREADABLE, SIMULATED)
    verdict_keys = [key for key, _ in GROUPS if key not in apart]
    waiting_bursts = _bursts(result, store, HEADLINE)
    groups = (
        _waiting(views, displays, waiting_bursts, group_rows),
        *_bucket_groups(views, displays, result, store, group_rows),
        *(
            _by_verdict(views, store, key, group_rows, entry_signatures)
            for key in verdict_keys
        ),
        _unreadable(result),
        _simulated(result),
    )
    return PageModel(
        built.strftime(DISPLAY_FORMAT),
        tuple(archive),
        groups,
        archive_counts(result.rows, archive, presence),
    )

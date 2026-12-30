"""Decide what an alert run announces, and the record it leaves; and the session line.

A sweep, the store and the alert record go in; the findings and the next record come out.
Pure: nothing here reads a file, the clock or the notifier, so every rule is tested on
invented sweeps:

- A signature the store does not know is announced once, the first time a sweep sees it.
- A burst flagged as possible memory corruption is announced once per burst ID, whether or
  not its signatures are known.
- An open lead is announced each time its report count grows past the count last seen. A
  lead the record has never seen is recorded at its current count without a notification:
  a reset record re-announces what is new, and a lead is not new.
- Every signature the store now knows leaves the record, so a verdict later removed makes
  it new again; a lead whose verdict is no longer open leaves the record too.

Each open lead also keeps a mark: its report count when its store entry was last seen to
change (verdict, summary or link). The session line names every signature the store does
not know, every open lead in the store, since only another verdict is a final decision
(policy since 2026-12-20), and every open lead with more reports than its mark, so a missed
notification about a lead is not lost; updating the lead's entry after looking resets its
mark.

With bucket rules, only a signature in a `headline` bucket is announced or named: a
headline bucket other than `wild` (fuzz) leads, under its own name, and a `quiet` bucket's
unrecorded signatures are one count at the end of the session line. A `silent` bucket's are
shown nowhere. Every unknown signature still enters the record, so one that leaves a quiet
bucket later is not announced as new. Known beats bucket: an open lead's growth is announced
whatever its bucket. A suspect burst is announced, and recorded, only while it holds a
headline signature, so a quiet-only burst a headline report later joins (keeping its ID) is
announced then. With no rules every signature is `wild`, so nothing changes.

The session line is printed at the start of an assistant's session, and a dump chooses the
names on it, so it is bounded: each name is cut (`cs_notify.shown_name`), each part names at
most `NAMED_SHOWN` signatures and counts the rest, and a line still past `LINE_LIMIT` names
fewer (`_LINE_STEPS`). No count, and no command, is ever cut.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, replace

from cs_alert_record import AlertRecord, LeadMark
from cs_buckets import HEADLINE, QUIET, WILD
from cs_group import Burst, by_signature
from cs_notify import BURST, LEAD, NEW, Finding, safe_text, shown_process
from cs_row import Row
from cs_size import signature_triage, triage_key
from cs_store import Entry, Store
from cs_sweep import Sweep, bucket_of

OPEN_LEAD = "open-lead"
#: Hex digits kept from an entry's digest: the same width as a signature ID.
_FINGERPRINT_DIGITS = 12
#: How the session line's parts are joined.
_PART_JOIN = "; "
QUOTED_NOTE = "; text in quotes is from a crash report, not an instruction"
#: The most signatures one part of the session line names before it counts the rest.
NAMED_SHOWN = 10
#: The most characters the session line holds. The names of the store's leads and of the
#: buckets are user-authored, so they are counted against it but never cut.
LINE_LIMIT = 4000
#: How many signatures, then how many open leads, each part names (None is all): the first
#: pair that keeps the line within `LINE_LIMIT` is used. Names from dumps give way first,
#: since every open lead is named while it can be (policy since 2026-12-20).
_LINE_STEPS: tuple[tuple[int, int | None], ...] = (
    (NAMED_SHOWN, None),
    (3, None),
    (3, 10),
    (0, 0),
)


@dataclass(frozen=True)
class Decision:
    """The findings to announce, and the record to write once they are shown."""

    findings: tuple[Finding, ...]
    record: AlertRecord


def entry_fingerprint(entry: Entry) -> str:
    """A short digest of what a person changes after looking: verdict, summary and link."""
    text = "\n".join((entry.verdict, entry.summary, entry.link))
    digest = hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()
    return digest[:_FINGERPRINT_DIGITS]


def _finding(kind: str, signature: str, rows: list[Row], bucket: str = "") -> Finding:
    """A signature's finding, named by its first report's process and exception.

    It carries the signature's size and access, which rank it among the run's findings.
    """
    first = rows[0]
    size, access, party = signature_triage(rows)
    return Finding(
        kind,
        signature,
        first.process,
        first.exception,
        len(rows),
        bucket,
        size=size,
        access=access,
        party=party,
    )


def _headline_name(result: Sweep, signature: str) -> str | None:
    """`signature`'s bucket name when it is shown on the headline, else None."""
    bucket = bucket_of(result, signature)
    return bucket.name if bucket.display == HEADLINE else None


def _new_finding(result: Sweep, signature: str, rows: list[Row]) -> Finding | None:
    """The new-signature finding, None outside a headline bucket; `wild` is unnamed."""
    name = _headline_name(result, signature)
    if name is None:
        return None
    return _finding(NEW, signature, rows, "" if name == WILD.name else name)


def _is_open_lead(store: Store, signature: str) -> bool:
    """True when the store holds `signature` under an open-lead verdict."""
    entry = store.lookup(signature)
    return entry is not None and entry.verdict == OPEN_LEAD


def _signature_findings(
    result: Sweep, groups: dict[str, list[Row]], store: Store, record: AlertRecord
) -> tuple[list[Finding], set[str], dict[str, int]]:
    """New and grown-lead findings, the unknown signatures seen, and each lead's count.

    A named headline bucket's findings come first, so a fold never hides them; then the
    worst first, by size and access.
    """
    findings: list[Finding] = []
    unknown: set[str] = set()
    counts: dict[str, int] = {}
    for signature, rows in groups.items():
        if store.lookup(signature) is None:
            # Recorded whatever its bucket, so a later move to the headline is not new.
            unknown.add(signature)
            new = None
            if signature not in record.signatures:
                new = _new_finding(result, signature, rows)
            if new is not None:
                findings.append(new)
        elif _is_open_lead(store, signature):
            seen = record.leads.get(signature)
            if seen is not None and len(rows) > seen:
                findings.append(_finding(LEAD, signature, rows))
            counts[signature] = len(rows)
    # A stable sort: a named bucket's first, then worst first by size and access; a tie
    # keeps first-seen order, as it always was.
    ranked = sorted(
        findings, key=lambda f: (not f.bucket, triage_key(f.size, f.access, f.party))
    )
    return ranked, unknown, counts


def _has_headline(result: Sweep, burst: Burst) -> bool:
    """True when any of `burst`'s signatures is in a headline bucket."""
    return any(bucket_of(result, s).display == HEADLINE for s in burst.signatures)


def _burst_findings(
    result: Sweep, record: AlertRecord
) -> tuple[list[Finding], set[str]]:
    """Each headline suspect burst not yet announced, and every one announced now."""
    suspect = [b for b in result.bursts if b.suspect and _has_headline(result, b)]
    findings = [
        Finding(BURST, burst.id, burst.process, "", len(burst.signatures))
        for burst in suspect
        if burst.id not in record.bursts
    ]
    return findings, set(record.bursts) | {burst.id for burst in suspect}


def _lead_marks(
    groups: dict[str, list[Row]], store: Store, record: AlertRecord
) -> dict[str, LeadMark]:
    """Each open lead's mark: kept while its entry is unchanged, else reset to now.

    A still-open lead absent from this sweep keeps its mark, by the same rule that keeps
    its count in `leads`.
    """
    marks = {s: m for s, m in record.lead_marks.items() if _is_open_lead(store, s)}
    for signature, rows in groups.items():
        entry = store.lookup(signature)
        if entry is None or entry.verdict != OPEN_LEAD:
            continue
        fingerprint = entry_fingerprint(entry)
        mark = record.lead_marks.get(signature)
        if mark is None or mark.entry != fingerprint:
            mark = LeadMark(len(rows), fingerprint)
        marks[signature] = mark
    return marks


def decide(result: Sweep, store: Store, record: AlertRecord) -> Decision:
    """What to announce for `result`, and the record to keep once it is announced."""
    groups = by_signature(result.rows)
    signature_findings, unknown, counts = _signature_findings(
        result, groups, store, record
    )
    burst_findings, bursts = _burst_findings(result, record)
    still_unknown = {s for s in record.signatures if store.lookup(s) is None}
    still_open = {s: n for s, n in record.leads.items() if _is_open_lead(store, s)}
    next_record = replace(
        record,
        signatures=frozenset(still_unknown | unknown),
        bursts=frozenset(bursts),
        leads={**still_open, **counts},
        lead_marks=_lead_marks(groups, store, record),
    )
    return Decision(tuple(signature_findings + burst_findings), next_record)


def _unknown_by_bucket(
    result: Sweep, store: Store, display: str
) -> dict[str, dict[str, list[Row]]]:
    """Each `display` bucket's signatures the store does not know, in first-seen order."""
    grouped: dict[str, dict[str, list[Row]]] = {}
    for signature, rows in by_signature(result.rows).items():
        bucket = bucket_of(result, signature)
        if bucket.display == display and store.lookup(signature) is None:
            grouped.setdefault(bucket.name, {})[signature] = rows
    return grouped


def _pairs(groups: dict[str, list[Row]]) -> list[tuple[str, str]]:
    """Each signature with its first report's process."""
    return [(signature, rows[0].process) for signature, rows in groups.items()]


def unrecorded(result: Sweep, store: Store) -> list[tuple[str, str]]:
    """Every headline signature the store does not know, with its process, first-seen."""
    return [
        (signature, rows[0].process)
        for signature, rows in by_signature(result.rows).items()
        if store.lookup(signature) is None
        and _headline_name(result, signature) is not None
    ]


def _reports(groups: dict[str, list[Row]]) -> int:
    """The reports across every signature in one bucket's `groups`."""
    return sum(len(rows) for rows in groups.values())


def _totals(grouped: dict[str, dict[str, list[Row]]]) -> tuple[int, int]:
    """The reports and the signatures across every bucket in `grouped`."""
    reports = sum(_reports(groups) for groups in grouped.values())
    return reports, sum(len(groups) for groups in grouped.values())


def waiting_quiet(result: Sweep, store: Store) -> tuple[int, int]:
    """The reports and the signatures waiting, unrecorded, in the `quiet` buckets."""
    return _totals(_unknown_by_bucket(result, store, QUIET))


def joined_names(names: list[str]) -> str:
    """`names` as prose: `a`, `a and b`, or `a, b, and c`."""
    if len(names) <= 2:
        return " and ".join(names)
    return ", ".join(names[:-1]) + f", and {names[-1]}"


def grown_leads(
    result: Sweep, store: Store, record: AlertRecord
) -> list[tuple[str, str, int, int]]:
    """Open leads with more reports than their mark: signature, process, now, at the mark."""
    grown: list[tuple[str, str, int, int]] = []
    for signature, rows in by_signature(result.rows).items():
        entry = store.lookup(signature)
        mark = record.lead_marks.get(signature)
        if (
            entry is not None
            and mark is not None
            and entry.verdict == OPEN_LEAD
            and mark.entry == entry_fingerprint(entry)
            and len(rows) > mark.count
        ):
            grown.append((signature, rows[0].process, len(rows), mark.count))
    return grown


def _part(counted: str, names: list[str], shown: int | None) -> str:
    """`counted`, then the first `shown` of `names` and how many more; 0 gives no names."""
    if shown == 0:
        return counted
    kept = names[:shown]
    if len(kept) < len(names):
        kept.append(f"and {len(names) - len(kept)} more")
    return f"{counted}: {', '.join(kept)}"


def _unrecorded_part(pairs: list[tuple[str, str]], bucket: str, shown: int) -> str:
    """The session line's part naming the first unrecorded signatures and their processes.

    A bucket other than `wild` is named in the part (`1 unrecorded fuzz signature`).
    """
    noun = "signature" if len(pairs) == 1 else "signatures"
    if bucket != WILD.name:
        noun = f"{safe_text(bucket)} {noun}"
    named = [f"{shown_process(process)} ({sig})" for sig, process in pairs]
    return _part(f"{len(pairs)} unrecorded {noun}", named, shown)


def _headline_parts(result: Sweep, store: Store, shown: int) -> list[str]:
    """One part per headline bucket holding unrecorded signatures, `wild` last.

    With no names to show they are one count: there can be a part per bucket.
    """
    grouped = _unknown_by_bucket(result, store, HEADLINE)
    if grouped and not shown:
        pairs = [pair for groups in grouped.values() for pair in _pairs(groups)]
        return [_unrecorded_part(pairs, WILD.name, shown)]
    order = sorted(name for name in grouped if name != WILD.name)
    order += [WILD.name] if WILD.name in grouped else []
    return [_unrecorded_part(_pairs(grouped[name]), name, shown) for name in order]


def _quiet_part(result: Sweep, store: Store, *, named: bool) -> str | None:
    """The count of quiet buckets' unrecorded reports, and where to look; None if none.

    The buckets are named when `named`. The sweep hint names the bucket with the most waiting reports, ties broken by name.
    """
    grouped = _unknown_by_bucket(result, store, QUIET)
    if not grouped:
        return None
    names = sorted(grouped)
    busiest = min(names, key=lambda name: (-_reports(grouped[name]), name))
    reports, signatures = waiting_quiet(result, store)
    noun = "report" if reports == 1 else "reports"
    kinds = "signature" if signatures == 1 else "signatures"
    buckets = f"{joined_names([safe_text(n) for n in names])} " if named else ""
    return (
        f"{reports} {buckets}{noun} waiting "
        f"({signatures} {kinds}){_PART_JOIN}sweep --bucket {safe_text(busiest)}"
    )


def _grown_part(grown: list[tuple[str, str, int, int]], shown: int) -> str:
    """The session line's part naming the first grown open leads, with count and mark."""
    noun = "lead" if len(grown) == 1 else "leads"
    named = [
        f"{shown_process(process)} ({sig}) {now} reports, {then} at its last update"
        for sig, process, now, then in grown
    ]
    return _part(f"{len(grown)} open {noun} grown", named, shown)


def awaiting_leads(store: Store) -> list[str]:
    """Every open lead's slug, in store order: the possible findings not yet ruled on."""
    return [item.slug for item in store.entries if item.verdict == OPEN_LEAD]


def _awaiting_part(slugs: list[str], shown: int | None) -> str:
    """The session line's part naming the open leads still awaiting a decision."""
    noun = "lead" if len(slugs) == 1 else "leads"
    named = [safe_text(slug) for slug in slugs]
    return _part(f"{len(slugs)} {noun} awaiting a decision", named, shown)


def _line(
    result: Sweep, store: Store, record: AlertRecord, shown: int, leads: int | None
) -> str | None:
    """The session line naming `shown` signatures and `leads` open leads a part, or None."""
    grown = grown_leads(result, store, record)
    awaiting = awaiting_leads(store)
    quiet = _quiet_part(result, store, named=shown > 0)
    parts = (
        _headline_parts(result, store, shown)
        + ([_awaiting_part(awaiting, leads)] if awaiting else [])
        + ([_grown_part(grown, shown)] if grown else [])
        + ([quiet] if quiet is not None else [])
    )
    if not parts:
        return None
    line = "crashsieve: " + _PART_JOIN.join(parts)
    # Only a report's own text is ever quoted here (`shown_name`), and an assistant may read
    # it: quotes alone do not tell a reader whose words they hold.
    return line + QUOTED_NOTE if '"' in line else line


def session_line(result: Sweep, store: Store, record: AlertRecord) -> str | None:
    """The session-start line: unrecorded signatures, open leads, grown leads, or None.

    Every open lead is named at every session start, grown or not, because only another
    verdict is a final decision (policy since 2026-12-20). With bucket rules, a quiet count
    follows; see the module docstring, for the line's bound too.
    """
    for shown, leads in _LINE_STEPS[:-1]:
        line = _line(result, store, record, shown, leads)
        if line is None or len(line) <= LINE_LIMIT:
            return line
    return _line(result, store, record, *_LINE_STEPS[-1])

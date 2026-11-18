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
not know, and every open lead with more reports than its mark, so a missed notification
about a lead is not lost; updating the lead's entry after looking resets its mark.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, replace

from cs_alert_record import AlertRecord, LeadMark
from cs_group import by_signature
from cs_notify import BURST, LEAD, NEW, Finding, safe_text
from cs_row import Row
from cs_store import Entry, Store
from cs_sweep import Sweep

OPEN_LEAD = "open-lead"
#: Hex digits kept from an entry's digest: the same width as a signature ID.
_FINGERPRINT_DIGITS = 12
#: How the session line's parts are joined.
_PART_JOIN = "; "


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


def _finding(kind: str, signature: str, rows: list[Row]) -> Finding:
    """A signature's finding, named by its first report's process and exception."""
    first = rows[0]
    return Finding(kind, signature, first.process, first.exception, len(rows))


def _is_open_lead(store: Store, signature: str) -> bool:
    """True when the store holds `signature` under an open-lead verdict."""
    entry = store.lookup(signature)
    return entry is not None and entry.verdict == OPEN_LEAD


def _signature_findings(
    groups: dict[str, list[Row]], store: Store, record: AlertRecord
) -> tuple[list[Finding], set[str], dict[str, int]]:
    """New and grown-lead findings, the unknown signatures seen, and each lead's count."""
    findings: list[Finding] = []
    unknown: set[str] = set()
    counts: dict[str, int] = {}
    for signature, rows in groups.items():
        if store.lookup(signature) is None:
            unknown.add(signature)
            if signature not in record.signatures:
                findings.append(_finding(NEW, signature, rows))
        elif _is_open_lead(store, signature):
            seen = record.leads.get(signature)
            if seen is not None and len(rows) > seen:
                findings.append(_finding(LEAD, signature, rows))
            counts[signature] = len(rows)
    return findings, unknown, counts


def _burst_findings(
    result: Sweep, record: AlertRecord
) -> tuple[list[Finding], set[str]]:
    """Each suspect burst not yet announced, and every suspect burst ID announced now."""
    suspect = [burst for burst in result.bursts if burst.suspect]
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
    signature_findings, unknown, counts = _signature_findings(groups, store, record)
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


def unrecorded(result: Sweep, store: Store) -> list[tuple[str, str]]:
    """Every signature the store does not know, with its process, in first-seen order."""
    return [
        (signature, rows[0].process)
        for signature, rows in by_signature(result.rows).items()
        if store.lookup(signature) is None
    ]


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


def _unrecorded_part(pairs: list[tuple[str, str]]) -> str:
    """The session line's part naming each unrecorded signature and its process."""
    noun = "signature" if len(pairs) == 1 else "signatures"
    named = ", ".join(f"{safe_text(process)} ({sig})" for sig, process in pairs)
    return f"{len(pairs)} unrecorded {noun}: {named}"


def _grown_part(grown: list[tuple[str, str, int, int]]) -> str:
    """The session line's part naming each grown open lead, its count and its mark."""
    noun = "lead" if len(grown) == 1 else "leads"
    named = ", ".join(
        f"{safe_text(process)} ({sig}) {now} reports, {then} at its last update"
        for sig, process, now, then in grown
    )
    return f"{len(grown)} open {noun} grown: {named}"


def session_line(result: Sweep, store: Store, record: AlertRecord) -> str | None:
    """The session-start line naming unrecorded signatures and grown open leads, or None."""
    pairs = unrecorded(result, store)
    grown = grown_leads(result, store, record)
    parts = ([_unrecorded_part(pairs)] if pairs else []) + (
        [_grown_part(grown)] if grown else []
    )
    if not parts:
        return None
    return "crashsieve: " + _PART_JOIN.join(parts)

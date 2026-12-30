"""Keep an alert run honest when its record is full: make room, and remember what was said.

A record over its bound once announced nothing more until someone deleted it, so a flood
of invented dumps could silence every real crash after it. Now a run over the bound:

1. drops the IDs whose reports are gone (`_without_gone`), which may be all it needs;
2. writes the rest packed, which holds more than twice as many (`cs_alert_record`);
3. when even that is full, keeps what it already held and then the worst new ones, and
   notes the day and one digest of the findings left out. The same findings stay quiet for
   the rest of that day; any change to them, a new signature above all, is announced.

No bounded record can name an unbounded set, so step 3 has to err one way. It announces
some again when something new arrives, and never hides the new one.

Pure, as `cs_alert` is.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence
from dataclasses import replace

import cs_alert_record
from cs_alert_record import AlertRecord
from cs_group import by_signature
from cs_notify import BURST, LEAD, NEW, Finding
from cs_sweep import Sweep

#: Hex digits kept of a digest: the same width as a signature ID.
_DIGEST_DIGITS = 12


def _held_out(findings: Sequence[Finding], day: str) -> str:
    """The record's note that `findings` were announced on `day`; empty for none."""
    if not findings:
        return ""
    keys = "\n".join(sorted(f"{finding.kind} {finding.key}" for finding in findings))
    digest = hashlib.sha256(keys.encode("ascii")).hexdigest()[:_DIGEST_DIGITS]
    return f"{day} {digest}"


def _recordable(findings: Sequence[Finding]) -> list[Finding]:
    """The findings the record holds by ID; a lead's count is kept apart, and always."""
    return [finding for finding in findings if finding.kind != LEAD]


def not_yet_announced(
    findings: Sequence[Finding], record: AlertRecord, day: str
) -> tuple[Finding, ...]:
    """`findings` without those a full record left out and already announced on `day`."""
    same = _held_out(_recordable(findings), day) == record.overflow != ""
    return tuple(f for f in findings if f.kind == LEAD or not same)


def _without_gone(record: AlertRecord, result: Sweep) -> AlertRecord:
    """`record` without the signatures and bursts no report in the sweep has.

    Safe to forget: nobody has judged such a signature, or it would have left the record,
    and none of its reports is left to look at. It is announced again only if a report
    with it arrives later, which is a crash that did happen again, and that nobody has
    ruled on. An archive that is briefly empty costs one repeated, bounded notification.
    It is done only for a record over its bound, so an ordinary one forgets nothing.
    """
    return replace(
        record,
        signatures=record.signatures & by_signature(result.rows).keys(),
        bursts=record.bursts & {burst.id for burst in result.bursts},
    )


def _squeezed(
    wanted: AlertRecord, before: AlertRecord, findings: Sequence[Finding], day: str
) -> AlertRecord:
    """`wanted` cut to the IDs that fit packed, noting the findings left out.

    What `before` held stays first, so an ID once held is not announced again; then this
    run's findings, worst first; then the signatures shown nowhere (`cs_alert`).
    """
    new = _recordable(findings)
    ids = [
        *((BURST, key) for key in sorted(before.bursts & wanted.bursts)),
        *((NEW, key) for key in sorted(before.signatures & wanted.signatures)),
        *((finding.kind, finding.key) for finding in new),
        *((NEW, key) for key in sorted(wanted.signatures)),
    ]
    held = set(list(dict.fromkeys(ids))[: cs_alert_record.packed_room(wanted)])
    return replace(
        wanted,
        signatures=frozenset(key for kind, key in held if kind == NEW),
        bursts=frozenset(key for kind, key in held if kind == BURST),
        overflow=_held_out([f for f in new if (f.kind, f.key) not in held], day),
    )


def make_room(
    wanted: AlertRecord,
    before: AlertRecord,
    result: Sweep,
    findings: Sequence[Finding],
    *,
    day: str,
    problem: str,
) -> AlertRecord:
    """The record to write for `wanted`, which is over its bound.

    `problem` is set on it only when dropping what is gone was not enough. `findings` are
    the run's own, those already announced today included.
    """
    kept = _without_gone(wanted, result)
    if cs_alert_record.fits(kept):
        return kept
    return _squeezed(replace(kept, problem=problem), before, findings, day)

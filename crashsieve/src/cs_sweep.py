"""Sweep reports into signatures and bursts, and render them as a table or as JSON.

`cs_collect` finds and reads the files; this groups, tags and shows them.

The table is for a person: simulated dumps first, one line each, then new signatures, worst
first by size and then access (`cs_size.triage_key`), each with its reports, then each known
signature on one line, then bursts, then anything unreadable. With a rules file
(`cs_buckets`), each signature carries its bucket (`cs_bucketing`): the table lists new
signatures under one heading per bucket, most visible first, a silent bucket as its heading
line alone, and the JSON gives each signature a `bucket` object. With no rules, no claim
file is read and both renderings are exactly as they were before buckets existed. The JSON
carries every field for a script to read. A sweep narrowed to one signature or one burst
(`select_files`, `restrict`) has a detail view instead: every field of every report in it.

Report fields are untrusted text, so both renderings are safe to print whatever a report
holds: the table spells out lone surrogates and terminal control characters, and the JSON
is ASCII with every such character escaped. The shared `stdio_utf8` library must already be
importable: the caller installs it through `cs_libs.install` first.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

import cs_bucketing
import cs_claims
import stdio_utf8
from cs_buckets import SILENT, WILD, Bucket, BucketsError, Rules
from cs_collect import DUMP_SUFFIX, HANG_SUFFIX
from cs_collect import collect as collect
from cs_group import DEFAULT_WINDOW, Burst, by_signature, find_bursts, signature_id
from cs_kernel_dump import WindowsKernelDumpRow
from cs_minidump import SIMULATED
from cs_panic import PanicRow
from cs_party import party_label
from cs_plugins import ReportParserPlugin
from cs_row import COARSE_NOTE, Row, SanitizerRow, Unreadable, capture_time
from cs_size import signature_triage, size_of, triage_key
from cs_store import Store

_INDENT = "    "
#: The width of a detail view's field labels, so the values line up.
_LABEL_WIDTH = 13
#: Each report's source as the page names it, by the reader that read it.
CRASH_REPORT = "Crash report"
HANG_REPORT = "Hang report"
KERNEL_DUMP = "Kernel dump"
KERNEL_PANIC = "Kernel panic"
MINIDUMP = "Minidump"
SANITIZER = "Sanitizer"
#: Between "Sanitizer" and a sidecar's producer: a middle dot with a space either side.
_PRODUCER_SEPARATOR = " \u00b7 "
#: No rules file: every report wild, and no claim read. Frozen, so one instance is shared.
NO_RULES = Rules()


@dataclass(frozen=True)
class Sweep:
    """One sweep's rows, unreadable files and bursts, and its simulated dumps apart.

    A simulated dump is one an app wrote on purpose without crashing, so it is no crash:
    it is listed (on the page, in its Simulated group), but is in no signature, burst or
    alert. `buckets` maps each signature ID to its bucket, empty when no rules were
    given; `bad_claims` are the claim files that could not be used, none read without rules.
    """

    rows: tuple[Row, ...]
    unreadable: tuple[Unreadable, ...]
    bursts: tuple[Burst, ...]
    simulated: tuple[Row, ...] = ()
    buckets: Mapping[str, Bucket] = field(default_factory=dict)
    bad_claims: tuple[Unreadable, ...] = ()


def source_label(row: Row) -> str:
    """The page's name for the kind of report `row` was read from.

    It follows `cs_collect.read_report`: sanitizer, Windows kernel dump, and Apple kernel
    panic rows by their class, never by their name alone; a `.hang` or `.dmp` file by its
    suffix; and anything else was read as `.ips`.
    A sanitizer row names its sidecar's producer when it has one; that is untrusted text,
    left for the page to escape and cap.
    """
    if isinstance(row, SanitizerRow):
        producer = row.producer
        return SANITIZER + _PRODUCER_SEPARATOR + producer if producer else SANITIZER
    if isinstance(row, WindowsKernelDumpRow):
        return KERNEL_DUMP
    if isinstance(row, PanicRow):
        return KERNEL_PANIC
    suffix = Path(row.file).suffix.lower()
    if suffix == HANG_SUFFIX:
        return HANG_REPORT
    return MINIDUMP if suffix == DUMP_SUFFIX else CRASH_REPORT


def _is_simulated(row: Row) -> bool:
    """Whether `row` is a simulated dump: the one place that rule is decided.

    Only a dump can be: `cs_collect.read_report` gives a `.dmp` file, and only one, to the
    dump reader, which names the exception from a numeric code, macOS's or Windows' own. An
    `.ips` report's exception type is untrusted text, and one reading "simulated" would
    otherwise be set apart and never alert.
    """
    return Path(row.file).suffix.lower() == DUMP_SUFFIX and row.exception == SIMULATED


def sweep(
    paths: Sequence[Path],
    *,
    since: date | None,
    window: timedelta = DEFAULT_WINDOW,
    rules: Rules = NO_RULES,
    parsers: Sequence[ReportParserPlugin] = (),
) -> Sweep:
    """Collect the reports, set simulated dumps apart, find the rest's bursts, and tag them.

    With no rules, no claim file is read and no signature is tagged: every one is wild.
    A claim that cannot be used is listed in `bad_claims` and the sweep goes on.
    """
    collected, unreadable = collect(paths, since=since, parsers=parsers)
    rows = tuple(r for r in collected if not _is_simulated(r))
    simulated = tuple(r for r in collected if _is_simulated(r))
    bursts = tuple(find_bursts(rows, window))
    if not rules.rules:
        return Sweep(rows, unreadable, bursts, simulated)
    claims, bad = cs_claims.collect_claims(paths)
    tagged = cs_bucketing.signature_buckets(by_signature(rows), rules, claims)
    return Sweep(rows, unreadable, bursts, simulated, tagged, bad)


def bucket_of(result: Sweep, signature: str) -> Bucket:
    """The bucket `signature` was tagged with, `WILD` when it was not tagged."""
    return result.buckets.get(signature, WILD)


def only_bucket(result: Sweep, name: str, rules: Rules) -> Sweep:
    """The sweep cut down to the reports of the signatures in bucket `name`.

    :raises BucketsError: `rules` define no bucket `name` (`wild` is always defined).
    """
    if name != WILD.name and rules.display_of(name) is None:
        raise BucketsError(f"unknown bucket `{name}`")
    files = {
        row.file
        for signature, rows in by_signature(result.rows).items()
        if bucket_of(result, signature).name == name
        for row in rows
    }
    return restrict(result, files)


def _signature_line(signature: str, rows: list[Row]) -> str:
    """A signature's summary: size and access, process, exception and signal, count, top."""
    first = rows[0]
    top = first.frames[0] if first.frames else "?"
    size, access, _party = signature_triage(rows)
    return (
        f"{signature}  {size} {access}  {first.process}  "
        f"{first.exception}/{first.signal}  {len(rows)} report(s)  top: {top}"
    )


def _coarse_note(rows: Sequence[Row]) -> list[str]:
    """The line under a coarse signature's own, nothing for any other."""
    return [_INDENT + COARSE_NOTE] if rows[0].coarse else []


def _ranked(new: Mapping[str, list[Row]]) -> list[tuple[str, list[Row]]]:
    """*new*'s signatures worst first, by size then access; a tie keeps first-seen order."""
    return sorted(new.items(), key=lambda item: triage_key(*signature_triage(item[1])))


def _burst_line(burst: Burst) -> str:
    """A burst's one line, flagged when it spans several signatures."""
    flag = "  possible memory corruption" if burst.suspect else ""
    return (
        f"BURST  {burst.id}  {burst.process}  {burst.start} to {burst.end}  "
        f"{len(burst.files)} report(s), {len(burst.signatures)} signature(s){flag}"
    )


def _shown(line: str) -> str:
    """`line` safe for a terminal: lone surrogates and control characters spelled out.

    A field holding a line break or an escape sequence would otherwise forge a row or act
    on the terminal; a lone surrogate would make a strict UTF-8 stream raise.
    """
    return stdio_utf8.spell_unsafe(stdio_utf8.printable(line))


def render_table(result: Sweep, store: Store) -> str:
    """The sweep as plain text for a terminal; simulated dumps follow the summary line."""
    groups = by_signature(result.rows)
    new = {s: r for s, r in groups.items() if store.lookup(s) is None}
    lines = [
        f"{len(result.rows)} report(s), {len(groups)} signature(s): "
        f"{len(new)} new, {len(groups) - len(new)} known"
    ]
    lines.extend(
        f"SIMULATED  {row.process}  {row.time}  {row.file}" for row in result.simulated
    )
    if result.buckets:
        lines.extend(_bucketed_new(result, new))
    else:
        for signature, rows in _ranked(new):
            lines.extend(_new_block(signature, rows, ""))
    for signature, rows in groups.items():
        entry = store.lookup(signature)
        if entry is not None:
            lines.append(
                f"KNOWN  {signature}  {entry.slug} ({entry.verdict})  {len(rows)} report(s)"
            )
            lines.extend(_coarse_note(rows))
    lines.extend(_burst_line(burst) for burst in result.bursts)
    unusable = (*result.unreadable, *result.bad_claims)
    lines.extend(f"UNREADABLE  {u.file}: {u.reason}" for u in unusable)
    return "".join(_shown(line) + "\n" for line in lines)


def _new_block(signature: str, rows: list[Row], link: str) -> list[str]:
    """A new signature's line, with a claim's link when it has one, then its reports."""
    shown_link = f"  link: {link}" if link else ""
    lines = [f"NEW    {_signature_line(signature, rows)}{shown_link}"]
    lines.extend(_coarse_note(rows))
    lines.extend(f"{_INDENT}{row.time}  {row.file}" for row in rows)
    return lines


def _bucket_place(key: tuple[str, str]) -> tuple[int, bool, str]:
    """Where a (display, name) heading goes: most visible first, wild first, then by name."""
    display, name = key
    return (cs_bucketing.display_rank(display), name != WILD.name, name)


def _bucketed_new(result: Sweep, new: dict[str, list[Row]]) -> list[str]:
    """The new signatures under one heading per bucket; a silent bucket is its heading."""
    grouped: dict[tuple[str, str], dict[str, list[Row]]] = {}
    for signature, rows in new.items():
        bucket = bucket_of(result, signature)
        grouped.setdefault((bucket.display, bucket.name), {})[signature] = rows
    lines: list[str] = []
    for key in sorted(grouped, key=_bucket_place):
        members = grouped[key]
        reports = sum(len(rows) for rows in members.values())
        lines.append(f"{key[1]}: {reports} report(s), {len(members)} signature(s)")
        if key[0] == SILENT:
            continue
        for signature, rows in _ranked(members):
            lines.extend(_new_block(signature, rows, bucket_of(result, signature).link))
    return lines


def _signature_record(
    signature: str, rows: list[Row], store: Store, result: Sweep
) -> dict[str, object]:
    """One signature's JSON object: ID, count, process, triage, store entry and files.

    Its triage is `cs_size.signature_triage`'s size and access. A tagged sweep adds the
    signature's bucket, so an untagged one keeps the shape it had before buckets existed.
    """
    size, access, party = signature_triage(rows)
    entry = store.lookup(signature)
    known = None if entry is None else {"slug": entry.slug, "verdict": entry.verdict}
    record: dict[str, object] = {
        "id": signature,
        "count": len(rows),
        "process": rows[0].process,
        "size": size,
        "severity": size,
        "party": party,
        "party_label": party_label(party),
        "access": access,
        "known": known,
        "files": [r.file for r in rows],
    }
    if result.buckets:
        record["bucket"] = asdict(bucket_of(result, signature))
    if rows[0].coarse:
        record |= {"coarse": True, "note": COARSE_NOTE}
    return record


def _row_record(row: Row) -> dict[str, object]:
    """One row's JSON object; `signed_extra` only when the row has any.

    Few rows do, so every other one keeps the shape it had before the field existed.
    """
    record = asdict(row)
    record["severity"] = size_of(row)
    record["party_label"] = party_label(row.party)
    if not row.signed_extra:
        del record["signed_extra"]
    return record


def _newest_first(rows: Sequence[Row]) -> list[Row]:
    """Return `rows` with parseable capture times newest-first, then untimed rows."""
    timed: list[tuple[datetime, Row]] = []
    untimed: list[Row] = []
    for row in rows:
        when = capture_time(row)
        if when is None:
            untimed.append(row)
        else:
            timed.append((when, row))
    timed.sort(key=lambda pair: pair[0], reverse=True)
    return [row for _, row in timed] + untimed


def render_json(result: Sweep, store: Store) -> str:
    """The sweep as JSON: every row, signature, burst, unreadable file and simulated dump.

    Rows are ordered newest-first so detail views showing `rows[0]` match the newest report.
    json.dumps escapes every non-ASCII character, a lone surrogate included, so the text
    is ASCII and any stream can carry it.
    """
    groups = by_signature(result.rows)
    document: dict[str, object] = {
        "rows": [_row_record(r) for r in _newest_first(result.rows)],
        "signatures": [
            _signature_record(s, r, store, result) for s, r in groups.items()
        ],
        "bursts": [{**asdict(b), "suspect": b.suspect} for b in result.bursts],
        "unreadable": [asdict(u) for u in result.unreadable],
        "simulated": [_row_record(r) for r in result.simulated],
    }
    if result.bad_claims:
        document["bad_claims"] = [asdict(u) for u in result.bad_claims]
    return json.dumps(document, indent=2, ensure_ascii=True) + "\n"


def select_files(
    result: Sweep, *, signature: str | None, burst: str | None
) -> list[str]:
    """The files of the rows with `signature`, else of the burst `burst`; empty when none."""
    if signature is not None:
        return [r.file for r in result.rows if signature_id(r) == signature]
    return [f for b in result.bursts if b.id == burst for f in b.files]


def restrict(result: Sweep, files: Collection[str]) -> Sweep:
    """The sweep cut down to the rows of `files` and the bursts holding any of them.

    The tags and the bad claims are kept, so a narrowed sweep still shows each bucket.
    """
    return Sweep(
        tuple(r for r in result.rows if r.file in files),
        (),
        tuple(b for b in result.bursts if any(f in files for f in b.files)),
        buckets=result.buckets,
        bad_claims=result.bad_claims,
    )


def _report_block(row: Row) -> list[str]:
    """Every non-empty field of `row`, one labeled line each, frames numbered from 0."""
    pairs = [
        ("file", row.file),
        ("time", row.time),
        ("process", row.process),
        ("path", row.path),
        ("parent", row.parent),
        ("responsible", row.responsible),
        ("coalition", row.coalition),
        ("exception", row.exception),
        ("signal", row.signal),
        ("subtype", row.subtype),
        ("access", row.access),
        ("termination", row.termination),
        ("thread", row.thread),
        ("build", row.build),
        ("producer", row.producer),
        ("target", row.target),
        ("link", row.link),
        ("reason", row.reason),
        ("also signed", " ".join(part for part in row.signed_extra if part)),
    ]
    pairs.extend(("abort", line) for line in row.abort)
    pairs.extend((f"frame {i}", frame) for i, frame in enumerate(row.frames))
    return [
        f"{_INDENT}{label:<{_LABEL_WIDTH}}{value}" for label, value in pairs if value
    ]


def _detail(header: str, rows: Sequence[Row], notes: Sequence[str] = ()) -> str:
    """`header` and `notes`, then a blank line and a block per report, every line safe."""
    lines = [header, *notes]
    for row in rows:
        lines.append("")
        lines.extend(_report_block(row))
    return "".join(_shown(line) + "\n" for line in lines)


def render_signature_detail(
    signature: str, rows: Sequence[Row], store: Store, notes: Sequence[str] = ()
) -> str:
    """One signature in full: its ID, process, count and store status, then each report.

    `rows` are the signature's own rows, at least one. `notes` follow the header line, one
    each (the sourcewarden leads it may match, `cs_leads.confirm_lines`), after the coarse
    one when the signature is coarse.
    """
    entry = store.lookup(signature)
    status = "NEW" if entry is None else f"KNOWN {entry.slug} ({entry.verdict})"
    header = (
        f"SIGNATURE  {signature}  {rows[0].process}  {len(rows)} report(s)  {status}"
    )
    return _detail(header, rows, (*_coarse_note(rows), *notes))


def render_burst_detail(burst: Burst, rows: Sequence[Row]) -> str:
    """One burst in full: its usual line, then each of its reports in the burst's order.

    `rows` must hold a row for every file in `burst`.
    """
    by_file = {r.file: r for r in rows}
    return _detail(_burst_line(burst), [by_file[f] for f in burst.files])

"""Collect reports from files and folders, and render a sweep as a table or as JSON.

The table is for a person: new signatures first, each with its reports, then each known
signature on one line, then bursts, then anything unreadable. The JSON carries every field
for a script or an assistant session to read. A sweep narrowed to one signature or one burst
(`select_files`, `restrict`) has a detail view instead: every field of every report in it.

Report fields are untrusted text, so both renderings are safe to print whatever a report
holds: the table spells out lone surrogates and terminal control characters, and the JSON
is ASCII with every such character escaped. The shared `stdio_utf8` library must already be
importable: the caller installs it through `cs_libs.install` first.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Sequence
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from pathlib import Path

import stdio_utf8
from cs_group import DEFAULT_WINDOW, Burst, by_signature, find_bursts, signature_id
from cs_row import Row, Unreadable, capture_time, hang_row, read_row
from cs_store import Store

#: The report suffixes a walked folder yields; a file named directly is read whatever it is.
SUFFIXES = (".ips", ".hang")
_INDENT = "    "
_HANG = ".hang"
#: The width of a detail view's field labels, so the values line up.
_LABEL_WIDTH = 13


@dataclass(frozen=True)
class Sweep:
    """One sweep's rows, unreadable files and bursts."""

    rows: tuple[Row, ...]
    unreadable: tuple[Unreadable, ...]
    bursts: tuple[Burst, ...]


def _files(paths: Sequence[Path]) -> list[Path]:
    """Every report file under `paths`: each folder walked and sorted, each file as named.

    A file named directly is taken whatever its suffix, because the person asked for it;
    a name that is neither a folder nor readable becomes Unreadable when it is read.
    """
    found: list[Path] = []
    for path in paths:
        if path.is_dir():
            found.extend(
                sorted(
                    p for p in path.rglob("*") if p.suffix in SUFFIXES and p.is_file()
                )
            )
        else:
            found.append(path)
    return found


def _read(path: Path) -> Row | Unreadable:
    """The row for one file, or why it could not be read."""
    if path.suffix == _HANG:
        try:
            return hang_row(path)
        except OSError as exc:
            return Unreadable(str(path), str(exc))
    return read_row(path)


def collect(
    paths: Sequence[Path], *, since: date | None
) -> tuple[tuple[Row, ...], tuple[Unreadable, ...]]:
    """Read every report under `paths`; keep rows captured on or after `since`.

    A row whose capture time does not parse is kept: dropping it would hide a report the
    person cannot date any other way.
    """
    rows: list[Row] = []
    unreadable: list[Unreadable] = []
    for path in _files(paths):
        result = _read(path)
        if isinstance(result, Unreadable):
            unreadable.append(result)
            continue
        when = capture_time(result)
        if since is None or when is None or when.date() >= since:
            rows.append(result)
    return tuple(rows), tuple(unreadable)


def sweep(
    paths: Sequence[Path], *, since: date | None, window: timedelta = DEFAULT_WINDOW
) -> Sweep:
    """Collect the reports and find their bursts."""
    rows, unreadable = collect(paths, since=since)
    return Sweep(rows, unreadable, tuple(find_bursts(rows, window)))


def _signature_line(signature: str, rows: list[Row]) -> str:
    """A signature's summary: process, exception and signal, count, and top frame."""
    first = rows[0]
    top = first.frames[0] if first.frames else "?"
    return (
        f"{signature}  {first.process}  {first.exception}/{first.signal}  "
        f"{len(rows)} report(s)  top: {top}"
    )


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
    """The sweep as plain text for a terminal."""
    groups = by_signature(result.rows)
    new = {s: r for s, r in groups.items() if store.lookup(s) is None}
    lines = [
        f"{len(result.rows)} report(s), {len(groups)} signature(s): "
        f"{len(new)} new, {len(groups) - len(new)} known"
    ]
    for signature, rows in new.items():
        lines.append(f"NEW    {_signature_line(signature, rows)}")
        lines.extend(f"{_INDENT}{row.time}  {row.file}" for row in rows)
    for signature, rows in groups.items():
        entry = store.lookup(signature)
        if entry is not None:
            lines.append(
                f"KNOWN  {signature}  {entry.slug} ({entry.verdict})  {len(rows)} report(s)"
            )
    lines.extend(_burst_line(burst) for burst in result.bursts)
    lines.extend(f"UNREADABLE  {u.file}: {u.reason}" for u in result.unreadable)
    return "".join(_shown(line) + "\n" for line in lines)


def _signature_record(
    signature: str, rows: list[Row], store: Store
) -> dict[str, object]:
    """One signature's JSON object: its ID, count, process, store entry and files."""
    entry = store.lookup(signature)
    known = None if entry is None else {"slug": entry.slug, "verdict": entry.verdict}
    return {
        "id": signature,
        "count": len(rows),
        "process": rows[0].process,
        "known": known,
        "files": [r.file for r in rows],
    }


def render_json(result: Sweep, store: Store) -> str:
    """The sweep as JSON: every row, signature, burst and unreadable file.

    json.dumps escapes every non-ASCII character, a lone surrogate included, so the text
    is ASCII and any stream can carry it.
    """
    groups = by_signature(result.rows)
    document = {
        "rows": [asdict(r) for r in result.rows],
        "signatures": [_signature_record(s, r, store) for s, r in groups.items()],
        "bursts": [{**asdict(b), "suspect": b.suspect} for b in result.bursts],
        "unreadable": [asdict(u) for u in result.unreadable],
    }
    return json.dumps(document, indent=2, ensure_ascii=True) + "\n"


def select_files(
    result: Sweep, *, signature: str | None, burst: str | None
) -> list[str]:
    """The files of the rows with `signature`, else of the burst `burst`; empty when none."""
    if signature is not None:
        return [r.file for r in result.rows if signature_id(r) == signature]
    return [f for b in result.bursts if b.id == burst for f in b.files]


def restrict(result: Sweep, files: Collection[str]) -> Sweep:
    """The sweep cut down to the rows of `files` and the bursts holding any of them."""
    return Sweep(
        tuple(r for r in result.rows if r.file in files),
        (),
        tuple(b for b in result.bursts if any(f in files for f in b.files)),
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
        ("exception", row.exception),
        ("signal", row.signal),
        ("subtype", row.subtype),
        ("termination", row.termination),
        ("thread", row.thread),
        ("build", row.build),
    ]
    pairs.extend(("abort", line) for line in row.abort)
    pairs.extend((f"frame {i}", frame) for i, frame in enumerate(row.frames))
    return [
        f"{_INDENT}{label:<{_LABEL_WIDTH}}{value}" for label, value in pairs if value
    ]


def _detail(header: str, rows: Sequence[Row]) -> str:
    """`header`, then a blank line and a block per report, every line made safe to print."""
    lines = [header]
    for row in rows:
        lines.append("")
        lines.extend(_report_block(row))
    return "".join(_shown(line) + "\n" for line in lines)


def render_signature_detail(signature: str, rows: Sequence[Row], store: Store) -> str:
    """One signature in full: its ID, process, count and store status, then each report.

    `rows` are the signature's own rows, at least one.
    """
    entry = store.lookup(signature)
    status = "NEW" if entry is None else f"KNOWN {entry.slug} ({entry.verdict})"
    header = (
        f"SIGNATURE  {signature}  {rows[0].process}  {len(rows)} report(s)  {status}"
    )
    return _detail(header, rows)


def render_burst_detail(burst: Burst, rows: Sequence[Row]) -> str:
    """One burst in full: its usual line, then each of its reports in the burst's order.

    `rows` must hold a row for every file in `burst`.
    """
    by_file = {r.file: r for r in rows}
    return _detail(_burst_line(burst), [by_file[f] for f in burst.files])

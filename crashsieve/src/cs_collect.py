"""Find the report files under the swept paths, and read each into a row.

Each file goes to one reader by its suffix, a plugin's parser, or its first bytes, and a
file that cannot be read becomes an `Unreadable` with the reason, never an exception. The
shared `atomic_write` library must already be importable: the caller installs it through
`cs_libs.install` first.
"""

from __future__ import annotations

import stat
from collections.abc import Collection, Sequence
from datetime import date
from pathlib import Path

import atomic_write
from cs_dump_row import dump_row
from cs_group import drop_twin_dumps
from cs_panic import panic_row_from_file
from cs_plugins import ReportParserPlugin
from cs_read import read_head
from cs_row import Row, Unreadable, capture_time, hang_row, read_row
from cs_sanitizer import (
    REPORT_SUFFIX,
    SIDECAR_SUFFIX,
    SNIFF_BYTES,
    is_sanitizer_file,
    sanitizer_row,
)

#: The suffix of a hang report, a minidump, and an Apple kernel panic.
HANG_SUFFIX = ".hang"
DUMP_SUFFIX = ".dmp"
PANIC_SUFFIX = ".panic"
#: The report suffixes a walked folder yields; a file named directly is read whatever it is.
SUFFIXES = (".ips", HANG_SUFFIX, DUMP_SUFFIX, PANIC_SUFFIX, REPORT_SUFFIX)
#: A sanitizer report's sidecar name ends so; it is read through its report, never alone.
_SIDECAR_END = REPORT_SUFFIX + SIDECAR_SUFFIX


def _files(paths: Sequence[Path], extra_suffixes: Collection[str] = ()) -> list[Path]:
    """Every report file under `paths`: each folder walked and sorted, each file as named.

    A file named directly is taken whatever its suffix, because the person asked for it;
    a name that is neither a folder nor readable becomes Unreadable when it is read. A
    sanitizer report's sidecar named directly stands for its report, since a sidecar is
    never a report of its own; a walked folder never yields one (`.json` is no suffix).
    """
    allowed = (*SUFFIXES, *extra_suffixes)
    found: list[Path] = []
    for path in paths:
        if path.is_dir():
            found.extend(
                sorted(
                    p
                    for p in path.rglob("*")
                    if p.suffix.lower() in allowed and p.is_file()
                )
            )
        elif path.name.lower().endswith(_SIDECAR_END):
            found.append(path.with_name(path.name[: -len(SIDECAR_SUFFIX)]))
        else:
            found.append(path)
    return found


def _safe_plugin_parse(parser: ReportParserPlugin, path: Path) -> Row | Unreadable:
    """Refuse symlinks/non-regular files and catch plugin exceptions per file."""
    try:
        info = path.lstat()
    except OSError as exc:
        return Unreadable(str(path), str(exc))
    if atomic_write.is_link_like(
        info.st_mode, getattr(info, "st_file_attributes", 0)
    ) or not stat.S_ISREG(info.st_mode):
        return Unreadable(str(path), "not a regular file")
    try:
        return parser.parse(path)
    except Exception as exc:  # noqa: BLE001 - isolate buggy third-party parser
        return Unreadable(str(path), f"plugin {parser.name} failed: {exc}")


def _plugin_read(
    path: Path, suffix: str, parsers: Sequence[ReportParserPlugin]
) -> Row | Unreadable | None:
    """Try custom `parsers` by suffix, then by sniffing `path`'s head, else return None."""
    for parser in parsers:
        if suffix in (ext.lower() for ext in parser.extensions):
            return _safe_plugin_parse(parser, path)
    try:
        head = read_head(path, SNIFF_BYTES)
    except OSError:
        return None
    if head is None:
        return None
    for parser in parsers:
        try:
            matched = parser.sniff(head)
        except Exception as exc:  # noqa: BLE001 - isolate buggy third-party sniffer
            return Unreadable(str(path), f"plugin {parser.name} sniff failed: {exc}")
        if matched:
            return _safe_plugin_parse(parser, path)
    return None


def read_report(
    path: Path, parsers: Sequence[ReportParserPlugin] = ()
) -> Row | Unreadable:
    """The row for one file, or why it could not be read.

    Built-in suffixes (`.hang`, `.dmp`, `.panic`, `.sanitizer`, `.ips`) are handled first;
    custom `parsers` are checked by extension and sniff before falling back to `.ips`.
    """
    suffix = path.suffix.lower()
    if suffix == HANG_SUFFIX:
        try:
            return hang_row(path)
        except OSError as exc:
            return Unreadable(str(path), str(exc))
    if suffix == DUMP_SUFFIX:
        return dump_row(path)
    if suffix == PANIC_SUFFIX:
        return panic_row_from_file(path)
    if suffix == REPORT_SUFFIX:
        return sanitizer_row(path)
    if suffix != ".ips" and parsers:
        parsed = _plugin_read(path, suffix, parsers)
        if parsed is not None:
            return parsed
    if is_sanitizer_file(path):
        return sanitizer_row(path)
    return read_row(path)


def collect(
    paths: Sequence[Path],
    *,
    since: date | None,
    parsers: Sequence[ReportParserPlugin] = (),
) -> tuple[tuple[Row, ...], tuple[Unreadable, ...]]:
    """Read every report under `paths`; keep rows captured on or after `since`.

    A row whose capture time does not parse is kept: dropping it would hide a report the
    person cannot date any other way. The second dump one Windows crash can leave is
    dropped (`cs_group.drop_twin_dumps`), so the crash is counted once.
    """
    extra_suffixes = tuple(
        ext.lower() for parser in parsers for ext in parser.extensions
    )
    rows: list[Row] = []
    unreadable: list[Unreadable] = []
    for path in _files(paths, extra_suffixes):
        result = read_report(path, parsers)
        if isinstance(result, Unreadable):
            unreadable.append(result)
            continue
        when = capture_time(result)
        if since is None or when is None or when.date() >= since:
            rows.append(result)
    return tuple(drop_twin_dumps(rows)), tuple(unreadable)

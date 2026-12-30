"""One crashsieve row from a sanitizer report and its optional sidecar.

The format, the signing rule and every refusal are the contract, `sanitizer-reports.md`
beside this suite; `cs_sanitizer_text` parses the text and `cs_sidecar` reads the sidecar.
This module is the file layer: it reads the report through the same no-follow read capture
uses, at most one byte past the 4 MiB cap, refuses in the contract's order (the file's size,
then its text, then its sidecar), and builds the row. The report is the crashed program's
own output, so every field stays untrusted text; the row keeps no path, and its frames hold
no source path.

The shared `atomic_write` and `ips_parse` libraries must already be importable (cs_row
imports the second): the caller installs them through `cs_libs.install` first.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

from cs_row import Row, SanitizerRow, Unreadable, modified_text
from cs_sanitizer_text import Parsed, holds_start_line, parse_report, program_from_name
from cs_read import OverCap, read_capped, read_head
from cs_sidecar import Sidecar, capture_text, read_sidecar

#: The largest report read, in bytes.
MAX_REPORT_BYTES: Final = 4 * 1024 * 1024
OVER_CAP: Final = f"report over {MAX_REPORT_BYTES} bytes"
#: A sanitizer report's suffix, matched in any case, as the sweep matches every suffix.
REPORT_SUFFIX: Final = ".sanitizer"
#: A sidecar is its report's file name with this added.
SIDECAR_SUFFIX: Final = ".json"
#: The suffixes another reader owns; a file with one is never sniffed.
OTHER_SUFFIXES: Final = (".ips", ".hang", ".dmp", ".panic")
#: How much of a file of no known suffix is read for a start line.
SNIFF_BYTES: Final = 64 * 1024


def sidecar_path(report: Path) -> Path:
    """The sidecar of `report`: its file name with `.json` added."""
    return report.with_name(report.name + SIDECAR_SUFFIX)


def is_sanitizer_file(path: Path) -> bool:
    """True when the sweep reads `path` as a sanitizer report.

    A `.sanitizer` file is one and an `.ips`, `.hang` or `.dmp` file is not, by suffix
    alone; any other file is one when its first 64 KiB hold a start line, read leniently.
    A file that cannot be read is not one, and its own reader reports why.
    """
    suffix = path.suffix.lower()
    if suffix == REPORT_SUFFIX or suffix in OTHER_SUFFIXES:
        return suffix == REPORT_SUFFIX
    try:
        head = read_head(path, SNIFF_BYTES)
    except OSError:
        return False
    if head is None:
        return False
    return holds_start_line(head.decode("utf-8", errors="replace"))


def _row(path: Path, parsed: Parsed, sidecar: Sidecar, modified: float) -> Row:
    """The row for a parsed report and its sidecar; the fields neither holds are empty."""
    program = sidecar.program
    return SanitizerRow(
        file=str(path),
        time=modified_text(modified)
        if sidecar.time is None
        else capture_text(sidecar.time),
        process=program_from_name(path.name) if program is None else program,
        path="",
        parent="",
        responsible="",
        exception=parsed.kind,
        signal="",
        subtype="",
        termination=parsed.tool,
        abort=(),
        thread="",
        frames=parsed.frames,
        build=sidecar.build,
        os_version="",
        symbols=parsed.frames,
        producer=sidecar.producer,
        target=sidecar.target,
        link=sidecar.link,
        reason=parsed.headline,
        coalition="",
        display_frames=parsed.display_frames,
    )


# fuzz-target
def sanitizer_row(path: Path) -> Row | Unreadable:
    """The row for the sanitizer report at `path`, or why it is refused. Never raises."""
    try:
        read = read_capped(path, MAX_REPORT_BYTES)
    except OverCap:
        return Unreadable(str(path), OVER_CAP)
    except OSError as exc:
        return Unreadable(str(path), str(exc))
    parsed = parse_report(read.data)
    if isinstance(parsed, str):
        return Unreadable(str(path), parsed)
    sidecar = read_sidecar(sidecar_path(path))
    if isinstance(sidecar, str):
        return Unreadable(str(path), sidecar)
    return _row(path, parsed, sidecar or Sidecar(), read.status.st_mtime)

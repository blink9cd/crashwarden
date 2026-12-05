"""One crashsieve row from a minidump, the binary file an app's own reporter writes.

A dump row carries what the minidump reader gives: the process, the Mach exception, one
frame as module and offset, and the dump's time. It has no signal, build, OS version or
symbols, so a dump is in no burst and its signature changes with each build of the app.

The `ips_parse` and `atomic_write` libraries must already be importable (cs_row and cs_read
import them): the caller installs them through `cs_libs.install` first.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from cs_minidump import (
    Minidump,
    MinidumpError,
    crash_frame,
    exception_name,
    parse_minidump,
    process_name,
)
from cs_read import OverCap, read_capped
from cs_row import CAPTURE_FORMAT, Row, Unreadable

#: The largest dump read; the largest seen on this kind of Mac is under 3 MB.
MAX_DUMP_BYTES = 64 * 1024 * 1024


def row_from_dump(file: str, dump: Minidump) -> Row:
    """The row for a parsed dump; the fields a dump does not hold are empty."""
    return Row(
        file=file,
        # In cs_row's capture format, so capture_time reads a dump's time like a report's.
        time=datetime.fromtimestamp(dump.time, tz=UTC).strftime(CAPTURE_FORMAT),
        process=process_name(dump),
        path=dump.modules[0].name if dump.modules else "",
        parent="",
        responsible="",
        exception=exception_name(dump.code),
        signal="",
        subtype=f"code 0x{dump.flags:x}",
        termination="",
        abort=(),
        thread="",
        frames=(crash_frame(dump),),
        build="",
        os_version="",
        # One per frame, as every row has; a dump's frame is never symbolized.
        symbols=("",),
        reason="",
    )


def dump_row(path: Path) -> Row | Unreadable:
    """The row for the dump at `path`, or why it cannot be read.

    Read through `cs_read.read_capped`, at most one byte past the bound, so an endless
    file is refused after `MAX_DUMP_BYTES + 1` bytes, and a link or a pipe is unreadable
    rather than followed or waited on.
    """
    try:
        data = read_capped(path, MAX_DUMP_BYTES).data
    except OverCap:
        return Unreadable(str(path), f"over {MAX_DUMP_BYTES} bytes")
    except OSError as exc:
        return Unreadable(str(path), str(exc))
    try:
        return row_from_dump(str(path), parse_minidump(data))
    except MinidumpError as exc:
        return Unreadable(str(path), str(exc))

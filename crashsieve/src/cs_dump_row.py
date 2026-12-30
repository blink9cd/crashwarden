"""One crashsieve row from a minidump, the binary file an app's own reporter writes.

A dump row carries what the minidump reader gives: the process, the exception, one frame as
module and offset, and the dump's time. It has no signal, build, OS version or symbols, so
a dump is in no burst and its signature changes with each build of the app. A Windows
dump's row (`cs_windows`) also has its process ID and create time, the exception's
parameters and, for an access violation, the access.

The `ips_parse` and `atomic_write` libraries must already be importable (cs_row and cs_read
import them): the caller installs them through `cs_libs.install` first.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import cs_windows
from cs_access import UNKNOWN
from cs_party import classify_party
from cs_kernel_dump import (
    HEADER_SIZE,
    KernelDumpError,
    is_kernel_dump,
    kernel_dump_row,
)
from cs_minidump import (
    Minidump,
    MinidumpError,
    crash_frame,
    exception_name,
    frame_at,
    parse_minidump,
    process_name,
)
from cs_read import read_head
from cs_row import CAPTURE_FORMAT, Row, Unreadable, WindowsDumpRow

#: The most of a dump read. A macOS dump is a few MB; a full Windows one can be many GB, and
#: is signed from this much of its start.
MAX_DUMP_BYTES = 64 * 1024 * 1024


def _windows_row(file: str, dump: Minidump) -> WindowsDumpRow:
    """The row for a Windows dump, whose fields `cs_windows` reads.

    A 32-bit program's context has a layout the reader does not know, so such a dump signs
    by the exception record's own address. Process ID 0 is the system's idle process, which
    no dump is of, so it reads as no ID.
    """
    at = dump.address if dump.pc is None else dump.pc
    frame = frame_at(dump, at, cs_windows.basename)
    path = dump.modules[0].name if dump.modules else ""
    row = _row(
        WindowsDumpRow,
        file,
        dump,
        process=cs_windows.basename(path),
        exception=cs_windows.exception_name(dump.code),
        frame=frame,
    )
    return replace(
        row,
        pid=str(dump.pid) if dump.pid else "",
        created="" if dump.created is None else str(dump.created),
        parameters=tuple(f"0x{value:x}" for value in dump.parameters),
        access=cs_windows.access(dump),
        signed_extra=cs_windows.discriminator(dump, frame),
        party=classify_party(proc_path=path, is_windows=True),
    )


def row_from_dump(file: str, dump: Minidump) -> Row:
    """The row for a parsed dump; the fields a dump does not hold are empty."""
    if cs_windows.is_windows(dump):
        return _windows_row(file, dump)
    return _row(
        Row,
        file,
        dump,
        process=process_name(dump),
        exception=exception_name(dump.code),
        frame=crash_frame(dump),
    )


def _row[R: Row](
    kind: type[R],
    file: str,
    dump: Minidump,
    *,
    process: str,
    exception: str,
    frame: str,
) -> R:
    """A `kind` row holding what a dump of either system gives."""
    proc_path = dump.modules[0].name if dump.modules else ""
    return kind(
        file=file,
        # In cs_row's capture format, so capture_time reads a dump's time like a report's.
        time=datetime.fromtimestamp(dump.time, tz=UTC).strftime(CAPTURE_FORMAT),
        process=process,
        path=proc_path,
        parent="",
        responsible="",
        exception=exception,
        signal="",
        subtype=f"code 0x{dump.flags:x}",
        termination="",
        abort=(),
        thread="",
        frames=(frame,),
        build="",
        os_version="",
        # One per frame, as every row has; a dump's frame is never symbolized.
        symbols=("",),
        reason="",
        coalition="",
        access=UNKNOWN,
        party=classify_party(proc_path=proc_path),
    )


def _large_dump_row(path: Path, head: bytes) -> Row | Unreadable:
    """The row for a dump over the bound, Windows only, from its already-read `head`.

    A `PAGEDU64` kernel dump is parsed from its first 4 KiB header alone (skipping
    `dbgeng.dll` so a multi-GB `MEMORY.DMP` is never opened by the debugger engine). A full
    Windows `MDMP` dump holds the process's memory after its header streams, so it is parsed
    from its first `MAX_DUMP_BYTES`; when those do not parse, or the dump is not a Windows
    one, its size is the answer, never a guess.
    """
    over = Unreadable(str(path), f"over {MAX_DUMP_BYTES} bytes")
    try:
        if is_kernel_dump(head):
            return kernel_dump_row(path, head[:HEADER_SIZE], allow_dbgeng=False)
        dump = parse_minidump(head)
    except (KernelDumpError, MinidumpError):
        return over
    return row_from_dump(str(path), dump) if cs_windows.is_windows(dump) else over


def dump_row(path: Path) -> Row | Unreadable:
    """The row for the dump at `path`, or why it cannot be read.

    Read once through `cs_read.read_head`, at most one byte past the bound, so an endless
    file is refused after `MAX_DUMP_BYTES + 1` bytes without a second read, and a link or a
    pipe is unreadable rather than followed or waited on. A regular file over the bound may
    be a full Windows dump, which `_large_dump_row` signs from its already-read prefix.
    """
    try:
        data = read_head(path, MAX_DUMP_BYTES + 1)
    except OSError as exc:
        return Unreadable(str(path), str(exc))
    if data is None:
        return Unreadable(str(path), "not a regular file")
    if len(data) > MAX_DUMP_BYTES:
        return _large_dump_row(path, data[:MAX_DUMP_BYTES])
    try:
        if is_kernel_dump(data):
            return kernel_dump_row(path, data)
        return row_from_dump(str(path), parse_minidump(data))
    except (KernelDumpError, MinidumpError) as exc:
        return Unreadable(str(path), str(exc))

"""Turn one parsed crash report into one row of the fields a triage reads.

It reads the report's body before any keep-list is applied (scrubbing is `ips_scrub`'s job,
for what leaves the machine), so the parent and responsible process and the abort messages
(`asi`) are available. The body is untrusted: every field is read through a checked accessor,
and a missing or mistyped field reads as empty, never as an exception.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from ips_parse import IpsError, ReadError, read_report

#: Frames kept per row; a signature uses fewer (cs_group.SIGNATURE_FRAMES).
TOP_FRAMES = 8
#: The body's `captureTime` format, which `hang_row` also reads and writes.
_CAPTURE_FORMAT = "%Y-%m-%d %H:%M:%S.%f %z"
#: What an unsymbolized frame or an unknown image reads as.
_UNKNOWN = "?"
#: The most of a `.hang` file read for its header; the header is its first few lines.
HANG_PREFIX_BYTES = 16 * 1024
#: The `.hang` header keys a row reads.
_HANG_COMMAND = "Command"
_HANG_PATH = "Path"
_HANG_PARENT = "Parent"
_HANG_TIME = "Date/Time"
#: macOS's hang file stem: the process, `_YYYY-MM-DD-HHMMSS`, then the host name.
_HANG_STEM = re.compile(r"(.+?)_[0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9]{6}(?:_.*)?", re.DOTALL)
#: A parent written with its process ID, `name [pid]`.
_PARENT_PID = re.compile(r"(.+?) \[[0-9]+\]", re.DOTALL)


@dataclass(frozen=True)
class Row:
    """One report's triage fields; every text field is a string, empty when absent."""

    file: str
    time: str
    process: str
    path: str
    parent: str
    responsible: str
    exception: str
    signal: str
    subtype: str
    termination: str
    abort: tuple[str, ...]
    thread: str
    frames: tuple[str, ...]
    build: str


@dataclass(frozen=True)
class Unreadable:
    """A file that could not be read or parsed, and why."""

    file: str
    reason: str


def _get(obj: object, key: str) -> object:
    """`obj[key]` when `obj` is an object, else None."""
    return obj.get(key) if isinstance(obj, dict) else None


def _text(obj: object, key: str) -> str:
    """`obj[key]` as text when it is a string or an integer, else empty."""
    value = _get(obj, key)
    # bool is an int subclass, and `True` is not a field's text.
    if isinstance(value, bool) or value is None:
        return ""
    return str(value) if isinstance(value, (str, int)) else ""


def _list(obj: object, key: str) -> list[object]:
    """`obj[key]` when it is a list, else an empty one."""
    value = _get(obj, key)
    return value if isinstance(value, list) else []


def _index(value: object, size: int) -> int | None:
    """`value` when it is an integer index into a list of `size` items, else None."""
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value < size:
        return value
    return None


def _triggered_thread(body: dict[str, object]) -> object:
    """The thread marked `triggered`, else the one `faultingThread` names, else None."""
    threads = _list(body, "threads")
    for thread in threads:
        if _get(thread, "triggered") is True:
            return thread
    index = _index(body.get("faultingThread"), len(threads))
    return None if index is None else threads[index]


def _frame(frame: object, images: list[object]) -> str:
    """One frame as `image:symbol`, either half `?` when unknown."""
    index = _index(_get(frame, "imageIndex"), len(images))
    image = _UNKNOWN if index is None else _text(images[index], "name") or _UNKNOWN
    return f"{image}:{_text(frame, 'symbol') or _UNKNOWN}"


def _abort_lines(body: dict[str, object]) -> tuple[str, ...]:
    """Each abort message in `asi` as `image: message`."""
    asi = body.get("asi")
    if not isinstance(asi, dict):
        return ()
    lines: list[str] = []
    for image, messages in asi.items():
        if isinstance(messages, list):
            lines.extend(f"{image}: {m}" for m in messages if isinstance(m, str))
    return tuple(lines)


def _termination(body: dict[str, object]) -> str:
    """The termination's indicator, else its namespace, code in hex and first reason.

    A signal crash names itself in `indicator` ("Segmentation fault: 11"); an iOS kill
    has none, and its reason is the namespace and code alone (RUNNINGBOARD 0xdead10cc).
    """
    termination = _get(body, "termination")
    indicator = _text(termination, "indicator")
    if indicator:
        return indicator
    namespace = _get(termination, "namespace")
    code = _get(termination, "code")
    parts = [namespace] if isinstance(namespace, str) and namespace else []
    # bool is an int subclass, and `True` is not a code.
    if isinstance(code, int) and not isinstance(code, bool):
        parts.append(hex(code))
    reasons = [r for r in _list(termination, "reasons") if isinstance(r, str) and r]
    head = " ".join(parts)
    return f"{head}: {reasons[0]}" if head and reasons else head


def _build(body: dict[str, object], process: str) -> str:
    """The main binary's build UUID, else the first image's, else empty."""
    images = _list(body, "usedImages")
    for image in images:
        if process and _text(image, "name") == process:
            return _text(image, "uuid")
    return _text(images[0], "uuid") if images else ""


# fuzz-target
def row_from_body(file: str, body: dict[str, object]) -> Row:
    """Build a row from a parsed body; never raises, whatever the body holds."""
    images = _list(body, "usedImages")
    thread = _triggered_thread(body)
    frames = tuple(_frame(f, images) for f in _list(thread, "frames")[:TOP_FRAMES])
    exception = _get(body, "exception")
    process = _text(body, "procName")
    return Row(
        file=file,
        time=_text(body, "captureTime"),
        process=process,
        path=_text(body, "procPath"),
        parent=_text(body, "parentProc"),
        responsible=_text(body, "responsibleProc"),
        exception=_text(exception, "type"),
        signal=_text(exception, "signal"),
        subtype=_text(exception, "subtype"),
        termination=_termination(body),
        abort=_abort_lines(body),
        thread=_text(thread, "name"),
        frames=frames,
        build=_build(body, process),
    )


def read_row(path: Path) -> Row | Unreadable:
    """Read and parse the `.ips` file at `path` into a row, or say why it could not be."""
    try:
        report = read_report(path)
    except (IpsError, ReadError) as exc:
        return Unreadable(str(path), str(exc))
    return row_from_body(str(path), report.body)


# fuzz-target
def hang_header(data: bytes) -> dict[str, str]:
    """The `Key:   value` lines of a `.hang` file's text, first occurrence of each key.

    `data` is untrusted: it is decoded as UTF-8 with bad bytes replaced, a line that is
    indented or has no colon is skipped, and an empty value counts as absent. Never raises.
    """
    header: dict[str, str] = {}
    for line in data.decode("utf-8", errors="replace").splitlines():
        key, colon, value = line.partition(":")
        value = value.strip()
        if colon and key and not key[0].isspace() and value:
            header.setdefault(key, value)
    return header


def parent_without_pid(parent: str) -> str:
    """`parent` without a trailing ` [<pid>]`, so one parent reads the same every run."""
    match = _PARENT_PID.fullmatch(parent)
    return match.group(1) if match else parent


def process_from_stem(stem: str) -> str:
    """A hang file stem without its `_YYYY-MM-DD-HHMMSS` and the host name after it.

    A stem of any other shape is the process as it is.
    """
    match = _HANG_STEM.fullmatch(stem)
    return match.group(1) if match else stem


def _hang_time(stated: str, path: Path) -> str:
    """The header's `Date/Time` when it parses, else the file's modification time."""
    try:
        datetime.strptime(stated, _CAPTURE_FORMAT)
    except ValueError:
        when = datetime.fromtimestamp(os.stat(path).st_mtime).astimezone()
        return when.strftime(_CAPTURE_FORMAT)
    return stated


def hang_row(path: Path) -> Row:
    """A `.hang` report, from its header, else from its name and modification time.

    The process is the header's `Command`, never the file name's host-name suffix, so one
    process's hangs share a signature and a recorded row names no machine.

    :raises OSError: the file cannot be read (removed mid-sweep, say); the caller handles
        it per file.
    """
    with path.open("rb") as handle:
        header = hang_header(handle.read(HANG_PREFIX_BYTES))
    return Row(
        file=str(path),
        time=_hang_time(header.get(_HANG_TIME, ""), path),
        process=header.get(_HANG_COMMAND) or process_from_stem(path.stem),
        path=header.get(_HANG_PATH, ""),
        parent=parent_without_pid(header.get(_HANG_PARENT, "")),
        responsible="",
        exception="hang",
        signal="",
        subtype="",
        termination="",
        abort=(),
        thread="",
        frames=(),
        build="",
    )


def capture_time(row: Row) -> datetime | None:
    """The row's capture time as an aware datetime, or None when it does not parse."""
    try:
        return datetime.strptime(row.time, _CAPTURE_FORMAT)
    except ValueError:
        return None

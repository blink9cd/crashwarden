"""Turn one parsed crash report into one row of the fields a triage reads.

It reads the report's body, and the OS version from its header line, before any keep-list is applied (scrubbing is `ips_scrub`'s job,
for what leaves the machine), so the parent and responsible process and the abort messages
(`asi`) are available. The body is untrusted: every field is read through a checked accessor,
and a missing or mistyped field reads as empty, never as an exception. Every file is read
through `cs_read`, never through a link or on a pipe.

The `ips_parse` and `atomic_write` libraries must already be importable: the caller installs
them through `cs_libs.install` first.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from cs_access import UNKNOWN, access_of
from cs_party import THIRD_PARTY, classify_party
from cs_read import OverCap, read_capped, read_head
from ips_parse import MAX_BYTES as MAX_IPS_BYTES
from ips_parse import IpsError, parse_report

#: Frames kept per row; a signature uses fewer (cs_group.SIGNATURE_FRAMES).
TOP_FRAMES = 8
#: The body's `captureTime` format, which `hang_row` also reads and writes, and
#: `cs_dump_row` writes a dump's time in.
CAPTURE_FORMAT = "%Y-%m-%d %H:%M:%S.%f %z"
#: What an unsymbolized frame or an unknown image reads as.
_UNKNOWN = "?"
#: The most of an exception reason a row keeps, ellipsis included: the body is untrusted,
#: and a composed message can hold anything an application put in it.
MAX_REASON_CHARS = 300
_ELLIPSIS = "..."
#: The most of a `.hang` file read for its header; the header is its first few lines.
HANG_PREFIX_BYTES = 16 * 1024
#: The `.hang` header keys a row reads.
_HANG_COMMAND = "Command"
_HANG_PATH = "Path"
_HANG_PARENT = "Parent"
_HANG_TIME = "Date/Time"
_HANG_OS = "OS Version"
#: The exception a `.hang` report's row carries; it has no signal.
HANG = "hang"
#: macOS's hang file stem: the process, `_YYYY-MM-DD-HHMMSS`, then the host name.
_HANG_STEM = re.compile(r"(.+?)_[0-9]{4}-[0-9]{2}-[0-9]{2}-[0-9]{6}(?:_.*)?", re.DOTALL)
#: A parent written with its process ID, `name [pid]`.
_PARENT_PID = re.compile(r"(.+?) \[[0-9]+\]", re.DOTALL)

#: What every listing of a coarse signature says of it.
COARSE_NOTE = "many bugs can share this location; may group more than one bug"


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
    #: The OS the report was written on, as the report states it ("macOS 11.2 (20D64)").
    os_version: str
    #: Each kept frame's symbol, empty when unknown; one per frame, in the same order.
    symbols: tuple[str, ...]
    #: A sanitizer report's sidecar fields, shown and never signed; empty for every other
    #: report kind (`cs_sanitizer`).
    producer: str = ""
    target: str = ""
    link: str = ""
    #: The process ID the report states, as text; empty when it states none. A claim
    #: matches a report on it, with the process and the time (`cs_claims`).
    pid: str = ""
    #: The uncaught exception's `name: composed_message` (an Objective-C or C++ abort),
    #: capped at `MAX_REASON_CHARS`; shown and never signed, empty when the body has none.
    reason: str = ""
    #: The `.ips` body's `coalitionName`: the launchd label of the job the process ran
    #: under, empty when the report states none. A bucket rule may match it, so a job a
    #: shared launcher started can be told from the launcher's other jobs (`cs_buckets`).
    coalition: str = ""
    #: The access that faulted (`cs_access`): read, write, exec, or unknown. Only an `.ips`
    #: bad access with an ARM64 syndrome or a Windows access violation can say; every other
    #: report reads unknown. Shown and ranked, never signed.
    access: str = UNKNOWN
    #: What the signature takes beyond the usual fields, for a Windows crash whose location
    #: many bugs can share (`cs_windows.discriminator`); empty for every other report.
    signed_extra: tuple[str, ...] = ()
    #: First-party vendor vs third-party classification (`cs_party`), never signed.
    party: str = THIRD_PARTY

    @property
    def coarse(self) -> bool:
        """Whether the signature may group more than one bug (`COARSE_NOTE`)."""
        return bool(self.signed_extra)


@dataclass(frozen=True)
class SanitizerRow(Row):
    """A row read from a sanitizer report: the same fields, and in no burst.

    Its own class, so grouping can tell it from an `.ips` row by what read it, never by a
    field the report's own text could forge.
    """

    #: Richer per-frame display lines (symbol, source location, basename+offset, up to 8
    #: frames) shown on the page without changing `frames` / `signature_id`.
    display_frames: tuple[str, ...] = ()


@dataclass(frozen=True)
class WindowsDumpRow(Row):
    """A row read from a Windows minidump: the same fields, and two only it has.

    Its own class, so twin dumps are looked for among these alone
    (`cs_group.drop_twin_dumps`) and these are sized by Windows' rules (`cs_size`), told by
    what read them and never by a field. The two fields are here and not in `Row`, so every
    other report's JSON keeps its shape.
    """

    #: The exception's parameters in hex, as text since a JSON reader may round a large
    #: number. An access violation's second is the fault address.
    parameters: tuple[str, ...] = ()
    #: When the crashed process started, in seconds since the epoch; empty when not stated.
    created: str = ""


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


def _reason(body: dict[str, object]) -> str:
    """The `exceptionReason`'s `name: composed_message`, else whichever half is text.

    Cut to `MAX_REASON_CHARS` with a trailing ellipsis; empty for a missing or mistyped
    field. It is never part of a signature.
    """
    reason = _get(body, "exceptionReason")
    halves = [_get(reason, key) for key in ("name", "composed_message")]
    text = ": ".join(h for h in halves if isinstance(h, str) and h)
    if len(text) <= MAX_REASON_CHARS:
        return text
    return text[: MAX_REASON_CHARS - len(_ELLIPSIS)] + _ELLIPSIS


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
def row_from_body(file: str, body: dict[str, object], header: object = None) -> Row:
    """Build a row from a parsed body and header line; never raises, whatever they hold."""
    if isinstance(header, dict):
        from cs_panic import is_panic_header, panic_row_from_body

        if is_panic_header(header):
            return panic_row_from_body(file, body, header)
    images = _list(body, "usedImages")
    thread = _triggered_thread(body)
    kept = _list(thread, "frames")[:TOP_FRAMES]
    frames = tuple(_frame(f, images) for f in kept)
    exception = _get(body, "exception")
    process = _text(body, "procName")
    proc_path = _text(body, "procPath")
    bundle_id = _text(_get(body, "bundleInfo"), "CFBundleIdentifier")
    return Row(
        file=file,
        time=_text(body, "captureTime"),
        process=process,
        path=proc_path,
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
        os_version=_text(header, "os_version"),
        symbols=tuple(_text(f, "symbol") for f in kept),
        pid=_text(body, "pid"),
        reason=_reason(body),
        coalition=_text(body, "coalitionName"),
        access=access_of(exception, thread),
        party=classify_party(proc_path=proc_path, bundle_id=bundle_id),
    )


def read_row(path: Path) -> Row | Unreadable:
    """Read and parse the `.ips` file at `path` into a row, or say why it could not be.

    Read through `cs_read.read_capped`, so a link or a pipe is unreadable rather than
    followed or waited on; the reasons are `ips_parse.read_report`'s own wording.
    """
    try:
        data = read_capped(path, MAX_IPS_BYTES).data
    except OverCap:
        return Unreadable(
            str(path), f"not a crash report: larger than {MAX_IPS_BYTES} bytes"
        )
    except OSError as exc:
        return Unreadable(str(path), f"could not read: {exc.strerror or exc}")
    try:
        report = parse_report(data)
    except IpsError as exc:
        return Unreadable(str(path), str(exc))
    return row_from_body(str(path), report.body, report.head)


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


def modified_text(mtime: float) -> str:
    """A modification time in the capture format, in this machine's zone.

    Empty when `datetime` cannot hold it: a volume may store a time past year 9999 (or a
    NaN), and one such file must leave its report a row without a time, not end a sweep.
    """
    try:
        when = datetime.fromtimestamp(mtime).astimezone()
    except (OverflowError, ValueError, OSError):
        # OverflowError past time_t, ValueError past year 9999 or for NaN, and OSError
        # where the platform's localtime() refuses the value.
        return ""
    return when.strftime(CAPTURE_FORMAT)


def _hang_time(stated: str, path: Path) -> str:
    """The header's `Date/Time` when it parses, else the file's modification time.

    Empty when neither is a time (see `modified_text`).
    """
    try:
        datetime.strptime(stated, CAPTURE_FORMAT)
    except ValueError:
        return modified_text(os.lstat(path).st_mtime)
    return stated


def hang_row(path: Path) -> Row:
    """A `.hang` report, from its header, else from its name and modification time.

    The process is the header's `Command`, never the file name's host-name suffix, so one
    process's hangs share a signature and a recorded row names no machine.

    :raises OSError: the file cannot be read (removed mid-sweep, say), or is a link or
        not a regular file (a pipe, say, which is never waited on); the caller handles it
        per file.
    """
    head = read_head(path, HANG_PREFIX_BYTES)
    if head is None:
        raise OSError(f"{path.name} is not a regular file")
    header = hang_header(head)
    proc_path = header.get(_HANG_PATH, "")
    return Row(
        file=str(path),
        time=_hang_time(header.get(_HANG_TIME, ""), path),
        process=header.get(_HANG_COMMAND) or process_from_stem(path.stem),
        path=proc_path,
        parent=parent_without_pid(header.get(_HANG_PARENT, "")),
        responsible="",
        exception=HANG,
        signal="",
        subtype="",
        termination="",
        abort=(),
        thread="",
        frames=(),
        build="",
        os_version=header.get(_HANG_OS, ""),
        symbols=(),
        reason="",
        coalition="",
        access=UNKNOWN,
        party=classify_party(proc_path=proc_path),
    )


def capture_time(row: Row) -> datetime | None:
    """The row's capture time as an aware datetime, or None when it does not parse."""
    try:
        return datetime.strptime(row.time, CAPTURE_FORMAT)
    except ValueError:
        return None

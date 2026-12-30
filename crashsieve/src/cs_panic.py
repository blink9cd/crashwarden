"""Parse Apple kernel panics: JSON-headed `bug_type` 210 `.ips` reports and `.panic` files.

Handles both modern Apple JSON-headed kernel panic reports (`bug_type: "210"`, found in
`panic-full-*.ips` and `.panic` files) and legacy plain-text `.panic` logs. The panic text
is untrusted input: `parse_panic_string` never raises, caps the headline reason at
`MAX_REASON_CHARS`, and bounds extracted frames to `TOP_FRAMES`.

The shared `ips_parse` and `atomic_write` libraries must already be importable: the caller
installs them through `cs_libs.install` first.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from cs_access import UNKNOWN
from cs_party import APPLE
from cs_read import OverCap, read_capped
from cs_row import (
    MAX_REASON_CHARS,
    TOP_FRAMES,
    Row,
    Unreadable,
    modified_text,
)
from ips_parse import MAX_BYTES as MAX_IPS_BYTES
from ips_parse import IpsError, parse_report

#: Apple IPS `bug_type` identifying a kernel panic report.
PANIC_BUG_TYPE: Final[str] = "210"
#: Exception value assigned to every kernel panic row.
PANIC_EXCEPTION: Final[str] = "KERNEL_PANIC"
#: Fallback process name when a panic log names no current thread process.
DEFAULT_PANIC_PROCESS: Final[str] = "kernel"
#: Maximum bytes read from a `.panic` file (matches `ips_parse.MAX_BYTES`).
MAX_PANIC_BYTES: Final[int] = MAX_IPS_BYTES

_ELLIPSIS: Final[str] = "..."
_KEXT_SECTION_HEADER: Final[str] = "Kernel Extensions in backtrace:"
_PROCESS_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*Process name corresponding to current thread(?:\s*\([^)]*\))?:\s*(\S.*)$"
)
_MODEL_RE: Final[re.Pattern[str]] = re.compile(r"^\s*System model name:\s*(\S+)")
_KEXT_RE: Final[re.Pattern[str]] = re.compile(r"^\s+([A-Za-z0-9_.-]+\([^)\s]*\))")
_BT_SYMBOL_RE: Final[re.Pattern[str]] = re.compile(
    r"^\s*0x[0-9a-fA-F]+\s*:\s*(?:0x[0-9a-fA-F]+\s+)?(?:[^\s:]+\s*:\s*)?"
    r"([A-Za-z_][A-Za-z0-9_.$:]*(?:\s*\+\s*0x[0-9a-fA-F]+)?)"
)


@dataclass(frozen=True)
class PanicRow(Row):
    """A crashsieve row produced from an Apple kernel panic report."""

    product: str = ""


@dataclass(frozen=True)
class PanicDetails:
    """Parsed triage fields extracted from an Apple kernel panic string."""

    reason: str
    process: str
    frames: tuple[str, ...]
    product: str = ""


def is_panic_header(header: dict[str, object]) -> bool:
    """Return True when an `.ips` header dict has `bug_type` equal to `"210"`."""
    return str(header.get("bug_type", "")) == PANIC_BUG_TYPE


def _text(obj: dict[str, object], key: str) -> str:
    """Return `obj[key]` as text when it is a string or integer (not bool), else empty."""
    value = obj.get(key)
    if isinstance(value, bool) or value is None:
        return ""
    return str(value) if isinstance(value, (str, int)) else ""


def _cap_reason(line: str) -> str:
    """Cap `line` at `MAX_REASON_CHARS`, adding an ellipsis when truncated."""
    if len(line) <= MAX_REASON_CHARS:
        return line
    return line[: MAX_REASON_CHARS - len(_ELLIPSIS)] + _ELLIPSIS


# fuzz-target
def parse_panic_string(text: str) -> PanicDetails:
    """Extract reason, process name, and kext/backtrace frames from panic text.

    `text` is untrusted kernel/report text. Never raises.
    """
    reason = ""
    process = ""
    product = ""
    kexts: list[str] = []
    bt_frames: list[str] = []
    in_kexts = False

    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not reason and stripped:
            reason = _cap_reason(stripped)

        if not process:
            proc_match = _PROCESS_RE.match(raw_line)
            if proc_match:
                process = proc_match.group(1).strip()

        if not product:
            model_match = _MODEL_RE.match(raw_line)
            if model_match:
                product = model_match.group(1)

        if in_kexts:
            if not stripped or not raw_line[0].isspace():
                in_kexts = False
            elif len(kexts) < TOP_FRAMES:
                kext_match = _KEXT_RE.match(raw_line)
                if kext_match:
                    kexts.append(kext_match.group(1))
        elif stripped == _KEXT_SECTION_HEADER:
            in_kexts = True
            continue

        if not kexts and len(bt_frames) < TOP_FRAMES:
            bt_match = _BT_SYMBOL_RE.match(raw_line)
            if bt_match:
                bt_frames.append(bt_match.group(1))

    frames = tuple(kexts) if kexts else tuple(bt_frames)
    return PanicDetails(
        reason=reason,
        process=process or DEFAULT_PANIC_PROCESS,
        frames=frames,
        product=product,
    )


def panic_row_from_body(
    file: str, body: dict[str, object], header: dict[str, object]
) -> PanicRow:
    """Build a `PanicRow` from a parsed `bug_type: "210"` body and header."""
    time_text = _text(body, "date") or _text(header, "timestamp")
    os_version = _text(header, "os_version") or _text(body, "build")
    build = _text(body, "build") or _text(header, "build_version") or os_version
    panic_text = _text(body, "panicString") or _text(body, "macOSPanicString")
    details = parse_panic_string(panic_text)
    product = _text(body, "product") or _text(header, "product") or details.product
    return PanicRow(
        file=file,
        time=time_text,
        process=details.process,
        path="",
        parent="",
        responsible="",
        exception=PANIC_EXCEPTION,
        signal="",
        subtype="",
        termination="",
        abort=(),
        thread="",
        frames=details.frames,
        build=build,
        os_version=os_version,
        symbols=tuple("" for _ in details.frames),
        reason=details.reason,
        coalition="",
        access=UNKNOWN,
        party=APPLE,
        product=product,
    )


def panic_row_from_file(path: Path) -> PanicRow | Unreadable:
    """Read and parse a `.panic` file (JSON-headed or plain text) into a `PanicRow`."""
    try:
        read = read_capped(path, MAX_PANIC_BYTES)
    except OverCap:
        return Unreadable(
            str(path), f"not a panic report: larger than {MAX_PANIC_BYTES} bytes"
        )
    except OSError as exc:
        return Unreadable(str(path), f"could not read: {exc.strerror or exc}")

    try:
        report = parse_report(read.data)
    except IpsError:
        report = None
    if report is not None and is_panic_header(report.head):
        return panic_row_from_body(str(path), report.body, report.head)
    details = parse_panic_string(read.data.decode("utf-8", errors="replace"))
    return PanicRow(
        file=str(path),
        time=modified_text(read.status.st_mtime),
        process=details.process,
        path="",
        parent="",
        responsible="",
        exception=PANIC_EXCEPTION,
        signal="",
        subtype="",
        termination="",
        abort=(),
        thread="",
        frames=details.frames,
        build="",
        os_version="",
        symbols=tuple("" for _ in details.frames),
        reason=details.reason,
        coalition="",
        access=UNKNOWN,
        party=APPLE,
        product=details.product,
    )

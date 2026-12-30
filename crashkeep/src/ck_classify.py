"""Decide whether a file in a report folder is a real crash report worth keeping.

macOS gives real crashes (`bug_type` `"309"`), kernel panics (`bug_type` `"210"`),
memory-pressure records (`JetsamEvent`), and simulated faults (`ExcUserFault_*`) the same
`.ips` extension; only the header's `bug_type` and the body's `isSimulated` flag tell them
apart. A `.hang` report (a frozen app) and a `.panic` report (a kernel panic, JSON-headed or
plain text) are kept by their extension. A minidump (`.dmp`, from Windows, Crashpad or
another reporter) is
checked for the exception code Crashpad gives a dump taken with no crash (`SimulateCrash`):
`0x43507378` on macOS, and `0x0517A7ED` in a dump whose system-info stream says Windows. Such a
simulated minidump is skipped; any other `.dmp` is kept.

The caller reads at most `PREFIX_BYTES` of each file, so a huge or hostile file cannot make a
run read without limit. A simulated dump whose exception or system-info stream lies past that
is therefore kept, never guessed at: crashsieve reads much more of the file, lists it as
simulated, and never announces it.
"""

from __future__ import annotations

import json
import re
import struct
from dataclasses import dataclass
from enum import Enum

#: The header's bug_type for a crash.
CRASH_BUG_TYPE = "309"
#: The header's bug_type for a kernel panic.
PANIC_BUG_TYPE: str = "210"
#: How much of a file to read: covers `.ips` headers/flags and Crashpad `.dmp` exception
#: streams (real Chrome/Drive simulated dumps place their exception stream under 128 KiB).
#: A flag or stream beyond it only over-keeps.
PREFIX_BYTES = 256 * 1024
#: The simulated-fault flag set. macOS writes it as `1` (`"isSimulated" : 1`); `true` is
#: accepted too. The word boundary keeps a longer number such as `10` from matching.
_SIMULATED = re.compile(rb'"isSimulated"\s*:\s*(?:1|true)\b')
#: Minimal minidump header/directory constants (Breakpad minidump_format.h) for detecting
#: Crashpad's `SimulateCrash` without parsing full dumps.
_MDMP_MAGIC = b"MDMP"
_MDMP_VERSION = 0xA793
_MDMP_VERSION_MASK = 0xFFFF
_MDMP_MAX_STREAMS = 1024
_MDMP_EXCEPTION_STREAM = 6
_MDMP_SYSTEM_INFO_STREAM = 7
_MDMP_CODE_OFFSET = 8
_MDMP_PLATFORM_OFFSET = 20
#: The platform ID Windows writes (VER_PLATFORM_WIN32_NT).
_MDMP_WINDOWS = 2
#: Crashpad's code for a dump taken with no crash: on macOS ("CPsx"), and on Windows, where it
#: counts only beside that platform ID.
_MDMP_SIMULATED_CODE = 0x43507378
_MDMP_WINDOWS_SIMULATED_CODE = 0x0517A7ED
_MDMP_HEADER = struct.Struct("<4sIIIIIQ")
_MDMP_ENTRY = struct.Struct("<III")
_MDMP_U32 = struct.Struct("<I")


class Kind(Enum):
    """What a file is, as far as archiving goes."""

    CRASH = "crash"
    PANIC = "panic"
    HANG = "hang"
    DUMP = "dump"
    SKIP = "skip"


@dataclass(frozen=True)
class Verdict:
    """The kind of a file and, for a skip, why."""

    kind: Kind
    reason: str


def _header(prefix: bytes) -> dict[str, object] | str:
    """The first line of `prefix` parsed as a JSON object, or the reason it is not one."""
    first, newline, _ = prefix.partition(b"\n")
    if not newline:
        return "no header line"
    try:
        header = json.loads(first.decode("utf-8"))
    # RecursionError: a hostile header nested deeper than the decoder's stack allows.
    except (UnicodeDecodeError, ValueError, RecursionError):
        return "unparsable header"
    return header if isinstance(header, dict) else "unparsable header"


def _streams(prefix: bytes) -> dict[int, tuple[int, int]]:
    """Each stream type's size and offset, the first entry of a type counting.

    Empty when `prefix` does not start as a minidump. The entries stop where `prefix` does.
    """
    if len(prefix) < _MDMP_HEADER.size:
        return {}
    magic, version, stream_count, dir_rva, *_ = _MDMP_HEADER.unpack_from(prefix, 0)
    if (
        magic != _MDMP_MAGIC
        or (version & _MDMP_VERSION_MASK) != _MDMP_VERSION
        or stream_count > _MDMP_MAX_STREAMS
    ):
        return {}
    streams: dict[int, tuple[int, int]] = {}
    for index in range(stream_count):
        offset = dir_rva + index * _MDMP_ENTRY.size
        if offset + _MDMP_ENTRY.size > len(prefix):
            break
        stream_type, size, rva = _MDMP_ENTRY.unpack_from(prefix, offset)
        streams.setdefault(stream_type, (size, rva))
    return streams


def _u32(prefix: bytes, offset: int) -> int | None:
    """The 32-bit number at `offset`, or None when it is past the end of `prefix`."""
    if offset + _MDMP_U32.size > len(prefix):
        return None
    (value,) = _MDMP_U32.unpack_from(prefix, offset)
    return int(value)


# fuzz-target
def is_simulated_minidump(prefix: bytes) -> bool:
    """Whether `prefix` is a valid minidump whose exception stream is Crashpad SimulateCrash.

    Conservative: any truncated, malformed, or non-MDMP bytes return False so a real or
    unusual dump is never dropped. Windows' code counts only in a dump that says it is from
    Windows; anywhere else it is a code like any other.
    """
    streams = _streams(prefix)
    if _MDMP_EXCEPTION_STREAM not in streams:
        return False
    # Its stated size is not checked, and never was for a macOS dump.
    _, exception = streams[_MDMP_EXCEPTION_STREAM]
    code = _u32(prefix, exception + _MDMP_CODE_OFFSET)
    if code != _MDMP_WINDOWS_SIMULATED_CODE:
        return code == _MDMP_SIMULATED_CODE
    size, system = streams.get(_MDMP_SYSTEM_INFO_STREAM, (0, 0))
    if size < _MDMP_PLATFORM_OFFSET + _MDMP_U32.size:
        return False
    return _u32(prefix, system + _MDMP_PLATFORM_OFFSET) == _MDMP_WINDOWS


def classify_by_name(name: str) -> Verdict | None:
    """The verdict for a file whose name alone decides it, or None when its content must.

    A caller asks this before opening a file, so a file skipped by its type is never read:
    an unreadable one is still only a skip, not a failure.
    """
    lower = name.lower()
    if lower.endswith(".hang"):
        return Verdict(Kind.HANG, "hang report")
    if lower.endswith(".panic"):
        return Verdict(Kind.PANIC, "kernel panic report")
    if lower.endswith((".ips", ".dmp")):
        return None
    return Verdict(Kind.SKIP, "not a crash report type")


def classify_minidump(prefix: bytes) -> Verdict:
    """Classify a file already known to be a minidump by its name, from its first bytes."""
    if is_simulated_minidump(prefix):
        return Verdict(Kind.SKIP, "simulated minidump")
    return Verdict(Kind.DUMP, "minidump")


# fuzz-target
def classify(name: str, prefix: bytes) -> Verdict:
    """Classify the file called `name` from the first `PREFIX_BYTES` of its content."""
    by_name = classify_by_name(name)
    if by_name is not None:
        return by_name
    if name.lower().endswith(".dmp"):
        return classify_minidump(prefix)
    header = _header(prefix)
    if isinstance(header, str):
        return Verdict(Kind.SKIP, header)
    # str() reads a numeric bug_type (309 or 210) the same as the usual string.
    bug_type = str(header.get("bug_type"))
    if bug_type == PANIC_BUG_TYPE:
        return Verdict(Kind.PANIC, "kernel panic report")
    if bug_type != CRASH_BUG_TYPE:
        return Verdict(Kind.SKIP, f"bug_type {bug_type}")
    if _SIMULATED.search(prefix):
        return Verdict(Kind.SKIP, "simulated fault")
    return Verdict(Kind.CRASH, "crash report")

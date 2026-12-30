"""What a report's crash was, in a reader's terms: its OS, its error line and a sample stack.

Every function here is pure and reads only a row's fields, which are untrusted text: a
missing field is empty, and no input raises.

- **OS family**: the report's stated OS version, by its leading name (`os_family`).
- **Error line**: `<exception> / <signal>` (`short_error`), then the most telling detail
  (`error_detail`): the exception subtype, which on macOS names the fault address; else the
  exception reason of an uncaught Objective-C or C++ exception; else the first abort
  message; else "sent by itself" for a self-signal (`self_signaled`); else "killed by the
  system" for a SIGKILL.
- **Sample stack**: the crashing thread's first `STACK_FRAMES` frames with a known symbol.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

from cs_row import Row, SanitizerRow

#: The OS families, in the order the page lists them; anything unrecognized is "Other".
OS_FAMILIES: Final = ("macOS", "iOS", "tvOS", "watchOS", "visionOS", "Other")
OTHER_OS: Final = "Other"
#: Each name an OS version can open with, and the family it belongs to.
_OS_NAMES: Final = (
    ("macOS", "macOS"),
    ("Mac OS X", "macOS"),
    ("iPhone OS", "iOS"),
    ("iPadOS", "iOS"),
    ("iOS", "iOS"),
    ("tvOS", "tvOS"),
    # Real Apple TV and Watch reports spell their OS this way in the header.
    ("Apple TVOS", "tvOS"),
    ("watchOS", "watchOS"),
    ("Watch OS", "watchOS"),
    ("visionOS", "visionOS"),
    ("xrOS", "visionOS"),
)
#: A fault address as a subtype states it: `at 0x` and at most 64 bits of hex digits.
_ADDRESS: Final = re.compile(r"\bat 0x([0-9a-fA-F]{1,16})\b")
#: A crashing thread whose top frame is one of these sent itself a signal ...
KILL_SYMBOLS: Final = frozenset({"kill", "__kill", "pthread_kill", "__pthread_kill"})
#: ... unless one of these is among its frames: that is an abort, which says more.
ABORT_SYMBOLS: Final = frozenset(
    {"abort", "__abort", "abort_with_payload", "abort_with_reason"}
)
_KILL_SIGNAL: Final = "SIGKILL"
SENT_BY_ITSELF: Final = "sent by itself"
#: Each sanitizer runtime's image-name prefix in a stack frame, and the sanitizer's name.
SANITIZER_RUNTIMES: Final = (
    ("libclang_rt.asan", "AddressSanitizer"),
    ("libclang_rt.ubsan", "UndefinedBehaviorSanitizer"),
    ("libclang_rt.tsan", "ThreadSanitizer"),
    ("libclang_rt.lsan", "LeakSanitizer"),
    ("libclang_rt.msan", "MemorySanitizer"),
)
#: Every sanitizer's name, as its own report spells it.
SANITIZERS: Final = tuple(name for _, name in SANITIZER_RUNTIMES)
KILLED_BY_SYSTEM: Final = "killed by the system"
#: The most frames a sample stack shows.
STACK_FRAMES: Final = 5


# fuzz-target
def os_family(os_version: str) -> str:
    """The family *os_version* names by its first word or words, else "Other"."""
    for name, family in _OS_NAMES:
        rest = os_version.removeprefix(name)
        # The name must be whole: "macOS" or "macOS 11", never "macOSX".
        if rest != os_version and (not rest or rest[0] == " "):
            return family
    return OTHER_OS


# fuzz-target
def fault_address(subtype: str) -> int | None:
    """The address after `at 0x` in *subtype*, or None when it states none."""
    match = _ADDRESS.search(subtype)
    return None if match is None else int(match.group(1), 16)


def self_signaled(symbols: Sequence[str]) -> bool:
    """True when the top frame is a kill call and no frame is an abort.

    A process that calls ``abort`` also ends in ``__pthread_kill``, so a kill call counts
    as the process signaling itself only when no abort frame is among the kept frames.
    """
    if not symbols or symbols[0] not in KILL_SYMBOLS:
        return False
    return not any(symbol in ABORT_SYMBOLS for symbol in symbols)


def stack_sanitizer(frames: Sequence[str]) -> str:
    """The sanitizer whose runtime is among *frames* (``image:symbol``), else empty.

    A sanitizer built to abort ends through libc's ``abort``, so its report's abort
    message says only "abort() called"; its runtime in the stack is what names it.
    """
    for frame in frames:
        for prefix, name in SANITIZER_RUNTIMES:
            if frame.startswith(prefix):
                return name
    return ""


def _names_a_sanitizer(messages: Sequence[str]) -> bool:
    """True when any abort message names a sanitizer itself."""
    return any(name in line for line in messages for name in SANITIZERS)


def short_error(exception: str, signal: str) -> str:
    """`<exception> / <signal>`, or whichever of the two is present."""
    return " / ".join(part for part in (exception, signal) if part)


def error_detail(row: Row) -> str:
    """The most telling detail of *row*'s crash, or empty when there is none.

    The subtype first (it holds the fault address), then a sanitizer found only in the
    stack (its abort message is libc's generic one), then the exception reason (an
    Objective-C or C++ abort's own words, which say more than libc's), then the first abort
    message, then a self-signal, then a SIGKILL from outside the process.
    """
    if row.subtype:
        return row.subtype
    sanitizer = stack_sanitizer(row.frames)
    if sanitizer and not _names_a_sanitizer(row.abort):
        return f"{sanitizer} stopped the process"
    if row.reason:
        return row.reason
    if row.abort:
        return row.abort[0]
    if self_signaled(row.symbols):
        return SENT_BY_ITSELF
    if row.signal == _KILL_SIGNAL:
        return KILLED_BY_SYSTEM
    return ""


def sample_stack(row: Row) -> tuple[str, ...]:
    """*row*'s first ``STACK_FRAMES`` frames whose symbol is known, top first."""
    if isinstance(row, SanitizerRow) and row.display_frames:
        return row.display_frames[:STACK_FRAMES]
    known = (frame for frame, symbol in zip(row.frames, row.symbols) if symbol)
    return tuple(known)[:STACK_FRAMES]


def launched_by(row: Row) -> str:
    """The process responsible for *row*'s, when it names a different one; else empty."""
    if row.responsible and row.responsible != row.process:
        return row.responsible
    return ""

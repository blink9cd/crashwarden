"""CVSS-style crash severity: Critical, High, Medium or Low, from one report.

The rules are tried top-down, Critical's first, and the first that holds decides; a crash
no rule names is Medium. A bad access is a SIGSEGV or SIGBUS (a SIGKILL with an access
exception is a code-signing kill, not a bad access). A sanitizer report's row is told by
its class, never its text, and has rules of its own: Critical/High when its tool is one of
the sanitizers the abort-message rule names (Critical for 1st-party), Low for a libFuzzer
timeout or out-of-memory, else Medium. A Windows dump's row is told by its class too,
since it has no signal: Critical for a stack-cookie failure, high-address write/exec, or
1st-party high-impact memory/instruction corruption; High for other high-impact memory or
instruction corruption; else Medium. The page shows the severity as a word beside the
error line that explains it, never as a color alone. The rule table, for a reader, is in
``crashsieve-page.md`` ("Severity: how much a crash is worth a look"); each rule here
names its row.
``triage_key`` orders crashes by severity, then access (``cs_access``), then 1st-party
ahead of 3rd-party (``cs_party``), worst first.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from typing import Final

from cs_access import EXEC, WRITE, access_rank, strongest
from cs_error import SANITIZERS, fault_address, self_signaled, stack_sanitizer
from cs_kernel_dump import WindowsKernelDumpRow
from cs_panic import PanicRow
from cs_party import THIRD_PARTY, is_first_party, party_rank
from cs_row import HANG, Row, SanitizerRow, WindowsDumpRow

CRITICAL: Final = "Critical"
HIGH: Final = "High"
MEDIUM: Final = "Medium"
LOW: Final = "Low"
#: Every severity, worst first.
SIZES: Final = (CRITICAL, HIGH, MEDIUM, LOW)
#: The lowest address past the null page, which a null pointer's field read lands in.
NULL_PAGE_END: Final = 0x1000
_BAD_ACCESS_SIGNALS: Final = frozenset({"SIGSEGV", "SIGBUS"})
_CRITICAL_ACCESSES: Final = frozenset({EXEC, WRITE})
#: Lowercase phrases a malloc abort message uses for a damaged heap.
_HEAP_PHRASES: Final = (
    "corrupt",
    "free block",
    "double free",
    "was not allocated",
    # Older libmalloc's wording for a block modified after it was freed.
    "checksum for freed object",
)
#: The tool a libFuzzer report of its own (not a sanitizer's) names.
_FUZZER: Final = "libFuzzer"
#: The libFuzzer kinds that stop a run rather than find damage: a slow or a large input.
_FUZZER_STOPS: Final = frozenset({"timeout", "out-of-memory"})
#: The Windows exceptions (`cs_windows.exception_name`) that are High (or Critical if 1st-party).
_WINDOWS_LARGE: Final = frozenset({"ILLEGAL_INSTRUCTION", "HEAP_CORRUPTION"})
#: The fail-fast reason for an overwritten stack cookie (FAST_FAIL_STACK_COOKIE_CHECK_FAILURE).
_STACK_COOKIE: Final = "0x2"
#: Windows kernel bugcheck codes indicating memory corruption or security violations.
_KERNEL_LARGE_BUGCHECKS: Final = frozenset(
    {
        0xA,
        0x19,
        0x1A,
        0x1E,
        0x3B,
        0x3D,
        0x50,
        0x7E,
        0xC2,
        0xC5,
        0xD1,
        0x139,
    }
)

_Rule = Callable[[Row], bool]


def _bad_access_at(row: Row, *, high: bool) -> bool:
    """A bad access whose stated address is past the null page (*high*) or inside it."""
    if row.signal not in _BAD_ACCESS_SIGNALS:
        return False
    address = fault_address(row.subtype)
    if address is None:
        return False
    return (address >= NULL_PAGE_END) == high


def _says(row: Row, phrases: Iterable[str], *, fold: bool) -> bool:
    """True when any abort message holds any of *phrases*, case-folded with *fold*."""
    lines = [line.lower() if fold else line for line in row.abort]
    return any(phrase in line for line in lines for phrase in phrases)


def _high_memory(row: Row) -> bool:
    """High-impact memory or instruction corruption."""
    return (
        _bad_access_at(row, high=True)
        or _says(row, SANITIZERS, fold=False)
        or bool(stack_sanitizer(row.frames))
        or _says(row, _HEAP_PHRASES, fold=True)
        or row.exception == "EXC_BAD_INSTRUCTION"
        or row.signal == "SIGILL"
    )


def _critical(row: Row) -> bool:
    """Critical's rules: high-address write/exec, or high-impact corruption in 1st-party."""
    if _bad_access_at(row, high=True) and row.access in _CRITICAL_ACCESSES:
        return True
    return _high_memory(row) and is_first_party(row.party)


def _medium(row: Row) -> bool:
    """Medium's named rules: a null dereference, a trap, a stated abort, a guard."""
    return (
        _bad_access_at(row, high=False)
        or row.exception in ("EXC_BREAKPOINT", "EXC_GUARD")
        or row.signal == "SIGTRAP"
        or (row.signal == "SIGABRT" and bool(row.abort))
    )


def _low(row: Row) -> bool:
    """Low's rules: the process was stopped rather than broken."""
    return (
        row.signal == "SIGKILL" or self_signaled(row.symbols) or row.exception == HANG
    )


#: Each severity's rules, in precedence order; a row no rule names is Medium.
_RULES: Final[tuple[tuple[str, _Rule], ...]] = (
    (CRITICAL, _critical),
    (HIGH, _high_memory),
    (MEDIUM, _medium),
    (LOW, _low),
)


def _sanitizer_size(row: SanitizerRow) -> str:
    """A sanitizer report's severity, from its tool, kind, and party."""
    if row.termination in SANITIZERS:
        return CRITICAL if is_first_party(row.party) else HIGH
    if row.termination == _FUZZER and row.exception in _FUZZER_STOPS:
        return LOW
    return MEDIUM


def _windows_size(row: WindowsDumpRow) -> str:
    """A Windows dump's severity, from its exception, parameters, access, and party."""
    if row.exception == "FAIL_FAST":
        return CRITICAL if row.parameters[:1] == (_STACK_COOKIE,) else MEDIUM
    if row.exception == "ACCESS_VIOLATION":
        # The first parameter is the access, the second the address it faulted at.
        high_addr = any(int(at, 16) >= NULL_PAGE_END for at in row.parameters[1:2])
        if not high_addr:
            return MEDIUM
        if row.access in _CRITICAL_ACCESSES or is_first_party(row.party):
            return CRITICAL
        return HIGH
    if row.exception in _WINDOWS_LARGE:
        return CRITICAL if is_first_party(row.party) else HIGH
    return MEDIUM


def _windows_kernel_size(row: WindowsKernelDumpRow) -> str:
    """A Windows kernel dump's severity, from its bugcheck stop code."""
    return CRITICAL if row.bugcheck_code in _KERNEL_LARGE_BUGCHECKS else MEDIUM


def size_of(row: Row) -> str:
    """*row*'s severity: the first level whose rules hold, else Medium.

    A sanitizer report is sized by its own rules, never by the `.ips` ones: its fields
    are the crashed program's text, which could name any `.ips` exception or signal. So are
    kernel panics, Windows kernel dumps, and Windows user-mode dumps.
    """
    if isinstance(row, SanitizerRow):
        return _sanitizer_size(row)
    if isinstance(row, PanicRow):
        return CRITICAL
    if isinstance(row, WindowsKernelDumpRow):
        return _windows_kernel_size(row)
    if isinstance(row, WindowsDumpRow):
        return _windows_size(row)
    for size, rule in _RULES:
        if rule(row):
            return size
    return MEDIUM


def largest(sizes: Iterable[str]) -> str:
    """The worst of *sizes*, at least one of which is in ``SIZES``."""
    held = set(sizes)
    return next(size for size in SIZES if size in held)


def size_rank(size: str) -> int:
    """Where *size* sorts, Critical first; a string that is no severity sorts after all."""
    return SIZES.index(size) if size in SIZES else len(SIZES)


def triage_key(
    size: str, access: str, party: str = THIRD_PARTY
) -> tuple[int, int, int]:
    """Where a crash sorts for triage, worst first: severity, access, then 1st-party."""
    return size_rank(size), access_rank(access), party_rank(party)


def signature_triage(rows: Sequence[Row]) -> tuple[str, str, str]:
    """A signature's severity, access, and party for triage, from *rows* (at least one).

    The worst severity, strongest access, and highest-priority party (1st-party ahead of
    3rd-party) among all its reports: one write among reads shows the write is reachable.
    The page (`cs_page_model`), sweep, and alert all use this.
    """
    return (
        largest(size_of(row) for row in rows),
        strongest(row.access for row in rows),
        min((row.party for row in rows), key=party_rank),
    )

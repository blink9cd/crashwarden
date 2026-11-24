"""How much a crash is worth a look: Large, Medium or Small, from one report.

The rules are tried top-down, Large's first, and the first that holds decides; a crash no
rule names is Medium. A bad access is a SIGSEGV or SIGBUS (a SIGKILL with an access
exception is a code-signing kill, not a bad access). A sanitizer report's row is told by
its class, never its text, and has rules of its own: Large when its tool is one of the
sanitizers the abort-message rule names, Small for a libFuzzer timeout or out-of-memory,
else Medium. The page shows the size as a word beside the error line that explains it,
never as a color alone. The rule table, for a reader, is in ``crashsieve-page.md``
("Size: how much a crash is worth a look"); each rule here names its row.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Final

from cs_error import SANITIZERS, fault_address, self_signaled, stack_sanitizer
from cs_row import HANG, Row, SanitizerRow

LARGE: Final = "Large"
MEDIUM: Final = "Medium"
SMALL: Final = "Small"
#: Every size, largest first.
SIZES: Final = (LARGE, MEDIUM, SMALL)
#: The lowest address past the null page, which a null pointer's field read lands in.
NULL_PAGE_END: Final = 0x1000
_BAD_ACCESS_SIGNALS: Final = frozenset({"SIGSEGV", "SIGBUS"})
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


def _large(row: Row) -> bool:
    """Large's rules: memory or instruction damage that may be exploitable."""
    return (
        _bad_access_at(row, high=True)
        or _says(row, SANITIZERS, fold=False)
        or bool(stack_sanitizer(row.frames))
        or _says(row, _HEAP_PHRASES, fold=True)
        or row.exception == "EXC_BAD_INSTRUCTION"
        or row.signal == "SIGILL"
    )


def _medium(row: Row) -> bool:
    """Medium's named rules: a null dereference, a trap, a stated abort, a guard."""
    return (
        _bad_access_at(row, high=False)
        or row.exception in ("EXC_BREAKPOINT", "EXC_GUARD")
        or row.signal == "SIGTRAP"
        or (row.signal == "SIGABRT" and bool(row.abort))
    )


def _small(row: Row) -> bool:
    """Small's rules: the process was stopped rather than broken."""
    return (
        row.signal == "SIGKILL" or self_signaled(row.symbols) or row.exception == HANG
    )


#: Each size's rules, in precedence order; a row no rule names is Medium.
_RULES: Final[tuple[tuple[str, _Rule], ...]] = (
    (LARGE, _large),
    (MEDIUM, _medium),
    (SMALL, _small),
)


def _sanitizer_size(row: SanitizerRow) -> str:
    """A sanitizer report's size, from its tool and its kind alone."""
    if row.termination in SANITIZERS:
        return LARGE
    if row.termination == _FUZZER and row.exception in _FUZZER_STOPS:
        return SMALL
    return MEDIUM


def size_of(row: Row) -> str:
    """*row*'s size: the first size whose rules hold, else Medium.

    A sanitizer report is sized by its own rules, never by the `.ips` ones: its fields
    are the crashed program's text, which could name any `.ips` exception or signal.
    """
    if isinstance(row, SanitizerRow):
        return _sanitizer_size(row)
    for size, rule in _RULES:
        if rule(row):
            return size
    return MEDIUM


def largest(sizes: Iterable[str]) -> str:
    """The largest of *sizes*, at least one of which is in ``SIZES``."""
    held = set(sizes)
    return next(size for size in SIZES if size in held)

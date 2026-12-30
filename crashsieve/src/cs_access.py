"""Which kind of memory access faulted: read, write, exec, or unknown, from one report.

Only an `.ips` crash report can say, and only for an `EXC_BAD_ACCESS` whose triggered
thread carries an ARM64 exception syndrome (`threadState.esr`). Apple's own decoded
`esr.description` ("(Data Abort) byte write Translation fault") decides when it names an
access; the raw register, `esr.value`, decides when the description is absent or names
none, by the ARM architecture's ESR layout. Any other report, or any field missing or mistyped on the way,
is `unknown`: never a guess. The body is untrusted, so every read is checked and nothing
here raises. The access is shown and ranked, never part of a signature (`cs_group`).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Final

READ: Final = "read"
WRITE: Final = "write"
EXEC: Final = "exec"
UNKNOWN: Final = "unknown"
#: Every access class, most worth a look first (owner question Q2 of the R3a plan).
ACCESSES: Final[tuple[str, ...]] = (EXEC, WRITE, READ, UNKNOWN)
#: The one exception type whose syndrome describes the access that faulted.
_BAD_ACCESS: Final = "EXC_BAD_ACCESS"
#: The most of a description matched: Apple's are a few words, and the body is untrusted.
MAX_DESCRIPTION_CHARS: Final = 200
_INSTRUCTION_ABORT: Final = "(Instruction Abort)"
#: A data abort's description: the class, an optional width word, then the direction.
_DATA_ABORT: Final = re.compile(r"\(Data Abort\)\s+(?:\w+\s+)?(read|write)\b")
#: ESR_ELx: the exception class is bits 26 to 31.
_EC_SHIFT: Final = 26
_EC_MASK: Final = 0x3F
#: Instruction aborts from a lower and from the same exception level.
_EC_INSTRUCTION_ABORTS: Final = frozenset({0x20, 0x21})
#: Data aborts from a lower and from the same exception level.
_EC_DATA_ABORTS: Final = frozenset({0x24, 0x25})
#: A data abort's ISS: WnR (bit 6) is set for a write.
_WNR_BIT: Final = 1 << 6
#: CM (bit 8) marks a cache-maintenance fault, which sets WnR whatever the access.
_CM_BIT: Final = 1 << 8
#: The register is 64 bits wide; a value outside it is no register.
_ESR_LIMIT: Final = 1 << 64


def _get(obj: object, key: str) -> object:
    """`obj[key]` when `obj` is an object, else None."""
    return obj.get(key) if isinstance(obj, dict) else None


def access_from_description(description: str) -> str:
    """The access Apple's decoded syndrome names, else `unknown`; exact case only."""
    text = description[:MAX_DESCRIPTION_CHARS].strip()
    if text.startswith(_INSTRUCTION_ABORT):
        return EXEC
    match = _DATA_ABORT.match(text)
    return UNKNOWN if match is None else match.group(1)


def access_from_value(value: int) -> str:
    """The access a raw 64-bit ESR value names by its exception class, else `unknown`."""
    exception_class = (value >> _EC_SHIFT) & _EC_MASK
    if exception_class in _EC_INSTRUCTION_ABORTS:
        return EXEC
    if exception_class not in _EC_DATA_ABORTS or value & _CM_BIT:
        return UNKNOWN
    return WRITE if value & _WNR_BIT else READ


def _register(esr: object) -> int | None:
    """`esr.value` when it is an integer a 64-bit register can hold, else None."""
    value = _get(esr, "value")
    # bool is an int subclass, and `True` is not a register.
    if isinstance(value, bool) or not isinstance(value, int):
        return None
    return value if 0 <= value < _ESR_LIMIT else None


# fuzz-target
def access_of(exception: object, thread: object) -> str:
    """The access a report's `exception` and triggered `thread` name; never raises."""
    if _get(exception, "type") != _BAD_ACCESS:
        return UNKNOWN
    esr = _get(_get(thread, "threadState"), "esr")
    description = _get(esr, "description")
    if isinstance(description, str) and description:
        named = access_from_description(description)
        # An unrecognized description says nothing, so it must not shadow the register.
        if named != UNKNOWN:
            return named
    value = _register(esr)
    return UNKNOWN if value is None else access_from_value(value)


def strongest(accesses: Iterable[str]) -> str:
    """The highest-ranked of *accesses*, `unknown` when none is a known class."""
    held = set(accesses)
    return next((access for access in ACCESSES if access in held), UNKNOWN)


def access_rank(access: str) -> int:
    """Where *access* sorts, 0 first; a string that is no class sorts after all of them."""
    return ACCESSES.index(access) if access in ACCESSES else len(ACCESSES)

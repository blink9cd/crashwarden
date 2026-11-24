"""Decide whether a file in a report folder is a real crash report worth keeping.

macOS gives real crashes, memory-pressure records (`JetsamEvent`), and simulated faults
(`ExcUserFault_*`) the same `.ips` extension; only the header's `bug_type` and the body's
`isSimulated` flag tell them apart. A `.hang` report (a frozen app) has no JSON header and is
kept by its extension, and so is a minidump (`.dmp`, from Crashpad or another reporter),
which crashkeep never parses. The caller reads at most `PREFIX_BYTES` of each file, so a huge or
hostile file cannot make a run read without limit.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from enum import Enum

#: The header's bug_type for a crash.
CRASH_BUG_TYPE = "309"
#: How much of a file to read: the header plus enough body to find the simulated flag in any
#: report seen so far. A flag beyond it would keep a simulated fault, which only over-keeps.
PREFIX_BYTES = 64 * 1024
#: The simulated-fault flag set. macOS writes it as `1` (`"isSimulated" : 1`); `true` is
#: accepted too. The word boundary keeps a longer number such as `10` from matching.
_SIMULATED = re.compile(rb'"isSimulated"\s*:\s*(?:1|true)\b')


class Kind(Enum):
    """What a file is, as far as archiving goes."""

    CRASH = "crash"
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


def classify_by_name(name: str) -> Verdict | None:
    """The verdict for a file whose name alone decides it, or None when its content must.

    A caller asks this before opening a file, so a file skipped by its type is never read:
    an unreadable one is still only a skip, not a failure.
    """
    if name.endswith(".hang"):
        return Verdict(Kind.HANG, "hang report")
    if name.endswith(".dmp"):
        # A minidump is kept by name alone: crashkeep stays a copier with no binary parser,
        # so simulated ones are kept too and crashsieve sets them apart.
        return Verdict(Kind.DUMP, "minidump")
    if not name.endswith(".ips"):
        return Verdict(Kind.SKIP, "not a crash report type")
    return None


# fuzz-target
def classify(name: str, prefix: bytes) -> Verdict:
    """Classify the file called `name` from the first `PREFIX_BYTES` of its content."""
    by_name = classify_by_name(name)
    if by_name is not None:
        return by_name
    header = _header(prefix)
    if isinstance(header, str):
        return Verdict(Kind.SKIP, header)
    # str() reads a numeric bug_type (309) the same as the usual string ("309").
    bug_type = str(header.get("bug_type"))
    if bug_type != CRASH_BUG_TYPE:
        return Verdict(Kind.SKIP, f"bug_type {bug_type}")
    if _SIMULATED.search(prefix):
        return Verdict(Kind.SKIP, "simulated fault")
    return Verdict(Kind.CRASH, "crash report")

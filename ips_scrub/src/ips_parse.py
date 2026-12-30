"""Parse a macOS ``.ips`` crash report into its header and body, bounded and strict.

A ``.ips`` file is two JSON documents: a one-line header object, a newline, then the body
object (pretty-printed by macOS). The file is a third party's output, read here as untrusted
input: the read is size-bounded, the nesting depth is bounded before any recursive walk, and
every way the text can fail to be a report becomes one :class:`IpsError` with a reason.

Kept apart from ``ips_report`` so a reader that never scrubs can parse without the
keep-lists.
"""

from __future__ import annotations

import json
import math
import os
import stat
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

#: The largest report read; real ones are tens of kilobytes, a busy process's a few MB.
MAX_BYTES = 16 * 1024 * 1024
#: The deepest nesting accepted; real reports nest about six levels.
MAX_DEPTH = 64

#: The two parts' names, used as the first segment of every location this tool prints.
HEADER, BODY = "header", "body"


class IpsError(Exception):
    """The input is not a crash report this tool will read (a refusal, exit 1)."""


class ReadError(Exception):
    """The input could not be read at all (could not run, exit 2)."""


@dataclass(frozen=True)
class Report:
    """A parsed report: the header object and the body object."""

    head: dict[str, object]
    body: dict[str, object]

    def parts(self) -> tuple[tuple[str, dict[str, object]], ...]:
        """Each part with its location name, header first."""
        return ((HEADER, self.head), (BODY, self.body))


def _depth(value: object) -> int:
    """How many objects and arrays deep a parsed JSON value nests, measured without recursion."""
    deepest, stack = 0, [(value, 1)]
    while stack:
        item, level = stack.pop()
        if isinstance(item, dict):
            stack.extend((child, level + 1) for child in item.values())
        elif isinstance(item, list):
            stack.extend((child, level + 1) for child in item)
        else:
            continue
        deepest = max(deepest, level)
    return deepest


def _unique_pairs(part: str) -> Callable[[list[tuple[str, object]]], dict[str, object]]:
    """An ``object_pairs_hook`` refusing a repeated key in any object of *part*.

    ``json.loads`` keeps the last of two equal keys, so a real value followed by a redacted
    copy would read as redacted while the file still carried the value. The key is not
    named: it may itself be the identifying text.
    """

    def build(pairs: list[tuple[str, object]]) -> dict[str, object]:
        out = dict(pairs)
        if len(out) != len(pairs):
            raise IpsError(
                f"not a crash report: duplicate key in an object of the {part}"
            )
        return out

    return build


#: Why a non-finite number is refused, the same for every way JSON text can spell one.
_NOT_FINITE = "holds NaN, Infinity, or a number too large for a float"


def _refuse_constant(part: str) -> Callable[[str], float]:
    """A ``parse_constant`` hook refusing ``NaN`` and the infinities, which JSON lacks."""

    def refuse(_token: str) -> float:
        raise IpsError(f"not a crash report: the {part} {_NOT_FINITE}")

    return refuse


def _finite_float(part: str) -> Callable[[str], float]:
    """A ``parse_float`` hook refusing a number too large for a float (``1e999``)."""

    def parse(token: str) -> float:
        value = float(token)
        if not math.isfinite(value):
            raise IpsError(f"not a crash report: the {part} {_NOT_FINITE}")
        return value

    return parse


def _parse_object(text: str, part: str) -> dict[str, object]:
    """Parse one part as a JSON object, or refuse naming the part."""
    try:
        value = json.loads(
            text,
            object_pairs_hook=_unique_pairs(part),
            parse_constant=_refuse_constant(part),
            parse_float=_finite_float(part),
        )
    except (ValueError, RecursionError) as exc:
        raise IpsError(f"not a crash report: the {part} is not JSON ({exc})") from exc
    if not isinstance(value, dict):
        raise IpsError(f"not a crash report: the {part} is not a JSON object")
    if _depth(value) > MAX_DEPTH:
        raise IpsError(
            f"not a crash report: the {part} is nested deeper than {MAX_DEPTH}"
        )
    return value


# fuzz-target
def parse_report(data: bytes) -> Report:
    """Split *data* into its header line and body and parse each, or raise IpsError."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise IpsError(f"not a crash report: not UTF-8 text ({exc})") from exc
    head, newline, body = text.partition("\n")
    if not newline or not body.strip():
        raise IpsError("not a crash report: a header line and no body")
    return Report(_parse_object(head, HEADER), _parse_object(body, BODY))


def read_report(path: Path, max_bytes: int = MAX_BYTES) -> Report:
    """Read *path* once without following symlinks, refusing more than *max_bytes*, and parse it."""
    flags = (
        os.O_RDONLY
        | getattr(os, "O_NOFOLLOW", 0)
        | getattr(os, "O_NONBLOCK", 0)
        | getattr(os, "O_BINARY", 0)
    )
    try:
        if path.is_symlink():
            raise OSError("symbolic link is not allowed")
        descriptor = os.open(path, flags)
        try:
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise OSError("not a regular file")
            with os.fdopen(descriptor, "rb") as handle:
                descriptor = -1
                data = handle.read(max_bytes + 1)
        finally:
            if descriptor >= 0:
                os.close(descriptor)
    except OSError as exc:
        raise ReadError(f"could not read: {exc.strerror or exc}") from exc
    if len(data) > max_bytes:
        raise IpsError(f"not a crash report: larger than {max_bytes} bytes")
    return parse_report(data)

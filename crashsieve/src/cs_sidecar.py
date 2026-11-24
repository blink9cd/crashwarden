"""A sanitizer report's optional sidecar: one strict JSON object, schema version 1.

The rules are `sanitizer-reports.md` ("The sidecar", "Refusals"). The standard library's
JSON reader is held to the contract's strictness: `NaN` and the infinities refused through
`parse_constant`, a repeated key found through `object_pairs_hook` (and reported only once
the whole document has parsed, since a syntax error anywhere outranks it), a lone surrogate
escape found by walking every decoded string, nesting past 64 levels refused by a scan
before the reader runs (so no interpreter's recursion limit decides it), and every number
kept as its raw token, so `schema` is checked as the token `1` and a huge number under an
unknown key costs nothing.

The shared `atomic_write` library must already be importable: the caller installs it
through `cs_libs.install` first.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from cs_read import OverCap, read_capped

#: The largest sidecar, in bytes.
MAX_SIDECAR_BYTES: Final = 64 * 1024
#: The longest string value, in code points.
MAX_STRING: Final = 1024
#: The deepest an array or object may nest, the top-level one counted as level 1.
MAX_DEPTH: Final = 64
#: The string keys, in the order they are checked.
STRING_KEYS: Final = ("producer", "program", "target", "build", "time", "link")
#: The only `schema` token supported.
SCHEMA_TOKEN: Final = "1"

UNREADABLE: Final = "sidecar: unreadable"
OVER_CAP: Final = f"sidecar: over {MAX_SIDECAR_BYTES} bytes"
NOT_UTF8: Final = "sidecar: not UTF-8"
BAD_JSON: Final = "sidecar: bad JSON"
DUPLICATE_KEY: Final = "sidecar: duplicate key"
NOT_OBJECT: Final = "sidecar: not an object"
NO_SCHEMA: Final = "sidecar: no schema"
UNSUPPORTED_SCHEMA: Final = "sidecar: unsupported schema"
BAD_TIME: Final = "sidecar: time is not ISO 8601 with a zone"

_TIME: Final = re.compile(
    r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(\.\d+)?(Z|[+-](\d{2}):(\d{2}))",
    re.ASCII,
)
#: A byte order mark, U+FEFF, which is no JSON.
_BOM: Final = chr(0xFEFF)
#: What a lone surrogate escape decodes to; a valid pair decodes to one character.
_SURROGATES: Final = re.compile(r"[\ud800-\udfff]")
#: Days in each month of a common year; February gains one in a leap year.
_MONTH_DAYS: Final = (31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31)
_LAST_HOUR: Final = 23
_LAST_MINUTE: Final = 59
#: Microsecond digits the row's time keeps; `%f` reads at most six.
_FRACTION_DIGITS: Final = 6


@dataclass(frozen=True)
class Sidecar:
    """A valid sidecar's known keys: empty when absent, `program` and `time` None."""

    producer: str = ""
    program: str | None = None
    target: str = ""
    build: str = ""
    time: str | None = None
    link: str = ""


class RawNumber(str):
    """A JSON number, kept as the exact token the sidecar holds."""


class _Duplicates:
    """An `object_pairs_hook` that builds each object and notes a repeated key."""

    def __init__(self) -> None:
        self.found = False

    def __call__(self, pairs: list[tuple[str, object]]) -> dict[str, object]:
        """The object for `pairs`, noting whether a key came twice."""
        built = dict(pairs)
        self.found = self.found or len(built) != len(pairs)
        return built


def _refuse_constant(token: str) -> object:
    """`parse_constant`: `NaN`, `Infinity` and `-Infinity` are not JSON."""
    raise ValueError(f"not JSON: {token}")


def _strings(document: object) -> list[str]:
    """Every string in `document`, keys included, walked without recursion."""
    found: list[str] = []
    pending = [document]
    while pending:
        value = pending.pop()
        if isinstance(value, str):
            found.append(value)
        elif isinstance(value, dict):
            found.extend(value)
            pending.extend(value.values())
        elif isinstance(value, list):
            pending.extend(value)
    return found


def nests_too_deep(text: str) -> bool:
    """True when an array or object in `text` sits deeper than `MAX_DEPTH` levels.

    A bracket outside a string opens or closes a level, so the top-level array or object
    is level 1; inside a string, a backslash takes the next character with it. The scan is
    one pass with no recursion, so it stops a deep document before the JSON reader, whose
    own recursion limit differs between interpreters. Invalid JSON may scan as anything,
    since it is refused either way.
    """
    depth = 0
    in_string = escaped = False
    for char in text:
        if in_string:
            in_string = escaped or char != '"'
            escaped = not escaped and char == "\\"
        elif char == '"':
            in_string = True
        elif char in "[{":
            depth += 1
            if depth > MAX_DEPTH:
                return True
        elif char in "]}":
            depth -= 1
    return False


def _decode(text: str) -> tuple[object, str | None]:
    """The JSON document in `text`, or the refusal: `BAD_JSON`, then `DUPLICATE_KEY`."""
    duplicates = _Duplicates()
    if text.startswith(_BOM) or nests_too_deep(text):
        return None, BAD_JSON
    try:
        document: object = json.loads(
            text,
            object_pairs_hook=duplicates,
            parse_int=RawNumber,
            parse_float=RawNumber,
            parse_constant=_refuse_constant,
        )
    except ValueError:
        return None, BAD_JSON
    if any(_SURROGATES.search(s) for s in _strings(document)):
        return None, BAD_JSON
    return document, DUPLICATE_KEY if duplicates.found else None


def _string_refusal(document: dict[str, object]) -> str | None:
    """The first known key holding a non-string or an over-long string, or None."""
    for key in STRING_KEYS:
        value = document.get(key)
        if value is None and key not in document:
            continue
        if not isinstance(value, str) or isinstance(value, RawNumber):
            return f"sidecar: {key} is not a string"
        if len(value) > MAX_STRING:
            return f"sidecar: {key} over {MAX_STRING} characters"
    return None


def _days_in(year: int, month: int) -> int:
    """The days of `month` in `year`, by the proleptic Gregorian calendar."""
    leap = year % 4 == 0 and (year % 100 != 0 or year % 400 == 0)
    return _MONTH_DAYS[month - 1] + (1 if month == 2 and leap else 0)


def is_iso_time(text: str) -> bool:
    """True when `text` is the contract's ISO 8601 time with a zone, naming a real moment."""
    match = _TIME.fullmatch(text)
    if match is None:
        return False
    year, month, day, hour, minute, second = (int(g) for g in match.groups()[:6])
    zone_hour, zone_minute = match.group(9), match.group(10)
    return (
        1 <= month <= len(_MONTH_DAYS)
        and 1 <= day <= _days_in(year, month)
        and hour <= _LAST_HOUR
        and minute <= _LAST_MINUTE
        and second <= _LAST_MINUTE
        and (zone_hour is None or int(zone_hour) <= _LAST_HOUR)
        and (zone_minute is None or int(zone_minute) <= _LAST_MINUTE)
    )


def capture_text(time: str) -> str:
    """A valid sidecar `time` in the `.ips` capture format, its fraction cut to six digits.

    Written from the fields rather than through `datetime`, which holds no year 0. Empty
    when `time` does not have the form.
    """
    match = _TIME.fullmatch(time)
    if match is None:
        return ""
    year, month, day, hour, minute, second = match.groups()[:6]
    digits = (match.group(7) or ".")[1:]
    fraction = digits[:_FRACTION_DIGITS].ljust(_FRACTION_DIGITS, "0")
    zone = match.group(8)
    offset = "+0000" if zone == "Z" else zone[0] + match.group(9) + match.group(10)
    return f"{year}-{month}-{day} {hour}:{minute}:{second}.{fraction} {offset}"


def _schema_refusal(document: dict[str, object]) -> str | None:
    """`NO_SCHEMA` or `UNSUPPORTED_SCHEMA`, or None for the token `1`."""
    if "schema" not in document:
        return NO_SCHEMA
    schema = document["schema"]
    if isinstance(schema, RawNumber) and str(schema) == SCHEMA_TOKEN:
        return None
    return UNSUPPORTED_SCHEMA


def _text(document: dict[str, object], key: str) -> str | None:
    """`document[key]` when it is a string, else None."""
    value = document.get(key)
    return value if isinstance(value, str) else None


def _sidecar(document: dict[str, object]) -> Sidecar:
    """The known keys of a document every check has passed."""
    return Sidecar(
        producer=_text(document, "producer") or "",
        program=_text(document, "program"),
        target=_text(document, "target") or "",
        build=_text(document, "build") or "",
        time=_text(document, "time"),
        link=_text(document, "link") or "",
    )


# fuzz-target
def parse_sidecar(data: bytes) -> Sidecar | str:
    """A sidecar's bytes as a Sidecar, or the first refusal the contract names.

    The size cap is the file layer's (`read_sidecar`); every other check is here, in the
    contract's order. Never raises.
    """
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return NOT_UTF8
    document, refusal = _decode(text)
    if refusal is not None:
        return refusal
    if not isinstance(document, dict):
        return NOT_OBJECT
    refusal = _schema_refusal(document) or _string_refusal(document)
    if refusal is not None:
        return refusal
    time = document.get("time")
    if isinstance(time, str) and not is_iso_time(time):
        return BAD_TIME
    return _sidecar(document)


def read_sidecar(path: Path) -> Sidecar | str | None:
    """The sidecar at `path`: None when nothing is there, else a Sidecar or a refusal."""
    try:
        data = read_capped(path, MAX_SIDECAR_BYTES).data
    except FileNotFoundError:
        return None
    except OverCap:
        return OVER_CAP
    except OSError:
        return UNREADABLE
    return parse_sidecar(data)

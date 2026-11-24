"""The leftover check: what must not survive in a scrubbed crash report.

Run on every report ``--mode scrub`` writes, on every input ``--mode excerpt`` reads, and by
``--mode check`` on any ``.ips`` a packaging script is about to ship. It needs no original to compare
against, so it works on a file alone, and it reports, one ``location: reason`` per finding:

* a key outside the keep-list whose value is not the redaction marker, or whose name is not
  a plain identifier or the scrub's placeholder, at the top level or inside a kept object;
* a home path or per-user temp path of any account, anywhere, in a key or a value;
* any of the account's names: one of four or more characters anywhere inside a string, in
  any case (so inside a computer or volume name too), a shorter one as a whole word;
* a value shaped like the identifiers the keep-list removes (a UUID, or any run of 32 or
  more hex digits), anywhere except a field where a binary's own UUID belongs, and there
  only when the field holds exactly one UUID.

Each string is searched as written and percent-decoded until decoding changes nothing, both
in Unicode normal form C, as the names are, so a ``file://`` URL or a decomposed accent hides
nothing. ``--mode scrub`` also passes what it just removed, so a copy of one elsewhere is
caught too: each removed string of two or more characters as a whole word, each removed
integer of three or more digits as a whole number inside a string and as the whole value of
an integer field naming a process by id (``termination.byPid``), and each removed parent or
responsible process name, at any length, in any field naming a process. The names and the
removed values are not looked for inside the scrub's own text (``<home>``, ``<temp-dir>``,
``<redacted>``, an ``<unknown-key-N>`` placeholder), which carries nothing from the report;
next to it they still are. Locations are
printed with any key that fails the check, or is neither on a keep-list nor a plain
identifier, masked; values never are, so a finding cannot leak what it found.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Final
from urllib.parse import unquote

import ips_nested
import ips_redact
import ips_report
from ips_report import REDACTED, Removed, Report

#: Where a binary's own UUID is kept: it is how a symbolicator finds the build.
BINARY_UUID_FIELDS = frozenset(
    {"header.slice_uuid", "body.usedImages[].uuid", "body.sharedCache.uuid"}
)
#: The one value a binary-UUID field may hold unchecked: exactly one UUID, as macOS writes
#: it. Anything else there (two UUIDs, a sentence, undashed hex) is checked like any string.
_ONE_UUID = re.compile(
    r"[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}"
)
#: The shapes of the removed session, boot, incident and reporter keys and the signature:
#: any run of 32 or more hex digits, with or without single dashes between them (a UUID
#: in any grouping, a hash, the 40-digit log signature).
_IDENTIFIER = re.compile(
    r"(?<![0-9A-Fa-f])[0-9A-Fa-f](?:-?[0-9A-Fa-f]){31,}(?![0-9A-Fa-f])"
)
#: A one-letter name or removed string matches ordinary text, so is not searched.
MIN_SEARCHED_LENGTH = 2
#: From this length a name is searched inside longer words too; shorter ones as words.
MIN_SUBSTRING_LENGTH = 4
#: A removed integer below this (fewer than three digits) matches ordinary counts.
MIN_SEARCHED_NUMBER = 100
#: The most times a string is percent-decoded, for text encoded more than once; decoding
#: stops earlier once a pass changes nothing.
MAX_DECODE_PASSES = 8
#: What a key that fails the check reads as in a finding's location.
MASKED_KEY = "<masked-key>"
#: A field naming a process ends with this (``termination.byProc``).
_PROCESS_FIELD_SUFFIX = "Proc"
#: An integer field naming a process by id ends with this (``termination.byPid``).
_PID_FIELD_SUFFIX = "Pid"
#: The Unicode normal form names and text are both compared in, so a name typed composed
#: matches text written decomposed (as macOS file names are) and the reverse.
_NORMAL_FORM: Final = "NFC"
#: The text the scrub writes itself: the marker, the home and temp tokens, and an unknown
#: key's placeholder. Its words carry nothing from the report, yet an account whose home
#: folder is named ``home`` matched ``<home>`` and failed every scrub, so the name and
#: removed-value searches skip it. Matched case-sensitively, as the scrub writes it.
_OWN_TEXT = re.compile(
    "|".join(
        [re.escape(t) for t in (REDACTED, ips_redact.HOME_TOKEN, ips_redact.TEMP_TOKEN)]
        + [ips_redact.PLACEHOLDER_KEY.pattern]
    )
)
#: What stands for the scrub's own text in a search: its brackets, so a name next to a
#: placeholder still meets a word boundary and is still found.
_OWN_TEXT_STAND_IN = "<>"


@dataclass(frozen=True)
class _Search:
    """The compiled patterns one check searches every string for, and the integers."""

    names: tuple[re.Pattern[str], ...]
    removed: tuple[re.Pattern[str], ...]
    numbers: tuple[re.Pattern[str], ...]
    processes: tuple[re.Pattern[str], ...]
    pids: frozenset[int]


def _normal(text: str) -> str:
    """*text* in the one normal form every comparison uses."""
    return unicodedata.normalize(_NORMAL_FORM, text)


def _word(text: str) -> re.Pattern[str]:
    """A case-insensitive whole-word pattern for *text*."""
    return re.compile(
        rf"(?<![A-Za-z0-9]){re.escape(_normal(text))}(?![A-Za-z0-9])", re.IGNORECASE
    )


def _number(value: int) -> re.Pattern[str]:
    """A whole-number pattern for *value*: not inside a longer number, word or dotted run.

    A number joined to a dot is part of a version (``621.1.11``), a decimal or an address
    in dotted form, not an identifier standing alone, and matching there refused reports
    whose version strings merely shared digits with a redacted counter.
    """
    return re.compile(rf"(?<![A-Za-z0-9.]){value}(?![A-Za-z0-9]|\.[0-9])")


def _name_pattern(name: str) -> re.Pattern[str]:
    """A long name anywhere inside a word; a short one only as a whole word."""
    name = _normal(name)
    if len(name) >= MIN_SUBSTRING_LENGTH:
        return re.compile(re.escape(name), re.IGNORECASE)
    return _word(name)


def _search(names: Sequence[str], removed: Removed) -> _Search:
    """Compile the patterns for the account's *names* and what a scrub *removed*."""
    numbers = {n for n in removed.numbers if abs(n) >= MIN_SEARCHED_NUMBER}
    return _Search(
        tuple(_name_pattern(n) for n in set(names) if len(n) >= MIN_SEARCHED_LENGTH),
        tuple(_word(t) for t in set(removed.strings) if len(t) >= MIN_SEARCHED_LENGTH),
        tuple(_number(n) for n in numbers),
        tuple(_word(name) for name in set(removed.processes) if name),
        frozenset(numbers),
    )


def _searchable(text: str) -> str:
    """*text* in the normal form, followed by its percent-decoded form when that differs.

    Decoded until a pass changes nothing, at most :data:`MAX_DECODE_PASSES` times, so text
    encoded several times over hides nothing and a pathological string still ends.
    """
    text = _normal(text)
    decoded = text
    for _ in range(MAX_DECODE_PASSES):
        once = unquote(decoded)
        if once == decoded:
            break
        decoded = once
    decoded = _normal(decoded)
    return text if decoded == text else f"{text}\n{decoded}"


def _without_own_text(text: str) -> str:
    """*text* with each piece of the scrub's own text replaced by :data:`_OWN_TEXT_STAND_IN`."""
    return _OWN_TEXT.sub(_OWN_TEXT_STAND_IN, text)


def _is_binary_uuid(where: str, text: str) -> bool:
    """Whether *text* is exactly one UUID in a field where a binary's own UUID belongs."""
    return (
        ips_report.shape_path(where) in BINARY_UUID_FIELDS
        and _ONE_UUID.fullmatch(text) is not None
    )


def _string_reasons(where: str, text: str, search: _Search) -> Iterator[str]:
    """Why the string *text* at *where* must not ship, in a fixed order."""
    plain = _searchable(text)
    content = _without_own_text(plain)
    if ips_redact.HOME_PATH.search(plain):
        yield "home path survives"
    if ips_redact.TEMP_PATH.search(plain):
        yield "per-user temp path survives"
    if any(pattern.search(content) for pattern in search.names):
        yield "the current user name survives"
    binary_uuid = _is_binary_uuid(where, text)
    if not binary_uuid and _IDENTIFIER.search(plain):
        yield "a value shaped like a redacted identifier survives"
    if _removed_survives(where, content, search, binary_uuid):
        yield "a redacted value survives"


def _removed_survives(
    where: str, plain: str, search: _Search, binary_uuid: bool
) -> bool:
    """Whether a value the scrub removed is in *plain*, the text at *where* less its own.

    Numbers are not looked for in a binary's UUID, whose all-digit groups would match one
    by chance; process names only in a field naming a process, where any length counts.
    """
    if any(pattern.search(plain) for pattern in search.removed):
        return True
    if not binary_uuid and any(pattern.search(plain) for pattern in search.numbers):
        return True
    in_process_field = where.endswith(_PROCESS_FIELD_SUFFIX)
    return in_process_field and any(p.search(plain) for p in search.processes)


def _shown(key: str, search: _Search) -> str:
    """*key* as a location prints it: masked when the key itself fails the check."""
    return MASKED_KEY if any(_string_reasons("(key)", key, search)) else key


def _is_plain_key(key: str) -> bool:
    """Whether *key* is named as the scrub names a key outside the keep-list."""
    return bool(
        ips_redact.PLAIN_KEY.fullmatch(key) or ips_redact.PLACEHOLDER_KEY.fullmatch(key)
    )


def _known_keys(where: str) -> frozenset[str]:
    """The keys the keep-lists name for the object at *where*, kept or redacted."""
    if where == ips_report.HEADER:
        return ips_report.HEADER_KEEP | ips_report.HEADER_REDACT
    if where == ips_report.BODY:
        return ips_report.BODY_KEEP | ips_report.BODY_REDACT
    return ips_nested.known_keys(ips_report.shape_path(where))


def _is_printable_key(key: str, where: str) -> bool:
    """Whether *key*, of the object at *where*, may be printed in a location as it is.

    Only a name a keep-list holds (a constant of this tool's) or one named as the scrub
    names a key: any other can carry a terminal escape, a line break or text the other
    tests do not recognize, as :func:`_keep_list_problems` masks it.
    """
    return key in _known_keys(where) or _is_plain_key(key)


def _keep_list_problems(
    part: dict[str, object],
    where: str,
    shown: str,
    keep: frozenset[str],
    search: _Search,
) -> Iterator[str]:
    """Each key of the object at *where* outside *keep* that holds a value, at any depth.

    A key outside *keep* must also be named as the scrub names one: a plain identifier or
    one of its placeholders. Any other name is masked in the location, since its
    punctuation or spaces can carry text the other tests do not recognize.
    """
    for key, value in part.items():
        if key not in keep:
            plain = _is_plain_key(key)
            label = f"{shown}.{_shown(key, search) if plain else MASKED_KEY}"
            if not plain:
                yield f"{label}: an unknown key's name is not a plain identifier"
            if value != REDACTED:
                yield f"{label}: outside the keep-list and not redacted"
        elif isinstance(value, (dict, list)):
            label = f"{shown}.{_shown(key, search)}"
            yield from _kept_problems(value, f"{where}.{key}", label, search)


def _kept_problems(
    value: object, where: str, shown: str, search: _Search
) -> Iterator[str]:
    """The nested keep-list problems under one kept value."""
    if isinstance(value, dict):
        keep = ips_nested.known_keys(ips_report.shape_path(where))
        yield from _keep_list_problems(value, where, shown, keep, search)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _kept_problems(
                child, f"{where}[{index}]", f"{shown}[{index}]", search
            )


def _string_problems(
    value: object, where: str, shown: str, search: _Search
) -> Iterator[str]:
    """Each ``location: reason`` for every key and string under *value*."""
    if isinstance(value, dict):
        for key, child in value.items():
            reasons = list(_string_reasons(f"{where}.{key} (key)", key, search))
            printed = not reasons and _is_printable_key(key, where)
            label = f"{shown}.{key if printed else MASKED_KEY}"
            yield from (f"{label} (key): {reason}" for reason in reasons)
            yield from _string_problems(child, f"{where}.{key}", label, search)
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _string_problems(
                child, f"{where}[{index}]", f"{shown}[{index}]", search
            )
    elif isinstance(value, str):
        yield from (
            f"{shown}: {reason}" for reason in _string_reasons(where, value, search)
        )
    elif _pid_survives(where, value, search):
        yield f"{shown}: a redacted value survives"


def _pid_survives(where: str, value: object, search: _Search) -> bool:
    """Whether a removed integer is the whole value of a field naming a process by id.

    The integer twin of the process-name rule: a redacted ``parentPid`` copied into a kept
    ``termination.byPid`` is a whole value, not text, so the string search never sees it.
    """
    return (
        where.endswith(_PID_FIELD_SUFFIX)
        and isinstance(value, int)
        and not isinstance(value, bool)
        and value in search.pids
    )


def key_is_clean(key: str, names: Sequence[str]) -> bool:
    """Whether an unknown key's name may be written as it is: no home, name or identifier."""
    return not any(_string_reasons("(key)", key, _search(names, Removed())))


def leftover_problems(
    report: Report, names: Sequence[str], removed: Removed | None = None
) -> list[str]:
    """Every ``location: reason`` that makes *report* unfit to ship; empty when clean.

    *names* are the account's names (:mod:`ips_account`); *removed* is what a scrub just
    took out, None when the check runs on a file alone.
    """
    search = _search(names, removed if removed is not None else Removed())
    keeps = {
        ips_report.HEADER: ips_report.HEADER_KEEP,
        ips_report.BODY: ips_report.BODY_KEEP,
    }
    problems: list[str] = []
    for name, part in report.parts():
        problems += _keep_list_problems(part, name, name, keeps[name], search)
    for name, part in report.parts():
        problems += _string_problems(part, name, name, search)
    return problems

"""sourcewarden's leads file, read as untrusted input, and a crash's possible match in it.

sourcewarden files leads per function and writes the open ones (`waiting` or `believed`) to
its `leads.json`, a contract documented in sourcewarden's own companion doc ("Leads output").
crashsieve reads that file and nothing else of sourcewarden's: it imports none of its code
and names no default path for the file, so crashwarden stays self-contained.

A crash may match a sourcewarden lead when any of the top `TOP_FRAMES` frame symbols of any
of its reports equals the lead's `function`, both normalized by `normalize_function`. The
match is a hint and never a confirmation, since a crash in the same function can be a
different bug: crashsieve only says "may match" and prints sourcewarden's `confirm` command,
which it never runs. (crashsieve's own store has an `open-lead` verdict too; the two are
different things, so this module always says "sourcewarden lead".)

The reader is careful: the file is read through `cs_read` (never through a link, never on a
pipe, never past `MAX_LEADS_BYTES`); a file of another `format` or `kind` is refused whole;
and a lead whose `id` or `function` is malformed, or whose `state` is not open, is skipped.
Every refusal is a `LeadsError`, never another exception.

The `atomic_write` library must already be importable: the caller installs it through
`cs_libs.install` first.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from cs_notify import NEW, Finding
from cs_read import OverCap, read_capped
from cs_row import Row

#: The largest leads file read; each lead is a few kilobytes, so this holds thousands.
MAX_LEADS_BYTES = 16 * 1024 * 1024
#: How many of a report's top frames are compared with the leads.
TOP_FRAMES = 5
#: The longest `function` a lead may hold before it is skipped as malformed.
MAX_FUNCTION_CHARS = 1024
#: The contract version and kind this reader takes.
_FORMAT = 2
_KIND = "sourcewarden.leads"
#: The states the contract lists; a lead in any other is not open, so it is skipped.
_OPEN_STATES = ("waiting", "believed")
#: A lead ID: 16 lowercase hexadecimal digits.
_LEAD_ID = re.compile(r"[0-9a-f]{16}")
#: An Itanium ABI tag on a demangled name, such as `[abi:cxx11]`.
_ABI_TAG = re.compile(r"\[abi:[^\]]*\]")
#: The word qualifiers a member function's name may end in, after its parameter list.
_WORD_QUALIFIERS = ("const", "volatile", "noexcept")
#: Every qualifier a member function's name may end in, `&&` tried before `&`.
_QUALIFIERS = (*_WORD_QUALIFIERS, "&&", "&")
#: The keyword `operator` ending a name, so the token after it is the operator's own.
_OPERATOR_END = re.compile(r"(?<![A-Za-z0-9_])operator$")
#: sourcewarden's own command, which crashsieve prints and never runs.
CONFIRM = "sourcewarden.py --mode confirm"


class LeadsError(Exception):
    """The leads file is missing, unreadable, too large, or not the contract's shape."""


@dataclass(frozen=True)
class SourcewardenLead:
    """One open sourcewarden lead: its ID and its function, normalized."""

    id: str
    function: str


def _ends_in_operator(text: str) -> bool:
    """Whether `text` ends in the keyword `operator`, so what follows it is the operator."""
    return _OPERATOR_END.search(text.rstrip()) is not None


def _is_qualifier(word: str, head: str) -> bool:
    """Whether `word`, with `head` before it, is a qualifier rather than part of the name.

    A word qualifier must stand alone, so `make_const` keeps its `const`. A reference
    qualifier follows only a parameter list or another qualifier, so `operator&&` and
    `operator&` keep theirs; nothing right after `operator` is ever a qualifier.
    """
    if _ends_in_operator(head):
        return False
    if word[0].isalpha():
        return head == "" or head[-1] in " )&"
    return head.rstrip().endswith((")", *_WORD_QUALIFIERS))


def _drop_qualifiers(text: str) -> str:
    """`text` without the trailing qualifiers a member function's name may end in."""
    while True:
        stripped = text.rstrip()
        for word in _QUALIFIERS:
            head = stripped[: -len(word)]
            if stripped.endswith(word) and _is_qualifier(word, head):
                text = head
                break
        else:
            return stripped


def _drop_parameters(text: str) -> str:
    """`text` without its trailing, balanced parameter list; unchanged when it has none."""
    if not text.endswith(")"):
        return text
    depth = 0
    for index in range(len(text) - 1, -1, -1):
        depth += {")": 1, "(": -1}.get(text[index], 0)
        if depth == 0:
            head = text[:index].rstrip()
            # `operator()` names the call operator: its `()` is the name, not parameters.
            return text if _ends_in_operator(head) else head
    return text


def normalize_function(name: str) -> str:
    """`name` with its ABI tags, trailing qualifiers and parameter list dropped.

    `lean::buffer::back() const &` and `back[abi:cxx11]()` become `lean::buffer::back` and
    `back`; a bare C name is unchanged. An operator keeps its own token, so
    `S::operator()(int) const` and `X::operator&&` become `S::operator()` and
    `X::operator&&`. The result is empty when nothing is left.
    """
    text = _ABI_TAG.sub("", name).strip()
    return _drop_parameters(_drop_qualifiers(text))


def _lead(raw: object) -> SourcewardenLead | None:
    """One lead from the file, or None when its id, function or state is malformed."""
    if not isinstance(raw, dict):
        return None
    lead_id, function = raw.get("id"), raw.get("function")
    if not isinstance(lead_id, str) or not _LEAD_ID.fullmatch(lead_id):
        return None
    # isprintable refuses control characters, line breaks and lone surrogates alike.
    if (
        not isinstance(function, str)
        or len(function) > MAX_FUNCTION_CHARS
        or not function.isprintable()
    ):
        return None
    if "state" in raw and raw["state"] not in _OPEN_STATES:
        return None
    normalized = normalize_function(function)
    return SourcewardenLead(lead_id, normalized) if normalized else None


def _document(data: bytes) -> dict[str, object]:
    """The file's top-level object.

    :raises LeadsError: not UTF-8 JSON, nested too deeply, or not an object.
    """
    try:
        document = json.loads(data)
    except (ValueError, RecursionError):
        # ValueError covers both a JSON error and bytes that are not UTF-8.
        raise LeadsError("not JSON") from None
    if not isinstance(document, dict):
        raise LeadsError("not a JSON object")
    return document


# fuzz-target
def parse_leads(data: bytes) -> tuple[SourcewardenLead, ...]:
    """Every well-formed open lead in a leads file's bytes, in the file's order.

    :raises LeadsError: not a JSON object, a `format` other than 2, a `kind` other than
        `sourcewarden.leads`, or a `leads` that is not a list.
    """
    document = _document(data)
    if type(document.get("format")) is not int or document["format"] != _FORMAT:
        raise LeadsError(f"`format` is not {_FORMAT}")
    if document.get("kind") != _KIND:
        raise LeadsError(f"`kind` is not {_KIND}")
    leads = document.get("leads")
    if not isinstance(leads, list):
        raise LeadsError("`leads` is not a list")
    parsed = (_lead(raw) for raw in leads)
    return tuple(lead for lead in parsed if lead is not None)


def load_leads(path: Path) -> tuple[SourcewardenLead, ...]:
    """The open leads in the file at `path`.

    :raises LeadsError: the file is missing, a link or not a regular file, over
        `MAX_LEADS_BYTES`, unreadable, or refused by `parse_leads`; the message names it.
    """
    name = f"the sourcewarden leads file {path}"
    try:
        data = read_capped(path, MAX_LEADS_BYTES).data
    except FileNotFoundError:
        raise LeadsError(f"{name} is missing") from None
    except OverCap:
        raise LeadsError(f"{name} is larger than {MAX_LEADS_BYTES} bytes") from None
    except OSError as exc:
        raise LeadsError(f"{name} cannot be read: {exc}") from None
    try:
        return parse_leads(data)
    except LeadsError as exc:
        raise LeadsError(f"{name} cannot be used: {exc}") from None


def _top_symbols(rows: Sequence[Row]) -> list[str]:
    """Each report's top frame symbols, normalized, shallowest depth first, unknown left out."""
    symbols = [
        normalize_function(row.symbols[depth])
        for depth in range(TOP_FRAMES)
        for row in rows
        if depth < len(row.symbols)
    ]
    return [symbol for symbol in symbols if symbol]


def matching_leads(
    rows: Sequence[Row], leads: Sequence[SourcewardenLead]
) -> tuple[SourcewardenLead, ...]:
    """The leads one signature's `rows` may match, the topmost frame's first, each once.

    Leads matching the same frame keep the file's order (sourcewarden lists believed leads
    first).
    """
    found: list[SourcewardenLead] = []
    for symbol in _top_symbols(rows):
        found.extend(
            lead for lead in leads if lead.function == symbol and lead not in found
        )
    return tuple(found)


def annotate(
    findings: Sequence[Finding],
    groups: Mapping[str, Sequence[Row]],
    leads: Sequence[SourcewardenLead],
) -> tuple[Finding, ...]:
    """`findings`, each new signature that may match a lead naming the best one's function.

    Only new-signature findings are compared; bursts and crashsieve's own open leads are
    left as they are, and with no leads nothing changes.
    """
    marked: list[Finding] = []
    for finding in findings:
        matches: tuple[SourcewardenLead, ...] = ()
        if leads and finding.kind == NEW:
            matches = matching_leads(groups.get(finding.key, ()), leads)
        if matches:
            finding = replace(finding, sourcewarden_lead=matches[0].function)
        marked.append(finding)
    return tuple(marked)


def confirm_lines(
    signature: str, rows: Sequence[Row], leads: Sequence[SourcewardenLead]
) -> list[str]:
    """One line per lead `signature` may match, with the command that would confirm it."""
    return [
        f"MAY MATCH  sourcewarden lead {lead.id} in {lead.function}; if it is the same "
        f"bug, run: {CONFIRM} --lead {lead.id} --crash-id {signature}"
        for lead in matching_leads(rows, leads)
    ]


def detail_notes(
    path: Path | None, signature: str, rows: Sequence[Row]
) -> tuple[list[str], str]:
    """The sweep detail's confirm lines, and why the leads file was not read, if it was not.

    No file named gives neither; a refused file gives no lines and its reason.
    """
    if path is None:
        return [], ""
    try:
        leads = load_leads(path)
    except LeadsError as exc:
        return [], str(exc)
    return confirm_lines(signature, rows, leads), ""

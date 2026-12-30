r"""Apply the keep-list to a crash report and rewrite home and temp paths.

Every top-level key off the keep-list becomes :data:`ips_report.REDACTED`; keys on neither
list are reported back so the list grows only by decision. Inside a kept value, each object
keeps only the keys :mod:`ips_nested` lists for its path, and any other key is redacted and
reported the same way. An unknown key whose name is not a plain identifier, or would
itself fail the leftover check, is renamed ``<unknown-key-N>``, so neither the output nor the
report on stderr carries it.

Then every string in what is left, header included and at any depth, has its home folder
(``/Users/<name>`` or ``/home/<name>`` in any case, with any run of slashes, plain or escaped
as JSON writes them (``\/``), and past any ``.`` or ``<any>/..`` component, or
``~<name>``) rewritten to ``<home>`` and its per-user temp folder
(``/var/folders/<a>/<b>/<c>``, with or without ``/private``) to ``<temp-dir>``. The folders
between a home and the end of its path name the person's work (a client, a project), so
they become ``*``, the mask macOS writes itself; the program's name is kept: the last
component, or everything from the first bundle (``Foo.app``) on. A path macOS already
masked is kept as it is.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field

import ips_nested
import ips_report
from ips_report import REDACTED, IpsError, Removed, Report

#: One path separator: a slash, or a slash escaped as JSON text writes it (``\/``), with
#: any number of backslashes before it, so text quoted more than once hides nothing.
_SEP = r"\\*/"
#: A run of separators, ``//`` and ``\/\/`` alike.
_RUN = rf"(?:{_SEP})+"
#: One path component: up to the next separator, spaces included, but never past a double
#: quote or a control character, which end a path inside a message. A backslash belongs
#: to the component unless it escapes the slash after it.
_COMPONENT = r"(?:[^/\\\"\x00-\x1f\x7f]|\\+(?![\\/]))+"
#: A per-user temp folder's component, which also ends at whitespace.
_TEMP_COMPONENT = r"(?:[^/\\\s\"]|\\+(?![\\/]))+"
#: The start of a path's leading run of separators. A match may begin only where a run
#: begins, so a long run is scanned once, not once from each of its characters (quadratic).
_RUN_START = r"(?<![/\\])"
#: One ``~<name>``: a letter or underscore, then any name characters.
_TILDE_NAME = r"~[A-Za-z_][\w.-]*"
#: A home folder, any account's, in any case and with any run of separators:
#: ``/Users/<name>`` (except the all-users ``Shared`` folder beside the homes),
#: ``/home/<name>``, or ``~<name>`` ending at any character a name cannot hold (but not a
#: C++ destructor, ``::~Name(`` or ``~Name(``). Components leading back to the homes folder
#: before the name, ``.`` and ``<any>/..`` (``Shared/..`` included), are part of the match,
#: so the name after them is the one rewritten. A chain of ``~<name>`` written back to back
#: is one match, so one pass rewrites all of it (:func:`rewrite_paths`).
HOME_PATH = re.compile(
    rf"{_RUN_START}{_RUN}(?:Users|home)"
    rf"(?:{_RUN}\.(?={_SEP})|{_RUN}{_COMPONENT}{_RUN}\.\.(?={_SEP}))*"
    rf"{_RUN}(?!Shared(?!{_COMPONENT})){_COMPONENT}"
    rf"|(?<![\w:~]){_TILDE_NAME}(?:{_TILDE_NAME})*(?![\w.(-])",
    re.IGNORECASE,
)
#: The components after a home's name, up to where the path ends.
_REST = re.compile(rf"(?:{_RUN}{_COMPONENT})*")
#: One separator run and the component after it, in those components.
_REST_PART = re.compile(rf"(?P<sep>{_RUN})(?P<name>{_COMPONENT})")
#: A per-user temp or cache folder: up to the three components macOS derives per account.
TEMP_PATH = re.compile(
    rf"{_RUN_START}(?:{_RUN}private)?{_RUN}var{_RUN}folders(?:{_RUN}{_TEMP_COMPONENT}){{1,3}}",
    re.IGNORECASE,
)
#: What stands for the folders dropped between a home and the end of its path: the mask
#: macOS writes itself for folders it leaves out, so a reader knows it at sight.
FOLDERS_MASK = "*"
#: A folder ending so names a bundle: the path is kept from the first one on, since a
#: bundle's insides are the program's own layout, and its name is the program's.
BUNDLE_SUFFIXES = (".app", ".appex", ".bundle", ".framework", ".plugin", ".xpc")
HOME_TOKEN = "<home>"
#: The most rewrite passes over one string, the last only confirming nothing changed. One
#: pass rewrites every path the patterns know; a second can find one a rewrite joined
#: together. A string still changing after that is refused, never rewritten a pass per
#: path (which took seconds on a few thousand ``~<name>``).
MAX_REWRITE_PASSES = 3
TEMP_TOKEN = "<temp-dir>"
#: Strings the scrub itself writes, which are never searched for as removed values.
_OWN_TOKENS = frozenset({REDACTED, HOME_TOKEN, TEMP_TOKEN})
#: The redacted keys naming another process, compared with process-naming fields.
PROCESS_KEYS = frozenset({"parentProc", "responsibleProc"})
#: The redacted key naming the launching app, often by a loaded image's bundle identifier.
_COALITION_KEY = "coalitionName"
_PLACEHOLDER = "<unknown-key-{}>"
#: A placeholder the scrub wrote, kept as it is when a scrubbed report is scrubbed again.
PLACEHOLDER_KEY = re.compile(r"<unknown-key-[0-9]+>")
#: An unknown key's name ships only when it is a plain identifier: punctuation or spaces in
#: a name can carry a path, a host or a sentence that the shape tests do not recognize.
PLAIN_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
#: The two parts' names: a location equal to one is a top-level object.
_PARTS = frozenset({ips_report.HEADER, ips_report.BODY})
#: An object being scrubbed and the copy being built from it.
_Objects = tuple[dict[str, object], dict[str, object]]

#: Whether an unknown key's name may be written as it is (it passes the leftover check).
KeyOk = Callable[[str], bool]


@dataclass(frozen=True)
class Scrubbed:
    """A scrubbed report, the unknown keys it redacted, and the values it removed."""

    report: Report
    unknown: tuple[str, ...]
    removed: Removed


# fuzz-target
def rewrite_paths(text: str) -> str:
    """Rewrite every home and per-user temp path in *text* to its placeholder.

    Repeated until nothing changes, at most :data:`MAX_REWRITE_PASSES` times: a rewrite
    could join the text around it into a new match. Raises IpsError when the text is still
    changing after the last pass, so a hostile string is refused rather than rewritten a
    pass per path.
    """
    for _ in range(MAX_REWRITE_PASSES):
        rewritten = _rewrite_homes(TEMP_PATH.sub(TEMP_TOKEN, text))
        if rewritten == text:
            return text
        text = rewritten
    raise IpsError(
        f"not scrubbable: a string's path rewrite did not settle in {MAX_REWRITE_PASSES} passes"
    )


def _rewrite_homes(text: str) -> str:
    """One pass of the home rewrite over *text*: each home, then the rest of its path.

    A home's rest never runs into the next home, so each home is rewritten on its own,
    and a second home following a folder under the first (``<home>/a<home>``) is never
    kept as the last component of the one before it.
    """
    homes = list(HOME_PATH.finditer(text))
    pieces: list[str] = []
    done = 0
    for index, home in enumerate(homes):
        limit = homes[index + 1].start() if index + 1 < len(homes) else len(text)
        # The first match from the home's end: the pattern matches the empty string, so
        # there always is one, and it never runs into the next home.
        rest = next(_REST.finditer(text, home.end(), limit))
        pieces += (text[done : home.start()], _home_tokens(home.group()))
        pieces.append(_reduced_rest(rest.group()))
        done = rest.end()
    pieces.append(text[done:])
    return "".join(pieces)


def _home_tokens(home: str) -> str:
    """The placeholder for one home: one per ``~<name>`` in a chain of them."""
    return HOME_TOKEN * home.count("~") if home.startswith("~") else HOME_TOKEN


def _reduced_rest(rest: str) -> str:
    """The components after a home, with the folders that name the person's work dropped.

    Kept whole when it is one component, when macOS already masked it (its first
    component is ``*``), or when its first component is a bundle. Otherwise the folders
    before the first bundle, or before the last component when there is none, become
    :data:`FOLDERS_MASK`, and the separator the path used is kept.
    """
    parts = list(_REST_PART.finditer(rest))
    if len(parts) < 2 or parts[0]["name"] == FOLDERS_MASK:
        return rest
    bundles = (
        i
        for i, part in enumerate(parts)
        if part["name"].lower().endswith(BUNDLE_SUFFIXES)
    )
    keep_from = next(bundles, len(parts) - 1)
    if keep_from == 0:
        return rest
    return parts[0]["sep"] + FOLDERS_MASK + rest[parts[keep_from].start() :]


def _leaves(value: object) -> Iterator[object]:
    """Every scalar value (not key) under the JSON *value*."""
    if isinstance(value, dict):
        for child in value.values():
            yield from _leaves(child)
    elif isinstance(value, list):
        for child in value:
            yield from _leaves(child)
    else:
        yield value


@dataclass
class _Scrubber:
    """One scrub's state: the unknown keys met and every (source key, value) removed."""

    key_ok: KeyOk
    unknown: dict[str, None] = field(default_factory=dict)
    removed: list[tuple[str, object]] = field(default_factory=list)
    placeholders: int = 0

    def _shown(self, key: str, taken: dict[str, object]) -> str:
        """*key*, or a fresh placeholder unless it is a plain identifier passing the check."""
        if PLACEHOLDER_KEY.fullmatch(key) or (
            PLAIN_KEY.fullmatch(key) and self.key_ok(key)
        ):
            return key
        while True:
            self.placeholders += 1
            name = _PLACEHOLDER.format(self.placeholders)
            if name not in taken:
                return name

    def redact(
        self, key: str, value: object, where: str, ctx: _Objects, report: bool
    ) -> None:
        """Redact *key* of the object at *where*; *ctx* is (input object, output object).

        A top-level key is recorded under its own name, which the removed-value exemptions
        key on; a nested one under its whole location, which none of them match. A key
        already holding the marker is not reported again, so a re-scrub prints nothing.
        """
        source, out = ctx
        shown = self._shown(key, {**source, **out}) if report else key
        if report and value != REDACTED:
            self.unknown[ips_report.shape_path(f"{where}.{shown}")] = None
        self.removed.append((key if where in _PARTS else f"{where}.{key}", value))
        out[shown] = REDACTED

    def kept(self, value: object, where: str) -> object:
        """A copy of a kept *value*: nested keep-lists applied, paths rewritten."""
        if isinstance(value, dict):
            known = ips_nested.known_keys(ips_report.shape_path(where))
            out: dict[str, object] = {}
            for key, child in value.items():
                if key in known:
                    out[key] = self.kept(child, f"{where}.{key}")
                else:
                    self.redact(key, child, where, (value, out), report=True)
            return out
        if isinstance(value, list):
            return [self.kept(child, f"{where}[{i}]") for i, child in enumerate(value)]
        if isinstance(value, str):
            return rewrite_paths(value)
        return value

    def part(
        self,
        part: dict[str, object],
        keep: frozenset[str],
        known: frozenset[str],
        name: str,
    ) -> dict[str, object]:
        """One part with the top-level keep-list applied."""
        out: dict[str, object] = {}
        for key, value in part.items():
            if key in keep:
                out[key] = self.kept(value, f"{name}.{key}")
            else:
                self.redact(key, value, name, (part, out), report=key not in known)
        return out


def _own_names(report: Report) -> set[str]:
    """The names the report gives the crashed process itself, which it states anyway.

    A redacted field can repeat one of them (an XPC service's coalition is named by its own
    bundle identifier), and a copy of the process's own name is not a leak, so the scrub's
    search for removed values skips these.
    """
    bundle = report.body.get("bundleInfo")
    candidates = (
        report.head.get("name"),
        report.head.get("app_name"),
        report.head.get("bundleID"),
        report.body.get("procName"),
        report.body.get("codeSigningID"),
        bundle.get("CFBundleIdentifier") if isinstance(bundle, dict) else None,
    )
    return {name for name in candidates if isinstance(name, str)}


def _image_bundle_ids(report: Report) -> set[str]:
    """Every loaded image's bundle identifier, which the report lists anyway."""
    images = report.body.get("usedImages")
    return {
        image["CFBundleIdentifier"]
        for image in (images if isinstance(images, list) else [])
        if isinstance(image, dict) and isinstance(image.get("CFBundleIdentifier"), str)
    }


def _removed(report: Report, pairs: list[tuple[str, object]]) -> Removed:
    """What the leftover check searches for, less what the report states anyway."""
    own = _own_names(report) | _OWN_TOKENS
    images = _image_bundle_ids(report)
    pid = report.body.get("pid")
    strings = [
        leaf
        for key, value in pairs
        for leaf in _leaves(value)
        if isinstance(leaf, str)
        and leaf not in own
        and not (key == _COALITION_KEY and leaf in images)
    ]
    # Only a removed value that is itself an integer (a user id, a pid, a time): the
    # integers inside a removed structure (a ring buffer's counters) are bulk data, and
    # searching for each refused reports whose version strings shared their digits.
    numbers = [
        value
        for _, value in pairs
        if isinstance(value, int) and not isinstance(value, bool) and value != pid
    ]
    processes = [
        value
        for key, value in pairs
        if key in PROCESS_KEYS and isinstance(value, str) and value not in own
    ]
    return Removed(
        tuple(dict.fromkeys(strings)),
        tuple(dict.fromkeys(numbers)),
        tuple(dict.fromkeys(processes)),
    )


def scrub(report: Report, key_ok: KeyOk = lambda _key: True) -> Scrubbed:
    """Apply the keep-lists and the path rewrite to *report*, leaving the input untouched.

    *key_ok* decides whether an unknown key's name may be written as it is; the CLI passes
    the leftover check's own test, so a name that would fail it becomes a placeholder.
    """
    scrubber = _Scrubber(key_ok)
    head = scrubber.part(
        report.head, ips_report.HEADER_KEEP, ips_report.HEADER_REDACT, ips_report.HEADER
    )
    body = scrubber.part(
        report.body, ips_report.BODY_KEEP, ips_report.BODY_REDACT, ips_report.BODY
    )
    return Scrubbed(
        Report(head, body),
        tuple(scrubber.unknown),
        _removed(report, scrubber.removed),
    )

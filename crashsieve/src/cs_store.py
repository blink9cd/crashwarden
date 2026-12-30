"""The known-signature store: one TOML file of triaged findings and the signatures they cover.

It is committed, so its reader is strict and its writer deterministic: entries keep their
order, every value is validated, a slug and a signature each appear once, and a home-folder
path anywhere is refused so the file cannot leak one.
"""

from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, replace
from pathlib import Path

import cs_libs

cs_libs.install(Path(__file__).resolve())

import atomic_write  # noqa: E402 - found only once cs_libs.install above has run

#: Far above any known-signature store; a larger file is refused before decoding.
MAX_STORE_BYTES = 4 * 1024 * 1024

VERDICTS = (
    "candidate",
    "filed",
    "ours",
    "not-worth-reporting",
    "fixed-upstream",
    "open-lead",
)
_KEYS = ("slug", "label", "verdict", "first_seen", "summary", "link", "signatures")
_SLUG = re.compile(r"[a-z0-9][a-z0-9-]*\Z")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}\Z")
#: A signature as the store and the page accept it: twelve lowercase hex digits.
SIGNATURE = re.compile(r"[0-9a-f]{12}\Z")
# A home-folder path in any spelling a committed file could leak: any case (macOS folders
# are case-insensitive), `/` or `\` separators, an optional drive letter, and the root
# account's homes. It counts unless a letter, digit, `.`, `~` or `-` comes right before it:
# those continue a word, a host name or a relative path (a web address's path, or a
# folder's subfolder named like a home root), while anything else (markup, a pipe, `_`, a
# scheme's `:`, a file URL's third `/`) can start a path. A web address is still kept:
# after `https:` comes `//`, and its path segments follow a host name's last character.
_HOME_PATH = re.compile(
    r"(?<![A-Za-z0-9.~-])"
    r"(?:[a-z]:)?[\\/]"
    r"(?:(?:users|home)[\\/][^\\/\s]+|(?:var[\\/])?root[\\/])",
    re.IGNORECASE,
)


def holds_home_path(text: str) -> bool:
    """Whether `text` holds a home-folder path, the store's own test, for sibling readers."""
    return _HOME_PATH.search(text) is not None


_SURROGATE = re.compile("[\ud800-\udfff]")
# TOML's short escapes; every other character TOML basic strings forbid gets \uXXXX.
_SHORT_ESCAPES = {
    '"': '\\"',
    "\\": "\\\\",
    "\b": "\\b",
    "\t": "\\t",
    "\n": "\\n",
    "\f": "\\f",
    "\r": "\\r",
}
# The highest code point a four-digit \u escape can name; above it, \UXXXXXXXX.
_BMP_MAX = 0xFFFF
_DELETE = 0x7F
_FIRST_PRINTABLE = 0x20


def is_slug(text: str) -> bool:
    """True when `text` is a valid entry slug: lowercase letters, digits and hyphens.

    The slug also names a folder (capture's evidence folder), so the rule admits no
    separator, no `..` and nothing absolute.
    """
    return _SLUG.match(text) is not None


class StoreError(Exception):
    """The store is not valid, or a change to it is refused; the message says why."""


@dataclass(frozen=True)
class Entry:
    """One triaged finding: how the ledger names it, its verdict, and its signatures."""

    slug: str
    label: str
    verdict: str
    first_seen: str
    summary: str
    link: str
    signatures: tuple[str, ...]


@dataclass(frozen=True)
class Store:
    """Every finding, in file order."""

    entries: tuple[Entry, ...]

    def lookup(self, signature: str) -> Entry | None:
        """Return the entry covering `signature`, or None when it is new."""
        for entry in self.entries:
            if signature in entry.signatures:
                return entry
        return None


def _string(raw: dict[str, object], key: str, *, allow_empty: bool) -> str:
    """Return the string at `key`, refusing a wrong type, an empty value or a home path."""
    value = raw.get(key, "" if allow_empty else None)
    if not isinstance(value, str) or (not value and not allow_empty):
        kind = "string" if allow_empty else "non-empty string"
        raise StoreError(f"`{key}` must be a {kind}")
    if holds_home_path(value):
        raise StoreError(f"`{key}` holds a home-folder path")
    # A lone surrogate is a str but not Unicode text: TOML cannot hold it, and encoding
    # the rendered store to UTF-8 would crash on it.
    if _SURROGATE.search(value):
        raise StoreError(f"`{key}` holds a lone surrogate code point")
    return value


def _signatures(raw: dict[str, object], slug: str) -> tuple[str, ...]:
    """Return the entry's signatures, each a 12-character lowercase hex ID."""
    signatures = raw.get("signatures", [])
    if not isinstance(signatures, list) or not all(
        isinstance(s, str) and SIGNATURE.match(s) for s in signatures
    ):
        raise StoreError(f"{slug}: signatures must be a list of 12-character hex IDs")
    return tuple(signatures)


def _entry(raw: object) -> Entry:
    """Validate one [[entry]] table into an Entry."""
    if not isinstance(raw, dict):
        raise StoreError("each [[entry]] must be a table")
    unknown = sorted(set(raw) - set(_KEYS))
    if unknown:
        raise StoreError(f"unknown entry key(s): {', '.join(unknown)}")
    slug = _string(raw, "slug", allow_empty=False)
    if not is_slug(slug):
        raise StoreError(f"slug {slug!r} must be lowercase letters, digits and hyphens")
    verdict = _string(raw, "verdict", allow_empty=False)
    if verdict not in VERDICTS:
        raise StoreError(f"verdict {verdict!r} is not one of {', '.join(VERDICTS)}")
    first_seen = _string(raw, "first_seen", allow_empty=False)
    if not _DATE.match(first_seen):
        raise StoreError(f"first_seen {first_seen!r} must be YYYY-MM-DD")
    return Entry(
        slug,
        _string(raw, "label", allow_empty=False),
        verdict,
        first_seen,
        _string(raw, "summary", allow_empty=False),
        _string(raw, "link", allow_empty=True),
        _signatures(raw, slug),
    )


def _check_unique(entries: tuple[Entry, ...]) -> None:
    """Refuse a slug, or a signature, that appears in more than one entry."""
    slugs: set[str] = set()
    signatures: set[str] = set()
    for entry in entries:
        if entry.slug in slugs:
            raise StoreError(f"slug {entry.slug!r} appears twice")
        slugs.add(entry.slug)
        for signature in entry.signatures:
            if signature in signatures:
                raise StoreError(f"signature {signature} is in two entries")
            signatures.add(signature)


# fuzz-target
def parse_store(text: str) -> Store:
    """Parse and validate store text.

    :raises StoreError: not TOML, or any entry or key invalid, or a slug or signature repeated.
    """
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise StoreError(f"not valid TOML: {exc}") from exc
    except RecursionError:
        # tomllib parses nested arrays and tables recursively, so deep enough nesting
        # exhausts the stack before it can report a decode error.
        raise StoreError("not valid TOML: nested too deeply") from None
    unknown = sorted(set(data) - {"entry"})
    if unknown:
        raise StoreError(f"unknown top-level key(s): {', '.join(unknown)}")
    raw = data.get("entry", [])
    if not isinstance(raw, list):
        raise StoreError("`entry` must be an array of tables ([[entry]])")
    entries = tuple(_entry(item) for item in raw)
    _check_unique(entries)
    return Store(entries)


def _escape_char(char: str) -> str:
    r"""Return `char` as a TOML basic string holds it, escaped where TOML requires or we choose.

    TOML basic strings forbid every control character but tab, and U+007F. Characters past
    the Basic Multilingual Plane are escaped as \UXXXXXXXX so the file stays plain ASCII
    there too: json.dumps would write a surrogate pair, which TOML refuses.
    """
    if char in _SHORT_ESCAPES:
        return _SHORT_ESCAPES[char]
    code = ord(char)
    if code < _FIRST_PRINTABLE or code == _DELETE:
        return f"\\u{code:04X}"
    if code > _BMP_MAX:
        return f"\\U{code:08X}"
    return char


def _toml_string(value: str) -> str:
    """Return `value` as a TOML basic string, quotes included, valid for any input."""
    return '"' + "".join(_escape_char(char) for char in value) + '"'


def render_store(store: Store) -> str:
    """Render the store as TOML, one [[entry]] per finding, in order."""
    lines = [
        "# crashsieve's known-signature store: written by crashsieve --mode record.",
        "",
    ]
    for entry in store.entries:
        lines.append("[[entry]]")
        for key in _KEYS[:-1]:
            lines.append(f"{key} = {_toml_string(getattr(entry, key))}")
        quoted = ", ".join(_toml_string(signature) for signature in entry.signatures)
        lines.append(f"signatures = [{quoted}]")
        lines.append("")
    return "\n".join(lines)


def load_store(path: Path) -> Store:
    """Read the store at `path`; a missing file is an empty store.

    :raises StoreError: the file cannot be read or decoded, or its text is invalid.
    """
    try:
        text = atomic_write.read_bytes_nofollow(
            path, max_bytes=MAX_STORE_BYTES
        ).data.decode("utf-8")
    except FileNotFoundError:
        return Store(())
    except (OSError, UnicodeDecodeError) as exc:
        raise StoreError(f"cannot read {path}: {exc}") from exc
    return parse_store(text)


def _with_new(store: Store, new: Entry) -> list[Entry]:
    """The store's entries with `new` at the end, refusing a slug it already holds."""
    if any(entry.slug == new.slug for entry in store.entries):
        raise StoreError(f"an entry named {new.slug!r} already exists")
    return [*store.entries, new]


def add(store: Store, new: Entry) -> Store:
    """Return the store with `new` added as it is, its signatures none or its own.

    Rendered and parsed back as `record` does, so what it returns is what the file can hold.

    :raises StoreError: the slug exists, or the file could not hold the result.
    """
    return parse_store(render_store(Store(tuple(_with_new(store, new)))))


def record(
    store: Store, *, signature: str, slug: str, new: Entry | None = None
) -> Store:
    """Return the store with `signature` attached to the entry `slug`, adding `new` first if given.

    The result is rendered and parsed back, so every rule the store file holds (slug,
    verdict, date and signature shapes, no home-folder path) also holds for what this returns.

    :raises StoreError: no such entry, a new entry whose slug exists or differs from `slug`,
        the signature already covered by another entry, or a result the file could not hold.
    """
    entries = list(store.entries)
    if new is not None:
        if new.slug != slug:
            raise StoreError(f"the new entry {new.slug!r} is not the entry {slug!r}")
        entries = _with_new(store, new)
    owner = store.lookup(signature)
    if owner is not None and owner.slug != slug:
        raise StoreError(f"signature {signature} is already in {owner.slug!r}")
    for index, entry in enumerate(entries):
        if entry.slug == slug:
            if signature not in entry.signatures:
                entries[index] = replace(
                    entry, signatures=(*entry.signatures, signature)
                )
            return parse_store(render_store(Store(tuple(entries))))
    raise StoreError(f"no entry named {slug!r}")

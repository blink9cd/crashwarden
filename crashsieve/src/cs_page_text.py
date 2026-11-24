"""The one display step every untrusted value on the sweep page passes.

Report fields, store values and sibling status lines are attacker-influenced: any app that
crashes chooses its own process name and exception strings. ``shown`` spells out every code
point that could hide or reorder text, or that strict UTF-8 cannot encode; ``text`` then caps,
escapes and isolates it in ``<bdi>``. Render functions return ``Markup``, so a plain ``str``
reaches the page only through ``text`` or ``plain``, and mypy rejects any other join.

``cs_libs.install`` must run before this module is imported (it reaches ``stdio_utf8``).
"""

from __future__ import annotations

import html
import re
import unicodedata
from collections.abc import Iterable, Mapping
from typing import Final, NewType

import stdio_utf8

#: Page markup: built only by this module's functions, never from a raw ``str``.
Markup = NewType("Markup", str)

#: The display caps, in characters after the display step: a field, a frame, a status line.
FIELD_CAP: Final = 256
FRAME_CAP: Final = 512
STATUS_CAP: Final = 255
#: The visible mark a clipped value ends in.
TRUNCATED: Final = "\u2026"

#: Controls, format characters (bidi marks, zero-width), surrogates, private use, the line
#: and paragraph separators, and unassigned code points: each can hide, reorder or break
#: displayed text, and an unassigned one renders as whatever a later font decides.
_HIDDEN: Final = frozenset({"Cc", "Cf", "Cs", "Co", "Zl", "Zp", "Cn"})
#: Space separators: every one but the ASCII space is spelled, since NBSP, the ideographic
#: space and the rest look like a space while matching none.
_SPACES: Final = "Zs"
_SPACE: Final = " "
#: Default-ignorable and blank code points in visible categories, so the category checks
#: above miss them: each draws nothing, or nothing a reader can tell from a space.
_BLANKS: Final = frozenset(
    (
        0x034F,  # combining grapheme joiner
        0x115F,  # Hangul choseong filler
        0x1160,  # Hangul jungseong filler
        0x17B4,  # Khmer vowel inherent aq
        0x17B5,  # Khmer vowel inherent aa
        *range(
            0x180B, 0x1810
        ),  # Mongolian free variation selectors and vowel separator
        0x2800,  # braille pattern blank
        0x3164,  # Hangul filler
        *range(0xFE00, 0xFE10),  # variation selectors 1 to 16
        0xFFA0,  # halfwidth Hangul filler
        *range(0xE0100, 0xE01F0),  # variation selectors 17 to 256
    )
)
#: Combining marks, nonspacing and enclosing. A few in a row are ordinary writing; a flood
#: stacks into a tower that overdraws the rows above and below.
_MARKS: Final = frozenset({"Mn", "Me"})
#: The most combining marks in a row left as they are; each later one in the run is spelled.
MARK_RUN: Final = 3
#: A safe tag, class or attribute name: nothing that can end a name or open a value.
_NAME: Final = re.compile(r"[a-z][a-z0-9-]*")
#: The first code point past the Basic Multilingual Plane: from here a ``\U`` escape.
_BMP_END: Final = 0x10000


def _spell(char: str) -> str:
    """One hidden character as visible escape text."""
    code = ord(char)
    return f"\\u{code:04x}" if code < _BMP_END else f"\\U{code:08x}"


def _hidden(char: str, category: str) -> bool:
    """True when *char*, of *category*, is spelled wherever it stands."""
    if category in _HIDDEN or ord(char) in _BLANKS:
        return True
    return category == _SPACES and char != _SPACE


# fuzz-target
def shown(value: str) -> str:
    """*value* with every hidden or unencodable code point spelled out; a fixed point.

    Each code point's fate depends only on what precedes it, so ``shown`` of a prefix is a
    prefix of ``shown`` of the whole; ``text`` relies on that to cut before this step.
    """
    # spell_unsafe takes the terminal-active controls and marks, printable the lone
    # surrogates; the pass below catches the rest (zero-width, BOM, private use, blanks).
    spelled = stdio_utf8.printable(stdio_utf8.spell_unsafe(value))
    out: list[str] = []
    run = 0
    for char in spelled:
        category = unicodedata.category(char)
        if _hidden(char, category):
            # Spelled as ASCII, it ends any run of marks, as it will when shown again.
            out.append(_spell(char))
            run = 0
        elif category in _MARKS:
            run += 1
            # Past the run's limit every mark is spelled, and the run keeps counting, so
            # a flood never gets a fresh three: shown again, the escape ends the run.
            out.append(_spell(char) if run > MARK_RUN else char)
        else:
            out.append(char)
            run = 0
    return "".join(out)


def clip(value: str, cap: int) -> str:
    """*value*, cut to *cap* characters with the truncation mark last when it was longer.

    A *cap* below one leaves no room for the mark, so it is refused with ``ValueError``.
    """
    if cap < 1:
        raise ValueError(f"a display cap must be at least 1, not {cap}")
    return value if len(value) <= cap else value[: cap - 1] + TRUNCATED


def _shown_head(value: str, cap: int) -> str:
    """``shown`` of *value*'s first ``cap + 1`` characters: all a clip to *cap* can need.

    Each character yields at least one shown character, and a prefix's shown form is a
    prefix of the whole's, so whatever a clip to *cap* keeps, or whether it cuts at all,
    is the same as for the whole, while a huge value costs no more than a capped one.
    """
    return shown(value[: cap + 1])


def shown_clipped(value: str, cap: int) -> str:
    """An untrusted *value* shown and clipped to *cap*: ``clip(shown(value), cap)``, cheaply."""
    return clip(_shown_head(value, cap), cap)


def shown_over(value: str, cap: int) -> bool:
    """Whether *value*'s shown form passes *cap*, so a clip to it would cut."""
    return len(_shown_head(value, cap)) > cap


def text(value: str, cap: int = FIELD_CAP) -> Markup:
    """An untrusted *value* as element text: shown, clipped, escaped, isolated."""
    return Markup(f"<bdi>{html.escape(shown_clipped(value, cap), quote=True)}</bdi>")


def plain(constant: str) -> Markup:
    """A trusted constant (a heading, a count) as escaped element text."""
    return Markup(html.escape(constant, quote=True))


def _checked(name: str) -> str:
    """*name* when it is a safe tag, class or attribute name; ``ValueError`` otherwise."""
    if not _NAME.fullmatch(name):
        raise ValueError(f"not a safe markup name: {name!r}")
    return name


def element(
    tag: str, body: Markup, *, cls: str = "", attrs: Mapping[str, str] | None = None
) -> Markup:
    """``<tag class=... attr=...>body</tag>``, every name checked, every value quoted.

    *cls* holds space-separated class names. *attrs* is for constants and counters only
    (ids, ``for``, ``rel``, an ``href`` that has passed the store link's scheme check),
    never for report text: untrusted values reach the page as element text, through
    ``text``. Each value is escaped and double-quoted all the same.
    """
    # Split first, so a blank cls names no class and renders no empty class="".
    classes = [_checked(c) for c in cls.split()]
    pairs = [("class", " ".join(classes))] if classes else []
    pairs += [(_checked(k), v) for k, v in (attrs or {}).items()]
    rendered = "".join(f' {k}="{html.escape(v, quote=True)}"' for k, v in pairs)
    name = _checked(tag)
    return Markup(f"<{name}{rendered}>{body}</{name}>")


def join(parts: Iterable[Markup], sep: Markup = Markup("")) -> Markup:
    """*parts* joined by *sep*, itself ``Markup`` so an untrusted separator cannot type-check."""
    return Markup(sep.join(parts))

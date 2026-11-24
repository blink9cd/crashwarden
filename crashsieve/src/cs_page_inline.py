"""A store value's inline Markdown spans as page markup: `code` and **bold**, nothing else.

Store labels and summaries are written in Markdown, so shown through ``text`` alone they
read with their backticks and stars. ``inline`` takes the same display step as ``text``
(``shown``, then ``clip``), then turns each paired backtick span into ``<code>`` and each
paired ``**`` span outside code into ``<strong>``. Every piece is escaped on its own, and
the only tags it can emit are its own, so a value still cannot add markup. An unpaired mark
stays literal, which is also what a clip that cuts a span in half leaves.

``cs_libs.install`` must run before this module is imported (through ``cs_page_text``).
"""

from __future__ import annotations

import html
from typing import Final

from cs_page_text import FIELD_CAP, Markup, shown_clipped

_TICK: Final = "`"
_STARS: Final = "**"


def _paired(value: str, mark: str) -> list[str]:
    """*value* split on *mark*, an unpaired last mark kept in the text beside it.

    Odd-indexed pieces are the spans between paired marks.
    """
    pieces = value.split(mark)
    if len(pieces) % 2 == 0:
        # An odd count of marks: the last one has no partner, so it stays text.
        pieces[-2:] = [pieces[-2] + mark + pieces[-1]]
    return pieces


def _wrapped(tag: str, body: str) -> str:
    """*body* escaped inside *tag*, or nothing for an empty span."""
    return f"<{tag}>{html.escape(body, quote=True)}</{tag}>" if body else ""


def _prose(value: str) -> str:
    """Text outside code: its paired ``**`` spans strong, the rest escaped."""
    pieces = _paired(value, _STARS)
    return "".join(
        _wrapped("strong", piece) if index % 2 else html.escape(piece, quote=True)
        for index, piece in enumerate(pieces)
    )


# fuzz-target
def inline(value: str, cap: int = FIELD_CAP) -> Markup:
    """An untrusted store *value* as element text, its code and bold spans marked up.

    Shown and clipped exactly as ``text`` does, then isolated in ``<bdi>`` the same way.
    """
    head = shown_clipped(value, cap)
    pieces = _paired(head, _TICK)
    body = "".join(
        _wrapped("code", piece) if index % 2 else _prose(piece)
        for index, piece in enumerate(pieces)
    )
    return Markup(f"<bdi>{body}</bdi>")

"""The sweep page's Health list: one row per agent, opening to details when not healthy.

A healthy row is a dot, the agent's name, its verdict word and its status line clipped to
``STATUS_CAP``; so is a row switched off, whose word is Off and whose class is its own, so
a choice never reads as Healthy, and so is one too slow to answer, whose word is Waiting. Any other row is a disclosure: its summary is the dot, name and word, and it
opens to the whole status line (clipped only at ``FULL_STATUS_CAP``, a safety bound) and the
command that asks the agent again. The verdict is a word, so it never rests on the dot's
color alone.

``cs_libs.install`` must run before this module is imported.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

from cs_page_health import ATTENTION, HEALTHY, UNJUDGED, WAITING, Health
from cs_page_text import STATUS_CAP, Markup, element, join, plain, text

#: The most characters an opened row shows of its status line.
FULL_STATUS_CAP: Final = 2048
#: Each health code's visible, spoken word; any other code cannot be judged.
HEALTH_WORDS: Final = {
    HEALTHY: "Healthy",
    ATTENTION: "Needs a look",
    UNJUDGED: "Cannot judge",
}
#: The word and class suffix of an agent switched off: neither healthy nor a problem.
OFF_WORD: Final = "Off"
_OFF_CLASS: Final = "off"
#: The word and class suffix of an agent too slow to answer, which is no problem either.
WAITING_WORD: Final = "Waiting"
_WAITING_CLASS: Final = "wait"
_NL: Final = Markup("\n")


def _span(cls: str, body: Markup) -> Markup:
    """A classed span."""
    return element("span", body, cls=cls)


def status_command(script: str) -> str:
    """The command that asks the agent behind *script* for its status.

    It names ``python``, as every documented command does, not ``python3``: on macOS a bare
    ``python3`` may be the system's interpreter, older than the suite's floor.
    """
    return f"python {script} --mode status"


def _head(row: Health, word: str) -> Markup:
    """The dot, the agent's name and its verdict word."""
    return join(
        (
            _span("dot", Markup("")),
            _span("hname", plain(row.name)),
            Markup(" "),
            _span("state", plain(word)),
        )
    )


def _opened(row: Health, code: int) -> Markup:
    """A row that is not healthy: its summary, then its whole line and how to check it."""
    parts = [
        element("summary", _head(row, HEALTH_WORDS[code])),
        element("p", text(row.line, FULL_STATUS_CAP), cls="hline"),
    ]
    if row.script:
        command = status_command(row.script)
        parts.append(element("p", plain("Check it:"), cls="caption"))
        parts.append(element("pre", text(command), cls="cmd"))
    return element("details", join(parts, _NL))


def _closed(row: Health, word: str) -> Markup:
    """A row with nothing to look into: its head, then its line clipped to a status line."""
    line = _span("hline", text(row.line, STATUS_CAP))
    return join((_span("hhead", _head(row, word)), line))


def _row(row: Health) -> Markup:
    """One agent's sidebar row."""
    if row.off:
        return element("li", _closed(row, OFF_WORD), cls=f"h h{_OFF_CLASS}")
    if row.code == WAITING:
        return element("li", _closed(row, WAITING_WORD), cls=f"h h{_WAITING_CLASS}")
    code = row.code if row.code in HEALTH_WORDS else UNJUDGED
    if code == HEALTHY:
        body = _closed(row, HEALTH_WORDS[code])
    else:
        body = _opened(row, code)
    return element("li", body, cls=f"h h{code}")


def health(rows: Sequence[Health]) -> Markup:
    """The health heading and list."""
    items = join(_row(row) for row in rows)
    return join(
        (element("h2", plain("Health")), element("ul", items, cls="health")), _NL
    )

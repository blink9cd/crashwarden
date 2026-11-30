"""The guided record box an unrecorded signature shows: what recording does, and how.

The command holds only constants, a signature that has passed the store's own pattern, and
the store the page was built with, one option per line. Each placeholder is single-quoted,
so an unedited paste reaches argparse whole and is refused, never read by the shell as a
redirect. The store is single-quoted too, a quote inside it closed, escaped and reopened,
so any path reaches crashsieve as one argument: `record` needs a store, and with no config
naming one the command would otherwise be refused. A page built with no store, or a path
too long or holding a character the page would spell rather than show, gets the
`'<store>'` placeholder instead, since a pasted path must be the path itself. The verdicts it
explains come from the store's own list (``cs_store.VERDICTS``), in the order the page's
tabs list their groups.

``cs_libs.install`` must run before this module is imported.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import Final

from cs_page_health import SCRIPT_NAME
from cs_page_model import GROUPS, VERDICT_GROUP, WAITING
from cs_page_text import Markup, element, join, plain, shown
from cs_store import SIGNATURE, VERDICTS

#: Each verdict in plain words, for a reader who has not used the store before.
VERDICT_WORDS: Final[Mapping[str, str]] = MappingProxyType(
    {
        "open-lead": "investigating",
        "candidate": "worth reporting",
        "filed": "reported upstream",
        "fixed-upstream": "fixed upstream",
        "ours": "our own code or test",
        "not-worth-reporting": "not worth reporting",
    }
)
#: What joins the command's lines: a shell line continuation, then an indent.
_CONTINUED: Final = " \\\n  "
#: The longest store path the command names: a macOS path's own limit. Past it the
#: placeholder stands in, so one row's box cannot grow without bound.
STORE_CAP: Final = 1024
_STORE_PLACEHOLDER: Final = "'<store>'"
_QUOTE: Final = "'"
#: A single quote inside single quotes: close, an escaped quote, reopen.
_QUOTED_QUOTE: Final = "'\\''"
_PLACEHOLDERS: Final = (
    ("--entry", "<short-name>"),
    ("--verdict", "<verdict>"),
    ("--label", "<one line naming the crash>"),
    ("--summary", "<what you found>"),
)
_HOW: Final = (
    f" Run this in the folder holding {SCRIPT_NAME}, with each placeholder replaced:"
)
#: What recording does, per group: only Needs triage's rows alert, and every other
#: group (Lab and agent runs) just loses the row.
_EXPLAIN: Final = (
    "Recording files this signature under a verdict, so it leaves Needs triage "
    "and alerts stop for it." + _HOW
)
_EXPLAIN_LISTED: Final = (
    "Recording files this signature under a verdict, so it leaves this list." + _HOW
)


def store_argument(store: str) -> str:
    """*store* single-quoted for a POSIX shell, or the placeholder when unfit to show.

    Unfit is empty, longer than ``STORE_CAP``, or holding a character ``shown`` spells
    (a control, a bidi mark, a line break): the page would show it changed, so the pasted
    command would name another file.
    """
    if not store or len(store) > STORE_CAP or shown(store) != store:
        return _STORE_PLACEHOLDER
    return _QUOTE + store.replace(_QUOTE, _QUOTED_QUOTE) + _QUOTE


def record_command(signature: str, store: str = "") -> str | None:
    """The record command for *signature* against *store*, "" for the placeholder.

    None unless *signature* is twelve lowercase hex digits.
    """
    if not SIGNATURE.fullmatch(signature):
        return None
    lines = [
        f"python {SCRIPT_NAME} --mode record",
        f"--store {store_argument(store)}",
        f"--signature {signature}",
        *(f"{option} '{placeholder}'" for option, placeholder in _PLACEHOLDERS),
    ]
    return _CONTINUED.join(lines)


def verdicts_in_order() -> tuple[str, ...]:
    """The store's verdicts in the order the page's tabs list their groups."""
    rank = {key: index for index, (key, _) in enumerate(GROUPS)}
    return tuple(sorted(VERDICTS, key=lambda verdict: rank[VERDICT_GROUP[verdict]]))


def _verdict_key() -> Markup:
    """Each verdict, as typed, beside its plain words."""
    items = (
        element(
            "li",
            join((element("code", plain(v)), plain(" " + VERDICT_WORDS[v]))),
        )
        for v in verdicts_in_order()
    )
    return element("ul", join(items), cls="verdicts")


def record_box(signature: str, store: str = "", group: str = WAITING) -> list[Markup]:
    """The record box for an unrecorded *signature*; nothing when its name is not valid.

    *store* is the store the page was built with, "" for none; *group* is the key of the
    group whose row shows the box, which decides what recording is said to do.
    """
    command = record_command(signature, store)
    if command is None:
        return []
    body = join(
        (
            element("h4", plain("Not recorded yet")),
            element("p", plain(_EXPLAIN if group == WAITING else _EXPLAIN_LISTED)),
            element("pre", plain(command), cls="cmd"),
            element("p", plain("Verdicts:"), cls="caption"),
            _verdict_key(),
        ),
        Markup("\n"),
    )
    return [element("div", body, cls="record")]

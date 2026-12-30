"""The sweep page's rows: a signature, a store entry, a burst, an unreadable file, a dump.

Each row is a disclosure whose summary scans short: the size word, the process or entry
label, counts and tags, then the error line. It opens to the store entry's summary and
link, the next step for an unrecorded signature, one sample stack, and either every report
(behind a nested toggle) or the entry's signatures. Every untrusted value goes through
``text``; the only attribute carrying outside text is a short web link's ``href``,
percent-encoded first.

``cs_libs.install`` must run before this module is imported.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final
from urllib.parse import quote, urlsplit

from cs_access import ACCESSES, UNKNOWN
from cs_error import short_error
from cs_page_model import (
    BurstView,
    EntryView,
    ReportView,
    SignatureView,
    SimulatedView,
    WAITING,
)
from cs_page_inline import inline
from cs_page_record import record_box
from cs_page_text import (
    FIELD_CAP,
    FRAME_CAP,
    Markup,
    element,
    join,
    plain,
    shown_over,
    text,
)
from cs_party import is_first_party, party_label
from cs_presence import DELETED, RETIRED
from cs_row import COARSE_NOTE
from cs_store import Entry

#: The most signatures one burst row lists; the rest are counted, so one row's cost is
#: bounded however many signatures a burst spans.
BURST_SIGNATURES: Final = 20
_NL: Final = Markup("\n")
_SPACE: Final = Markup(" ")
_COMMA: Final = Markup(", ")
#: The muted lines' separator, a middle dot, and the arrow from a first time to a last.
DOT: Final = plain(f" {chr(0xB7)} ")
#: What stands where an entry's counts would, on an open lead with no report in the sweep:
#: one that holds no signature, and one whose signatures' reports are not kept.
NO_SIGNATURE: Final = "no crash signature"
NO_REPORT: Final = "no kept report"
_ARROW: Final = f" {chr(0x2192)} "
_WEB_SCHEMES: Final = ("http", "https")
#: The URL characters an href keeps as they are; everything else is percent-encoded.
_URL_SAFE: Final = "!#$%&'()*+,-./:;=?@[]~_"
#: Why a simulated dump is listed apart from the crashes.
SIMULATED_REASON: Final = "written on purpose, not a crash"


def plural(count: int, noun: str) -> str:
    """*count* and *noun*, the noun plural unless the count is one."""
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def _span(cls: str, body: Markup) -> Markup:
    """A classed span."""
    return element("span", body, cls=cls)


def is_web_link(link: str) -> bool:
    """True when *link* is an ``http`` or ``https`` URL as written, so safe to follow."""
    try:
        scheme = urlsplit(link).scheme
    except ValueError:
        return False
    # urlsplit drops leading blanks and controls; a browser may not, so the raw text
    # must itself open with the scheme.
    return scheme in _WEB_SCHEMES and link.lower().startswith(scheme + ":")


def web_href(link: str) -> str:
    """*link* with every space, control, quote and non-ASCII code point percent-encoded."""
    return quote(link, safe=_URL_SAFE, errors="surrogatepass")


def _link(link: str) -> Markup:
    """A store link: an anchor when it is a short web link, text otherwise.

    A link whose shown form passes ``FIELD_CAP`` would show clipped while its ``href`` led
    somewhere unseen, so it is shown as text only. The shown form is what counts, not the
    raw length: ``shown`` spells a no-break space as six characters, so a short link padded
    with them could push its real host past the clip.
    """
    if shown_over(link, FIELD_CAP) or not is_web_link(link):
        return text(link)
    attrs = {"href": web_href(link), "rel": "noreferrer noopener"}
    return element("a", text(link), attrs=attrs)


def _size(size: str) -> Markup:
    """The severity word, as a pill whose class follows it; the word, not the color, tells."""
    return _span(f"size size-{size.lower()}", plain(size))


def _party(party: str) -> Markup:
    """The 1st-party / 3rd-party label as a pill beside the severity."""
    cls = "party party-first" if is_first_party(party) else "party party-third"
    return _span(cls, plain(party_label(party)))


def _access(access: str) -> list[Markup]:
    """A known access as a pill beside the size, else nothing; the word, not the color."""
    if access == UNKNOWN or access not in ACCESSES:
        return []
    return [_span(f"access access-{access}", plain(access))]


def _error(view: SignatureView) -> list[Markup]:
    """The error line, `<exception> / <signal>: <detail>`; nothing when all are empty."""
    short = short_error(view.exception, view.signal)
    if not short and not view.detail:
        return []
    parts = [text(short)] if short else []
    if view.detail:
        parts.append(text(view.detail))
    return [_span("err", join(parts, plain(": ")))]


def _stack(view: SignatureView) -> list[Markup]:
    """The newest report's sample stack, captioned; nothing when no frame is known."""
    if not view.stack:
        return []
    frames = join(element("li", text(f, FRAME_CAP)) for f in view.stack)
    caption = element("p", plain("Sample stack, newest report"), cls="caption")
    return [caption, element("ol", frames, cls="stack")]


def _entry_text(entry: Entry | None) -> list[Markup]:
    """A store entry's summary and, when it has one, its link."""
    if entry is None:
        return []
    parts = [element("p", inline(entry.summary), cls="summary")]
    if entry.link:
        parts.append(element("p", _link(entry.link), cls="link"))
    return parts


def _claim_link(link: str) -> list[Markup]:
    """The link a claim lent the signature's bucket, labeled; nothing when it has none.

    A claim is its producer's file, untrusted like a sanitizer sidecar, so its link is
    shown as text and never made a link.
    """
    if not link:
        return []
    return [element("p", join((plain("claim "), text(link))), cls="link")]


def _shown_fields(view: ReportView) -> list[Markup]:
    """A sanitizer report's non-empty producer, target and link, each labeled, as text.

    The link is the producer's own, untrusted, so it is never made a link.
    """
    pairs = (("producer", view.producer), ("target", view.target), ("link", view.link))
    return [
        join((_SPACE, _span("term", join((plain(f"{label} "), text(value))))))
        for label, value in pairs
        if value
    ]


def _source(sources: Sequence[str]) -> list[Markup]:
    """The report kinds as one quiet pill, joined by commas; nothing when there are none.

    A sanitizer kind names its producer, untrusted text, so the joined kinds pass ``text``,
    escaped and capped like any other field.
    """
    if not sources:
        return []
    return [_span("pill source", text(", ".join(sources)))]


_PRESENCE_STATES: Final = (DELETED, RETIRED)


def _presence_pills(deleted: int, retired: int, total: int) -> list[Markup]:
    """Summary pills for a signature's deleted and retired report counts."""
    pills: list[Markup] = []
    if deleted > 0:
        label = (
            "all deleted" if deleted == total and total > 1 else f"{deleted} deleted"
        )
        pills.append(_span("pill deleted", plain(label)))
    if retired > 0:
        label = (
            "all retired" if retired == total and total > 1 else f"{retired} retired"
        )
        pills.append(_span("pill retired", plain(label)))
    return pills


def _report(view: ReportView) -> Markup:
    """One report: time, source, presence state, file, termination, sidecar, frames."""
    frames = join(element("li", text(f, FRAME_CAP)) for f in view.frames)
    source = [*_source((view.source,)), _SPACE] if view.source else []
    state = (
        [_span(f"pill {view.source_state}", plain(view.source_state)), _SPACE]
        if view.source_state in _PRESENCE_STATES
        else []
    )
    body = join(
        (
            _span("time", text(view.time)),
            _SPACE,
            *source,
            *state,
            _span("file", text(view.file)),
            _SPACE,
            _span("term", text(view.termination)),
            *_shown_fields(view),
            element("ol", frames, cls="frames"),
        )
    )
    return element("li", body)


def _headline(view: SignatureView) -> Markup:
    """A signature's first line: severity, party, access, source, process, count, tags."""
    parts = [
        _size(view.size),
        _party(view.party),
        *_access(view.access),
        *_source(view.sources),
        _span("proc", text(view.process)),
        _span("pill", plain(plural(view.count, "report"))),
        *_presence_pills(view.deleted_count, view.retired_count, view.count),
    ]
    if view.entry is not None:
        parts.append(_span("chip label", inline(view.entry.label)))
    if view.bucket:
        parts.append(_span("chip bucket", text(view.bucket)))
    if view.launched_by:
        launched = join((plain("launched by "), text(view.launched_by)))
        parts.append(_span("chip launched", launched))
    return _span("line1", join(parts, _SPACE))


def _subline(view: SignatureView) -> Markup:
    """A signature's muted line: where it ran from, and when."""
    seen = (plain("first "), text(view.first_seen), plain(_ARROW + "last "))
    parts = (
        _span("path", text(view.path)),
        _span("seen", join((*seen, text(view.last_seen)))),
    )
    return _span("line2", join(parts, DOT))


def _coarse(view: SignatureView) -> list[Markup]:
    """A coarse signature's muted note; nothing for any other."""
    return [_span("line2", plain(COARSE_NOTE))] if view.coarse else []


def _growth(view: SignatureView) -> str:
    """A grown lead's growth: its report count now, and the mark it grew from."""
    now = plural(view.count, "report")
    return f"grew to {now} from {view.grown_from} since its entry last changed"


def _triage(view: SignatureView, group: str) -> list[Markup]:
    """A triaged row's next step: the record box when unrecorded, else its growth."""
    if view.entry is None:
        return record_box(view.signature, view.record_store, group)
    if view.grown_from is None:
        return []
    return [element("p", plain(_growth(view)), cls="earlier growth")]


def _hidden_reports(view: SignatureView) -> str:
    """How many reports are not listed: "earlier" below a list, "not shown" with none."""
    if view.reports:
        return f"and {plural(view.earlier, 'earlier report')}"
    # The cap emptied the list, so nothing above is "later" than these.
    return f"{plural(view.earlier, 'report')} not shown"


def _all_reports(view: SignatureView) -> list[Markup]:
    """Every listed report behind a nested toggle, then how many are not listed.

    With no report listed (the byte cap dropped them) only the count shows, untoggled.
    """
    hidden: list[Markup] = []
    if view.earlier > 0:
        hidden.append(element("p", plain(_hidden_reports(view)), cls="earlier"))
    if not view.reports:
        return hidden
    summary = element("summary", plain(f"All {plural(view.count, 'report')}"))
    reports = element("ol", join(_report(r) for r in view.reports), cls="reports")
    return [element("details", join((summary, reports, *hidden), _NL), cls="all")]


def signature_row(
    view: SignatureView, *, waiting: bool, group: str = WAITING
) -> Markup:
    """One signature row, a disclosure whose summary line is always visible.

    A *waiting* row shows its next step, worded for the row's *group*.
    """
    lines = (_headline(view), *_error(view), _subline(view), *_coarse(view))
    summary = element("summary", join(lines))
    parts = [summary, *_entry_text(view.entry), *_claim_link(view.bucket_link)]
    if waiting:
        parts += _triage(view, group)
    parts += _stack(view)
    parts += _all_reports(view)
    return element("details", join(parts, _NL), cls="sig")


def _signature_item(view: SignatureView) -> Markup:
    """One of an entry's signatures: size, source, process, count, short error, last seen.

    Its size shows which signature makes the entry's own size what it is.
    """
    source = [*_source(view.sources), _SPACE] if view.sources else []
    parts = [
        join(
            (
                _size(view.size),
                _SPACE,
                _party(view.party),
                *[part for pill in _access(view.access) for part in (_SPACE, pill)],
                _SPACE,
                *source,
                _span("proc", text(view.process)),
                _SPACE,
                _span("pill", plain(plural(view.count, "report"))),
            )
        ),
        text(short_error(view.exception, view.signal)),
        join((plain("last seen "), text(view.last_seen))),
    ]
    if view.coarse:
        parts.append(plain(COARSE_NOTE))
    return element("li", join(parts, DOT))


def _entry_signatures(row: EntryView) -> list[Markup]:
    """The entry's signatures, captioned, then how many more are not listed."""
    parts: list[Markup] = [element("p", plain("Signatures"), cls="caption")]
    if row.signatures:
        items = join(_signature_item(v) for v in row.signatures)
        parts.append(element("ul", items, cls="siglist"))
    if row.signatures_hidden > 0:
        more = (
            f"and {row.signatures_hidden} more"
            if row.signatures
            else f"{plural(row.signatures_hidden, 'signature')} not shown"
        )
        parts.append(element("p", plain(more), cls="earlier"))
    return parts


def _unseen_row(entry: Entry) -> Markup:
    """An open lead with no report in the sweep: its label and day, then its own text."""
    missing = NO_REPORT if entry.signatures else NO_SIGNATURE
    seen = join((plain(missing), DOT, plain("first seen "), text(entry.first_seen)))
    lines = (
        _span("line1", _span("proc", inline(entry.label))),
        _span("line2", seen),
    )
    parts = [element("summary", join(lines)), *_entry_text(entry)]
    return element("details", join(parts, _NL), cls="sig entry")


def entry_row(row: EntryView) -> Markup:
    """One store entry's row on one OS: label, counts, newest error, then its signatures."""
    if row.newest is None:
        return _unseen_row(row.entry)
    head = join(
        (
            _size(row.size),
            _party(row.party),
            *_access(row.access),
            _span("proc", inline(row.entry.label)),
        ),
        _SPACE,
    )
    counts = (
        f"{plural(row.count, 'report')} in {plural(row.signature_count, 'signature')}"
    )
    seen = join((plain(counts), DOT, plain("last seen "), text(row.last_seen)))
    summary = element(
        "summary",
        join(
            (
                _span("line1", head),
                *_error(row.newest),
                _span("line2", seen),
            )
        ),
    )
    parts = [
        summary,
        *_entry_text(row.entry),
        *_stack(row.newest),
        *_entry_signatures(row),
    ]
    return element("details", join(parts, _NL), cls="sig entry")


def _burst_signatures(signatures: Sequence[str]) -> Markup:
    """The first ``BURST_SIGNATURES`` signatures, comma-separated, then "and N more"."""
    listed = [text(s) for s in signatures[:BURST_SIGNATURES]]
    rest = len(signatures) - len(listed)
    if rest > 0:
        listed.append(plain(f"and {rest} more"))
    return join(listed, _COMMA)


def burst_row(view: BurstView) -> Markup:
    """One suspect burst: a chip and the process, then build, window and signatures."""
    chip = _span("chip warn", plain("Suspect burst"))
    head = join((chip, _SPACE, _span("proc", text(view.process))))
    window = join((text(view.start), plain(_ARROW), text(view.end)))
    sigs = _span("sigs", _burst_signatures(view.signatures))
    detail = join(
        (
            join((plain("build "), _span("build", text(view.build)))),
            _span("span", window),
            join((plain("signatures "), sigs)),
        ),
        DOT,
    )
    body = join((_span("line1", head), _span("line2", detail)))
    return element("div", body, cls="burst")


def unreadable_row(row_file: str, reason: str) -> Markup:
    """One unreadable file: its name, then why."""
    body = join((_span("file", text(row_file)), _span("reason", text(reason))))
    return element("li", body, cls="bad")


def simulated_row(view: SimulatedView) -> Markup:
    """One simulated dump: its process, time and file, then why it is not a crash."""
    body = join(
        (
            _span("proc", text(view.process)),
            _span("time", text(view.time)),
            _span("file", text(view.file)),
            _span("reason", plain(SIMULATED_REASON)),
        )
    )
    return element("li", body, cls="sim")

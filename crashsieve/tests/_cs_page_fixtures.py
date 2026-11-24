"""Invented page models and health rows for the sweep page's render suites.

Every value is made up. The models are built from the page model's dataclasses directly, so
the render suites need no sweep, store file or alert record on disk.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import cs_libs

# The page modules import the shared libraries; only cs_libs puts them on sys.path.
cs_libs.install(Path(cs_libs.__file__))

from cs_page_health import Health  # noqa: E402 - needs the library path installed above
from cs_page_model import (  # noqa: E402 - as above
    GROUPS,
    BurstView,
    EntryView,
    Group,
    PageModel,
    ReportView,
    SignatureView,
    SimulatedView,
)
from cs_row import Unreadable  # noqa: E402 - as above
from cs_store import Entry  # noqa: E402 - as above

BUILT = "2021-03-06 07:08 +0000"
ARCHIVE = ("samples/archive",)
#: One health row for each code: healthy, needs a look, cannot judge.
HEALTH = (
    Health(
        "crashkeep",
        0,
        "crashkeep: healthy, last run an invented minute ago",
        "crashkeep.py",
    ),
    Health(
        "devicepull",
        1,
        "devicepull: an invented device has not copied for 8 days",
        "devicepull.py",
    ),
    Health(
        "crashsieve alerts",
        2,
        "status did not answer within 10 s and 64 KiB",
        "crashsieve.py",
    ),
)
#: The sample signature's error detail and sample stack.
DETAIL = "KERN_INVALID_ADDRESS at 0x00006000041a2010"
STACK = ("libsample.dylib:sample_alloc", "samplecrash:main")
#: The verdict each recorded group's sample entry carries, by group key.
VERDICTS = {
    "investigating": "open-lead",
    "worth": "candidate",
    "reported": "filed",
    "fixed": "fixed-upstream",
    "ours": "ours",
    "ignored": "not-worth-reporting",
}
HTTPS_LINK = "https://example.invalid/issues/1"
FILE_LINK = "file:///opt/sample/notes.txt"
#: The waiting group's unrecorded signature, and the grown lead's.
NEW_SIG = "0123456789ab"
LEAD_SIG = "00000000000a"
#: The report count the grown lead's mark holds: it has grown past it.
LEAD_MARK = 2
#: Unreadable rows the full model holds.
UNREADABLE = (
    Unreadable("bad-one.ips", "not JSON"),
    Unreadable("bad-two.ips", "no crash header"),
)

#: Simulated dumps the full model holds, newest first.
SIMULATED = (
    SimulatedView("Sample", "2021-03-04 05:09:00.000000 +0000", "reports/Sample-2.dmp"),
    SimulatedView("Sample", "2021-03-04 05:08:00.000000 +0000", "reports/Sample-1.dmp"),
)


def report(stamp: str, name: str = "sample.ips") -> ReportView:
    """One invented report view."""
    return ReportView(
        f"2021-03-04 05:{stamp}:00.0000 +0000",
        name,
        "SIGNAL 11 Segmentation fault",
        ("libsample.dylib sample_alloc", "samplecrash main"),
    )


def entry(key: str, link: str = "") -> Entry:
    """The invented store entry filed under group *key*."""
    return Entry(
        f"sample-{key}",
        f"an invented {key} label",
        VERDICTS[key],
        "2021-03-05",
        f"an invented {key} summary",
        link,
        (),
    )


def signature(
    sig: str, entry: Entry | None, earlier: int = 0, grown_from: int | None = None
) -> SignatureView:
    """An invented signature with two reports, *earlier* more not shown."""
    reports = (report("07"), report("06", "older.ips"))
    return SignatureView(
        signature=sig,
        process="samplecrash",
        path="/opt/sample/bin/samplecrash",
        exception="EXC_BAD_ACCESS",
        signal="SIGSEGV",
        count=len(reports) + earlier,
        first_seen="2021-03-04 05:06 +0000",
        last_seen="2021-03-04 05:07 +0000",
        entry=entry,
        reports=reports,
        earlier=earlier,
        grown_from=grown_from,
        os="macOS",
        size="Large",
        detail=DETAIL,
        stack=STACK,
    )


def entry_row(
    key: str, link: str = "", sigs: tuple[str, ...] = ("000000000001",), hidden: int = 0
) -> EntryView:
    """An invented entry row filed under group *key*, listing signatures *sigs*."""
    known = entry(key, link)
    views = tuple(replace(signature(s, known), reports=()) for s in sigs)
    return EntryView(
        entry=known,
        os="macOS",
        size="Large",
        count=sum(v.count for v in views),
        newest=views[0],
        signatures=views,
        signatures_hidden=hidden,
    )


BURST = BurstView(
    "burst-1",
    "samplecrash",
    "1.0 (1)",
    "2021-03-04 05:06:07.0000 +0000",
    "2021-03-04 05:08:00.0000 +0000",
    (NEW_SIG, LEAD_SIG),
)


def _recorded(key: str, index: int) -> Group:
    """The recorded group *key*, one entry row in it; the reported one links over https."""
    links = {"reported": HTTPS_LINK, "worth": FILE_LINK}
    row = entry_row(key, links.get(key, ""), (f"{index:012x}",))
    return Group(key, dict(GROUPS)[key], entries=(row,))


def model() -> PageModel:
    """Every group empty: the smallest page."""
    return PageModel(BUILT, ARCHIVE, tuple(Group(k, t) for k, t in GROUPS))


def full_model() -> PageModel:
    """A signature per verdict group, a grown lead, a burst, two unreadable files, two dumps."""
    lead = signature(LEAD_SIG, entry("investigating"), earlier=3, grown_from=LEAD_MARK)
    waiting = Group(
        "waiting",
        "Needs triage",
        signatures=(signature(NEW_SIG, None), lead),
        bursts=(BURST,),
    )
    recorded = [_recorded(key, i + 1) for i, key in enumerate(VERDICTS)]
    unreadable = Group("unreadable", "Unreadable", unreadable=UNREADABLE)
    simulated = Group("simulated", "Simulated", simulated=SIMULATED)
    return PageModel(BUILT, ARCHIVE, (waiting, *recorded, unreadable, simulated))


def _hostile_entry(value: str, link: str) -> Entry:
    """A store entry whose label, summary and link all hold *value*."""
    return Entry("sample", value, "open-lead", "2021-03-05", value, link, ())


def _hostile_signature(value: str, entry: Entry | None) -> SignatureView:
    """A signature whose every text field, report and frame holds *value*."""
    view = ReportView(value, value, value, (value, value))
    return SignatureView(
        signature=NEW_SIG,
        process=value,
        path=value,
        exception=value,
        signal=value,
        count=3,
        first_seen=value,
        last_seen=value,
        entry=entry,
        reports=(view,),
        earlier=2,
    )


def model_with(value: str, *, http: bool = False) -> PageModel:
    """A model holding *value* in every untrusted field at once.

    The store link is ``file:`` plus *value*, shown as text, or with *http* set an ``http``
    URL with *value* appended, which is an anchor whose href must still be escaped.
    """
    link = f"http://example.invalid/{value}" if http else f"file:{value}"
    hostile_entry = _hostile_entry(value, link)
    burst = BurstView(value, value, value, value, value, (value, value))
    waiting = Group(
        "waiting",
        "Needs triage",
        signatures=(
            _hostile_signature(value, None),
            _hostile_signature(value, hostile_entry),
        ),
        bursts=(burst,),
    )
    unreadable = Group(
        "unreadable",
        "Unreadable",
        unreadable=(Unreadable(value, value),),
        unreadable_hidden=4,
    )
    simulated = Group(
        "simulated",
        "Simulated",
        simulated=(SimulatedView(value, value, value),),
        simulated_hidden=4,
    )
    rest = tuple(Group(k, t) for k, t in GROUPS[1:-2])
    return PageModel(value, (value, value), (waiting, *rest, unreadable, simulated))


def health_with(value: str) -> tuple[Health, ...]:
    """The three health rows, each line holding *value*."""
    return tuple(Health(row.name, row.code, value) for row in HEALTH)


def with_group(model: PageModel, group: Group) -> PageModel:
    """*model* with the group sharing *group*'s key replaced by it."""
    groups = tuple(group if g.key == group.key else g for g in model.groups)
    return replace(model, groups=groups)


def panel(page: str, key: str) -> str:
    """The section for group *key* in *page*, from its opening tag to its close."""
    start = page.index(f'<section class="panel" id="p-{key}">')
    return page[start : page.index("</section>", start)]

"""Tests for cs_page_cap: details dropped group by group, then rows, Waiting's last.

Every model is invented (`_cs_page_fixtures`); no report, store or status is read.
"""

from __future__ import annotations

import re
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from unittest import mock

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import _cs_page_fixtures as fx  # noqa: E402 - needs the library path installed above
import cs_page_cap  # noqa: E402 - as above
import cs_page_render  # noqa: E402 - as above
from cs_error import OS_FAMILIES  # noqa: E402 - as above
from cs_page_model import (  # noqa: E402 - as above
    GROUPS,
    EntryView,
    Group,
    PageModel,
    ReportView,
    SignatureView,
)
from cs_store import Entry  # noqa: E402 - as above
from cs_page_text import FIELD_CAP, FRAME_CAP  # noqa: E402 - as above

_DROPPED = (
    '<p class="dropped">Report details left out: the page passed its size cap.</p>'
)
#: The page's own notice, in its header, once rows are left out.
_ROWS_DROPPED = '<p class="dropped">Rows left out: the page passed its size cap.'
#: Every listed row's opening tag: a signature, an entry, a burst, a file or a dump.
_ROW = re.compile(
    r'<details class="sig(?: entry)?">|<div class="burst">|<li class="(?:bad|sim)">'
)
#: An OS section's heading and the row count it shows.
_HEADING = re.compile(r'<h3 class="os">[^<]* \u00b7 ([0-9]+)</h3>')
#: The most whole-page and per-group renders one call may make, whatever the model.
_PAGE_RENDERS = 3
_PANEL_RENDERS = 2 * len(GROUPS)
_PART_RENDERS = 4 * len(GROUPS)
#: The flood: Waiting signatures, and reports under each.
_FLOOD_SIGNATURES = 2000
_FLOOD_REPORTS = 20


def _size(page: str) -> int:
    """The page's UTF-8 length, the unit its cap is in."""
    return len(page.encode("utf-8"))


def _rows(page: str, key: str) -> int:
    """How many rows group *key*'s panel lists."""
    return len(_ROW.findall(fx.panel(page, key)))


def _stripped_page() -> str:
    """The full model's page with every group's details dropped and every row kept."""
    page = cs_page_cap.render_page(fx.full_model(), fx.HEALTH)
    for _ in cs_page_cap.DROP_ORDER:
        page = cs_page_cap.render_page(fx.full_model(), fx.HEALTH, cap=_size(page) - 1)
    return page


@contextmanager
def _counted() -> Iterator[tuple[mock.MagicMock, mock.MagicMock, mock.MagicMock]]:
    """Count the whole-page, panel and panel-part renders made inside the block."""
    with (
        mock.patch.object(cs_page_render, "page", wraps=cs_page_render.page) as page,
        mock.patch.object(cs_page_render, "panel", wraps=cs_page_render.panel) as panel,
        mock.patch.object(
            cs_page_render, "panel_parts", wraps=cs_page_render.panel_parts
        ) as parts,
    ):
        yield page, panel, parts


class DetailCapTests(unittest.TestCase):
    """Past the cap, report details go first, group by group."""

    def setUp(self) -> None:
        """The full page and its size."""
        self.full = cs_page_cap.render_page(fx.full_model(), fx.HEALTH)
        self.size = _size(self.full)

    def test_a_page_within_the_cap_is_whole(self) -> None:
        """At exactly its own size, nothing is dropped."""
        page = cs_page_cap.render_page(fx.full_model(), fx.HEALTH, cap=self.size)
        self.assertEqual(page, self.full)
        self.assertNotIn(_DROPPED, page)
        self.assertNotIn(_ROWS_DROPPED, page)

    def test_the_byte_cap_drops_ignored_details_next_and_says_so(self) -> None:
        """Once Simulated's dumps are gone, Ignored's stack and signature list go next."""
        first = cs_page_cap.render_page(fx.full_model(), fx.HEALTH, cap=self.size - 1)
        cap = _size(first) - 1
        page = cs_page_cap.render_page(fx.full_model(), fx.HEALTH, cap=cap)
        self.assertLessEqual(_size(page), cap)
        ignored = fx.panel(page, "ignored")
        self.assertIn(_DROPPED, ignored)
        self.assertNotIn('class="siglist"', ignored)
        self.assertNotIn('class="stack"', ignored)
        # Nothing is listed above it, so "more" would mislead.
        self.assertIn('<p class="earlier">1 signature not shown</p>', ignored)
        self.assertIn("2 reports in 1 signature", ignored)
        for key, _ in GROUPS[:-3]:
            with self.subTest(key=key):
                self.assertNotIn(_DROPPED, fx.panel(page, key))
                self.assertIn('class="stack"', fx.panel(page, key))
        self.assertIn('class="reports"', fx.panel(page, "waiting"))

    def test_the_drop_order_holds_every_group_once(self) -> None:
        keys = [key for key, _ in GROUPS]
        self.assertEqual(sorted(cs_page_cap.DROP_ORDER), sorted(keys))

    def test_a_new_group_joins_the_drop_order(self) -> None:
        """A group added to the page drops with the verdict groups, never raising."""
        keys = ("waiting", "investigating", "new", "unreadable", "simulated")
        self.assertEqual(
            cs_page_cap.drop_order(keys),
            ("simulated", "new", "investigating", "unreadable", "waiting"),
        )

    def test_the_drop_order(self) -> None:
        """Each tighter cap drops the next group in the order, Waiting last."""
        order = cs_page_cap.DROP_ORDER
        self.assertEqual(
            order,
            (
                "simulated",
                "ignored",
                "ours",
                "fixed",
                "reported",
                "worth",
                "investigating",
                "unreadable",
                "waiting",
            ),
        )
        previous = self.full
        for step, key in enumerate(order):
            with self.subTest(key=key):
                page = cs_page_cap.render_page(
                    fx.full_model(), fx.HEALTH, cap=_size(previous) - 1
                )
                for done in order[: step + 1]:
                    self.assertIn(_DROPPED, fx.panel(page, done))
                for later in order[step + 1 :]:
                    self.assertNotIn(_DROPPED, fx.panel(page, later))
                previous = page

    def test_stripping_alone_keeps_every_row(self) -> None:
        """Once every detail is gone the page fits, every row is listed, none is dropped."""
        page = _stripped_page()
        self.assertNotIn(_ROWS_DROPPED, page)
        self.assertNotIn('class="reports"', page)
        self.assertEqual(_rows(page, "waiting"), 3)
        self.assertEqual(fx.panel(page, "waiting").count('<pre class="cmd">'), 1)
        self.assertNotIn('class="stack"', page)
        self.assertNotIn('class="siglist"', page)
        # The strip left no unreadable row above the count, so "and 2 more" would mislead.
        unreadable = fx.panel(page, "unreadable")
        self.assertIn('<p class="earlier">2 files not shown</p>', unreadable)
        self.assertNotIn("more", unreadable)
        # The grown lead says all five of its reports are not shown.
        self.assertIn('<p class="earlier">5 reports not shown</p>', page)

    def test_an_empty_group_never_says_it_dropped(self) -> None:
        """A group with nothing to drop shows no notice, even past the cap."""
        page = cs_page_cap.render_page(fx.model(), (), cap=1)
        self.assertNotIn(_DROPPED, page)
        self.assertNotIn(_ROWS_DROPPED, page)


class RowCapTests(unittest.TestCase):
    """Past the strip, rows go too: oldest first, in DROP_ORDER, Waiting's last."""

    def test_one_byte_past_the_strip_drops_ignored_row_first(self) -> None:
        """Ignored's one row goes, it says so, and the page says rows were left out."""
        cap = _size(_stripped_page()) - 1
        page = cs_page_cap.render_page(fx.full_model(), fx.HEALTH, cap=cap)
        self.assertLessEqual(_size(page), cap)
        self.assertIn(_ROWS_DROPPED, page)
        self.assertEqual(_rows(page, "ignored"), 0)
        self.assertIn(
            '<p class="earlier">1 row not shown</p>', fx.panel(page, "ignored")
        )
        for key in ("waiting", "investigating", "worth", "reported", "fixed", "ours"):
            with self.subTest(key=key):
                self.assertGreater(_rows(page, key), 0)

    def test_the_cap_is_a_hard_bound_and_waiting_goes_last(self) -> None:
        """At every cap down to the floor the page fits, and Waiting loses rows last."""
        full = fx.full_model()
        floor = _size(cs_page_cap.render_page(full, fx.HEALTH, cap=1))
        top = _size(_stripped_page())
        for cap in range(top, floor - 1, -97):
            page = cs_page_cap.render_page(full, fx.HEALTH, cap=cap)
            with self.subTest(cap=cap):
                self.assertLessEqual(_size(page), cap)
                if _rows(page, "waiting") < 3:
                    others = [key for key, _ in GROUPS if key != "waiting"]
                    self.assertEqual(sum(_rows(page, key) for key in others), 0)

    def test_rows_drop_oldest_first(self) -> None:
        """Of three Waiting rows, the newest stay: the listed rows are a prefix."""
        views = tuple(fx.signature(f"{i:012x}", None) for i in range(1, 4))
        group = Group("waiting", "Needs triage", signatures=views)
        model = fx.with_group(fx.model(), group)
        floor = _size(cs_page_cap.render_page(model, (), cap=1))
        whole = _size(cs_page_cap.render_page(model, ()))
        seen = set()
        for cap in range(floor, whole + 1, 13):
            listed = re.findall(
                r"--signature ([0-9a-f]{12})",
                cs_page_cap.render_page(model, (), cap=cap),
            )
            self.assertEqual(listed, [v.signature for v in views][: len(listed)])
            seen.add(len(listed))
        self.assertEqual(seen, {0, 1, 2, 3})

    def test_at_the_floor_every_group_counts_its_rows(self) -> None:
        """Below the floor every row is gone, each group says how many, counts unchanged."""
        page = cs_page_cap.render_page(fx.full_model(), fx.HEALTH, cap=1)
        self.assertIn(_ROWS_DROPPED, page)
        self.assertEqual(len(_ROW.findall(page)), 0)
        self.assertIn(
            '<p class="earlier">3 rows not shown</p>', fx.panel(page, "waiting")
        )
        self.assertIn('<span class="count">3</span>', page)
        self.assertIn('<span class="count">2</span>', page)

    def test_a_small_page_costs_one_page_render(self) -> None:
        """A page within the cap is measured and rendered without a second pass."""
        with _counted() as (page, panel, _):
            cs_page_cap.render_page(fx.full_model(), fx.HEALTH)
        self.assertLessEqual(page.call_count, _PAGE_RENDERS)
        self.assertLessEqual(panel.call_count, _PANEL_RENDERS)


class FloodTests(unittest.TestCase):
    """A hostile flood is bounded in bytes and in render passes."""

    def test_a_flood_of_quoted_waiting_signatures_fits_the_cap(self) -> None:
        """2,000 signatures of 20 reports, every field full of quotes, fit PAGE_CAP."""
        with _counted() as (page, panel, parts):
            out = cs_page_cap.render_page(_flood(), fx.HEALTH)
        self.assertLessEqual(_size(out), cs_page_cap.PAGE_CAP)
        self.assertIn(_ROWS_DROPPED, out)
        self.assertGreater(_rows(out, "waiting"), 0)
        self.assertLessEqual(page.call_count, _PAGE_RENDERS)
        self.assertLessEqual(panel.call_count, _PANEL_RENDERS)
        self.assertLessEqual(parts.call_count, _PART_RENDERS)


def _flood() -> PageModel:
    """A model whose Waiting group holds the flood, every field at its cap of quotes."""
    field = '"' * FIELD_CAP
    frame = '"' * FRAME_CAP
    report = ReportView(field, field, field, (frame,) * 8)
    reports = (report,) * _FLOOD_REPORTS
    views = tuple(
        SignatureView(
            signature=f"{i:012x}",
            process=field,
            path=field,
            exception=field,
            signal=field,
            count=_FLOOD_REPORTS,
            first_seen=field,
            last_seen=field,
            entry=None,
            reports=reports,
            earlier=0,
            os=OS_FAMILIES[i % len(OS_FAMILIES)],
            detail=field,
            stack=(frame,) * 5,
            launched_by=field,
        )
        for i in range(_FLOOD_SIGNATURES)
    )
    group = Group("waiting", "Needs triage", signatures=views)
    return fx.with_group(fx.model(), group)


def _entry_flood() -> PageModel:
    """A model whose Ignored group holds a flood of entries, each listing many signatures."""
    field = '"' * FIELD_CAP
    known = Entry("sample", field, "not-worth-reporting", "2021-03-05", field, "", ())
    view = replace(fx.signature("000000000001", known), process=field, reports=())
    rows = tuple(
        EntryView(
            entry=known,
            os=OS_FAMILIES[i % len(OS_FAMILIES)],
            size="Small",
            count=40,
            newest=replace(view, stack=('"' * FRAME_CAP,) * 5),
            signatures=(view,) * 20,
            signatures_hidden=7,
        )
        for i in range(_FLOOD_SIGNATURES)
    )
    group = Group("ignored", "Ignored", entries=rows)
    return fx.with_group(fx.model(), group)


def _mixed_model() -> PageModel:
    """The full model with Waiting and Ours spread over three OS families."""
    oses = ("iOS", "macOS", "tvOS", "macOS", "Other")
    views = tuple(
        replace(fx.signature(f"{i + 1:012x}", None), os=os) for i, os in enumerate(oses)
    )
    waiting = Group("waiting", "Needs triage", signatures=views, bursts=(fx.BURST,))
    rows = tuple(
        replace(fx.entry_row("ours", sigs=(f"{i + 9:012x}",)), os=os)
        for i, os in enumerate(oses)
    )
    ours = Group("ours", "Ours", entries=rows)
    return fx.with_group(fx.with_group(fx.full_model(), waiting), ours)


class SectionCapTests(unittest.TestCase):
    """Rows dropped from OS sections: the bound holds and the counts add up."""

    def test_every_cap_holds_and_the_counts_add_up(self) -> None:
        """At every cap, the page fits, and each panel's headings plus hidden rows match."""
        model = _mixed_model()
        floor = _size(cs_page_cap.render_page(model, fx.HEALTH, cap=1))
        top = _size(cs_page_cap.render_page(model, fx.HEALTH))
        for cap in range(top, floor - 1, -211):
            page = cs_page_cap.render_page(model, fx.HEALTH, cap=cap)
            with self.subTest(cap=cap):
                self.assertLessEqual(_size(page), cap)
                for key, total in (("waiting", 6), ("ours", 5)):
                    panel = fx.panel(page, key)
                    shown = sum(int(n) for n in _HEADING.findall(panel))
                    self.assertEqual(shown, _count(panel))
                    self.assertEqual(shown + _hidden(panel), total)
                    self.assertIn(f'<span class="count">{total}</span>', page)

    def test_an_entry_flood_fits_the_cap_and_keeps_its_count(self) -> None:
        """2,000 entry rows of 20 full signatures each fit PAGE_CAP in a few passes."""
        with _counted() as (page, panel, parts):
            out = cs_page_cap.render_page(_entry_flood(), fx.HEALTH)
        self.assertLessEqual(_size(out), cs_page_cap.PAGE_CAP)
        self.assertIn(_ROWS_DROPPED, out)
        self.assertGreater(_count(fx.panel(out, "ignored")), 0)
        self.assertIn(f'<span class="count">{_FLOOD_SIGNATURES}</span>', out)
        self.assertLessEqual(page.call_count, _PAGE_RENDERS)
        self.assertLessEqual(panel.call_count, _PANEL_RENDERS)
        self.assertLessEqual(parts.call_count, _PART_RENDERS)


def _count(panel: str) -> int:
    """How many rows *panel* lists."""
    return len(_ROW.findall(panel))


def _hidden(panel: str) -> int:
    """The rows *panel* says it does not list: "and N more" or "N rows not shown"."""
    match = re.search(
        r'<p class="earlier">(?:and ([0-9]+) more|([0-9]+) rows? not shown)</p>', panel
    )
    if match is None:
        return 0
    return int(match.group(1) or match.group(2))


class SampleTests(unittest.TestCase):
    """The render shape the sample page relies on."""

    def test_every_attribute_is_double_quoted(self) -> None:
        """No single-quoted or bare attribute value anywhere outside the style."""
        page = cs_page_cap.render_page(fx.full_model(), fx.HEALTH)
        body = page.split("</style>", 1)[1]
        self.assertIsNone(re.search(r"<[a-z]+[^>]*=\s*'", body))
        self.assertIsNone(re.search(r"<[a-z]+[^>]*=[^\"\s>]", body))


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest discovery
    unittest.main()

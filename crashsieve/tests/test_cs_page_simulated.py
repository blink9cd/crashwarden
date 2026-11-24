"""Tests for the sweep page's Simulated group: model, rows, byte cap and waiting list.

A simulated dump is one an app wrote on purpose without crashing. The page lists it in its
own group, which is never waiting and never in the waiting list. Every row is invented.
"""

from __future__ import annotations

import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import _cs_page_fixtures as fx  # noqa: E402 - needs the library path installed above
import cs_page_cap  # noqa: E402 - as above
import cs_page_model  # noqa: E402 - as above
import cs_store  # noqa: E402 - as above
from cs_alert_record import AlertRecord  # noqa: E402 - as above
from cs_page_model import Group, SimulatedView  # noqa: E402 - as above
from cs_row import CAPTURE_FORMAT, Row  # noqa: E402 - as above
from cs_sweep import Sweep  # noqa: E402 - as above
from cs_waiting import waiting_document  # noqa: E402 - as above

BUILT = datetime(2021, 3, 6, 7, 8, tzinfo=timezone.utc)
#: An invented first dump time; each later dump is a minute on.
_START = datetime(2021, 3, 4, 5, 6, tzinfo=timezone.utc)
_DROPPED = (
    '<p class="dropped">Report details left out: the page passed its size cap.</p>'
)
_SIM_ROW = '<li class="sim">'
_REASON = "written on purpose, not a crash"


def _time(minute: int) -> str:
    """The invented dump time *minute* minutes after the start, in capture format."""
    return (_START + timedelta(minutes=minute)).strftime(CAPTURE_FORMAT)


def sim_row(name: str, time: str, process: str = "Sample") -> Row:
    """An invented simulated dump's row."""
    return Row(
        file=f"reports/{name}.dmp",
        time=time,
        process=process,
        path="/Applications/Sample.app/Contents/MacOS/Sample",
        parent="",
        responsible="",
        exception="simulated",
        signal="",
        subtype="code 0x0",
        termination="",
        abort=(),
        thread="",
        frames=("Sample +0x4010",),
        build="",
        os_version="",
        symbols=("",),
    )


def build(simulated: tuple[Row, ...]) -> cs_page_model.PageModel:
    """The model for a sweep holding only *simulated*, with an empty store and record."""
    return cs_page_model.build_model(
        Sweep((), (), (), simulated),
        cs_store.Store(()),
        AlertRecord(),
        built=BUILT,
        archive=("reports",),
    )


def group(model: cs_page_model.PageModel, key: str) -> Group:
    """The model's group named *key*."""
    (found,) = [g for g in model.groups if g.key == key]
    return found


def _size(page: str) -> int:
    """The page's UTF-8 length, the unit its cap is in."""
    return len(page.encode("utf-8"))


class ModelTests(unittest.TestCase):
    """The Simulated group in the page model."""

    def test_the_group_is_last_and_its_cap(self) -> None:
        """Simulated follows Unreadable, and lists at most 200 rows."""
        self.assertEqual(cs_page_model.GROUPS[-2][0], "unreadable")
        self.assertEqual(cs_page_model.GROUPS[-1], ("simulated", "Simulated"))
        self.assertEqual(cs_page_model.SIMULATED_ROWS, 200)

    def test_rows_are_newest_first(self) -> None:
        """Each dump is a row of its process, time and file, newest first."""
        rows = (
            sim_row("b", _time(1)),
            sim_row("c", _time(2), "Other"),
            sim_row("a", _time(0)),
        )
        found = group(build(rows), "simulated")
        self.assertEqual(
            found.simulated,
            (
                SimulatedView("Other", _time(2), "reports/c.dmp"),
                SimulatedView("Sample", _time(1), "reports/b.dmp"),
                SimulatedView("Sample", _time(0), "reports/a.dmp"),
            ),
        )
        self.assertEqual((found.simulated_hidden, found.count), (0, 3))

    def test_an_untimed_dump_follows_the_timed_ones(self) -> None:
        """A dump whose time does not parse is listed after every timed one."""
        rows = (sim_row("x", "not a time"), sim_row("y", _time(0)))
        found = group(build(rows), "simulated")
        files = [v.file for v in found.simulated]
        self.assertEqual(files, ["reports/y.dmp", "reports/x.dmp"])

    def test_past_the_cap_the_newest_are_listed_and_the_rest_counted(self) -> None:
        """Past SIMULATED_ROWS, the newest are kept and the rest are only counted."""
        cap = cs_page_model.SIMULATED_ROWS
        rows = tuple(sim_row(f"d{i}", _time(i)) for i in range(cap + 3))
        found = group(build(rows), "simulated")
        self.assertEqual(len(found.simulated), cap)
        self.assertEqual(found.simulated[0].file, f"reports/d{cap + 2}.dmp")
        self.assertEqual(found.simulated[-1].file, "reports/d3.dmp")
        self.assertEqual((found.simulated_hidden, found.count), (3, cap + 3))

    def test_a_simulated_dump_is_never_waiting(self) -> None:
        """Only Simulated counts a simulated dump; every other group stays empty."""
        model = build((sim_row("a", _time(0)),))
        for g in model.groups:
            with self.subTest(key=g.key):
                self.assertEqual(g.count, 1 if g.key == "simulated" else 0)

    def test_count_adds_listed_and_hidden_rows(self) -> None:
        """A group's count includes its simulated rows and its hidden ones."""
        view = SimulatedView("Sample", _time(0), "a.dmp")
        made = Group("simulated", "Simulated", simulated=(view,), simulated_hidden=4)
        self.assertEqual(made.count, 5)


class RenderTests(unittest.TestCase):
    """The Simulated panel's markup."""

    def page(self, made: Group) -> str:
        """The page for the empty model with *made* in place of its group."""
        return cs_page_cap.render_page(fx.with_group(fx.model(), made), ())

    def test_a_row_shows_process_time_file_and_why(self) -> None:
        """Each row: the process, the time, the file, then the fixed reason."""
        view = SimulatedView("Sample", _time(0), "reports/a.dmp")
        made = Group("simulated", "Simulated", simulated=(view,))
        panel = fx.panel(self.page(made), "simulated")
        self.assertIn(
            '<li class="sim"><span class="proc"><bdi>Sample</bdi></span>'
            f'<span class="time"><bdi>{_time(0)}</bdi></span>'
            '<span class="file"><bdi>reports/a.dmp</bdi></span>'
            f'<span class="reason">{_REASON}</span></li>',
            panel,
        )
        self.assertNotIn('class="earlier"', panel)
        self.assertNotIn('<h3 class="os">', panel)

    def test_every_field_is_escaped(self) -> None:
        """A hostile process, time or file is escaped, never markup."""
        hostile = '<b id="x">&'
        view = SimulatedView(hostile, hostile, hostile)
        panel = fx.panel(
            self.page(Group("simulated", "Simulated", simulated=(view,))), "simulated"
        )
        self.assertNotIn("<b ", panel)
        self.assertEqual(panel.count("&lt;b id=&quot;x&quot;&gt;&amp;"), 3)

    def test_a_long_field_is_clipped(self) -> None:
        """A process past the field cap is clipped, as every shown field is."""
        view = SimulatedView("p" * 1000, _time(0), "a.dmp")
        panel = fx.panel(
            self.page(Group("simulated", "Simulated", simulated=(view,))), "simulated"
        )
        self.assertNotIn("p" * 1000, panel)

    def test_hidden_rows_are_counted(self) -> None:
        """Below listed rows the rest read "and N more"; with none, "N files not shown"."""
        view = SimulatedView("Sample", _time(0), "a.dmp")
        listed = Group("simulated", "Simulated", simulated=(view,), simulated_hidden=5)
        panel = fx.panel(self.page(listed), "simulated")
        self.assertIn('<p class="earlier">and 5 more</p>', panel)
        for hidden, words in ((1, "1 file not shown"), (3, "3 files not shown")):
            with self.subTest(hidden=hidden):
                bare = Group("simulated", "Simulated", simulated_hidden=hidden)
                panel = fx.panel(self.page(bare), "simulated")
                self.assertIn(f'<p class="earlier">{words}</p>', panel)
                self.assertNotIn("more", panel)

    def test_an_empty_group_says_nothing_here(self) -> None:
        """With no dump the panel reads as every empty group does, its tab muted."""
        page = cs_page_cap.render_page(fx.model(), ())
        self.assertIn('<p class="empty">Nothing here.</p>', fx.panel(page, "simulated"))
        self.assertIn('<label class="tab zero" for="g-simulated">', page)


class CapTests(unittest.TestCase):
    """Under the byte cap Simulated loses its rows first."""

    def test_simulated_is_first_in_the_drop_order(self) -> None:
        """Simulated goes before Ignored; the rest keep their order."""
        self.assertEqual(cs_page_cap.DROP_ORDER[:2], ("simulated", "ignored"))

    def test_one_byte_over_drops_simulated_rows_before_ignored_loses_anything(
        self,
    ) -> None:
        """Simulated's rows go, counted; Ignored keeps its stack and signature list."""
        whole = cs_page_cap.render_page(fx.full_model(), fx.HEALTH)
        page = cs_page_cap.render_page(fx.full_model(), fx.HEALTH, cap=_size(whole) - 1)
        simulated = fx.panel(page, "simulated")
        self.assertIn(_DROPPED, simulated)
        self.assertNotIn(_SIM_ROW, simulated)
        count = len(fx.SIMULATED)
        self.assertIn(f'<p class="earlier">{count} files not shown</p>', simulated)
        self.assertIn(f'<span class="count">{count}</span>', page)
        ignored = fx.panel(page, "ignored")
        self.assertNotIn(_DROPPED, ignored)
        self.assertIn('class="siglist"', ignored)
        self.assertIn('class="stack"', ignored)


class WaitingTests(unittest.TestCase):
    """The waiting list never carries a simulated dump."""

    def test_only_simulated_rows_give_the_empty_sweeps_list(self) -> None:
        """A sweep of simulated dumps alone writes exactly the empty sweep's list."""
        rows = tuple(sim_row(f"d{i}", _time(i)) for i in range(3))
        self.assertEqual(
            waiting_document(build(rows), built=BUILT),
            waiting_document(build(()), built=BUILT),
        )

    def test_the_list_counts_no_simulated_group(self) -> None:
        """The groups the list counts are every group but Simulated."""
        document = json.loads(waiting_document(build(()), built=BUILT))
        keys = [k for k, _ in cs_page_model.GROUPS if k != "simulated"]
        self.assertEqual(list(document["groups"]), keys)


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest discovery
    unittest.main()

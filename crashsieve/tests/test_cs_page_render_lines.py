"""Tests for the sweep page's row lines: the growth line, long links, signals, hidden rows.

Every model is invented (`_cs_page_fixtures`); no report, store or status is read.
"""

from __future__ import annotations

import unittest
from dataclasses import replace
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import _cs_page_fixtures as fx  # noqa: E402 - needs the library path installed above
import cs_page_cap  # noqa: E402 - as above
import cs_page_rows  # noqa: E402 - as above
from cs_page_model import Group, SignatureView  # noqa: E402 - as above
from cs_page_text import FIELD_CAP  # noqa: E402 - as above

_WAITING = "Needs triage"
#: A no-break space: one raw character, six once shown spells it.
_NBSP = chr(0xA0)


def _waiting_page(*views: SignatureView, rows_hidden: int = 0) -> str:
    """The Waiting panel of a page whose Waiting group holds *views*."""
    group = Group("waiting", _WAITING, signatures=views, rows_hidden=rows_hidden)
    page = cs_page_cap.render_page(fx.with_group(fx.model(), group), ())
    return fx.panel(page, "waiting")


class GrowthTests(unittest.TestCase):
    """A grown lead shows its growth; only an unrecorded signature shows the command."""

    def setUp(self) -> None:
        """Render the full model once per test."""
        self.page = cs_page_cap.render_page(fx.full_model(), fx.HEALTH)

    def test_only_an_unrecorded_signature_shows_the_command(self) -> None:
        """The grown lead in Waiting has an entry, so it shows no record command."""
        waiting = fx.panel(self.page, "waiting")
        self.assertEqual(waiting.count('<pre class="cmd">'), 1)
        self.assertIn(f"--signature {fx.NEW_SIG} ", waiting)
        self.assertNotIn(f"--signature {fx.LEAD_SIG}", self.page)

    def test_a_grown_lead_in_waiting_shows_its_growth(self) -> None:
        """The lead's line names its count now and the mark it grew from."""
        waiting = fx.panel(self.page, "waiting")
        self.assertIn(
            '<p class="earlier growth">grew to 5 reports from 2 since its entry '
            "last changed</p>",
            waiting,
        )
        self.assertEqual(waiting.count("growth"), 1)

    def test_the_growth_line_is_only_in_waiting(self) -> None:
        """The same lead under Investigating shows no growth line."""
        lead = fx.signature(fx.LEAD_SIG, fx.entry("investigating"), 3, fx.LEAD_MARK)
        group = Group("investigating", "Investigating", signatures=(lead,))
        page = cs_page_cap.render_page(fx.with_group(fx.model(), group), ())
        self.assertNotIn("growth", page)

    def test_one_report_now_reads_singular(self) -> None:
        """A lead grown from none to one report reads "1 report"."""
        lead = replace(
            fx.signature(fx.LEAD_SIG, fx.entry("investigating")), count=1, grown_from=0
        )
        self.assertIn("grew to 1 report from 0 since", _waiting_page(lead))

    def test_a_known_signature_without_a_mark_shows_neither(self) -> None:
        """A known signature with no growth mark shows no command and no growth line."""
        known = fx.signature(fx.LEAD_SIG, fx.entry("investigating"))
        waiting = _waiting_page(known)
        self.assertNotIn('class="cmd"', waiting)
        self.assertNotIn("growth", waiting)


class LinkTests(unittest.TestCase):
    """Only a short web link is an anchor."""

    def _link_line(self, link: str) -> str:
        """The rendered link paragraph of a Waiting row whose entry holds *link*."""
        view = fx.signature(fx.LEAD_SIG, fx.entry("investigating", link))
        waiting = _waiting_page(view)
        start = waiting.index('<p class="link">')
        return waiting[start : waiting.index("</p>", start)]

    def test_a_link_at_the_field_cap_is_an_anchor(self) -> None:
        """A web link of exactly FIELD_CAP characters is still clickable."""
        lead = "https://example.invalid/"
        link = lead + "a" * (FIELD_CAP - len(lead))
        self.assertIn("<a href=", self._link_line(link))

    def test_a_link_past_the_field_cap_is_text_only(self) -> None:
        """A web link one character past FIELD_CAP is shown as text, never an anchor."""
        lead = "https://example.invalid/"
        link = lead + "a" * (FIELD_CAP + 1 - len(lead))
        line = self._link_line(link)
        self.assertNotIn("<a ", line)
        self.assertIn("<bdi>https://example.invalid/aaa", line)

    def test_a_short_link_whose_shown_form_is_long_is_text_only(self) -> None:
        """NBSP padding spelled out pushes the real host past the clip: no anchor."""
        link = "https://good.example" + _NBSP * 40 + "@evil.example/"
        self.assertLessEqual(len(link), FIELD_CAP)
        line = self._link_line(link)
        self.assertNotIn("<a ", line)

    def test_a_link_shown_at_exactly_the_field_cap_is_an_anchor(self) -> None:
        """A link whose shown form is exactly FIELD_CAP characters stays clickable."""
        lead = "https://good.example/" + _NBSP * 39
        self.assertIn("<a href=", self._link_line(lead + "x"))
        self.assertNotIn("<a ", self._link_line(lead + "xy"))


class BurstSignatureTests(unittest.TestCase):
    """One burst row lists at most BURST_SIGNATURES signatures, then counts the rest."""

    def _burst_panel(self, count: int) -> str:
        """The Waiting panel of a page holding one burst over *count* signatures."""
        sigs = tuple(f"{i:012x}" for i in range(count))
        burst = replace(fx.BURST, signatures=sigs)
        group = Group("waiting", _WAITING, bursts=(burst,))
        page = cs_page_cap.render_page(fx.with_group(fx.model(), group), ())
        return fx.panel(page, "waiting")

    def test_the_cap_is_twenty(self) -> None:
        self.assertEqual(cs_page_rows.BURST_SIGNATURES, 20)

    def test_signatures_past_the_cap_are_counted(self) -> None:
        cap = cs_page_rows.BURST_SIGNATURES
        panel = self._burst_panel(cap + 5)
        self.assertIn(f"<bdi>{cap - 1:012x}</bdi>", panel)
        self.assertNotIn(f"<bdi>{cap:012x}</bdi>", panel)
        self.assertIn(", and 5 more</span>", panel)

    def test_signatures_at_the_cap_are_all_listed(self) -> None:
        cap = cs_page_rows.BURST_SIGNATURES
        panel = self._burst_panel(cap)
        self.assertIn(f"<bdi>{cap - 1:012x}</bdi></span>", panel)
        self.assertNotIn("more</span>", panel)


class SignalTests(unittest.TestCase):
    """How a row shows its exception and signal."""

    def test_an_empty_signal_shows_the_exception_alone(self) -> None:
        """A hang with no signal has no slash and no empty part."""
        view = replace(fx.signature(fx.NEW_SIG, None), exception="hang", signal="")
        waiting = _waiting_page(view)
        self.assertIn('<span class="err"><bdi>hang</bdi>: ', waiting)
        self.assertNotIn(" / ", waiting)

    def test_a_signal_follows_the_exception(self) -> None:
        """With a signal, both parts show, slash-separated."""
        waiting = _waiting_page(fx.signature(fx.NEW_SIG, None))
        self.assertIn("<bdi>EXC_BAD_ACCESS / SIGSEGV</bdi>", waiting)


class HiddenRowTests(unittest.TestCase):
    """Rows past a group's cap are counted, never listed."""

    def test_hidden_rows_below_listed_rows_are_more(self) -> None:
        """One row listed and two hidden reads "and 2 more", and the tab counts three."""
        group = Group(
            "waiting",
            _WAITING,
            signatures=(fx.signature(fx.NEW_SIG, None),),
            rows_hidden=2,
        )
        page = cs_page_cap.render_page(fx.with_group(fx.model(), group), ())
        self.assertIn('<p class="earlier">and 2 more</p>', fx.panel(page, "waiting"))
        self.assertIn('<span class="count">3</span>', page)

    def test_hidden_rows_with_none_listed_are_not_shown(self) -> None:
        """With no row listed, the count reads "not shown", singular or plural."""
        for hidden, words in ((1, "1 row not shown"), (4, "4 rows not shown")):
            with self.subTest(hidden=hidden):
                waiting = _waiting_page(rows_hidden=hidden)
                self.assertIn(f'<p class="earlier">{words}</p>', waiting)
                self.assertNotIn("Nothing here.", waiting)


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest discovery
    unittest.main()

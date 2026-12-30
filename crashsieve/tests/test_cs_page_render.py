"""Tests for cs_page_render: the static sweep page, its policy, groups and byte cap.

Every model is invented (`_cs_page_fixtures`); no report, store or status is read.
"""

from __future__ import annotations

import base64
import hashlib
import unittest
from dataclasses import replace
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import _cs_page_fixtures as fx  # noqa: E402 - needs the library path installed above
import cs_page_cap  # noqa: E402 - as above
import cs_page_mark  # noqa: E402 - as above
import cs_page_record  # noqa: E402 - as above
import cs_page_render  # noqa: E402 - as above
import cs_page_rows  # noqa: E402 - as above
import cs_page_style  # noqa: E402 - as above
from cs_page_health import Health  # noqa: E402 - as above
from cs_page_model import GROUPS, Group  # noqa: E402 - as above
from cs_row import Unreadable  # noqa: E402 - as above

#: The arrow the page's muted lines use, from a first time to a last.
_ARROW = chr(0x2192)


class HeadTests(unittest.TestCase):
    """The fixed opening, the policy and the constant style block."""

    def test_the_file_opens_with_the_fixed_opening(self) -> None:
        """Doctype, charset and the policy come first, ahead of any data."""
        page = cs_page_cap.render_page(fx.model(), fx.HEALTH)
        self.assertTrue(page.startswith(cs_page_render.PAGE_OPENING))
        lines = page.splitlines()
        self.assertEqual(lines[0], "<!doctype html>")
        self.assertEqual(lines[1], '<html lang="en">')
        self.assertEqual(lines[2], "<head>")
        self.assertEqual(lines[3], '<meta charset="utf-8">')
        self.assertTrue(
            lines[4].startswith('<meta http-equiv="Content-Security-Policy"')
        )
        self.assertEqual(
            lines[5], '<meta name="generator" content="crashsieve sweep page">'
        )
        self.assertTrue(cs_page_render.PAGE_OPENING.endswith(lines[5] + "\n"))

    def test_the_head_carries_referrer_viewport_and_title(self) -> None:
        """After the opening: no-referrer, the viewport, the constant title."""
        page = cs_page_cap.render_page(fx.model(), fx.HEALTH)
        rest = page[len(cs_page_render.PAGE_OPENING) :].splitlines()
        self.assertEqual(rest[0], '<meta name="referrer" content="no-referrer">')
        self.assertIn('name="viewport"', rest[1])
        self.assertTrue(rest[2].startswith('<link rel="icon" href="data:'))
        self.assertEqual(rest[3], "<title>crashwarden sweep</title>")
        self.assertTrue(page.endswith("</body>\n</html>\n"))

    def test_the_head_links_the_small_app_icon(self) -> None:
        """The favicon is Crashwarden.app's small icon, inline as a data URI."""
        page = cs_page_cap.render_page(fx.model(), fx.HEALTH)
        self.assertIn(f'<link rel="icon" href="{cs_page_mark.favicon_href()}">', page)

    def test_the_policy_lets_only_a_data_image_load(self) -> None:
        """Nothing loads by default; an image may come only from a data URI."""
        policy = cs_page_render.policy()
        self.assertIn("img-src data:", policy)
        self.assertIn("default-src 'none'", policy)

    def test_the_policy_is_exactly_the_five_directives(self) -> None:
        """The policy string, with the style hash in its one source."""
        self.assertEqual(
            cs_page_render.policy(),
            f"default-src 'none'; style-src {cs_page_render.style_source()}; "
            "img-src data:; form-action 'none'; base-uri 'none'",
        )
        self.assertIn(cs_page_render.policy(), cs_page_render.PAGE_OPENING)

    def test_the_policy_hash_matches_the_shipped_style(self) -> None:
        """The hash in the policy is the hash of the style block as shipped."""
        page = cs_page_cap.render_page(fx.model(), fx.HEALTH)
        css = page.split("<style>", 1)[1].split("</style>", 1)[0]
        digest = base64.b64encode(hashlib.sha256(css.encode("utf-8")).digest()).decode(
            "ascii"
        )
        self.assertIn(f"style-src 'sha256-{digest}'", page)
        self.assertEqual(css, cs_page_style.STYLE)
        self.assertNotIn("</style", cs_page_style.STYLE.lower())

    def test_no_forbidden_element_or_attribute(self) -> None:
        """No script, form, base, iframe, inline style or refresh; one link, the icon."""
        page = cs_page_cap.render_page(fx.full_model(), fx.HEALTH).lower()
        for needle in (
            "<script",
            "<form",
            "<base",
            "<iframe",
            " style=",
            '<meta http-equiv="refresh',
        ):
            with self.subTest(needle=needle):
                self.assertNotIn(needle, page)
        self.assertEqual(page.count("<link"), 1)
        self.assertEqual(page.count('<link rel="icon" href="data:'), 1)

    def test_title_is_constant(self) -> None:
        """A hostile build time or archive never reaches the title."""
        hostile = fx.model_with("</title><b>x</b>")
        page = cs_page_cap.render_page(hostile, fx.HEALTH)
        self.assertEqual(cs_page_render.TITLE, "crashwarden sweep")
        self.assertEqual(page.count("<title>"), 1)
        self.assertIn("<title>crashwarden sweep</title>", page)

    def test_the_style_has_a_rule_per_group(self) -> None:
        """Each group's panel, highlight and focus rules are in the constant style."""
        for key, _ in GROUPS:
            with self.subTest(key=key):
                self.assertIn(f"#g-{key}:checked ~ main #p-{key}", cs_page_style.STYLE)
                self.assertIn(
                    f'#g-{key}:checked ~ nav label[for="g-{key}"]', cs_page_style.STYLE
                )
                self.assertIn(
                    f'#g-{key}:focus-visible ~ nav label[for="g-{key}"]',
                    cs_page_style.STYLE,
                )
        self.assertTrue(cs_page_style.STYLE.isascii())


class SidebarTests(unittest.TestCase):
    """The header, the group inputs, the health rows and the tabs."""

    def test_the_header_shows_build_time_and_archive(self) -> None:
        """Built on its own line under the title, then swept; each value isolated."""
        page = cs_page_cap.render_page(fx.model(), fx.HEALTH)
        self.assertIn(
            f'<header class="top"><h1>{cs_page_mark.MARK}crashwarden</h1>'
            '<p class="built">Built <bdi>2021-03-06 07:08 +0000</bdi></p>'
            '<p class="swept">Swept <bdi>samples/archive</bdi></p></header>',
            page,
        )

    def test_several_archives_are_listed_and_none_says_so(self) -> None:
        """Two archive folders are comma-joined; an empty archive reads as none."""
        two = replace(fx.model(), archive=("a", "b"))
        self.assertIn(
            "Swept <bdi>a</bdi>, <bdi>b</bdi></p>", cs_page_cap.render_page(two, ())
        )
        none = replace(fx.model(), archive=())
        self.assertIn("Swept no archive</p>", cs_page_cap.render_page(none, ()))

    def test_waiting_is_checked_and_every_group_has_input_label_and_panel(self) -> None:
        """One input, label and panel per group, in order; only waiting is checked."""
        page = cs_page_cap.render_page(fx.model(), fx.HEALTH)
        self.assertIn(
            '<input type="radio" name="group" id="g-waiting" class="tab-input" checked>',
            page,
        )
        self.assertEqual(page.count(" checked>"), 1)
        positions = []
        for key, title in GROUPS:
            with self.subTest(key=key):
                self.assertIn(f'id="g-{key}" class="tab-input"', page)
                self.assertIn(
                    f'for="g-{key}"><span class="tname">{title}</span> ', page
                )
                self.assertIn(
                    f'<section class="panel" id="p-{key}"><h2>{title}</h2>', page
                )
                positions.append(page.index(f'id="p-{key}"'))
        self.assertEqual(positions, sorted(positions))
        # The LAST input must precede the sidebar, or its sibling rules cannot reach it.
        self.assertLess(page.index('id="g-simulated"'), page.index("<nav"))
        self.assertLess(page.index("</nav>"), page.index("<main>"))

    def test_counts_in_the_sidebar(self) -> None:
        """Each tab counts its group's rows, a burst and hidden files included."""
        page = cs_page_cap.render_page(fx.full_model(), fx.HEALTH)
        expected = {"waiting": 3, "investigating": 1, "unreadable": 2, "ignored": 1}
        for key, count in expected.items():
            with self.subTest(key=key):
                self.assertRegex(
                    page,
                    rf'<label class="tab" for="g-{key}"><span class="tname">[^<]*</span> '
                    rf'<span class="count">{count}</span></label>',
                )

    def test_a_zero_count_group_is_marked_zero(self) -> None:
        """An empty group's tab carries the zero class; a group with rows does not."""
        page = cs_page_cap.render_page(fx.model(), ())
        for key, _ in GROUPS:
            with self.subTest(key=key):
                self.assertIn(f'<label class="tab zero" for="g-{key}">', page)
        full = cs_page_cap.render_page(fx.full_model(), ())
        self.assertNotIn("tab zero", full)

    def test_the_tabs_sit_in_one_wrapper(self) -> None:
        """The labels share one wrapper, so a phone-width page can wrap them as pills."""
        page = cs_page_cap.render_page(fx.model(), ())
        tabs = page.split('<div class="tabs">', 1)[1].split("</div>", 1)[0]
        self.assertEqual(tabs.count("<label "), len(GROUPS))

    def test_health_rows_carry_class_and_spoken_word(self) -> None:
        """Each code maps to its class and its screen-reader word."""
        page = cs_page_cap.render_page(fx.model(), fx.HEALTH)
        self.assertIn(
            '<li class="h h0"><span class="hhead"><span class="dot"></span>'
            '<span class="hname">crashkeep</span> <span class="state">Healthy</span>'
            '</span><span class="hline"><bdi>crashkeep: healthy, last run an invented '
            "minute ago</bdi></span></li>",
            page,
        )
        self.assertIn('<li class="h h1">', page)
        self.assertIn('<span class="state">Needs a look</span>', page)
        self.assertIn('<li class="h h2">', page)
        self.assertIn('<span class="state">Cannot judge</span>', page)
        self.assertNotIn('class="sr"', page)

    def test_an_off_row_has_its_own_word_and_class(self) -> None:
        """An agent switched off is Off, never Healthy, and is not opened for a look."""
        row = Health("crashkeep", 0, "crashkeep: off (switched off)", "x.py", off=True)
        page = cs_page_cap.render_page(fx.model(), (row,))
        self.assertIn(
            '<li class="h hoff"><span class="hhead"><span class="dot"></span>'
            '<span class="hname">crashkeep</span> <span class="state">Off</span>'
            '</span><span class="hline"><bdi>crashkeep: off (switched off)</bdi>'
            "</span></li>",
            page,
        )
        self.assertNotIn("Healthy", page)

    def test_a_waiting_row_has_its_own_word_and_no_problem_color(self) -> None:
        """An agent too slow to answer is Waiting, and is not opened for a look."""
        row = Health("crashkeep", 75, "status did not answer in time", "x.py")
        page = cs_page_cap.render_page(fx.model(), (row,))
        self.assertIn(
            '<li class="h hwait"><span class="hhead"><span class="dot"></span>'
            '<span class="hname">crashkeep</span> <span class="state">Waiting</span>'
            '</span><span class="hline"><bdi>status did not answer in time</bdi>'
            "</span></li>",
            page,
        )
        self.assertNotIn("Cannot judge", page)

    def test_an_unknown_health_code_cannot_be_judged(self) -> None:
        """A code outside 0 to 2 is shown as cannot judge, never as a new class."""
        page = cs_page_cap.render_page(fx.model(), (Health("crashkeep", 7, "odd"),))
        self.assertIn('<li class="h h2">', page)
        self.assertIn('<span class="state">Cannot judge</span>', page)

    def test_a_long_health_line_is_capped_at_the_status_cap(self) -> None:
        """A status line past STATUS_CAP is clipped with the mark."""
        long_line = "x" * 400
        page = cs_page_cap.render_page(fx.model(), (Health("crashkeep", 0, long_line),))
        self.assertIn("<bdi>" + "x" * 254 + chr(0x2026) + "</bdi>", page)

    def test_no_health_rows_is_an_empty_list(self) -> None:
        """With no rows the health list is present and empty."""
        page = cs_page_cap.render_page(fx.model(), ())
        self.assertIn('<ul class="health"></ul>', page)


class RowTests(unittest.TestCase):
    """Signature, burst and unreadable rows."""

    def setUp(self) -> None:
        """Render the full model once per test."""
        self.page = cs_page_cap.render_page(fx.full_model(), fx.HEALTH)

    def test_a_signature_row_shows_its_summary_fields(self) -> None:
        """Size, process, path, the error line, the count, the seen times, the label."""
        waiting = fx.panel(self.page, "waiting")
        self.assertIn(
            '<details class="sig"><summary><span class="line1">'
            '<span class="size size-high">High</span> '
            '<span class="party party-third">3rd-party</span> <span class="proc">',
            waiting,
        )
        self.assertIn('</span></span><span class="err">', waiting)
        self.assertIn(
            '</span><span class="line2"><span class="path">'
            "<bdi>/opt/sample/bin/samplecrash</bdi></span>",
            waiting,
        )
        self.assertIn("<bdi>EXC_BAD_ACCESS / SIGSEGV</bdi>", waiting)
        self.assertIn('<span class="pill">2 reports</span>', waiting)
        self.assertIn(
            f"first <bdi>2021-03-04 05:06 +0000</bdi> {_ARROW} last "
            "<bdi>2021-03-04 05:07 +0000</bdi>",
            waiting,
        )
        self.assertIn(
            '<span class="chip label"><bdi>an invented investigating label</bdi></span>',
            waiting,
        )
        self.assertIn("<bdi>an invented investigating summary</bdi>", waiting)

    def test_one_report_is_singular(self) -> None:
        """A count of one reads "1 report"."""
        view = replace(fx.signature("0000000000ff", None), count=1)
        group = Group("waiting", "Needs triage", signatures=(view,))
        page = cs_page_cap.render_page(fx.with_group(fx.model(), group), ())
        self.assertIn(">1 report<", page)

    def test_an_unrecorded_signature_has_no_label_summary_or_link(self) -> None:
        """A row with no entry shows no store fields."""
        view = fx.signature(fx.NEW_SIG, None)
        group = Group("waiting", "Needs triage", signatures=(view,))
        page = fx.panel(
            cs_page_cap.render_page(fx.with_group(fx.model(), group), ()), "waiting"
        )
        for cls in ("chip label", "summary", "link"):
            with self.subTest(cls=cls):
                self.assertNotIn(f'class="{cls}"', page)

    def test_reports_list_time_file_termination_and_frames(self) -> None:
        """Each report is an item, its frames an ordered list."""
        view = fx.signature(fx.NEW_SIG, None)
        group = Group("waiting", "Needs triage", signatures=(view,))
        page = cs_page_cap.render_page(fx.with_group(fx.model(), group), ())
        waiting = fx.panel(page, "waiting")
        self.assertIn('<ol class="reports"><li>', waiting)
        self.assertIn("<bdi>older.ips</bdi>", waiting)
        self.assertIn("<bdi>SIGNAL 11 Segmentation fault</bdi>", waiting)
        self.assertIn(
            '<ol class="frames"><li><bdi>libsample.dylib sample_alloc</bdi></li>',
            waiting,
        )
        self.assertNotIn('class="earlier"', waiting)

    def test_earlier_reports_are_counted(self) -> None:
        """A signature with reports past the cap says how many more."""
        investigating = fx.panel(self.page, "investigating")
        self.assertNotIn('class="earlier"', investigating)
        self.assertIn(
            '<p class="earlier">and 3 earlier reports</p>',
            fx.panel(self.page, "waiting"),
        )

    def test_one_earlier_report_is_singular(self) -> None:
        """One earlier report reads singular."""
        view = fx.signature("0000000000ff", None, earlier=1)
        group = Group("waiting", "Needs triage", signatures=(view,))
        page = cs_page_cap.render_page(fx.with_group(fx.model(), group), ())
        self.assertIn('<p class="earlier">and 1 earlier report</p>', page)

    def test_a_frame_is_capped_at_the_frame_cap(self) -> None:
        """A frame keeps up to FRAME_CAP characters, past the field cap."""
        report = fx.ReportView("t", "f", "x", ("y" * 600,))
        view = replace(fx.signature(fx.NEW_SIG, None), reports=(report,))
        group = Group("waiting", "Needs triage", signatures=(view,))
        page = cs_page_cap.render_page(fx.with_group(fx.model(), group), ())
        self.assertIn("<bdi>" + "y" * 511 + chr(0x2026) + "</bdi>", page)

    def test_an_https_link_is_an_anchor_and_a_file_link_is_text(self) -> None:
        """Only an http or https link is clickable, and it leaks no referrer."""
        self.assertIn(
            f'<a href="{fx.HTTPS_LINK}" rel="noreferrer noopener"><bdi>{fx.HTTPS_LINK}</bdi></a>',
            fx.panel(self.page, "reported"),
        )
        worth = fx.panel(self.page, "worth")
        self.assertIn(f"<bdi>{fx.FILE_LINK}</bdi>", worth)
        self.assertNotIn("<a ", worth)

    def test_link_schemes(self) -> None:
        """Scheme case, a leading space, javascript and a bad host decide the anchor."""
        cases = {
            "HTTP://example.invalid/x": True,
            "http://example.invalid/x": True,
            " http://example.invalid/x": False,
            "javascript:alert(1)": False,
            "http://[example.invalid/x": False,
            "example.invalid/x": False,
        }
        for link, anchored in cases.items():
            with self.subTest(link=link):
                self.assertEqual(cs_page_rows.is_web_link(link), anchored)

    def test_an_anchor_href_is_percent_encoded(self) -> None:
        """Spaces, quotes, controls and a lone surrogate leave the href encoded."""
        link = 'http://example.invalid/a b"<' + chr(0) + chr(0xD800)
        href = cs_page_rows.web_href(link)
        self.assertEqual(href, "http://example.invalid/a%20b%22%3C%00%ED%A0%80")

    def test_an_empty_link_is_not_shown(self) -> None:
        """An entry with no link shows no link line."""
        self.assertNotIn('class="link"', fx.panel(self.page, "fixed"))

    def test_the_record_command_quotes_placeholders(self) -> None:
        """Only a twelve-digit lowercase hex signature gets a command."""
        self.assertIsNotNone(cs_page_record.record_command("0123456789ab"))
        for bad in (
            "0123456789AB",
            "0123456789a",
            "0123456789abc",
            "0123456789a;",
            "0123456789ab\n",
        ):
            with self.subTest(bad=bad):
                self.assertIsNone(cs_page_record.record_command(bad))

    def test_only_waiting_rows_show_the_command(self) -> None:
        """The unrecorded Waiting row carries the escaped command; no other row does."""
        waiting = fx.panel(self.page, "waiting")
        self.assertIn(
            '<pre class="cmd">python crashsieve.py --mode record \\\n'
            "  --store &#x27;&lt;store&gt;&#x27; \\\n"
            f"  --signature {fx.NEW_SIG} \\\n  --entry &#x27;&lt;short-name&gt;&#x27;",
            waiting,
        )
        self.assertEqual(waiting.count("--mode record"), 1)
        self.assertEqual(self.page.count("--mode record"), 1)

    def test_a_waiting_row_with_a_bad_signature_has_no_command(self) -> None:
        """A signature that is not twelve hex digits shows no command at all."""
        view = fx.signature("not-a-sig", None)
        group = Group("waiting", "Needs triage", signatures=(view,))
        page = cs_page_cap.render_page(fx.with_group(fx.model(), group), ())
        self.assertNotIn('class="cmd"', page)
        self.assertNotIn('class="record"', page)

    def test_a_burst_row(self) -> None:
        """Process, build, start to end, then its signatures."""
        waiting = fx.panel(self.page, "waiting")
        self.assertIn(
            '<div class="burst"><span class="line1"><span class="chip warn">'
            'Suspect burst</span> <span class="proc"><bdi>samplecrash</bdi></span></span>'
            '<span class="line2">build <span class="build"><bdi>1.0 (1)</bdi></span>',
            waiting,
        )
        self.assertIn(
            f"<bdi>2021-03-04 05:06:07.0000 +0000</bdi> {_ARROW} "
            "<bdi>2021-03-04 05:08:00.0000 +0000</bdi>",
            waiting,
        )
        self.assertIn(f"<bdi>{fx.NEW_SIG}</bdi>, <bdi>{fx.LEAD_SIG}</bdi>", waiting)

    def test_unreadable_rows_show_file_and_reason(self) -> None:
        """Each unreadable file is an item: file, then reason."""
        unreadable = fx.panel(self.page, "unreadable")
        self.assertIn(
            '<li class="bad"><span class="file"><bdi>bad-one.ips</bdi></span>'
            '<span class="reason"><bdi>not JSON</bdi></span></li>',
            unreadable,
        )
        self.assertNotIn('class="earlier"', unreadable)

    def test_hidden_unreadable_files_are_counted(self) -> None:
        """Files past the row cap are counted, not listed."""
        group = Group(
            "unreadable",
            "Unreadable",
            unreadable=(Unreadable("a", "b"),),
            unreadable_hidden=5,
        )
        page = cs_page_cap.render_page(fx.with_group(fx.model(), group), ())
        self.assertIn('<p class="earlier">and 5 more</p>', fx.panel(page, "unreadable"))
        self.assertIn('<span class="count">6</span>', page)

    def test_hidden_unreadable_files_with_no_rows_are_not_shown(self) -> None:
        """With no row listed, the count reads "not shown", never "and N more"."""
        for hidden, words in ((1, "1 file not shown"), (3, "3 files not shown")):
            with self.subTest(hidden=hidden):
                group = Group("unreadable", "Unreadable", unreadable_hidden=hidden)
                page = cs_page_cap.render_page(fx.with_group(fx.model(), group), ())
                unreadable = fx.panel(page, "unreadable")
                self.assertIn(f'<p class="earlier">{words}</p>', unreadable)
                self.assertNotIn("more", unreadable)

    def test_empty_groups_say_nothing_here(self) -> None:
        """A group with no rows says so; a group with rows does not."""
        empty = cs_page_cap.render_page(fx.model(), ())
        for key, _ in GROUPS:
            with self.subTest(key=key):
                self.assertIn(
                    '<p class="empty">Nothing here.</p>', fx.panel(empty, key)
                )
        self.assertNotIn('class="empty"', self.page)


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest discovery
    unittest.main()

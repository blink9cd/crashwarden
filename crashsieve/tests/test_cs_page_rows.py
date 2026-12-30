"""Tests for the sweep page's rows: error lines, sizes, stacks, OS sections, entries.

Every model is invented (`_cs_page_fixtures`); no report, store or status is read.
"""

from __future__ import annotations

import shlex
import unittest
from dataclasses import replace
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import _cs_page_fixtures as fx  # noqa: E402 - needs the library path installed above
import cs_page_cap  # noqa: E402 - as above
import cs_page_record  # noqa: E402 - as above
import cs_page_style  # noqa: E402 - as above
import cs_store  # noqa: E402 - as above
from cs_page_health import Health  # noqa: E402 - as above
from cs_page_model import BurstView, Group, SignatureView  # noqa: E402 - as above

_DOT = chr(0xB7)


def _waiting(*views: SignatureView, bursts: tuple[BurstView, ...] = ()) -> str:
    """The Waiting panel of a page whose Waiting holds *views* and *bursts*."""
    group = Group("waiting", "Needs triage", signatures=views, bursts=bursts)
    page = cs_page_cap.render_page(fx.with_group(fx.model(), group), ())
    return fx.panel(page, "waiting")


class SignatureRowTests(unittest.TestCase):
    """A signature row's error line, size, launcher, stack and reports toggle."""

    def test_the_summary_shows_the_size_and_the_error_line(self) -> None:
        panel = _waiting(fx.signature(fx.NEW_SIG, None))
        self.assertIn('<span class="size size-high">High</span>', panel)
        self.assertIn(
            '<span class="err"><bdi>EXC_BAD_ACCESS / SIGSEGV</bdi>: '
            f"<bdi>{fx.DETAIL}</bdi></span>",
            panel,
        )

    def test_an_error_without_detail_or_any_field(self) -> None:
        bare = replace(fx.signature(fx.NEW_SIG, None), detail="", size="Small")
        panel = _waiting(bare)
        self.assertIn(
            '<span class="err"><bdi>EXC_BAD_ACCESS / SIGSEGV</bdi></span>', panel
        )
        self.assertIn('<span class="size size-small">Small</span>', panel)
        blank = replace(bare, exception="", signal="")
        self.assertNotIn('class="err"', _waiting(blank))

    def test_a_launcher_is_tagged(self) -> None:
        view = replace(fx.signature(fx.NEW_SIG, None), launched_by="samplelauncher")
        self.assertIn(
            '<span class="chip launched">launched by <bdi>samplelauncher</bdi></span>',
            _waiting(view),
        )
        self.assertNotIn("launched by", _waiting(fx.signature(fx.NEW_SIG, None)))

    def test_the_sample_stack_is_a_small_list(self) -> None:
        panel = _waiting(fx.signature(fx.NEW_SIG, None))
        self.assertIn(
            '<p class="caption">Sample stack, newest report</p>\n<ol class="stack">'
            "<li><bdi>libsample.dylib:sample_alloc</bdi></li>"
            "<li><bdi>samplecrash:main</bdi></li></ol>",
            panel,
        )
        no_stack = replace(fx.signature(fx.NEW_SIG, None), stack=())
        self.assertNotIn('class="stack"', _waiting(no_stack))

    def test_every_report_sits_behind_a_toggle(self) -> None:
        panel = _waiting(fx.signature(fx.NEW_SIG, None))
        self.assertIn(
            '<details class="all"><summary>All 2 reports</summary>\n<ol class="reports">',
            panel,
        )
        one = replace(fx.signature(fx.NEW_SIG, None), count=1)
        self.assertIn("<summary>All 1 report</summary>", _waiting(one))


class OsSectionTests(unittest.TestCase):
    """Each tab lists its rows under one heading per OS family, in a fixed order."""

    def test_waiting_sections_in_family_order_then_bursts(self) -> None:
        phone = replace(fx.signature("0000000000aa", None), os="iOS")
        mac = fx.signature(fx.NEW_SIG, None)
        panel = _waiting(phone, mac, bursts=(fx.BURST,))
        mac_at = panel.index(f'<h3 class="os">macOS {_DOT} 1</h3>')
        phone_at = panel.index(f'<h3 class="os">iOS {_DOT} 1</h3>')
        bursts_at = panel.index(f'<h3 class="os">Suspect bursts {_DOT} 1</h3>')
        self.assertLess(mac_at, phone_at)
        self.assertLess(phone_at, bursts_at)
        self.assertLess(panel.index("0000000000aa"), bursts_at)

    def test_an_entry_tab_sections_its_entries(self) -> None:
        page = cs_page_cap.render_page(fx.full_model(), ())
        self.assertIn(f'<h3 class="os">macOS {_DOT} 1</h3>', fx.panel(page, "reported"))


class EntryRowTests(unittest.TestCase):
    """A verdict tab's row stands for one store entry on one OS."""

    def _panel(self, hidden: int = 0) -> str:
        row = fx.entry_row(
            "reported", fx.HTTPS_LINK, ("000000000001", "000000000002"), hidden
        )
        group = Group("reported", "Reported", entries=(row,))
        page = cs_page_cap.render_page(fx.with_group(fx.model(), group), ())
        return fx.panel(page, "reported")

    def test_the_summary_names_the_entry_its_counts_and_newest_error(self) -> None:
        panel = self._panel()
        self.assertIn('<details class="sig entry"><summary>', panel)
        self.assertIn('<span class="size size-high">High</span>', panel)
        self.assertIn(
            '<span class="proc"><bdi>an invented reported label</bdi></span>', panel
        )
        self.assertIn(
            "4 reports in 2 signatures "
            f"{_DOT} last seen <bdi>2021-03-04 05:07 +0000</bdi>",
            panel,
        )
        self.assertIn(f"<bdi>{fx.DETAIL}</bdi>", panel)
        self.assertIn("<bdi>an invented reported summary</bdi>", panel)
        self.assertIn('<a href="https://example.invalid/issues/1"', panel)
        self.assertIn('<ol class="stack">', panel)
        self.assertNotIn('class="reports"', panel)

    def test_the_signatures_list_and_its_hidden_count(self) -> None:
        panel = self._panel(hidden=3)
        self.assertIn('<p class="caption">Signatures</p>\n<ul class="siglist">', panel)
        self.assertIn(
            '<li><span class="size size-high">High</span> '
            '<span class="party party-third">3rd-party</span> '
            '<span class="proc"><bdi>samplecrash</bdi></span> '
            f'<span class="pill">2 reports</span> {_DOT} '
            f"<bdi>EXC_BAD_ACCESS / SIGSEGV</bdi> {_DOT} last seen "
            "<bdi>2021-03-04 05:07 +0000</bdi></li>",
            panel,
        )
        self.assertIn('<p class="earlier">and 3 more</p>', panel)
        self.assertNotIn("more</p>", self._panel())

    def test_one_signature_is_singular(self) -> None:
        row = fx.entry_row("reported")
        group = Group("reported", "Reported", entries=(row,))
        page = cs_page_cap.render_page(fx.with_group(fx.model(), group), ())
        self.assertIn("2 reports in 1 signature ", fx.panel(page, "reported"))

    def test_first_party_pill_shows_distinct_class_and_label(self) -> None:
        apple_view = replace(fx.signature(fx.NEW_SIG, None), party="first-party-apple")
        self.assertIn(
            '<span class="party party-first">1st-party (Apple)</span>',
            _waiting(apple_view),
        )
        ms_view = replace(fx.signature(fx.NEW_SIG, None), party="first-party-microsoft")
        self.assertIn(
            '<span class="party party-first">1st-party (Microsoft)</span>',
            _waiting(ms_view),
        )

    def test_entry_tabs_count_entries(self) -> None:
        page = cs_page_cap.render_page(fx.full_model(), ())
        self.assertIn(
            '<label class="tab" for="g-reported"><span class="tname">Reported</span> '
            '<span class="count">1</span></label>',
            page,
        )


class RecordBoxTests(unittest.TestCase):
    """An unrecorded signature's guided record box."""

    def test_the_command_puts_one_option_per_line(self) -> None:
        self.assertEqual(
            cs_page_record.record_command("0123456789ab"),
            "python crashsieve.py --mode record \\\n"
            "  --store '<store>' \\\n"
            "  --signature 0123456789ab \\\n"
            "  --entry '<short-name>' \\\n"
            "  --verdict '<verdict>' \\\n"
            "  --label '<one line naming the crash>' \\\n"
            "  --summary '<what you found>'",
        )
        for bad in ("0123456789AB", "0123456789a", "0123456789ab; rm", ""):
            with self.subTest(bad=bad):
                self.assertIsNone(cs_page_record.record_command(bad))

    def test_the_record_command_names_the_store_quoted(self) -> None:
        """The store the page was built with, single-quoted, a quote inside it too."""
        for store in (
            "/invented/store.toml",
            "/invented/it's a store.toml",
            '/invented/$HOME `x` \\ "q".toml',
        ):
            with self.subTest(store=store):
                command = cs_page_record.record_command("0123456789ab", store)
                assert command is not None
                self.assertIn("--store '", command)
                argv = shlex.split(command)
                self.assertEqual(argv[argv.index("--store") + 1], store)

    def test_the_record_command_without_a_store_has_its_placeholder(self) -> None:
        command = cs_page_record.record_command("0123456789ab")
        assert command is not None
        self.assertIn("  --store '<store>' \\\n", command)

    def test_a_store_path_unfit_to_show_is_the_placeholder(self) -> None:
        """A hidden character, or a path past the cap, is never pasted as is."""
        for store in (
            "/invented/\u202estore.toml",
            "/invented/a\nb.toml",
            "/" + "x" * cs_page_record.STORE_CAP,
        ):
            with self.subTest(store=store[:20]):
                command = cs_page_record.record_command("0123456789ab", store)
                assert command is not None
                self.assertIn("--store '<store>'", command)

    def test_a_store_path_at_the_cap_is_named(self) -> None:
        store = "/" + "x" * (cs_page_record.STORE_CAP - 1)
        command = cs_page_record.record_command("0123456789ab", store)
        assert command is not None
        self.assertIn(f"--store '{store}'", command)

    def test_a_waiting_row_names_its_views_store_escaped(self) -> None:
        view = replace(fx.signature(fx.NEW_SIG, None), record_store="/a/b's <s>")
        group = Group("waiting", "Needs triage", signatures=(view,))
        page = cs_page_cap.render_page(fx.with_group(fx.model(), group), ())
        self.assertIn("--store &#x27;/a/b&#x27;\\&#x27;&#x27;s &lt;s&gt;&#x27;", page)

    def test_every_verdict_has_words_in_tab_order(self) -> None:
        self.assertEqual(set(cs_page_record.VERDICT_WORDS), set(cs_store.VERDICTS))
        self.assertEqual(
            cs_page_record.verdicts_in_order(),
            (
                "open-lead",
                "candidate",
                "filed",
                "fixed-upstream",
                "ours",
                "not-worth-reporting",
            ),
        )

    def test_the_box_explains_shows_the_command_and_the_verdicts(self) -> None:
        panel = _waiting(fx.signature(fx.NEW_SIG, None))
        self.assertIn('<div class="record"><h4>Not recorded yet</h4>', panel)
        self.assertIn("so it leaves Needs triage and alerts stop for it", panel)
        self.assertIn(
            '<pre class="cmd">python crashsieve.py --mode record \\\n'
            "  --store &#x27;&lt;store&gt;&#x27; \\\n"
            f"  --signature {fx.NEW_SIG} \\\n"
            "  --entry &#x27;&lt;short-name&gt;&#x27;",
            panel,
        )
        self.assertIn("<li><code>open-lead</code> investigating</li>", panel)
        self.assertIn("<li><code>ours</code> our own code or test</li>", panel)
        self.assertEqual(panel.count('class="record"'), 1)

    def test_a_recorded_or_badly_named_signature_has_no_box(self) -> None:
        lead = fx.signature(fx.LEAD_SIG, fx.entry("investigating"), grown_from=1)
        self.assertNotIn('class="record"', _waiting(lead))
        odd = fx.signature("NOT-A-SIG", None)
        self.assertNotIn('class="record"', _waiting(odd))


class HealthTests(unittest.TestCase):
    """A health row that is not healthy opens to its full line and how to check it."""

    def test_an_unhealthy_row_expands_and_a_healthy_one_does_not(self) -> None:
        page = cs_page_cap.render_page(fx.model(), fx.HEALTH)
        self.assertIn(
            '<li class="h h1"><details><summary><span class="dot"></span>'
            '<span class="hname">devicepull</span> '
            '<span class="state">Needs a look</span></summary>',
            page,
        )
        self.assertIn(
            '<p class="caption">Check it:</p>\n'
            '<pre class="cmd"><bdi>python devicepull.py --mode status</bdi></pre>',
            page,
        )
        self.assertIn("python crashsieve.py --mode status", page)
        self.assertNotIn("python crashkeep.py", page)
        # A bare python3 may be an older system interpreter than the suite's floor, so the
        # hint names the interpreter the way every documented command does.
        self.assertNotIn("python3 devicepull.py", page)
        self.assertIn('<li class="h h0"><span class="hhead">', page)

    def test_the_full_line_passes_the_status_cap_up_to_its_own(self) -> None:
        long_line = "x" * 400
        rows = (Health("devicepull", 1, long_line, "devicepull.py"),)
        page = cs_page_cap.render_page(fx.model(), rows)
        self.assertIn(f'<p class="hline"><bdi>{long_line}</bdi></p>', page)
        huge = (Health("devicepull", 1, "y" * 9000, "devicepull.py"),)
        page = cs_page_cap.render_page(fx.model(), huge)
        self.assertNotIn("y" * 9000, page)
        self.assertIn(chr(0x2026) + "</bdi></p>", page)

    def test_a_row_without_a_script_shows_no_command(self) -> None:
        page = cs_page_cap.render_page(fx.model(), (Health("crashkeep", 2, "odd"),))
        self.assertIn('<span class="state">Cannot judge</span>', page)
        self.assertNotIn("Check it:", page)


class WrapTests(unittest.TestCase):
    """Nothing on the page scrolls sideways, and nothing selects itself."""

    def test_the_style_wraps_commands_and_drops_user_select(self) -> None:
        self.assertNotIn("user-select", cs_page_style.STYLE)
        self.assertNotIn("overflow-x", cs_page_style.STYLE)
        self.assertNotIn("white-space: pre;", cs_page_style.STYLE)
        self.assertIn("white-space: pre-wrap", cs_page_style.STYLE)


if __name__ == "__main__":
    unittest.main()

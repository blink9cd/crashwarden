"""Tests for the sweep page's buckets: the three-way split, the two groups, waiting.json.

The invented archive (`_cs_bucket_fixtures`) holds a wild pair, a `lab` report, a claimed
`fuzz` report, and a silent `build` report. With rules, Needs triage keeps the headline
signatures, "Lab and agent runs" the quiet ones, and "Silent buckets" only counts the
silent ones. With no rules the page is exactly as before: the goldens hold that.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_page_cap  # noqa: E402 - needs the library path installed above
import cs_page_render  # noqa: E402 - as above
import cs_page_style  # noqa: E402 - as above
from _cs_bucket_fixtures import RULES, write_archive  # noqa: E402 - as above
from _cs_page_fixtures import HEALTH  # noqa: E402 - as above
from cs_alert_record import AlertRecord  # noqa: E402 - as above
from cs_buckets import Bucket  # noqa: E402 - as above
from cs_group import Burst  # noqa: E402 - as above
from cs_page_model import (  # noqa: E402 - as above
    BUCKET_GROUPS,
    GROUPS,
    LAB_AGENT,
    SILENT_BUCKETS,
    WAITING,
    BucketCount,
    Group,
    PageModel,
    build_model,
)
from cs_store import Entry, Store  # noqa: E402 - as above
from cs_sweep import Sweep, sweep  # noqa: E402 - as above
from cs_waiting import waiting_document  # noqa: E402 - as above

_BUILT = datetime(2021, 3, 6, 7, 8, tzinfo=timezone.utc)
#: A claim link that would break the markup if it reached the page unescaped.
_HOSTILE_LINK = 'bug_reports/<b>"x"</b>/'
#: What a panel says when the cap dropped its report details.
_DROPPED = "Report details left out"


def _group(model: PageModel, key: str) -> Group:
    """The model's group `key`."""
    (group,) = [g for g in model.groups if g.key == key]
    return group


def _processes(group: Group) -> list[str]:
    """The processes of the group's listed signatures, in order."""
    return [view.process for view in group.signatures]


def _panel(page: str, key: str) -> str:
    """The markup of group `key`'s panel in `page`."""
    return page.split(f'id="p-{key}"', 1)[1].split("</section>", 1)[0]


class _BucketCase(unittest.TestCase):
    """The invented archive swept with and without the invented rules."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        write_archive(self.root)
        self.ruled = sweep([self.root], since=None, rules=RULES)
        self.plain = sweep([self.root], since=None)

    def model(self, result: Sweep, store: Store | None = None) -> PageModel:
        """The page model for `result`, with an empty store unless one is given."""
        return build_model(
            result,
            Store(()) if store is None else store,
            AlertRecord(),
            built=_BUILT,
            archive=(str(self.root),),
        )


class SplitTests(_BucketCase):
    """Each unrecorded signature goes to the group its bucket's display names."""

    def test_no_rules_keeps_the_nine_groups(self) -> None:
        """A sweep with no rules has exactly today's groups, in today's order."""
        keys = [g.key for g in self.model(self.plain).groups]
        self.assertEqual(keys, [key for key, _ in GROUPS])

    def test_rules_add_two_groups_after_needs_triage(self) -> None:
        """The two bucket groups follow Needs triage, titled as the plan names them."""
        groups = self.model(self.ruled).groups
        self.assertEqual(
            [(g.key, g.title) for g in groups[:3]],
            [(WAITING, "Needs triage"), *BUCKET_GROUPS],
        )
        self.assertEqual(
            BUCKET_GROUPS,
            (("lab-agent", "Lab and agent runs"), ("build", "Silent buckets")),
        )
        self.assertEqual(len(groups), len(GROUPS) + 2)

    def test_needs_triage_keeps_only_headline_buckets(self) -> None:
        """The wild pair and the claimed fuzz report wait; the lab and probe ones do not."""
        waiting = _group(self.model(self.ruled), WAITING)
        self.assertEqual(sorted(_processes(waiting)), ["claimedproc", "samplecrash"])

    def test_lab_group_holds_the_quiet_buckets(self) -> None:
        """The lab report's signature is listed under Lab and agent runs, its bucket named."""
        lab = _group(self.model(self.ruled), LAB_AGENT)
        self.assertEqual(_processes(lab), ["lab_reader"])
        self.assertEqual(lab.signatures[0].bucket, "lab")

    def test_silent_group_only_counts(self) -> None:
        """The probe report is counted per bucket in Silent buckets, never listed."""
        silent = _group(self.model(self.ruled), SILENT_BUCKETS)
        self.assertEqual(silent.signatures, ())
        self.assertEqual(silent.bucket_counts, (BucketCount("build", 1, 1),))
        self.assertEqual(silent.count, 1)

    def test_headline_bucket_other_than_wild_is_named(self) -> None:
        """A fuzz signature waiting shows its bucket and claim link; a wild one shows none."""
        waiting = _group(self.model(self.ruled), WAITING)
        by_process = {view.process: view for view in waiting.signatures}
        self.assertEqual(by_process["claimedproc"].bucket, "fuzz")
        self.assertTrue(by_process["claimedproc"].bucket_link)
        self.assertEqual(by_process["samplecrash"].bucket, "")

    def test_known_beats_bucket(self) -> None:
        """A recorded lab signature goes to its verdict's group, not to Lab and agent runs."""
        (lab_sig,) = [s for s, b in self.ruled.buckets.items() if b.name == "lab"]
        entry = Entry(
            "lab-x", "an invented lab", "ours", "2021-03-05", "", "", (lab_sig,)
        )
        model = self.model(self.ruled, Store((entry,)))
        self.assertEqual(_group(model, LAB_AGENT).signatures, ())
        self.assertEqual(_group(model, "ours").count, 1)

    def test_a_burst_follows_its_most_visible_unrecorded_signature(self) -> None:
        """A suspect burst of quiet signatures waits under Lab; of silent ones, nowhere."""
        lab = [s for s, b in self.ruled.buckets.items() if b.name == "lab"]
        build = [s for s, b in self.ruled.buckets.items() if b.name == "build"]
        quiet = Burst("b-quiet", "lab_reader", "1", "t0", "t1", (), (*lab, *build))
        silent = Burst("b-silent", "probe_one", "1", "t0", "t1", (), (*build, *build))
        model = self.model(replace(self.ruled, bursts=(quiet, silent)))
        self.assertEqual(_group(model, WAITING).bursts, ())
        lab_bursts = _group(model, LAB_AGENT).bursts
        self.assertEqual([b.burst_id for b in lab_bursts], ["b-quiet"])
        self.assertEqual(_group(model, SILENT_BUCKETS).bursts, ())


class RenderTests(_BucketCase):
    """The bucket groups' markup: tabs, the collapsed count lines, escaping."""

    def page(self, result: Sweep) -> str:
        """The rendered page for `result`."""
        return cs_page_cap.render_page(self.model(result), HEALTH)

    def test_tabs_and_panels_for_both_groups(self) -> None:
        """Each bucket group has its radio input, its tab, and its panel."""
        page = self.page(self.ruled)
        for key, title in BUCKET_GROUPS:
            with self.subTest(key=key):
                self.assertIn(f'id="g-{key}"', page)
                self.assertIn(f'label[for="g-{key}"]', page)
                self.assertIn(f'id="p-{key}"', page)
                self.assertIn(f"<h2>{title}</h2>", page)

    def test_the_bucketed_style_switches_the_new_groups(self) -> None:
        """The bucketed page ships a style with the new groups' rules, pinned by hash."""
        page = self.page(self.ruled)
        style = cs_page_style.BUCKETED_STYLE
        self.assertIn(f"<style>{style}</style>", page)
        self.assertIn(cs_page_render.style_source(style), page)
        self.assertIn("#g-lab-agent:checked ~ main #p-lab-agent", style)
        self.assertTrue(style.startswith(cs_page_style.STYLE))

    def test_no_rules_page_keeps_todays_style(self) -> None:
        """With no rules, the page ships the plain style and opens as before."""
        page = self.page(self.plain)
        self.assertTrue(page.startswith(cs_page_render.PAGE_OPENING))
        self.assertNotIn("lab-agent", page)

    def test_silent_buckets_render_collapsed(self) -> None:
        """Silent buckets is a closed disclosure of one count line per bucket."""
        page = self.page(self.ruled)
        panel = _panel(page, SILENT_BUCKETS)
        self.assertIn('<details class="buckets">', panel)
        self.assertNotIn(" open", panel)
        self.assertIn("<li><bdi>build</bdi>: 1 signature, 1 report</li>", panel)
        self.assertNotIn("probe_one", panel)

    def test_lab_item_shows_its_bucket_and_claim_link(self) -> None:
        """A lab row names its bucket and shows the link a claim lent it, escaped."""
        (lab_sig,) = [s for s, b in self.ruled.buckets.items() if b.name == "lab"]
        buckets = dict(self.ruled.buckets)
        buckets[lab_sig] = Bucket("lab", "quiet", _HOSTILE_LINK)
        page = self.page(replace(self.ruled, buckets=buckets))
        panel = _panel(page, LAB_AGENT)
        self.assertIn('<span class="chip bucket"><bdi>lab</bdi></span>', panel)
        self.assertIn("bug_reports/&lt;b&gt;&quot;x&quot;&lt;/b&gt;/", panel)
        self.assertNotIn("<b>", panel)

    def test_a_lab_record_box_never_names_needs_triage(self) -> None:
        """A lab row's record box says recording leaves this list, never Needs triage."""
        page = self.page(self.ruled)
        lab = _panel(page, LAB_AGENT)
        self.assertIn('<div class="record">', lab)
        self.assertNotIn("Needs triage", lab)
        self.assertIn("so it leaves this list.", lab)
        self.assertIn("so it leaves Needs triage", _panel(page, WAITING))

    def test_a_web_claim_link_is_never_an_anchor(self) -> None:
        """A claim is its producer's file, so even an https link of its shows as text."""
        (lab_sig,) = [s for s, b in self.ruled.buckets.items() if b.name == "lab"]
        buckets = dict(self.ruled.buckets)
        buckets[lab_sig] = Bucket("lab", "quiet", "https://example.invalid/run/1")
        page = self.page(replace(self.ruled, buckets=buckets))
        self.assertIn("claim <bdi>https://example.invalid/run/1</bdi>", page)
        self.assertNotIn('href="https://example.invalid', page)

    def test_the_cap_drops_bucket_groups_first(self) -> None:
        """Past the cap, Lab and agent runs loses its details before any verdict group."""
        order = cs_page_cap.drop_order(
            (WAITING, LAB_AGENT, SILENT_BUCKETS, "ours", "unreadable", "simulated")
        )
        self.assertEqual(
            order,
            ("simulated", SILENT_BUCKETS, LAB_AGENT, "ours", "unreadable", WAITING),
        )
        model = self.model(self.ruled)
        full = cs_page_cap.render_page(model, HEALTH)
        # One byte short drops only Simulated's dumps; one byte short of that, Lab's too.
        first = cs_page_cap.render_page(model, HEALTH, cap=len(full.encode()) - 1)
        self.assertNotIn(_DROPPED, _panel(first, LAB_AGENT))
        second = cs_page_cap.render_page(model, HEALTH, cap=len(first.encode()) - 1)
        self.assertIn(_DROPPED, _panel(second, LAB_AGENT))
        self.assertNotIn(_DROPPED, _panel(second, WAITING))


class WaitingListTests(_BucketCase):
    """waiting.json counts and lists Needs triage's headline signatures only."""

    def test_waiting_lists_headline_signatures_only(self) -> None:
        """The lab and probe signatures are neither listed nor counted as groups."""
        document = json.loads(waiting_document(self.model(self.ruled), built=_BUILT))
        processes = sorted(row["process"] for row in document["waiting"])
        self.assertEqual(processes, ["claimedproc", "samplecrash"])
        self.assertNotIn(LAB_AGENT, document["groups"])
        self.assertNotIn(SILENT_BUCKETS, document["groups"])
        self.assertEqual(document["groups"][WAITING], 3)


if __name__ == "__main__":  # pragma: no cover - run by test_crashsieve.py's discovery
    unittest.main()

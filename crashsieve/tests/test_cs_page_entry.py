"""Tests for the page model's OS, size and error fields, and its store-entry rows.

Reports and stores are invented, in temporary folders; every value is made up.
"""

from __future__ import annotations

import unittest
from dataclasses import replace
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_store  # noqa: E402 - needs the library path installed above
from _cs_alert_fixtures import (  # noqa: E402 - as above
    T0,
    T1,
    T2,
    T3,
    entry,
    signature_ids,
    store_of,
    sweep_folder,
)
from _cs_fixtures import report_bytes  # noqa: E402 - as above
from cs_alert import entry_fingerprint  # noqa: E402 - as above
from cs_alert_record import AlertRecord, LeadMark  # noqa: E402 - as above
from cs_page_cap import render_page  # noqa: E402 - as above
from cs_page_model import GROUP_ROWS, PageModel  # noqa: E402 - as above
from cs_size import HIGH, LOW, MEDIUM  # noqa: E402 - as above
from cs_store import Entry  # noqa: E402 - as above
from test_cs_page_model import FolderTest, build, group  # noqa: E402 - as above

_HIGH = "KERN_INVALID_ADDRESS at 0x00006000041a2010"
_MAC = "macOS 11.2 (20D64)"
_PHONE = "iPhone OS 14.4 (18D52)"
#: A well-formed signature no report in any of these sweeps has.
_UNKEPT = "0123456789ab"
#: A label holding HTML in plain text, in a code span and in a bold span, and as shown.
_MARKUP = "</bdi><img src=x onerror=\"a('b')\"> `<i>c</i>` **<i>d</i>**"
_MARKUP_SHOWN = (
    "&lt;/bdi&gt;&lt;img src=x onerror=&quot;a(&#x27;b&#x27;)&quot;&gt; "
    "<code>&lt;i&gt;c&lt;/i&gt;</code> <strong>&lt;i&gt;d&lt;/i&gt;</strong>"
)


def _frames(name: str) -> tuple[tuple[str, str], ...]:
    """Frames that make a signature of their own."""
    return (("libsample.dylib", name), ("samplecrash", "main"))


class SignatureFieldsTest(FolderTest):
    """A signature's OS, size, error detail, stack and launcher come from its newest."""

    def test_the_fields_come_from_the_newest_report(self) -> None:
        self.write("old.ips", report_bytes(time=T0, os_version=_PHONE))
        newest = report_bytes(
            time=T1, os_version=_MAC, subtype=_HIGH, responsible="samplelauncher"
        )
        self.write("new.ips", newest)
        (view,) = group(build(sweep_folder(self.reports)), "waiting").signatures
        self.assertEqual(view.os, "macOS")
        self.assertEqual(view.size, HIGH)
        self.assertEqual(view.detail, _HIGH)
        self.assertEqual(
            view.stack,
            (
                "libsample.dylib:sample_free",
                "libsample.dylib:sample_unref",
                "samplecrash:main",
            ),
        )
        self.assertEqual(view.launched_by, "samplelauncher")

    def test_a_report_launched_by_itself_has_no_launcher(self) -> None:
        self.write("a.ips", report_bytes(time=T0, responsible="samplecrash"))
        (view,) = group(build(sweep_folder(self.reports)), "waiting").signatures
        self.assertEqual(view.launched_by, "")
        self.assertEqual(view.os, "Other")


class EntryRowsTest(FolderTest):
    """A verdict group holds one row per store entry per OS."""

    def _two_signatures(self) -> list[str]:
        """Two macOS signatures: an older null read and a newer high bad access."""
        self.write(
            "a.ips",
            report_bytes(time=T0, os_version=_MAC, subtype="x at 0x10"),
        )
        self.write(
            "b.ips",
            report_bytes(
                time=T1, os_version=_MAC, frames=_frames("f_b"), subtype=_HIGH
            ),
        )
        self.write(
            "c.ips",
            report_bytes(
                time=T2, os_version=_MAC, frames=_frames("f_b"), subtype=_HIGH
            ),
        )
        return signature_ids(sweep_folder(self.reports))

    def test_an_entry_with_two_signatures_is_one_row(self) -> None:
        older, newer = self._two_signatures()
        known = entry("two", "candidate", [older, newer])
        worth = group(build(sweep_folder(self.reports), store_of(known)), "worth")
        self.assertEqual(worth.signatures, ())
        (row,) = worth.entries
        self.assertEqual((row.entry, row.os, row.count), (known, "macOS", 3))
        self.assertEqual([s.signature for s in row.signatures], [newer, older])
        self.assertEqual((row.signature_count, row.signatures_hidden), (2, 0))
        self.assertEqual(row.size, HIGH)
        assert row.newest is not None
        self.assertEqual(row.newest.signature, newer)
        self.assertEqual(row.last_seen, row.newest.last_seen)
        self.assertEqual(worth.count, 1)

    def test_an_entry_on_two_oses_is_a_row_in_each(self) -> None:
        self.write("a.ips", report_bytes(time=T0, os_version=_MAC))
        self.write(
            "b.ips", report_bytes(time=T1, os_version=_PHONE, frames=_frames("f_b"))
        )
        result = sweep_folder(self.reports)
        known = entry("both", "ours", signature_ids(result))
        ours = group(build(result, store_of(known)), "ours")
        self.assertEqual([r.os for r in ours.entries], ["iOS", "macOS"])
        self.assertEqual(ours.count, 2)

    def test_entries_sort_by_their_newest_last_seen(self) -> None:
        self.write("a.ips", report_bytes(time=T3))
        self.write("b.ips", report_bytes(time=T1, frames=_frames("f_b")))
        self.write("c.ips", report_bytes(time=T2, frames=_frames("f_c")))
        result = sweep_folder(self.reports)
        late, mid_old, mid_new = signature_ids(result)
        store = store_of(
            entry("one", "filed", [mid_old]),
            entry("two", "filed", [mid_new, late]),
        )
        reported = group(build(result, store), "reported")
        self.assertEqual([r.entry.slug for r in reported.entries], ["two", "one"])

    def test_an_entrys_signatures_past_the_cap_are_counted(self) -> None:
        for index in range(3):
            frames = _frames(f"f{index}")
            self.write(f"{index}.ips", report_bytes(time=T0, frames=frames))
        result = sweep_folder(self.reports)
        known = entry("many", "not-worth-reporting", signature_ids(result))
        model = build(result, store_of(known), entry_signatures=2)
        (row,) = group(model, "ignored").entries
        self.assertEqual((len(row.signatures), row.signatures_hidden), (2, 1))
        self.assertEqual(row.signature_count, 3)

    def test_the_row_cap_counts_entries(self) -> None:
        self.write("a.ips", report_bytes(time=T0))
        self.write("b.ips", report_bytes(time=T1, frames=_frames("f_b")))
        result = sweep_folder(self.reports)
        first, second = signature_ids(result)
        store = store_of(entry("a", "ours", [first]), entry("b", "ours", [second]))
        ours = group(build(result, store, group_rows=1), "ours")
        self.assertEqual([r.entry.slug for r in ours.entries], ["b"])
        self.assertEqual((ours.rows_hidden, ours.count), (1, 2))

    def test_an_entrys_size_is_its_largest_signatures(self) -> None:
        self.write("a.ips", report_bytes(time=T1, signal="SIGKILL", subtype=""))
        self.write(
            "b.ips",
            report_bytes(time=T0, frames=_frames("f_b"), signal="SIGTRAP", subtype=""),
        )
        result = sweep_folder(self.reports)
        known = entry("mixed", "open-lead", signature_ids(result))
        (row,) = group(build(result, store_of(known)), "investigating").entries
        self.assertEqual([s.size for s in row.signatures], [LOW, MEDIUM])
        self.assertEqual(row.size, MEDIUM)


class UnseenLeadTest(FolderTest):
    """An open lead with no report in the sweep, signed or not, is still listed."""

    def _groups(self, *known: Entry, group_rows: int = GROUP_ROWS) -> PageModel:
        """The model of one signed report, over the store holding `known`."""
        self.write("a.ips", report_bytes(time=T0, os_version=_MAC))
        result = sweep_folder(self.reports)
        return build(result, store_of(*known), group_rows=group_rows)

    def test_it_is_an_investigating_row_and_nothing_else(self) -> None:
        lead = entry("hang", "open-lead", [])
        model = self._groups(lead)
        (row,) = group(model, "investigating").entries
        self.assertEqual((row.entry, row.os, row.size), (lead, "", ""))
        self.assertEqual((row.count, row.signature_count, row.last_seen), (0, 0, ""))
        self.assertIsNone(row.newest)
        # The one report stays unrecorded: the lead covers no crash.
        self.assertEqual(len(group(model, "waiting").signatures), 1)
        listed = [g.key for g in model.groups if g.entries]
        self.assertEqual(listed, ["investigating"])

    def test_a_lead_whose_reports_are_gone_is_listed_with_the_unsigned(self) -> None:
        gone = entry("gone", "open-lead", [_UNKEPT])
        model = self._groups(entry("hang", "open-lead", []), gone)
        rows = group(model, "investigating").entries
        self.assertEqual([r.entry.slug for r in rows], ["gone", "hang"])
        self.assertEqual((rows[0].count, rows[0].newest), (0, None))
        self.assertEqual(len(group(model, "waiting").signatures), 1)

    def test_a_lead_with_any_report_in_the_sweep_is_listed_once(self) -> None:
        self.write("a.ips", report_bytes(time=T0, os_version=_MAC))
        (signed,) = signature_ids(sweep_folder(self.reports))
        model = self._groups(entry("crash", "open-lead", [_UNKEPT, signed]))
        (row,) = group(model, "investigating").entries
        self.assertEqual([s.signature for s in row.signatures], [signed])

    def test_a_decided_entry_with_no_report_is_not_listed(self) -> None:
        for verdict in cs_store.VERDICTS:
            for signatures in ([], [_UNKEPT]):
                if verdict != "open-lead":
                    with self.subTest(verdict=verdict, signatures=signatures):
                        model = self._groups(entry("ruled", verdict, signatures))
                        self.assertEqual([g.key for g in model.groups if g.entries], [])

    def test_it_follows_the_leads_with_reports_and_counts_toward_the_cap(self) -> None:
        self.write("a.ips", report_bytes(time=T0, os_version=_MAC))
        (signed,) = signature_ids(sweep_folder(self.reports))
        known = (
            entry("b-hang", "open-lead", []),
            entry("a-hang", "open-lead", []),
            entry("crash", "open-lead", [signed]),
        )
        rows = group(self._groups(*known), "investigating").entries
        self.assertEqual([r.entry.slug for r in rows], ["crash", "a-hang", "b-hang"])
        capped = group(self._groups(*known, group_rows=1), "investigating")
        self.assertEqual([r.entry.slug for r in capped.entries], ["crash"])
        self.assertEqual((capped.rows_hidden, capped.count), (2, 3))

    def test_its_row_says_what_is_missing_and_survives_the_byte_cap(self) -> None:
        for signatures, missing in (
            ([], "no crash signature"),
            ([_UNKEPT], "no kept report"),
        ):
            with self.subTest(missing=missing):
                self._check_row(signatures, missing)

    def _check_row(self, signatures: list[str], missing: str) -> None:
        """The row of a lead holding `signatures`, whole and stripped, says `missing`."""
        model = self._groups(entry("hang", "open-lead", signatures))
        whole = render_page(model, ())
        for page in (whole, render_page(model, (), cap=len(whole.encode()) - 1)):
            start = page.index('<section class="panel" id="p-investigating">')
            panel = page[start : page.index("</section>", start)]
            self.assertIn("an invented hang", panel)
            self.assertIn("an invented finding", panel)
            self.assertIn(
                f'<span class="line2">{missing} \N{MIDDLE DOT} first seen '
                "<bdi>2021-03-05</bdi>",
                panel,
            )
            self.assertNotIn("size-", panel)
            self.assertNotIn("Signatures", panel)
            self.assertNotIn("last seen", panel)

    def test_markup_in_a_leads_label_is_text_wherever_the_page_shows_it(self) -> None:
        for name, time in (("a.ips", T0), ("b.ips", T1)):
            self.write(name, report_bytes(time=time, os_version=_MAC))
        result = sweep_folder(self.reports)
        (signed,) = signature_ids(result)
        hang, gone, crash = (
            replace(entry(slug, "open-lead", held), label=f"{slug} {_MARKUP}")
            for slug, held in (("hang", []), ("gone", [_UNKEPT]), ("crash", [signed]))
        )
        mark = LeadMark(count=1, entry=entry_fingerprint(crash))
        record = AlertRecord(lead_marks={signed: mark})
        page = render_page(build(result, store_of(hang, gone, crash), record), ())
        # Each lead's own row, and the grown one's label in Needs triage too.
        for slug, places in (("hang", 1), ("gone", 1), ("crash", 2)):
            with self.subTest(slug=slug):
                self.assertEqual(page.count(f"{slug} {_MARKUP_SHOWN}"), places)
        self.assertNotIn("<img", page)
        self.assertNotIn("<i>", page)


if __name__ == "__main__":
    unittest.main()

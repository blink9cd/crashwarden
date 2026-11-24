"""Tests for the page model's OS, size and error fields, and its store-entry rows.

Reports and stores are invented, in temporary folders; every value is made up.
"""

from __future__ import annotations

import unittest
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

from _cs_alert_fixtures import (  # noqa: E402 - needs the library path installed above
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
from cs_size import LARGE, MEDIUM, SMALL  # noqa: E402 - as above
from test_cs_page_model import FolderTest, build, group  # noqa: E402 - as above

_HIGH = "KERN_INVALID_ADDRESS at 0x00006000041a2010"
_MAC = "macOS 11.2 (20D64)"
_PHONE = "iPhone OS 14.4 (18D52)"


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
        self.assertEqual(view.size, LARGE)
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
        self.assertEqual(row.size, LARGE)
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
        self.assertEqual([s.size for s in row.signatures], [SMALL, MEDIUM])
        self.assertEqual(row.size, MEDIUM)


if __name__ == "__main__":
    unittest.main()

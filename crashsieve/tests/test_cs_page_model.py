"""Tests for cs_page_model: the sweep page's nine triage groups.

Reports, stores and records are invented, in temporary folders; every value is made up.
"""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_alert  # noqa: E402 - needs the library path installed above
import cs_page_model  # noqa: E402 - as above
import cs_store  # noqa: E402 - as above
import cs_sweep  # noqa: E402 - as above
from _cs_alert_fixtures import (  # noqa: E402 - as above
    OTHER_FRAMES,
    T0,
    T1,
    T2,
    T3,
    entry,
    signature_ids,
    store_of,
    sweep_folder,
    write_burst,
)
from _cs_fixtures import report_bytes, write_report  # noqa: E402 - as above
from cs_alert_record import AlertRecord, LeadMark  # noqa: E402 - as above
from cs_row import Unreadable  # noqa: E402 - as above

BUILT = datetime(2021, 3, 6, 7, 8, tzinfo=timezone.utc)
NO_TIME = "not a time"
#: The path report_bytes writes for the default process, and two invented others.
DEFAULT_PATH = b"/opt/sample/bin/samplecrash"
OLD_PATH = b"/opt/sample/old/samplecrash"
MID_PATH = b"/opt/sample/mid/samplecrash"


def build(
    result: cs_sweep.Sweep,
    store: cs_store.Store | None = None,
    record: AlertRecord | None = None,
    *,
    reports_cap: int = cs_page_model.REPORTS_PER_SIGNATURE,
    group_rows: int = cs_page_model.GROUP_ROWS,
    entry_signatures: int = cs_page_model.ENTRY_SIGNATURES,
) -> cs_page_model.PageModel:
    """The page model for `result` with an empty store and record unless given."""
    return cs_page_model.build_model(
        result,
        store if store is not None else store_of(),
        record if record is not None else AlertRecord(),
        built=BUILT,
        archive=("reports",),
        reports_cap=reports_cap,
        group_rows=group_rows,
        entry_signatures=entry_signatures,
    )


def group(model: cs_page_model.PageModel, key: str) -> cs_page_model.Group:
    """The model's group named `key`."""
    (found,) = [g for g in model.groups if g.key == key]
    return found


def sigs(model: cs_page_model.PageModel, key: str) -> list[str]:
    """The signature IDs in group `key`, in display order, its entries' included."""
    found = group(model, key)
    listed = [view.signature for view in found.signatures]
    return listed + [s.signature for row in found.entries for s in row.signatures]


class FolderTest(unittest.TestCase):
    """A temporary reports folder per test."""

    def setUp(self) -> None:
        """Make an empty reports folder."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.reports = Path(tmp.name) / "reports"
        self.reports.mkdir()

    def write(self, name: str, data: bytes) -> None:
        """Write one report into the folder."""
        write_report(self.reports, name, data)


class ShapeTest(unittest.TestCase):
    """The model's fixed shape."""

    def test_all_nine_groups_exist_even_when_empty(self) -> None:
        """Every group is present, in GROUPS order, with a zero count."""
        model = cs_page_model.build_model(
            cs_sweep.Sweep((), (), ()),
            cs_store.Store(()),
            AlertRecord(),
            built=datetime(2021, 3, 6, 7, 8, tzinfo=timezone.utc),
            archive=("reports",),
        )
        self.assertEqual(
            [g.key for g in model.groups], [k for k, _ in cs_page_model.GROUPS]
        )
        self.assertEqual(
            [g.title for g in model.groups], [t for _, t in cs_page_model.GROUPS]
        )
        self.assertEqual([g.count for g in model.groups], [0] * 9)
        self.assertEqual(model.built, "2021-03-06 07:08 +0000")
        self.assertEqual(model.archive, ("reports",))

    def test_every_verdict_maps_to_a_group(self) -> None:
        """Each store verdict maps to a group key but Waiting, Unreadable and Simulated."""
        self.assertEqual(set(cs_page_model.VERDICT_GROUP), set(cs_store.VERDICTS))
        apart = {"waiting", "unreadable", "simulated"}
        keys = {k for k, _ in cs_page_model.GROUPS} - apart
        self.assertEqual(set(cs_page_model.VERDICT_GROUP.values()), keys)

    def test_the_constants(self) -> None:
        """The caps the page uses."""
        self.assertEqual(cs_page_model.REPORTS_PER_SIGNATURE, 20)
        self.assertEqual(cs_page_model.UNREADABLE_ROWS, 200)
        self.assertEqual(cs_page_model.GROUP_ROWS, 200)
        self.assertEqual(cs_page_model.ENTRY_SIGNATURES, 20)

    def test_count_adds_every_kind_of_row(self) -> None:
        """A group's count is its signatures, bursts, unreadable rows and hidden rows."""
        burst = cs_page_model.BurstView("b", "p", "x", T0, T1, ("s1", "s2"))
        bad = Unreadable("f", "r")
        made = cs_page_model.Group("k", "t", bursts=(burst,), unreadable=(bad,))
        self.assertEqual(cs_page_model.Group("k", "t", unreadable_hidden=3).count, 3)
        self.assertEqual(cs_page_model.Group("k", "t", rows_hidden=4).count, 4)
        self.assertEqual(made.count, 2)


class GroupRowsTest(FolderTest):
    """Each group shows at most its row cap of signatures and bursts, the rest counted."""

    def test_waiting_keeps_the_newest_signatures_then_bursts(self) -> None:
        """Two signatures and a burst under a cap of two: the burst is counted, not kept."""
        write_burst(self.reports)
        result = sweep_folder(self.reports)
        first, second = signature_ids(result)
        waiting = group(build(result, group_rows=2), "waiting")
        self.assertEqual([v.signature for v in waiting.signatures], [second, first])
        self.assertEqual(waiting.bursts, ())
        self.assertEqual((waiting.rows_hidden, waiting.count), (1, 3))
        named = len(waiting.hidden_signatures) + len(waiting.hidden_bursts)
        self.assertEqual(named, waiting.rows_hidden)

    def test_a_cap_of_one_keeps_the_newest_signature(self) -> None:
        """A tighter cap keeps the newest signature, and counts the rest in each group."""
        write_burst(self.reports)
        result = sweep_folder(self.reports)
        first, second = signature_ids(result)
        waiting = group(build(result, group_rows=1), "waiting")
        self.assertEqual([v.signature for v in waiting.signatures], [second])
        self.assertEqual((waiting.rows_hidden, waiting.count), (2, 3))
        self.assertNotIn(first, sigs(build(result, group_rows=1), "waiting"))

    def test_under_the_cap_nothing_is_hidden(self) -> None:
        """At the default cap a small sweep hides no row."""
        write_burst(self.reports)
        waiting = group(build(sweep_folder(self.reports)), "waiting")
        self.assertEqual((len(waiting.signatures), len(waiting.bursts)), (2, 1))
        self.assertEqual(waiting.rows_hidden, 0)


class WaitingTest(FolderTest):
    """What lands in Needs triage."""

    def test_an_unrecorded_signature_is_waiting(self) -> None:
        """With an empty store, every signature waits and no verdict group holds one."""
        write_burst(self.reports)
        result = sweep_folder(self.reports)
        model = build(result)
        self.assertEqual(sorted(sigs(model, "waiting")), sorted(signature_ids(result)))
        for view in group(model, "waiting").signatures:
            self.assertIsNone(view.entry)
        for key in cs_page_model.VERDICT_GROUP.values():
            self.assertEqual(sigs(model, key), [])

    def test_a_grown_lead_is_waiting_and_investigating(self) -> None:
        """Three reports of an open lead marked at one: in Waiting and Investigating."""
        for name, time in (("a.ips", T0), ("b.ips", T1), ("c.ips", T3)):
            self.write(name, report_bytes(time=time))
        result = sweep_folder(self.reports)
        (sig,) = signature_ids(result)
        lead = entry("a-lead", "open-lead", [sig])
        mark = LeadMark(count=1, entry=cs_alert.entry_fingerprint(lead))
        model = build(result, store_of(lead), AlertRecord(lead_marks={sig: mark}))
        self.assertEqual(sigs(model, "waiting"), [sig])
        self.assertEqual(sigs(model, "investigating"), [sig])
        self.assertEqual(group(model, "waiting").signatures[0].entry, lead)
        self.assertEqual(group(model, "waiting").signatures[0].count, 3)
        # The mark it grew from travels with it, for the page's growth line.
        self.assertEqual(group(model, "waiting").signatures[0].grown_from, 1)

    def test_a_lead_at_its_mark_is_only_investigating(self) -> None:
        """An open lead that has not grown past its mark does not wait."""
        self.write("a.ips", report_bytes(time=T0))
        result = sweep_folder(self.reports)
        (sig,) = signature_ids(result)
        lead = entry("a-lead", "open-lead", [sig])
        mark = LeadMark(count=1, entry=cs_alert.entry_fingerprint(lead))
        model = build(result, store_of(lead), AlertRecord(lead_marks={sig: mark}))
        self.assertEqual(sigs(model, "waiting"), [])
        self.assertEqual(sigs(model, "investigating"), [sig])
        (row,) = group(model, "investigating").entries
        self.assertIsNone(row.signatures[0].grown_from)

    def test_an_unrecorded_signature_has_grown_from_nothing(self) -> None:
        """Only a grown lead carries a mark; an unrecorded signature has none."""
        self.write("a.ips", report_bytes(time=T0))
        (view,) = group(build(sweep_folder(self.reports)), "waiting").signatures
        self.assertIsNone(view.grown_from)


class VerdictTest(FolderTest):
    """A known signature goes to the group its verdict maps to."""

    def test_a_known_signature_goes_to_its_verdict_group(self) -> None:
        """Each verdict puts the signature in its own group and nowhere else."""
        self.write("a.ips", report_bytes(time=T0))
        result = sweep_folder(self.reports)
        (sig,) = signature_ids(result)
        for verdict, key in cs_page_model.VERDICT_GROUP.items():
            with self.subTest(verdict=verdict):
                known = entry("a-finding", verdict, [sig])
                model = build(result, store_of(known))
                holding = [g.key for g in model.groups if sigs(model, g.key)]
                self.assertEqual(holding, [key])
                self.assertEqual(group(model, key).entries[0].entry, known)


class BurstTest(FolderTest):
    """Suspect bursts in Waiting."""

    def test_a_burst_leaves_waiting_once_every_signature_is_recorded(self) -> None:
        """Shown while any signature is unrecorded; gone once all are recorded."""
        write_burst(self.reports)
        result = sweep_folder(self.reports)
        first, second = signature_ids(result)
        (burst,) = result.bursts
        shown = group(build(result), "waiting").bursts
        self.assertEqual(
            shown,
            (
                cs_page_model.BurstView(
                    burst.id, "samplecrash", burst.build, T0, T2, (first, second)
                ),
            ),
        )
        half = store_of(entry("one", "ours", [first]))
        self.assertEqual(len(group(build(result, half), "waiting").bursts), 1)
        full = store_of(entry("one", "ours", [first]), entry("two", "filed", [second]))
        model = build(result, full)
        self.assertEqual(group(model, "waiting").bursts, ())
        self.assertEqual(group(model, "waiting").count, 0)

    def test_a_burst_of_one_signature_is_not_shown(self) -> None:
        """A burst that is not suspect never reaches Waiting."""
        self.write("a.ips", report_bytes(time=T0))
        self.write("b.ips", report_bytes(time=T1))
        result = sweep_folder(self.reports)
        self.assertEqual(len(result.bursts), 1)
        self.assertEqual(group(build(result), "waiting").bursts, ())


class SeenTest(FolderTest):
    """First and last seen."""

    def test_first_and_last_seen_are_the_min_and_max_time(self) -> None:
        """Out-of-order reports and an unparseable time: min and max of the rest."""
        self.write("a.ips", report_bytes(time=T1))
        self.write("b.ips", report_bytes(time=T3))
        self.write("c.ips", report_bytes(time=NO_TIME))
        self.write("d.ips", report_bytes(time=T0))
        (view,) = group(build(sweep_folder(self.reports)), "waiting").signatures
        self.assertEqual(view.first_seen, "2021-03-04 05:06 +0000")
        self.assertEqual(view.last_seen, "2021-03-09 09:00 +0000")
        self.assertEqual(view.count, 4)

    def test_last_instant_is_the_latest_time_as_an_instant(self) -> None:
        """The instant the display text was made from, offset and all."""
        self.write("a.ips", report_bytes(time=T1))
        self.write("b.ips", report_bytes(time=T3))
        (view,) = group(build(sweep_folder(self.reports)), "waiting").signatures
        assert view.last_instant is not None
        self.assertEqual(
            view.last_instant.strftime(cs_page_model.DISPLAY_FORMAT), view.last_seen
        )
        self.assertEqual(view.last_instant.isoformat(), "2021-03-09T09:00:00+00:00")

    def test_seen_is_empty_when_no_time_parses(self) -> None:
        """Both are empty strings when no row has a parseable time."""
        self.write("a.ips", report_bytes(time=NO_TIME))
        (view,) = group(build(sweep_folder(self.reports)), "waiting").signatures
        self.assertEqual((view.first_seen, view.last_seen), ("", ""))
        self.assertIsNone(view.last_instant)


class OrderTest(FolderTest):
    """Signature order within a group."""

    def test_signatures_sort_newest_last_seen_first(self) -> None:
        """Newest last seen first; a tie breaks by signature; no time comes last."""
        self.write("a.ips", report_bytes(time=T0, signal="SIGBUS"))
        self.write("b.ips", report_bytes(time=T3, signal="SIGILL"))
        self.write("c.ips", report_bytes(time=NO_TIME, signal="SIGFPE"))
        self.write("d.ips", report_bytes(time=T1, signal="SIGTRAP"))
        self.write("e.ips", report_bytes(time=T1, frames=OTHER_FRAMES))
        result = sweep_folder(self.reports)
        bus, ill, fpe, trap, other = signature_ids(result)
        tied = sorted((trap, other))
        self.assertEqual(sigs(build(result), "waiting"), [ill, *tied, bus, fpe])

    def test_order_uses_times_not_display_strings(self) -> None:
        """A later instant in an earlier-reading offset still sorts first."""
        self.write("a.ips", report_bytes(time="2021-03-04 05:00:00.0000 +0000"))
        later = "2021-03-04 01:00:00.0000 -0500"
        self.write("b.ips", report_bytes(time=later, signal="SIGBUS"))
        result = sweep_folder(self.reports)
        first, second = signature_ids(result)
        self.assertEqual(sigs(build(result), "waiting"), [second, first])


class ReportsTest(FolderTest):
    """The reports under a signature."""

    def test_reports_are_newest_first_with_untimed_last_in_file_order(self) -> None:
        """Timed reports newest first, then the untimed ones as the sweep found them."""
        for name, time in (
            ("a.ips", T1),
            ("b.ips", NO_TIME),
            ("c.ips", T2),
            ("d.ips", NO_TIME),
            ("e.ips", T0),
        ):
            self.write(name, report_bytes(time=time))
        (view,) = group(build(sweep_folder(self.reports)), "waiting").signatures
        names = [Path(report.file).name for report in view.reports]
        self.assertEqual(names, ["c.ips", "a.ips", "e.ips", "b.ips", "d.ips"])
        self.assertEqual(view.earlier, 0)

    def test_reports_past_the_cap_are_counted_as_earlier(self) -> None:
        """Three reports, a cap of two: the two newest shown, one counted as earlier."""
        for name, time in (("a.ips", T0), ("b.ips", T2), ("c.ips", T1)):
            self.write(name, report_bytes(time=time))
        model = build(sweep_folder(self.reports), reports_cap=2)
        (view,) = group(model, "waiting").signatures
        self.assertEqual([r.time for r in view.reports], [T2, T1])
        self.assertEqual(view.count, 3)
        self.assertEqual(view.earlier, 1)

    def test_a_report_view_carries_its_fields(self) -> None:
        """Time, file, termination and frames come straight from the row, and its source."""
        self.write("a.ips", report_bytes(time=T0))
        result = sweep_folder(self.reports)
        (row,) = result.rows
        (view,) = group(build(result), "waiting").signatures
        expected = cs_page_model.ReportView(
            T0, row.file, row.termination, row.frames, source="Crash report"
        )
        self.assertEqual(view.reports, (expected,))
        self.assertEqual(row.termination, "Segmentation fault: 11")

    def test_fields_come_from_the_newest_row(self) -> None:
        """The newest report's path wins, wherever it sits in file order."""
        mid = report_bytes(time=T1).replace(DEFAULT_PATH, MID_PATH)
        old = report_bytes(time=T0).replace(DEFAULT_PATH, OLD_PATH)
        self.write("a.ips", mid)
        self.write("b.ips", report_bytes(time=T2))
        self.write("c.ips", old)
        (view,) = group(build(sweep_folder(self.reports)), "waiting").signatures
        self.assertEqual(view.path, DEFAULT_PATH.decode())
        self.assertEqual(
            (view.process, view.exception, view.signal),
            ("samplecrash", "EXC_BAD_ACCESS", "SIGSEGV"),
        )

    def test_fields_come_from_the_first_file_when_no_time_parses(self) -> None:
        """With no parseable time, the first row in file order supplies the fields."""
        first = report_bytes(time=NO_TIME).replace(DEFAULT_PATH, OLD_PATH)
        second = report_bytes(time=NO_TIME).replace(DEFAULT_PATH, MID_PATH)
        self.write("a.ips", first)
        self.write("b.ips", second)
        (view,) = group(build(sweep_folder(self.reports)), "waiting").signatures
        self.assertEqual(view.path, OLD_PATH.decode())

    def test_triage_fields_aggregate_worst_across_all_rows(self) -> None:
        """SignatureView size, access, and party match signature_triage across all rows."""
        older_critical = report_bytes(
            time=T0,
            subtype="KERN_INVALID_ADDRESS at 0x0000000100001000",
            esr={"value": 0x92000046},
        ).replace(DEFAULT_PATH, b"/System/Library/CoreServices/samplecrash")
        newer_medium = report_bytes(
            time=T2,
            subtype="KERN_INVALID_ADDRESS at 0x0000000000000010",
            esr={"value": 0x92000006},
        )
        self.write("old.ips", older_critical)
        self.write("new.ips", newer_medium)
        (view,) = group(build(sweep_folder(self.reports)), "waiting").signatures
        self.assertEqual(view.size, "Critical")
        self.assertEqual(view.access, "write")
        self.assertEqual(view.party, "first-party-apple")


class UnreadableTest(unittest.TestCase):
    """The Unreadable group."""

    def test_unreadable_keeps_the_first_rows_and_counts_the_rest(self) -> None:
        """Past UNREADABLE_ROWS, rows are counted in unreadable_hidden, not kept."""
        cap = cs_page_model.UNREADABLE_ROWS
        bad = tuple(Unreadable(f"f{i}.ips", "invented reason") for i in range(cap + 3))
        model = build(cs_sweep.Sweep((), bad, ()))
        found = group(model, "unreadable")
        self.assertEqual(found.unreadable, bad[:cap])
        self.assertEqual(found.unreadable_hidden, 3)
        self.assertEqual(found.count, cap + 3)

    def test_few_unreadable_rows_are_all_kept(self) -> None:
        """Under the cap nothing is hidden."""
        bad = (Unreadable("f.ips", "invented reason"),)
        found = group(build(cs_sweep.Sweep((), bad, ())), "unreadable")
        self.assertEqual((found.unreadable, found.unreadable_hidden), (bad, 0))


if __name__ == "__main__":
    unittest.main()

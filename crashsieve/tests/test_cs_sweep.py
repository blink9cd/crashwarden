"""Tests for cs_sweep: collecting reports from files and folders, and the two renderings."""

from __future__ import annotations

import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from typing import cast

import cs_libs

# cs_sweep imports cs_row, which imports ips_parse, and the stdio_utf8 library; only
# cs_libs' bounded search puts them on sys.path. The aggregator installs them before any
# suite loads; this suite installs them too, so it also imports alone in a fresh
# interpreter. install adds each folder once.
cs_libs.install(Path(cs_libs.__file__))

import cs_group  # noqa: E402 - needs the library path installed above
import cs_sweep  # noqa: E402 - as above
from _cs_dump_fixtures import dump_bytes, header_only_dump  # noqa: E402 - as above
from _cs_fixtures import BUILD_A, BUILD_B, report_bytes, write_report  # noqa: E402 - as above
from cs_kernel_dump import WindowsKernelDumpRow  # noqa: E402 - as above
from cs_minidump import SIMULATED, SIMULATED_CODE  # noqa: E402 - as above
from cs_panic import PANIC_EXCEPTION, PanicRow  # noqa: E402 - as above
from cs_row import Row, Unreadable  # noqa: E402 - as above
from cs_store import Entry, Store  # noqa: E402 - as above

T0 = "2021-03-04 05:06:07.0000 +0000"
T1 = "2021-03-04 05:07:00.0000 +0000"
T2 = "2021-03-04 05:08:00.0000 +0000"
LATER = "2021-03-09 09:00:00.0000 +0000"
OTHER_FRAMES = (("libsample.dylib", "sample_alloc"),)


def _temp_folder(case: unittest.TestCase) -> Path:
    """A temporary folder removed when `case` ends."""
    tmp = tempfile.TemporaryDirectory()
    case.addCleanup(tmp.cleanup)
    return Path(tmp.name)


def _names(paths: tuple[str, ...] | list[str]) -> list[str]:
    """The base names of `paths`, in order."""
    return [Path(p).name for p in paths]


def _known(signature: str) -> Store:
    """A store whose one entry covers `signature`."""
    entry = Entry(
        "sample-overflow",
        "an invented overflow",
        "fixed-upstream",
        "2021-03-05",
        "fixed in a later release",
        "",
        (signature,),
    )
    return Store((entry,))


class CollectTest(unittest.TestCase):
    """collect: what it reads, what it skips, and what it reports as unreadable."""

    def setUp(self) -> None:
        """A temporary folder of reports."""
        self.root = _temp_folder(self)

    def test_a_folder_is_walked_recursively_for_ips_and_hang_files(self) -> None:
        write_report(self.root, "a.ips", report_bytes())
        write_report(self.root / "deep" / "er", "b.ips", report_bytes(time=T1))
        write_report(self.root / "deep", "SampleApp.hang", b"invented hang report")
        rows, unreadable = cs_sweep.collect([self.root], since=None)
        self.assertEqual(
            sorted(_names([r.file for r in rows])), ["SampleApp.hang", "a.ips", "b.ips"]
        )
        self.assertEqual(unreadable, ())

    def test_a_walked_folder_skips_other_extensions(self) -> None:
        write_report(self.root, "a.ips", report_bytes())
        write_report(self.root, "notes.txt", b"not a report")
        write_report(self.root, "b.diag", b"not a report either")
        rows, unreadable = cs_sweep.collect([self.root], since=None)
        self.assertEqual(_names([r.file for r in rows]), ["a.ips"])
        self.assertEqual(unreadable, ())

    def test_a_walked_folder_collects_an_upper_case_dmp(self) -> None:
        write_report(self.root, "UP.DMP", dump_bytes())
        rows, unreadable = cs_sweep.collect([self.root], since=None)
        self.assertEqual(_names([r.file for r in rows]), ["UP.DMP"])
        self.assertEqual(unreadable, ())

    def test_an_upper_case_hang_is_read_as_a_hang(self) -> None:
        write_report(self.root, "SampleApp.HANG", b"invented hang report")
        rows, unreadable = cs_sweep.collect([self.root], since=None)
        self.assertEqual(_names([r.file for r in rows]), ["SampleApp.HANG"])
        self.assertEqual(unreadable, ())

    def test_a_file_named_directly_is_read(self) -> None:
        path = write_report(self.root, "a.ips", report_bytes())
        rows, _ = cs_sweep.collect([path], since=None)
        self.assertEqual([r.file for r in rows], [str(path)])
        self.assertEqual(rows[0].process, "samplecrash")

    def test_a_file_named_directly_is_read_whatever_its_extension(self) -> None:
        report = write_report(self.root, "copy.txt", report_bytes())
        other = write_report(self.root, "notes.txt", b"not a report")
        rows, unreadable = cs_sweep.collect([report, other], since=None)
        self.assertEqual([r.file for r in rows], [str(report)])
        self.assertEqual([u.file for u in unreadable], [str(other)])

    def test_an_unparsable_ips_is_unreadable(self) -> None:
        path = write_report(self.root, "broken.ips", b"not a report")
        rows, unreadable = cs_sweep.collect([self.root], since=None)
        self.assertEqual(rows, ())
        self.assertEqual(len(unreadable), 1)
        self.assertIsInstance(unreadable[0], Unreadable)
        self.assertEqual(unreadable[0].file, str(path))
        self.assertTrue(unreadable[0].reason)

    def test_an_ips_removed_mid_sweep_is_unreadable(self) -> None:
        gone = self.root / "gone.ips"
        rows, unreadable = cs_sweep.collect([gone], since=None)
        self.assertEqual(rows, ())
        self.assertEqual([u.file for u in unreadable], [str(gone)])

    def test_a_hang_removed_mid_sweep_is_unreadable(self) -> None:
        gone = self.root / "gone.hang"
        rows, unreadable = cs_sweep.collect([gone], since=None)
        self.assertEqual(rows, ())
        self.assertEqual([u.file for u in unreadable], [str(gone)])
        self.assertTrue(unreadable[0].reason)

    def test_rows_captured_before_since_are_dropped(self) -> None:
        write_report(self.root, "old.ips", report_bytes(time=T0))
        write_report(self.root, "new.ips", report_bytes(time=LATER))
        rows, _ = cs_sweep.collect([self.root], since=date(2021, 3, 9))
        self.assertEqual(_names([r.file for r in rows]), ["new.ips"])

    def test_a_row_captured_on_the_since_day_is_kept(self) -> None:
        write_report(self.root, "a.ips", report_bytes(time=T0))
        rows, _ = cs_sweep.collect([self.root], since=date(2021, 3, 4))
        self.assertEqual(len(rows), 1)

    def test_a_row_with_no_parsable_time_is_kept_under_since(self) -> None:
        write_report(self.root, "a.ips", report_bytes(time="sometime"))
        rows, _ = cs_sweep.collect([self.root], since=date(2099, 1, 1))
        self.assertEqual(len(rows), 1)

    def test_several_paths_are_read_in_the_order_given(self) -> None:
        first = write_report(self.root / "one", "z.ips", report_bytes())
        second = write_report(self.root / "two", "a.ips", report_bytes(time=T1))
        rows, _ = cs_sweep.collect([first.parent, second.parent], since=None)
        self.assertEqual([r.file for r in rows], [str(first), str(second)])


class SweepTest(unittest.TestCase):
    """sweep: rows and unreadable files from collect, bursts from cs_group."""

    def setUp(self) -> None:
        """A temporary folder of reports."""
        self.root = _temp_folder(self)

    def test_a_sweep_holds_rows_unreadable_and_bursts(self) -> None:
        write_report(self.root, "a.ips", report_bytes(time=T0))
        write_report(self.root, "b.ips", report_bytes(time=T1, frames=OTHER_FRAMES))
        write_report(self.root, "broken.ips", b"not a report")
        result = cs_sweep.sweep([self.root], since=None)
        self.assertEqual(len(result.rows), 2)
        self.assertEqual(len(result.unreadable), 1)
        self.assertEqual(len(result.bursts), 1)
        self.assertTrue(result.bursts[0].suspect)

    def test_the_window_splits_bursts(self) -> None:
        write_report(self.root, "a.ips", report_bytes(time=T0))
        write_report(self.root, "b.ips", report_bytes(time=T1))
        narrow = cs_sweep.sweep([self.root], since=None, window=timedelta(seconds=10))
        self.assertEqual(narrow.bursts, ())


class RenderTableTest(unittest.TestCase):
    """render_table: new signatures first, known ones on one line, bursts, then unreadable."""

    def setUp(self) -> None:
        """A temporary folder holding a suspect burst, a lone report and a broken file."""
        self.root = _temp_folder(self)
        write_report(self.root, "a.ips", report_bytes(time=T0))
        write_report(self.root, "b.ips", report_bytes(time=T1))
        write_report(
            self.root,
            "c.ips",
            report_bytes(time=T2, signal="SIGTRAP", frames=OTHER_FRAMES),
        )
        write_report(
            self.root, "d.ips", report_bytes("othertool", build=BUILD_B, time=LATER)
        )
        write_report(self.root, "zz-broken.ips", b"not a report")
        self.result = cs_sweep.sweep([self.root], since=None)
        groups = cs_group.by_signature(self.result.rows)
        self.first = next(iter(groups))

    def test_the_summary_line_counts_reports_and_signatures(self) -> None:
        table = cs_sweep.render_table(self.result, _known(self.first))
        self.assertEqual(
            table.splitlines()[0], "4 report(s), 3 signature(s): 2 new, 1 known"
        )

    def test_new_signatures_come_before_known_ones(self) -> None:
        lines = cs_sweep.render_table(self.result, _known(self.first)).splitlines()
        kinds = [line.split()[0] for line in lines[1:] if not line.startswith(" ")]
        self.assertEqual(kinds, ["NEW", "NEW", "KNOWN", "BURST", "UNREADABLE"])

    def test_a_new_signature_lists_each_of_its_reports(self) -> None:
        table = cs_sweep.render_table(self.result, Store(()))
        self.assertIn(f"NEW    {self.first}  Medium unknown  samplecrash", table)
        self.assertIn("2 report(s)  top: libsample.dylib:sample_free", table)
        self.assertIn(f"    {T0}  {self.root / 'a.ips'}", table)
        self.assertIn(f"    {T1}  {self.root / 'b.ips'}", table)

    def test_a_known_signature_is_one_line_naming_its_slug_and_verdict(self) -> None:
        table = cs_sweep.render_table(self.result, _known(self.first))
        known = [line for line in table.splitlines() if line.startswith("KNOWN")]
        self.assertEqual(
            known,
            [f"KNOWN  {self.first}  sample-overflow (fixed-upstream)  2 report(s)"],
        )
        self.assertNotIn(str(self.root / "a.ips"), table)

    def test_a_suspect_burst_says_possible_memory_corruption(self) -> None:
        table = cs_sweep.render_table(self.result, Store(()))
        bursts = [line for line in table.splitlines() if line.startswith("BURST")]
        self.assertEqual(len(bursts), 1)
        self.assertTrue(bursts[0].endswith("possible memory corruption"))
        self.assertIn("3 report(s), 2 signature(s)", bursts[0])

    def test_a_burst_of_one_signature_is_not_flagged(self) -> None:
        root = _temp_folder(self)
        write_report(root, "a.ips", report_bytes(time=T0))
        write_report(root, "b.ips", report_bytes(time=T1))
        table = cs_sweep.render_table(cs_sweep.sweep([root], since=None), Store(()))
        bursts = [line for line in table.splitlines() if line.startswith("BURST")]
        self.assertEqual(len(bursts), 1)
        self.assertNotIn("memory corruption", bursts[0])

    def test_unreadable_files_are_listed_last(self) -> None:
        lines = cs_sweep.render_table(self.result, Store(())).splitlines()
        self.assertTrue(
            lines[-1].startswith(f"UNREADABLE  {self.root / 'zz-broken.ips'}: ")
        )

    def test_a_signature_with_no_frames_shows_a_question_mark(self) -> None:
        root = _temp_folder(self)
        write_report(root, "SampleApp.hang", b"invented hang report")
        table = cs_sweep.render_table(cs_sweep.sweep([root], since=None), Store(()))
        self.assertIn("SampleApp  hang/  1 report(s)  top: ?", table)

    def test_an_empty_sweep_is_one_summary_line(self) -> None:
        empty = cs_sweep.Sweep((), (), ())
        self.assertEqual(
            cs_sweep.render_table(empty, Store(())),
            "0 report(s), 0 signature(s): 0 new, 0 known\n",
        )

    def test_a_lone_surrogate_is_escaped_and_the_table_encodes(self) -> None:
        root = _temp_folder(self)
        write_report(root, "a.ips", report_bytes("\ud800"))
        table = cs_sweep.render_table(cs_sweep.sweep([root], since=None), Store(()))
        self.assertIn("\\ud800", table)
        table.encode("utf-8")

    def test_a_control_character_in_a_field_is_spelled_out(self) -> None:
        root = _temp_folder(self)
        write_report(root, "a.ips", report_bytes("evil\x1b[2Jname\nNEW"))
        table = cs_sweep.render_table(cs_sweep.sweep([root], since=None), Store(()))
        self.assertIn("evil\\x1b[2Jname\\x0aNEW", table)
        self.assertNotIn("\x1b", table)
        self.assertEqual(len(table.splitlines()), 3)


class RenderJsonTest(unittest.TestCase):
    """render_json: every row, signature, burst and unreadable file, as parseable JSON."""

    def setUp(self) -> None:
        """A temporary folder holding a suspect burst and a broken file."""
        self.root = _temp_folder(self)
        write_report(self.root, "a.ips", report_bytes(time=T0))
        write_report(self.root, "b.ips", report_bytes(time=T1, frames=OTHER_FRAMES))
        write_report(self.root, "broken.ips", b"not a report")
        self.result = cs_sweep.sweep([self.root], since=None)
        self.first = cs_group.signature_id(self.result.rows[0])

    def load(self, store: Store) -> dict[str, list[dict[str, object]]]:
        """Render with `store` and parse the JSON back."""
        data = json.loads(cs_sweep.render_json(self.result, store))
        self.assertIsInstance(data, dict)
        return cast(dict[str, list[dict[str, object]]], data)

    def test_the_top_level_keys(self) -> None:
        data = self.load(Store(()))
        self.assertEqual(
            sorted(data), ["bursts", "rows", "signatures", "simulated", "unreadable"]
        )

    def test_rows_carry_every_field(self) -> None:
        rows = self.load(Store(()))["rows"]
        self.assertEqual(len(rows), 2)
        # Rows are sorted newest-first, so T1 (b.ips) precedes T0 (a.ips).
        self.assertEqual(rows[0]["time"], T1)
        self.assertEqual(rows[0]["process"], "samplecrash")
        self.assertEqual(rows[0]["build"], BUILD_A)
        self.assertEqual(rows[0]["frames"], ["libsample.dylib:sample_alloc"])
        self.assertEqual(rows[1]["time"], T0)
        self.assertEqual(
            rows[1]["frames"],
            [
                "libsample.dylib:sample_free",
                "libsample.dylib:sample_unref",
                "samplecrash:main",
            ],
        )

    def test_signatures_carry_id_count_and_known(self) -> None:
        signatures = self.load(_known(self.first))["signatures"]
        self.assertEqual([s["id"] for s in signatures][0], self.first)
        self.assertEqual([s["count"] for s in signatures], [1, 1])
        self.assertEqual(
            signatures[0]["known"],
            {"slug": "sample-overflow", "verdict": "fixed-upstream"},
        )
        self.assertIsNone(signatures[1]["known"])
        self.assertEqual(_names(cast(list[str], signatures[0]["files"])), ["a.ips"])

    def test_bursts_carry_suspect(self) -> None:
        bursts = self.load(Store(()))["bursts"]
        self.assertEqual(len(bursts), 1)
        self.assertIs(bursts[0]["suspect"], True)
        self.assertEqual(len(cast(list[str], bursts[0]["signatures"])), 2)

    def test_unreadable_files_carry_file_and_reason(self) -> None:
        unreadable = self.load(Store(()))["unreadable"]
        self.assertEqual(
            _names([cast(str, u["file"]) for u in unreadable]), ["broken.ips"]
        )
        self.assertTrue(unreadable[0]["reason"])

    def test_a_lone_surrogate_is_escaped_and_the_json_encodes(self) -> None:
        root = _temp_folder(self)
        write_report(root, "a.ips", report_bytes("\ud800"))
        text = cs_sweep.render_json(cs_sweep.sweep([root], since=None), Store(()))
        text.encode("utf-8")
        self.assertIn("\\ud800", text)


class MinidumpSweepTest(unittest.TestCase):
    """A folder of one report, a real dump, a simulated dump and a header-only dump."""

    def setUp(self) -> None:
        """Write the four files and sweep them."""
        root = _temp_folder(self)
        write_report(root, "a.ips", report_bytes())
        write_report(root, "real.dmp", dump_bytes())
        write_report(root, "sim.dmp", dump_bytes(code=SIMULATED_CODE))
        write_report(root, "zero.dmp", header_only_dump())
        self.result = cs_sweep.sweep([root], since=None)

    def test_simulated_dumps_are_set_apart(self) -> None:
        self.assertEqual(
            _names([r.file for r in self.result.rows]), ["a.ips", "real.dmp"]
        )
        self.assertEqual(_names([r.file for r in self.result.simulated]), ["sim.dmp"])
        self.assertEqual(self.result.simulated[0].exception, SIMULATED)
        (unreadable,) = self.result.unreadable
        self.assertEqual(
            (Path(unreadable.file).name, unreadable.reason),
            ("zero.dmp", "no exception stream"),
        )

    def test_the_table_lists_a_simulated_dump_apart_and_never_as_new(self) -> None:
        text = cs_sweep.render_table(self.result, Store(()))
        (sim,) = self.result.simulated
        self.assertIn(f"SIMULATED  Sample  {sim.time}  {sim.file}\n", text)
        new = [line for line in text.splitlines() if line.startswith("NEW")]
        self.assertEqual(len(new), 2)
        self.assertFalse(any(SIMULATED in line for line in new))
        self.assertTrue(text.startswith("2 report(s), 2 signature(s)"))

    def test_the_json_lists_simulated_dumps_shaped_like_rows(self) -> None:
        data = json.loads(cs_sweep.render_json(self.result, Store(())))
        (sim,) = data["simulated"]
        self.assertEqual(sorted(sim), sorted(data["rows"][0]))
        self.assertEqual(Path(sim["file"]).name, "sim.dmp")

    def test_a_report_typed_simulated_is_not_set_apart(self) -> None:
        # Only a dump can be simulated: a report's exception type is untrusted text.
        root = _temp_folder(self)
        write_report(root, "a.ips", report_bytes(exception=SIMULATED))
        result = cs_sweep.sweep([root], since=None)
        self.assertEqual(_names([r.file for r in result.rows]), ["a.ips"])
        self.assertEqual(result.simulated, ())

    def test_an_upper_case_dmp_is_read_as_a_dump_and_set_apart_when_simulated(
        self,
    ) -> None:
        root = _temp_folder(self)
        write_report(root, "SIM.DMP", dump_bytes(code=SIMULATED_CODE))
        result = cs_sweep.sweep([root], since=None)
        self.assertEqual(_names([r.file for r in result.simulated]), ["SIM.DMP"])
        self.assertEqual(result.rows, ())

    def test_a_sweep_without_dumps_has_no_simulated_rows(self) -> None:
        root = _temp_folder(self)
        write_report(root, "a.ips", report_bytes())
        result = cs_sweep.sweep([root], since=None)
        self.assertEqual(result.simulated, ())
        self.assertNotIn("SIMULATED", cs_sweep.render_table(result, Store(())))


class SourceLabelKernelTest(unittest.TestCase):
    """source_label distinguishes kernel dumps and kernel panics from minidumps and .ips."""

    def _plain_row(self, file: str) -> Row:
        return Row(
            file=file,
            time=T0,
            process="kernel",
            path="",
            parent="",
            responsible="",
            exception="TEST",
            signal="",
            subtype="",
            termination="",
            abort=(),
            thread="",
            frames=(),
            build="",
            os_version="",
            symbols=(),
        )

    def test_windows_kernel_dump_row_is_labeled_kernel_dump(self) -> None:
        row = WindowsKernelDumpRow(
            file="010126-1234-01.dmp",
            time=T0,
            process="kernel",
            path="",
            parent="",
            responsible="",
            exception="TEST",
            signal="",
            subtype="",
            termination="",
            abort=(),
            thread="",
            frames=(),
            build="",
            os_version="",
            symbols=(),
            bugcheck_code=0x50,
            dump_type=1,
        )
        self.assertEqual(cs_sweep.source_label(row), "Kernel dump")

    def test_panic_row_is_labeled_kernel_panic_for_ips_and_panic_files(self) -> None:
        for name in ("panic-full-2026-01-01-000000.ips", "Kernel_2026-01-01.panic"):
            with self.subTest(name=name):
                row = PanicRow(
                    file=name,
                    time=T0,
                    process="kernel",
                    path="",
                    parent="",
                    responsible="",
                    exception=PANIC_EXCEPTION,
                    signal="",
                    subtype="",
                    termination="",
                    abort=(),
                    thread="",
                    frames=(),
                    build="",
                    os_version="",
                    symbols=(),
                )
                self.assertEqual(cs_sweep.source_label(row), "Kernel panic")

    def test_plain_row_falls_back_to_crash_report_or_minidump(self) -> None:
        self.assertEqual(
            cs_sweep.source_label(self._plain_row("a.ips")),
            "Crash report",
        )
        self.assertEqual(
            cs_sweep.source_label(self._plain_row("a.dmp")),
            "Minidump",
        )


if __name__ == "__main__":
    unittest.main()

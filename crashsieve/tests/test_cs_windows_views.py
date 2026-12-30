"""Windows dumps through a sweep: twin dumps counted once, and coarse signatures marked.

Every dump is invented (`_cs_dump_fixtures`).
"""

from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_sweep  # noqa: E402 - needs the library path installed above
from _cs_dump_fixtures import (  # noqa: E402 - as above
    RAISED_PC,
    SAMPLE_TIME,
    dump_bytes,
    windows_dump,
)
from cs_alert_record import AlertRecord  # noqa: E402 - as above
from cs_dump_row import row_from_dump  # noqa: E402 - as above
from cs_group import TWIN_WINDOW, drop_twin_dumps, signature_id  # noqa: E402 - as above
from cs_minidump import SIMULATED, parse_minidump  # noqa: E402 - as above
from cs_page_cap import render_page  # noqa: E402 - as above
from cs_page_model import build_model  # noqa: E402 - as above
from cs_row import COARSE_NOTE, Row  # noqa: E402 - as above
from cs_store import Entry, Store  # noqa: E402 - as above

_BUILT = datetime(2021, 3, 6, 7, 8, tzinfo=UTC)
#: The code Crashpad on Windows gives a dump taken with no crash.
_NO_CRASH = 0x0517_A7ED
_WINDOW_S = int(TWIN_WINDOW.total_seconds())


def _row(file: str, after: int = 0, **options: Any) -> Row:
    """An invented Windows dump's row, `after` seconds past the sample time."""
    data = windows_dump(time=SAMPLE_TIME + after, **options)
    return row_from_dump(file, parse_minidump(data))


def _kept(*rows: Row) -> list[str]:
    """The files `drop_twin_dumps` keeps, in its order."""
    return [row.file for row in drop_twin_dumps(rows)]


class TwinDumpsTest(unittest.TestCase):
    def test_the_window_is_a_minute(self) -> None:
        self.assertEqual(TWIN_WINDOW, timedelta(seconds=60))

    def test_the_first_by_time_stays(self) -> None:
        self.assertEqual(_kept(_row("a", 5), _row("b", 0)), ["b"])

    def test_equal_times_keep_the_first_by_file(self) -> None:
        self.assertEqual(_kept(_row("b"), _row("a")), ["a"])

    def test_the_window_edge(self) -> None:
        self.assertEqual(_kept(_row("a"), _row("b", _WINDOW_S)), ["a"])
        self.assertEqual(_kept(_row("a"), _row("b", _WINDOW_S + 1)), ["a", "b"])

    def test_the_window_is_measured_from_the_dump_that_stays(self) -> None:
        rows = (_row("a"), _row("b", 50), _row("c", 100), _row("d", 110))
        self.assertEqual(_kept(*rows), ["a", "c"])

    def test_another_process_pid_or_signature_is_no_twin(self) -> None:
        renamed = (("C:\\Apps\\other.exe", 0x1_4000_0000, 0x10_0000),)
        rows = (
            _row("a"),
            _row("b", 1, pid=4243),
            _row("c", 2, modules=renamed),
            _row("d", 3, code=0xC000_001D),
        )
        self.assertEqual(_kept(*rows), ["a", "b", "c", "d"])

    def test_a_dump_naming_no_pid_is_kept(self) -> None:
        self.assertEqual(_kept(_row("a", pid=None), _row("b", pid=None)), ["a", "b"])

    def test_process_id_zero_is_no_process_id(self) -> None:
        self.assertEqual(_kept(_row("a", pid=0), _row("b", pid=0)), ["a", "b"])

    def test_two_create_times_are_two_processes(self) -> None:
        # Windows can give a new process the ID of one that just ended.
        same = (_row("a", created=77), _row("b", 1, created=77))
        self.assertEqual(_kept(*same), ["a"])
        reused = (_row("a", created=77), _row("b", 1, created=78))
        self.assertEqual(_kept(*reused), ["a", "b"])

    def test_a_create_time_only_one_dump_states_decides_nothing(self) -> None:
        self.assertEqual(_kept(_row("a", created=77), _row("b", 1)), ["a"])
        self.assertEqual(_kept(_row("a"), _row("b", 1, created=77)), ["a"])

    def test_a_dropped_dumps_create_time_still_tells_a_third_apart(self) -> None:
        # The first names no create time: the second is its twin, the third another process.
        rows = (_row("a"), _row("b", 1, created=77), _row("c", 2, created=78))
        self.assertEqual(_kept(*rows), ["a", "c"])

    def test_a_twin_is_found_past_another_processs_dump(self) -> None:
        rows = (
            _row("a", created=77),
            _row("b", 1, created=78),
            _row("c", 2, created=77),
            _row("d", 3, created=78),
        )
        self.assertEqual(_kept(*rows), ["a", "b"])

    def test_dumps_taken_with_no_crash_are_never_twins(self) -> None:
        rows = (_row("a", code=_NO_CRASH), _row("b", 1, code=_NO_CRASH))
        self.assertEqual(_kept(*rows), ["a", "b"])

    def test_mac_dumps_are_never_twins(self) -> None:
        mac = parse_minidump(dump_bytes(pid=7))
        rows = (row_from_dump("a", mac), row_from_dump("b", mac))
        self.assertEqual(_kept(*rows), ["a", "b"])
        # A row another reader gave a process ID, as an `.ips` report's has, is none either.
        named = [replace(row, pid="7") for row in rows]
        self.assertEqual(_kept(*named), ["a", "b"])

    def test_the_order_given_is_kept(self) -> None:
        rows = (_row("z", 500), _row("m", 3), _row("a", 0))
        self.assertEqual(_kept(*rows), ["z", "a"])


class WindowsSweepTest(unittest.TestCase):
    def setUp(self) -> None:
        """A temporary folder for the dumps."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def sweep(self, dumps: dict[str, bytes], since: date | None = None) -> Any:
        """Write `dumps` by file name, and sweep them."""
        for name, data in dumps.items():
            (self.root / name).write_bytes(data)
        return cs_sweep.sweep([self.root], since=since)

    def page(self, result: cs_sweep.Sweep, store: Store) -> str:
        """The sweep's page."""
        model = build_model(
            result, store, AlertRecord(), built=_BUILT, archive=("dumps",)
        )
        return render_page(model, ())

    def test_a_sweep_counts_twins_once(self) -> None:
        result = self.sweep(
            {
                "sample.exe(1).4242.dmp": windows_dump(time=SAMPLE_TIME + 2),
                "sample.exe.4242.dmp": windows_dump(),
            }
        )
        (row,) = result.rows
        self.assertEqual(Path(row.file).name, "sample.exe.4242.dmp")

    def test_a_dump_taken_with_no_crash_is_set_apart(self) -> None:
        result = self.sweep(
            {
                "none.dmp": windows_dump(code=_NO_CRASH),
                "triggered.dmp": windows_dump(code=0x0CCA_11ED),
                "mac.dmp": dump_bytes(code=_NO_CRASH),
            }
        )
        (apart,) = result.simulated
        self.assertEqual(
            (Path(apart.file).name, apart.exception), ("none.dmp", SIMULATED)
        )
        crashes = {Path(row.file).name: row.exception for row in result.rows}
        self.assertEqual(
            crashes, {"triggered.dmp": "CRASHPAD_TRIGGERED", "mac.dmp": "0x517a7ed"}
        )
        self.assertIn(
            "SIMULATED  sample.exe  ", cs_sweep.render_table(result, Store(()))
        )

    def test_a_coarse_signature_says_so_everywhere_it_is_listed(self) -> None:
        result = self.sweep({"a.dmp": windows_dump(pc=RAISED_PC)})
        (row,) = result.rows
        signature = signature_id(row)
        entry = Entry(
            "sample", "an invented bug", "ours", "2021-03-05", "s", "", (signature,)
        )
        for store in (Store(()), Store((entry,))):
            with self.subTest(known=bool(store.entries)):
                table = cs_sweep.render_table(result, store)
                self.assertEqual(table.count(COARSE_NOTE), 1)
                self.assertEqual(self.page(result, store).count(COARSE_NOTE), 1)
                detail = cs_sweep.render_signature_detail(signature, [row], store)
                self.assertEqual(detail.count(COARSE_NOTE), 1)
                self.assertIn(f"also signed  {row.signed_extra[1]}\n", detail)
                document = json.loads(cs_sweep.render_json(result, store))
                (record,) = document["signatures"]
                self.assertIs(record["coarse"], True)
                self.assertEqual(record["note"], COARSE_NOTE)
                (shown,) = document["rows"]
                self.assertEqual(shown["signed_extra"], list(row.signed_extra))

    def test_no_other_signature_gains_a_word(self) -> None:
        result = self.sweep({"mac.dmp": dump_bytes(), "win.dmp": windows_dump()})
        store = Store(())
        self.assertNotIn(COARSE_NOTE, cs_sweep.render_table(result, store))
        self.assertNotIn(COARSE_NOTE, self.page(result, store))
        document = json.loads(cs_sweep.render_json(result, store))
        for shown in document["rows"]:
            self.assertNotIn("signed_extra", shown)
        mac, windows = document["rows"]
        self.assertEqual(set(windows) - set(mac), {"created", "parameters"})
        self.assertEqual(windows["parameters"], ["0x0", "0x10"])
        for record in document["signatures"]:
            self.assertFalse({"coarse", "note"} & set(record))


if __name__ == "__main__":
    unittest.main()

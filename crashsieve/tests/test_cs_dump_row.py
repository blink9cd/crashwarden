"""Tests for cs_dump_row: one crashsieve row from a minidump, every dump invented."""

from __future__ import annotations

import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

import _cs_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import cs_libs

# cs_dump_row imports cs_row, which imports ips_parse; only cs_libs' bounded search puts it
# on sys.path, so this suite installs it too and imports alone in a fresh interpreter.
cs_libs.install(Path(cs_libs.__file__))

import cs_dump_row  # noqa: E402 - needs the library path installed above
import cs_read  # noqa: E402 - as above
from _cs_dump_fixtures import (  # noqa: E402 - as above
    SAMPLE_MODULES,
    SAMPLE_PC,
    SAMPLE_TIME,
    dump_bytes,
    header_only_dump,
    windows_dump,
)
from cs_dump_row import dump_row, row_from_dump  # noqa: E402 - as above
from cs_group import signature_id  # noqa: E402 - as above
from cs_minidump import (  # noqa: E402 - as above
    SIMULATED,
    SIMULATED_CODE,
    MinidumpError,
    parse_minidump,
)
from cs_row import Row, Unreadable, capture_time  # noqa: E402 - as above

#: The module-list stream type, left out to build a dump with no modules.
_MODULE_LIST = 4
#: How far the second load moves every image and the PC.
_SHIFT = 0x1000_0000
_DEFAULT_DUMP = dump_bytes()
_WINDOWS_DUMP = windows_dump()


class RowFromDumpTest(unittest.TestCase):
    def row(self, **kwargs: Any) -> Row:
        """The row for a dump built with the fixture options `kwargs`."""
        return row_from_dump("x.dmp", parse_minidump(dump_bytes(**kwargs)))

    def test_fields(self) -> None:
        row = self.row(code=1, flags=2)
        self.assertEqual(row.file, "x.dmp")
        self.assertEqual(row.process, "Sample")
        self.assertEqual(row.exception, "EXC_BAD_ACCESS")
        self.assertEqual(row.subtype, "code 0x2")
        self.assertEqual(row.frames, ("Sample:+0x4010",))
        self.assertEqual(row.symbols, ("",))
        self.assertEqual(row.path, SAMPLE_MODULES[0][0])
        self.assertEqual((row.signal, row.build), ("", ""))

    def test_fields_a_dump_cannot_give_are_empty(self) -> None:
        row = self.row()
        empty = (row.parent, row.responsible, row.termination, row.thread)
        self.assertEqual(empty + (row.coalition,), ("", "", "", "", ""))
        self.assertEqual((row.abort, row.os_version), ((), ""))

    def test_no_modules_gives_no_path(self) -> None:
        row = self.row(omit=frozenset({_MODULE_LIST}))
        self.assertEqual((row.path, row.process, row.frames), ("", "?", ("?",)))

    def test_time_is_the_capture_format(self) -> None:
        row = self.row()
        self.assertEqual(capture_time(row), datetime.fromtimestamp(SAMPLE_TIME, tz=UTC))

    def test_simulated(self) -> None:
        self.assertEqual(self.row(code=SIMULATED_CODE).exception, SIMULATED)

    def test_same_place_same_signature_across_loads(self) -> None:
        moved = tuple((n, b + _SHIFT, s) for n, b, s in SAMPLE_MODULES)
        a = self.row()
        b = self.row(modules=moved, pc=SAMPLE_PC + _SHIFT)
        self.assertEqual(signature_id(a), signature_id(b))

    @given(
        st.sampled_from((_DEFAULT_DUMP, _WINDOWS_DUMP)),
        st.binary(max_size=64),
        st.integers(min_value=0, max_value=len(_WINDOWS_DUMP)),
    )
    def test_any_parsed_dump_gives_a_row(
        self, whole: bytes, noise: bytes, at: int
    ) -> None:
        data = bytearray(whole)
        data[at : at + len(noise)] = noise
        try:
            dump = parse_minidump(bytes(data))
        except MinidumpError:
            return
        row = row_from_dump("x.dmp", dump)
        self.assertEqual(len(row.frames), len(row.symbols))


class DumpRowTest(unittest.TestCase):
    def setUp(self) -> None:
        """A temporary folder for the dumps."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def write(self, data: bytes, name: str = "a.dmp") -> Path:
        path = self.root / name
        path.write_bytes(data)
        return path

    def test_reads_a_file(self) -> None:
        path = self.write(dump_bytes())
        row = dump_row(path)
        assert isinstance(row, Row)
        self.assertEqual((row.file, row.process), (str(path), "Sample"))

    def test_header_only_is_unreadable(self) -> None:
        path = self.write(header_only_dump())
        self.assertEqual(dump_row(path), Unreadable(str(path), "no exception stream"))

    def test_oversized_is_unreadable(self) -> None:
        path = self.write(dump_bytes())
        with mock.patch.object(cs_dump_row, "MAX_DUMP_BYTES", 10):
            self.assertEqual(dump_row(path), Unreadable(str(path), "over 10 bytes"))

    def test_exactly_the_bound_is_read(self) -> None:
        data = dump_bytes()
        path = self.write(data)
        with mock.patch.object(cs_dump_row, "MAX_DUMP_BYTES", len(data)):
            self.assertIsInstance(dump_row(path), Row)

    def test_a_windows_dump_over_the_bound_is_read_from_its_start(self) -> None:
        whole = windows_dump()
        path = self.write(whole + bytes(1000))
        with mock.patch.object(cs_dump_row, "MAX_DUMP_BYTES", len(whole)):
            row = dump_row(path)
        assert isinstance(row, Row)
        self.assertEqual((row.process, row.pid), ("sample.exe", "4242"))

    def test_the_start_of_a_large_dump_is_read_byte_for_byte(self) -> None:
        # A text-mode read turns a CR LF pair into one LF and stops at 0x1A on Windows.
        whole = windows_dump(pid=0x0A0D_1A0A)
        path = self.write(whole + bytes(1000))
        with mock.patch.object(cs_dump_row, "MAX_DUMP_BYTES", len(whole)):
            row = dump_row(path)
        assert isinstance(row, Row)
        self.assertEqual(row.pid, str(0x0A0D_1A0A))

    def test_a_large_dump_whose_start_lacks_the_fields_is_unreadable(self) -> None:
        path = self.write(windows_dump())
        with mock.patch.object(cs_dump_row, "MAX_DUMP_BYTES", 400):
            self.assertEqual(dump_row(path), Unreadable(str(path), "over 400 bytes"))

    def test_a_mac_dump_over_the_bound_stays_unreadable(self) -> None:
        whole = dump_bytes()
        path = self.write(whole + bytes(1000))
        reason = f"over {len(whole)} bytes"
        with mock.patch.object(cs_dump_row, "MAX_DUMP_BYTES", len(whole)):
            self.assertEqual(dump_row(path), Unreadable(str(path), reason))

    def test_a_large_dump_gone_before_its_start_is_read_is_unreadable(self) -> None:
        path = self.write(windows_dump())
        for outcome, reason in (
            ({"return_value": None}, "not a regular file"),
            ({"side_effect": OSError("gone")}, "gone"),
        ):
            with (
                self.subTest(outcome=outcome),
                mock.patch.object(cs_dump_row, "MAX_DUMP_BYTES", 10),
                mock.patch.object(cs_dump_row, "read_head", **outcome),
            ):
                self.assertEqual(dump_row(path), Unreadable(str(path), reason))

    def test_missing_file_is_unreadable(self) -> None:
        path = self.root / "gone.dmp"
        with self.assertRaises(OSError) as caught:
            cs_read.read_capped(path, 1)
        self.assertEqual(dump_row(path), Unreadable(str(path), str(caught.exception)))


if __name__ == "__main__":
    unittest.main()

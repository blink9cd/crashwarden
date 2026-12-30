"""Tests for cs_kernel_dump: Windows PAGEDU64 kernel dump parser and dbgeng enrichment."""

from __future__ import annotations

import struct
import sys
import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

import _cs_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import cs_libs

# cs_dump_row imports cs_row, which imports ips_parse; install shared libs so this suite
# imports cleanly when run standalone in a fresh interpreter.
cs_libs.install(Path(cs_libs.__file__))

import cs_dump_row  # noqa: E402 - needs the library path installed above
import cs_kernel_dump  # noqa: E402 - as above
from cs_dump_row import dump_row  # noqa: E402 - as above
from cs_kernel_dump import (  # noqa: E402 - as above
    BUGCHECK_NAMES,
    HEADER_SIZE,
    KernelDumpError,
    WindowsKernelDumpRow,
    bugcheck_name,
    enrich_with_dbgeng,
    filetime_to_datetime,
    is_kernel_dump,
    kernel_dump_row,
    parse_kernel_dump_header,
)
from cs_row import Unreadable, WindowsDumpRow, capture_time  # noqa: E402 - as above

#: 2026-01-15 12:30:45 UTC as Windows FILETIME (100-ns ticks since 1601-01-01).
_SAMPLE_DT = datetime(2026, 1, 15, 12, 30, 45, tzinfo=UTC)
_FILETIME_EPOCH = datetime(1601, 1, 1, tzinfo=UTC)
_SAMPLE_FILETIME = int((_SAMPLE_DT - _FILETIME_EPOCH).total_seconds()) * 10_000_000


def build_kernel_dump(
    *,
    magic: bytes = b"PAGEDU64",
    major_version: int = 15,
    minor_version: int = 26300,
    machine_image_type: int = 0x8664,
    number_processors: int = 16,
    bugcheck_code: int = 0x133,
    parameters: tuple[int, int, int, int] = (0x1, 0x1E00, 0xFFFFF800_00001000, 0x0),
    exception_code: int = 0,
    exception_flags: int = 0,
    exception_record: int = 0,
    exception_address: int = 0,
    exception_num_params: int = 0,
    dump_type: int = 4,
    system_time: int = _SAMPLE_FILETIME,
    size: int = HEADER_SIZE,
) -> bytes:
    """Build a synthetic x64 DUMP_HEADER64 buffer with the given fields."""
    buf = bytearray(size)
    buf[0 : len(magic)] = magic
    if size >= HEADER_SIZE:
        struct.pack_into("<II", buf, 0x008, major_version, minor_version)
        struct.pack_into("<II", buf, 0x030, machine_image_type, number_processors)
        struct.pack_into("<I", buf, 0x038, bugcheck_code)
        struct.pack_into("<QQQQ", buf, 0x040, *parameters)
        struct.pack_into(
            "<IIQQI",
            buf,
            0x800,
            exception_code,
            exception_flags,
            exception_record,
            exception_address,
            exception_num_params,
        )
        struct.pack_into("<I", buf, 0xF98, dump_type)
        struct.pack_into("<Q", buf, 0xFA8, system_time)
    return bytes(buf)


class DetectionTest(unittest.TestCase):
    def test_is_kernel_dump_matches_exact_magic(self) -> None:
        self.assertTrue(is_kernel_dump(b"PAGEDU64"))
        self.assertTrue(is_kernel_dump(b"PAGEDU64" + b"\x00" * 32))

    def test_is_kernel_dump_rejects_short_and_other_magic(self) -> None:
        self.assertFalse(is_kernel_dump(b""))
        self.assertFalse(is_kernel_dump(b"PAGEDU6"))
        self.assertFalse(is_kernel_dump(b"MDMP\x93\xa7\x00\x00"))
        self.assertFalse(is_kernel_dump(b"PAGEDUMP"))


class ParseHeaderTest(unittest.TestCase):
    def test_parses_known_bugcheck_fields(self) -> None:
        raw = build_kernel_dump(bugcheck_code=0x133, minor_version=26300, dump_type=4)
        hdr = parse_kernel_dump_header(raw)
        self.assertEqual(hdr.major_version, 15)
        self.assertEqual(hdr.minor_version, 26300)
        self.assertEqual(hdr.machine_image_type, 0x8664)
        self.assertEqual(hdr.number_processors, 16)
        self.assertEqual(hdr.bugcheck_code, 0x133)
        self.assertEqual(hdr.parameters, (0x1, 0x1E00, 0xFFFFF800_00001000, 0x0))
        self.assertEqual(hdr.dump_type, 4)
        self.assertEqual(hdr.system_time, _SAMPLE_FILETIME)
        self.assertEqual(hdr.timestamp, _SAMPLE_DT)
        self.assertEqual(bugcheck_name(hdr.bugcheck_code), "DPC_WATCHDOG_VIOLATION")

    def test_unknown_bugcheck_formats_as_hex(self) -> None:
        raw = build_kernel_dump(bugcheck_code=0xDEAD_BEEF)
        hdr = parse_kernel_dump_header(raw)
        self.assertEqual(bugcheck_name(hdr.bugcheck_code), "BUGCHECK_0xDEADBEEF")

    def test_all_documented_bugcheck_names_present(self) -> None:
        for code in (
            0xA,
            0x19,
            0x1A,
            0x1E,
            0x3B,
            0x3D,
            0x50,
            0x7E,
            0x9F,
            0xC2,
            0xC5,
            0xD1,
            0x116,
            0x117,
            0x124,
            0x133,
            0x139,
            0x141,
            0x15F,
        ):
            self.assertIn(code, BUGCHECK_NAMES)

    def test_parses_0x3d_exception_record(self) -> None:
        raw = build_kernel_dump(
            bugcheck_code=0x3D,
            exception_code=0xC000_0005,
            exception_flags=0x1,
            exception_record=0xFFFFF800_00002000,
            exception_address=0xFFFFF800_00003000,
            exception_num_params=2,
        )
        hdr = parse_kernel_dump_header(raw)
        self.assertEqual(hdr.bugcheck_code, 0x3D)
        self.assertEqual(
            bugcheck_name(hdr.bugcheck_code), "INTERRUPT_EXCEPTION_NOT_HANDLED"
        )
        self.assertEqual(hdr.exception_record.code, 0xC000_0005)
        self.assertEqual(hdr.exception_record.flags, 0x1)
        self.assertEqual(hdr.exception_record.record, 0xFFFFF800_00002000)
        self.assertEqual(hdr.exception_record.address, 0xFFFFF800_00003000)
        self.assertEqual(hdr.exception_record.number_parameters, 2)

    def test_zero_and_overflow_filetime_yield_none(self) -> None:
        self.assertIsNone(filetime_to_datetime(0))
        self.assertIsNone(filetime_to_datetime((1 << 64) - 1))
        hdr_zero = parse_kernel_dump_header(build_kernel_dump(system_time=0))
        self.assertIsNone(hdr_zero.timestamp)
        hdr_max = parse_kernel_dump_header(build_kernel_dump(system_time=(1 << 64) - 1))
        self.assertIsNone(hdr_max.timestamp)

    def test_truncated_or_bad_magic_raises_kernel_dump_error(self) -> None:
        with self.assertRaises(KernelDumpError):
            parse_kernel_dump_header(b"PAGEDU64" + b"\x00" * 100)
        with self.assertRaises(KernelDumpError):
            parse_kernel_dump_header(build_kernel_dump(magic=b"MDMP\x93\xa7\x00\x00"))
        with self.assertRaises(KernelDumpError):
            parse_kernel_dump_header(b"")


class EnrichmentTest(unittest.TestCase):
    def test_non_windows_returns_empty_immediately(self) -> None:
        with (
            mock.patch.object(sys, "platform", "linux"),
            mock.patch.object(cs_kernel_dump, "_query_dbgeng") as query_mock,
        ):
            self.assertEqual(enrich_with_dbgeng(Path("fake.dmp")), ("", ()))
            query_mock.assert_not_called()

    def test_windows_oserror_returns_empty(self) -> None:
        with (
            mock.patch.object(sys, "platform", "win32"),
            mock.patch.object(
                cs_kernel_dump, "_query_dbgeng", side_effect=OSError("dbgeng missing")
            ),
        ):
            self.assertEqual(enrich_with_dbgeng(Path("fake.dmp")), ("", ()))

    def test_windows_success_returns_module_and_frames(self) -> None:
        expected = ("nvlddmkm.sys", ("nvlddmkm.sys:+0x1234",))
        with (
            mock.patch.object(sys, "platform", "win32"),
            mock.patch.object(cs_kernel_dump, "_query_dbgeng", return_value=expected),
        ):
            self.assertEqual(enrich_with_dbgeng(Path("fake.dmp")), expected)


class KernelDumpRowTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_unenriched_row_fields_and_coarse_signature(self) -> None:
        raw = build_kernel_dump(bugcheck_code=0x133, minor_version=26300, dump_type=4)
        path = self.root / "kernel.dmp"
        with mock.patch.object(
            cs_kernel_dump, "enrich_with_dbgeng", return_value=("", ())
        ):
            row = kernel_dump_row(path, raw)
        self.assertIsInstance(row, WindowsKernelDumpRow)
        self.assertIsInstance(row, WindowsDumpRow)
        self.assertEqual(row.file, str(path))
        self.assertEqual(row.process, "ntoskrnl.exe")
        self.assertEqual(row.exception, "DPC_WATCHDOG_VIOLATION")
        self.assertEqual(row.frames, ("bugcheck:0x133",))
        self.assertEqual(row.symbols, ("",))
        self.assertEqual(row.parameters, ("0x1", "0x1e00", "0xfffff80000001000", "0x0"))
        self.assertEqual(row.build, "26300")
        self.assertEqual(row.os_version, "Windows 26300")
        self.assertEqual(row.time, "2026-01-15 12:30:45.000000 +0000")
        self.assertEqual(capture_time(row), _SAMPLE_DT)
        self.assertEqual(row.signed_extra, ("0x133", "0x1"))
        self.assertTrue(row.coarse)
        self.assertEqual(row.bugcheck_code, 0x133)
        self.assertEqual(row.dump_type, 4)

    def test_enriched_row_uses_dbgeng_module_and_frames(self) -> None:
        raw = build_kernel_dump(bugcheck_code=0x116, minor_version=0, system_time=0)
        path = self.root / "gpu.dmp"
        with mock.patch.object(
            cs_kernel_dump,
            "enrich_with_dbgeng",
            return_value=("nvlddmkm.sys", ("nvlddmkm.sys:+0x1234",)),
        ):
            row = kernel_dump_row(path, raw, allow_dbgeng=True)
        self.assertEqual(row.process, "nvlddmkm.sys")
        self.assertEqual(row.exception, "VIDEO_TDR_FAILURE")
        self.assertEqual(row.frames, ("nvlddmkm.sys:+0x1234",))
        self.assertEqual(row.symbols, ("",))
        self.assertEqual(row.build, "")
        self.assertEqual(row.os_version, "")
        self.assertEqual(row.time, "")
        self.assertEqual(row.signed_extra, ())
        self.assertFalse(row.coarse)

    def test_dump_row_reads_small_kernel_dump(self) -> None:
        path = self.root / "mini.dmp"
        path.write_bytes(build_kernel_dump(bugcheck_code=0x50))
        with mock.patch.object(
            cs_kernel_dump, "enrich_with_dbgeng", return_value=("", ())
        ):
            row = dump_row(path)
        assert isinstance(row, WindowsKernelDumpRow)
        self.assertEqual(row.exception, "PAGE_FAULT_IN_NONPAGED_AREA")

    def test_dump_row_maps_truncated_kernel_dump_to_unreadable(self) -> None:
        path = self.root / "short.dmp"
        path.write_bytes(b"PAGEDU64" + b"\x00" * 32)
        result = dump_row(path)
        self.assertIsInstance(result, Unreadable)

    def test_kernel_dump_row_skips_dbgeng_when_disallowed(self) -> None:
        raw = build_kernel_dump(bugcheck_code=0x133)
        path = self.root / "huge.dmp"
        with mock.patch.object(cs_kernel_dump, "enrich_with_dbgeng") as enrich_mock:
            row = kernel_dump_row(path, raw, allow_dbgeng=False)
        enrich_mock.assert_not_called()
        self.assertEqual(row.process, "ntoskrnl.exe")
        self.assertEqual(row.frames, ("bugcheck:0x133",))

    def test_dump_row_reads_large_kernel_dump_over_cap(self) -> None:
        raw = build_kernel_dump(bugcheck_code=0x9F)
        path = self.root / "memory.dmp"
        path.write_bytes(raw + b"\x00" * 1024)
        read_sizes: list[int] = []
        real_read_head = cs_dump_row.read_head

        def spy_read_head(target: Path, limit: int) -> bytes | None:
            read_sizes.append(limit)
            return real_read_head(target, limit)

        with (
            mock.patch.object(cs_dump_row, "MAX_DUMP_BYTES", len(raw)),
            mock.patch.object(cs_dump_row, "read_head", side_effect=spy_read_head),
            mock.patch.object(cs_kernel_dump, "enrich_with_dbgeng") as enrich_mock,
        ):
            row = dump_row(path)
        assert isinstance(row, WindowsKernelDumpRow)
        self.assertEqual(row.exception, "DRIVER_POWER_STATE_FAILURE")
        enrich_mock.assert_not_called()
        self.assertEqual(read_sizes, [len(raw) + 1])

    def test_large_truncated_kernel_dump_is_unreadable(self) -> None:
        raw = build_kernel_dump(bugcheck_code=0x9F)
        path = self.root / "memory_short_cap.dmp"
        path.write_bytes(raw)
        with mock.patch.object(cs_dump_row, "MAX_DUMP_BYTES", 64):
            self.assertEqual(dump_row(path), Unreadable(str(path), "over 64 bytes"))


class FuzzTest(unittest.TestCase):
    @given(st.binary(max_size=8192))
    def test_fuzz_parse_kernel_dump_header(self, data: bytes) -> None:
        try:
            hdr = parse_kernel_dump_header(data)
        except KernelDumpError:
            return
        self.assertEqual(len(hdr.parameters), 4)
        self.assertTrue(bool(bugcheck_name(hdr.bugcheck_code)))


if __name__ == "__main__":
    unittest.main()

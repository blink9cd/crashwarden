"""Tests for cs_minidump: the few fields of a minidump, read from bytes that are never trusted."""

from __future__ import annotations

import struct
import unittest

from hypothesis import given
from hypothesis import strategies as st

import _cs_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
from _cs_dump_fixtures import (
    PC_AT,
    SAMPLE_MODULES,
    SAMPLE_PC,
    SAMPLE_TIME,
    dump_bytes,
    header_only_dump,
)
from cs_minidump import (
    EXCEPTION_STREAM_BYTES,
    MAX_MODULES,
    MAX_NAME_BYTES,
    MAX_STREAMS,
    SIMULATED,
    SIMULATED_CODE,
    MinidumpError,
    crash_frame,
    exception_name,
    parse_minidump,
    process_name,
)

#: Stream types, as the builder writes them.
_MODULE_LIST, _EXCEPTION, _SYSTEM_INFO = 4, 6, 7
#: Offsets inside the exception stream (the thread context's size and location) and inside a
#: module record (its name's location), from Breakpad's minidump_format.h.
_CONTEXT_LOCATION_AT = 160
_NAME_RVA_AT = 20
_RECORD_SIZE = 108
_ENTRY_SIZE = 12
_HEADER_SIZE = 32


def _entry_at(data: bytes | bytearray, kind: int) -> int:
    """The offset of the directory entry for stream `kind` in a builder's dump."""
    (count,) = struct.unpack_from("<I", data, 8)
    for index in range(count):
        at = _HEADER_SIZE + _ENTRY_SIZE * index
        if struct.unpack_from("<I", data, at)[0] == kind:
            return at
    raise AssertionError(f"no stream {kind}")


def _stream(data: bytes | bytearray, kind: int) -> tuple[int, int]:
    """The (size, offset) of stream `kind`, read from the dump's own directory."""
    size, rva = struct.unpack_from("<II", data, _entry_at(data, kind) + 4)
    return size, rva


def _context(data: bytes) -> tuple[int, int]:
    """The (size, offset) of the crashing thread's context, from the exception stream."""
    _, at = _stream(data, _EXCEPTION)
    size, rva = struct.unpack_from("<II", data, at + _CONTEXT_LOCATION_AT)
    return size, rva


def _name_rva_at(data: bytes | bytearray, index: int) -> int:
    """The offset of module `index`'s name-location field."""
    _, at = _stream(data, _MODULE_LIST)
    return at + 4 + index * _RECORD_SIZE + _NAME_RVA_AT


def _name_at(data: bytes | bytearray, index: int = 0) -> int:
    """The offset of module `index`'s name (its byte-length field)."""
    (rva,) = struct.unpack_from("<I", data, _name_rva_at(data, index))
    return rva


#: The default dump, whose whole length the mutation property may reach.
_DEFAULT_DUMP = dump_bytes()


class ParseMinidumpTest(unittest.TestCase):
    def test_reads_code_flags_arch_and_pc(self) -> None:
        dump = parse_minidump(dump_bytes(code=1, flags=2))
        self.assertEqual(
            (dump.code, dump.flags, dump.arch, dump.pc), (1, 2, 12, SAMPLE_PC)
        )

    def test_reads_time_and_modules_in_order(self) -> None:
        dump = parse_minidump(dump_bytes())
        self.assertEqual(dump.time, SAMPLE_TIME)
        self.assertEqual(
            [(m.name, m.base, m.size) for m in dump.modules], list(SAMPLE_MODULES)
        )

    def test_amd64_pc_comes_from_rip(self) -> None:
        self.assertEqual(parse_minidump(dump_bytes(arch=9, pc=0x2000)).pc, 0x2000)

    def test_old_arm64_layout_is_read(self) -> None:
        self.assertEqual(parse_minidump(dump_bytes(arch=0x8003, pc=0x3000)).pc, 0x3000)

    def test_unknown_architecture_has_no_pc(self) -> None:
        self.assertIsNone(parse_minidump(dump_bytes(arch=0x77)).pc)

    def test_no_system_info_has_no_arch_and_no_pc(self) -> None:
        dump = parse_minidump(dump_bytes(omit=frozenset({7})))
        self.assertEqual((dump.arch, dump.pc), (None, None))

    def test_system_info_stated_under_two_bytes_has_no_arch_and_no_pc(self) -> None:
        # The stream states 0 bytes, but the two bytes after its start look like a valid
        # architecture: reading them would take them from outside the stream.
        data = bytearray(dump_bytes())
        struct.pack_into("<I", data, _entry_at(data, _SYSTEM_INFO) + 4, 0)
        dump = parse_minidump(bytes(data))
        self.assertEqual((dump.arch, dump.pc), (None, None))

    def test_no_module_list_gives_no_modules(self) -> None:
        self.assertEqual(parse_minidump(dump_bytes(omit=frozenset({4}))).modules, ())

    def test_context_too_short_for_the_pc_has_no_pc(self) -> None:
        data = bytearray(dump_bytes())
        _, at = _stream(data, _EXCEPTION)
        struct.pack_into("<I", data, at + _CONTEXT_LOCATION_AT, PC_AT[12] + 7)
        self.assertIsNone(parse_minidump(bytes(data)).pc)

    def test_context_just_long_enough_for_the_pc_has_it(self) -> None:
        data = bytearray(dump_bytes())
        _, at = _stream(data, _EXCEPTION)
        struct.pack_into("<I", data, at + _CONTEXT_LOCATION_AT, PC_AT[12] + 8)
        self.assertEqual(parse_minidump(bytes(data)).pc, SAMPLE_PC)

    def test_distinct_names_as_long_as_the_file_allows_are_read(self) -> None:
        names = [(f"/{index:03d}" + "x" * 2000, index << 32, 1) for index in range(8)]
        dump = parse_minidump(dump_bytes(modules=names))
        self.assertEqual([m.name for m in dump.modules], [n for n, _, _ in names])


class RefusalTest(unittest.TestCase):
    def assert_refused(self, data: bytes, reason: str) -> None:
        with self.assertRaises(MinidumpError) as caught:
            parse_minidump(data)
        self.assertEqual(str(caught.exception), reason)

    def test_wrong_magic(self) -> None:
        self.assert_refused(dump_bytes(magic=b"XXXX"), "not a minidump")

    def test_wrong_version(self) -> None:
        self.assert_refused(
            dump_bytes(version=0x1234), "unsupported minidump version 0x1234"
        )

    def test_version_high_bits_are_ignored(self) -> None:
        parse_minidump(dump_bytes(version=0x0005_A793))

    def test_header_only_dump_has_no_exception_stream(self) -> None:
        self.assert_refused(header_only_dump(), "no exception stream")

    def test_short_file(self) -> None:
        self.assert_refused(b"MDMP", "truncated header")

    def test_directory_past_the_end(self) -> None:
        self.assert_refused(dump_bytes()[:40], "truncated stream directory")

    def test_too_many_streams(self) -> None:
        data = bytearray(dump_bytes())
        struct.pack_into("<I", data, 8, MAX_STREAMS + 1)
        self.assert_refused(
            bytes(data), f"{MAX_STREAMS + 1} streams, over {MAX_STREAMS}"
        )

    def test_too_many_modules(self) -> None:
        data = bytearray(dump_bytes())
        # The module list is the last directory entry; its rva is the entry's third field.
        (streams,) = struct.unpack_from("<I", data, 8)
        (list_at,) = struct.unpack_from("<I", data, 32 + 12 * (streams - 1) + 8)
        struct.pack_into("<I", data, list_at, MAX_MODULES + 1)
        self.assert_refused(
            bytes(data), f"{MAX_MODULES + 1} modules, over {MAX_MODULES}"
        )

    def test_more_modules_than_the_stream_holds(self) -> None:
        data = bytearray(dump_bytes())
        size, at = _stream(data, _MODULE_LIST)
        room = (size - 4) // _RECORD_SIZE
        struct.pack_into("<I", data, at, room + 1)
        self.assert_refused(
            bytes(data), f"{room + 1} modules, over the {room} the stream holds"
        )

    def test_names_sharing_one_location_are_capped(self) -> None:
        long_name = "/" + "a" * 4000
        modules = [(long_name, 0, 1)] + [("/b", 0, 1)] * 200
        data = bytearray(dump_bytes(modules=modules))
        shared = _name_at(data)
        for index in range(len(modules)):
            struct.pack_into("<I", data, _name_rva_at(data, index), shared)
        self.assert_refused(
            bytes(data), f"module names total over the file's {len(data)} bytes"
        )

    def test_truncated_exception_record(self) -> None:
        data = dump_bytes()
        _, at = _stream(data, _EXCEPTION)
        cut = at + _CONTEXT_LOCATION_AT + 4
        self.assert_refused(data[:cut], "truncated exception record")

    def test_exception_stream_stated_too_short(self) -> None:
        # A stream stating fewer bytes than the record would read the next stream's bytes.
        data = bytearray(dump_bytes())
        short = EXCEPTION_STREAM_BYTES - 1
        struct.pack_into("<I", data, _entry_at(data, _EXCEPTION) + 4, short)
        self.assert_refused(
            bytes(data),
            f"exception stream of {short} bytes, under {EXCEPTION_STREAM_BYTES}",
        )

    def test_exception_stream_stated_exactly_long_enough(self) -> None:
        data = dump_bytes()
        self.assertEqual(_stream(data, _EXCEPTION)[0], EXCEPTION_STREAM_BYTES)
        parse_minidump(data)

    def test_truncated_system_info(self) -> None:
        # The system-info stream comes first in the file, so cutting the file there would
        # cut the exception stream too; point its directory entry at the last byte instead.
        data = bytearray(dump_bytes())
        struct.pack_into("<I", data, _entry_at(data, _SYSTEM_INFO) + 8, len(data) - 1)
        self.assert_refused(bytes(data), "truncated system info")

    def test_truncated_thread_context(self) -> None:
        data = dump_bytes(omit=frozenset({_MODULE_LIST}))
        _, at = _context(data)
        self.assert_refused(data[: at + PC_AT[12] + 4], "truncated thread context")

    def test_truncated_module_list(self) -> None:
        data = dump_bytes()
        _, at = _stream(data, _MODULE_LIST)
        # Inside the first record's name location, the last field the reader takes.
        cut = at + 4 + _NAME_RVA_AT + 2
        self.assert_refused(data[:cut], "truncated module list")

    def test_module_name_past_the_end(self) -> None:
        data = dump_bytes()
        self.assert_refused(data[: len(data) - 10], "truncated module name")

    def test_odd_module_name_length(self) -> None:
        data = bytearray(dump_bytes(modules=(("/a", 0, 1),)))
        name_at = len(data) - 4 - 4 - 2  # length field of the one name
        self.assertEqual(name_at, _name_at(data))
        struct.pack_into("<I", data, name_at, 3)
        self.assert_refused(bytes(data), "bad module name length")

    def test_overlong_module_name_length(self) -> None:
        data = bytearray(dump_bytes())
        struct.pack_into("<I", data, _name_at(data), MAX_NAME_BYTES + 2)
        self.assert_refused(bytes(data), "bad module name length")


class NamingTest(unittest.TestCase):
    def test_exception_names(self) -> None:
        self.assertEqual(exception_name(1), "EXC_BAD_ACCESS")
        self.assertEqual(exception_name(10), "EXC_CRASH")
        self.assertEqual(exception_name(SIMULATED_CODE), SIMULATED)
        self.assertEqual(exception_name(0x43506E78), "NSException")
        self.assertEqual(exception_name(0x99), "0x99")

    def test_process_is_main_module_basename(self) -> None:
        self.assertEqual(process_name(parse_minidump(dump_bytes())), "Sample")

    def test_process_unknown_without_modules(self) -> None:
        self.assertEqual(
            process_name(parse_minidump(dump_bytes(omit=frozenset({4})))), "?"
        )

    def test_crash_frame_is_module_and_offset(self) -> None:
        self.assertEqual(crash_frame(parse_minidump(dump_bytes())), "Sample:+0x4010")

    def test_crash_frame_unknown_outside_every_module(self) -> None:
        self.assertEqual(crash_frame(parse_minidump(dump_bytes(pc=0x10))), "?")

    def test_crash_frame_unknown_without_pc(self) -> None:
        self.assertEqual(crash_frame(parse_minidump(dump_bytes(arch=0x77))), "?")


class FuzzTest(unittest.TestCase):
    @given(st.binary(max_size=2048))
    def test_fuzz_parse_minidump(self, data: bytes) -> None:
        try:
            dump = parse_minidump(data)
        except MinidumpError:
            return
        crash_frame(dump)
        process_name(dump)

    @given(
        st.binary(max_size=64),
        st.integers(min_value=0, max_value=len(_DEFAULT_DUMP)),
    )
    def test_mutated_dump_parses_or_is_refused(self, noise: bytes, at: int) -> None:
        data = bytearray(_DEFAULT_DUMP)
        data[at : at + len(noise)] = noise
        try:
            parse_minidump(bytes(data))
        except MinidumpError:
            pass

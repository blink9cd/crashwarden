"""Tests for ck_excerpt: what an excerpt holds, what it leaves out, and a hostile dump."""

from __future__ import annotations

import io
import struct
import unittest
from unittest import mock

from hypothesis import given, settings
from hypothesis import strategies as st

import _ck_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import ck_excerpt
from _ck_dump_fixtures import (
    CRASH_SP,
    CRASHED,
    LATER_SP,
    MODULES,
    PRIVATE,
    STACK_BYTES,
    STACK_START,
    STAMP,
    UNLOADED,
    FullDump,
    context,
    crashsieve_reader,
    stack_bytes,
)
from ck_excerpt import ExcerptError, build_excerpt

READER = crashsieve_reader()
STACK = stack_bytes()
FROM_SP = CRASH_SP - STACK_START


def excerpt(dump: bytes) -> bytes:
    """`dump`'s excerpt."""
    return build_excerpt(io.BytesIO(dump))


def places(data: bytes | bytearray) -> dict[int, tuple[int, int]]:
    """Each stream's offset and size by type."""
    _, _, count, at, _, _, _ = struct.unpack_from("<4sIIIIIQ", data)
    entries = [struct.unpack_from("<III", data, at + 12 * i) for i in range(count)]
    found = {kind: (place, size) for kind, size, place in entries}
    assert len(found) == count
    return found


def streams(data: bytes) -> dict[int, bytes]:
    """Each stream of `data` by type, checked to be inside it."""
    found = places(data)
    assert all(at + size <= len(data) for at, size in found.values())
    return {kind: data[at : at + size] for kind, (at, size) in found.items()}


def string_at(data: bytes, at: int) -> str:
    """The string at `at`."""
    (size,) = struct.unpack_from("<I", data, at)
    return data[at + 4 : at + 4 + size].decode("utf-16-le")


def stack_of(data: bytes) -> tuple[int, bytes]:
    """The one thread's stack: its address and bytes, as thread and memory list agree."""
    found = streams(data)
    start, size, at = struct.unpack_from("<QII", found[3], 4 + 24)
    if 5 in found:
        assert found[5] == struct.pack("<IQII", 1, start, size, at)
    else:
        assert (size, at) == (0, 0)
    return start, data[at : at + size]


class HoldsTest(unittest.TestCase):
    """What an excerpt of an ordinary full dump holds, and all it holds."""

    def setUp(self) -> None:
        """One dump and its excerpt."""
        self.dump = FullDump().build()
        self.data = excerpt(self.dump)
        self.streams = streams(self.data)

    def test_it_holds_seven_streams_and_the_dump_s_time(self) -> None:
        self.assertEqual({3, 4, 5, 6, 7, 14, 15}, set(self.streams))
        header = struct.unpack_from("<4sIIIIIQ", self.data)
        # The flags say what an excerpt holds, not what its dump did.
        self.assertEqual((b"MDMP", 0x61B1_A793, 7, 32, 0, STAMP, 0x20), header)

    def test_crashsieve_reads_the_same_of_it_as_of_the_whole_dump(self) -> None:
        # Everything crashsieve signs a dump by is in this one value.
        whole = READER.parse_minidump(self.dump)
        self.assertEqual(whole, READER.parse_minidump(self.data))
        self.assertEqual(MODULES, tuple(m.name for m in whole.modules))
        self.assertEqual((4242, 2), (whole.pid, whole.platform))

    def test_it_holds_the_crashed_thread_alone_with_its_own_context(self) -> None:
        rows = self.streams[3]
        self.assertEqual((1, CRASHED), struct.unpack_from("<II", rows))
        self.assertEqual(4 + 48, len(rows))
        size, at = struct.unpack_from("<II", rows, 4 + 40)
        self.assertEqual(context(LATER_SP), self.data[at : at + size])

    def test_its_memory_is_the_stack_from_the_pointer_at_the_crash_up(self) -> None:
        self.assertEqual((CRASH_SP, STACK[FROM_SP:]), stack_of(self.data))

    def test_the_names_it_points_to_are_the_dump_s(self) -> None:
        (service_pack,) = struct.unpack_from("<I", self.streams[7], 24)
        self.assertEqual("Service Pack 7", string_at(self.data, service_pack))
        (unloaded,) = struct.unpack_from("<I", self.streams[14], 12 + 20)
        self.assertEqual(UNLOADED, string_at(self.data, unloaded))

    def test_no_other_memory_or_stream_and_no_debug_record_is_in_it(self) -> None:
        self.assertIn(PRIVATE, self.dump)
        self.assertNotIn(PRIVATE, self.data)
        for index in range(len(MODULES)):
            records = self.streams[4][4 + 108 * index + 76 :][:16]
            self.assertEqual(bytes(16), records)

    def test_an_excerpt_s_own_excerpt_is_the_same(self) -> None:
        self.assertEqual(self.data, excerpt(self.data))


class StackTest(unittest.TestCase):
    """Where the stack is found, and how much of it is kept."""

    def test_a_stack_the_thread_itself_points_to_is_found_there(self) -> None:
        dump = FullDump(stack_in_thread=True, omit=frozenset({9})).build()
        self.assertEqual((CRASH_SP, STACK[FROM_SP:]), stack_of(excerpt(dump)))

    def test_a_long_stack_is_cut_at_the_cap_from_the_pointer_up(self) -> None:
        with mock.patch.object(ck_excerpt, "MAX_STACK_BYTES", 64):
            start, kept = stack_of(excerpt(FullDump().build()))
        self.assertEqual((CRASH_SP, STACK[FROM_SP : FROM_SP + 64]), (start, kept))

    def test_without_a_context_at_the_crash_the_thread_s_own_gives_the_pointer(
        self,
    ) -> None:
        dump = FullDump(crash_context=b"").build()
        self.assertEqual(LATER_SP, stack_of(excerpt(dump))[0])

    def test_without_a_pointer_in_the_stack_all_of_it_is_kept(self) -> None:
        for name, dump in (
            ("elsewhere", FullDump(crash_context=context(0x99))),
            ("unknown processor", FullDump(arch=99)),
            ("a context cut short", FullDump(crash_context=bytes(100))),
            ("no system info", FullDump(omit=frozenset({7}))),
        ):
            with self.subTest(name):
                got = stack_of(excerpt(dump.build()))
                self.assertEqual((STACK_START, STACK), got)

    def test_a_32_bit_program_s_pointer_is_read(self) -> None:
        # Below 4 GB there, so this stack is not at its usual address.
        body = bytearray(716)
        struct.pack_into("<I", body, 196, 0x1000)
        got = ck_excerpt._stack_pointer(0, bytes(body))
        self.assertEqual(0x1000, got)

    def test_a_stack_whose_size_is_not_stated_is_left_out(self) -> None:
        # Where it ends is then unknown, and what comes after it is other memory.
        for in_thread in (False, True):
            dump = FullDump(stated_stack=0, stack_in_thread=in_thread).build()
            with self.subTest(in_thread=in_thread):
                self.assertEqual((0, b""), stack_of(excerpt(dump)))

    def test_a_stack_the_dump_does_not_hold_is_left_out(self) -> None:
        whole = FullDump().build()
        cut = whole[: whole.index(STACK)]
        for name, dump in (
            ("cut short", cut),
            ("no memory list", FullDump(omit=frozenset({9})).build()),
            ("a memory list too short", FullDump(sizes={9: 8}).build()),
            ("a list of one range", FullDump(sizes={9: 32}).build()),
            ("not where the thread says", FullDump(stack_at=0x99).build()),
        ):
            with self.subTest(name):
                data = excerpt(dump)
                self.assertEqual((0, b""), stack_of(data))
                self.assertNotIn(5, streams(data))
                self.assertEqual(data, excerpt(data))

    def test_a_stack_cut_short_in_the_file_is_kept_as_far_as_it_goes(self) -> None:
        whole = FullDump().build()
        cut = whole[: whole.index(STACK) + FROM_SP + 40]
        self.assertEqual(STACK[FROM_SP : FROM_SP + 40], stack_of(excerpt(cut))[1])


class MissingPartsTest(unittest.TestCase):
    """A dump without a part, or with one that is not sound."""

    def test_a_part_the_dump_lacks_is_left_out(self) -> None:
        for kind in (3, 4, 7, 14, 15):
            with self.subTest(kind=kind):
                dump = FullDump(omit=frozenset({kind})).build()
                data = excerpt(dump)
                self.assertNotIn(kind, streams(data))
                whole = READER.parse_minidump(dump)
                self.assertEqual(whole, READER.parse_minidump(data))

    def test_a_crashed_thread_not_in_the_list_leaves_out_the_list(self) -> None:
        found = streams(excerpt(FullDump(threads=(1, 2)).build()))
        self.assertEqual({4, 6, 7, 14, 15}, set(found))

    def test_a_long_or_unsound_list_of_unloaded_modules_is_left_out(self) -> None:
        bad_name = (
            FullDump().build().replace(b"\x22\0\0\0s\0a\0m", b"\x23\0\0\0s\0a\0m")
        )
        for name, dump in (
            ("long", FullDump(unloaded=65).build()),
            ("cut", FullDump(sizes={14: 20}).build()),
            ("a bad name", bad_name),
        ):
            with self.subTest(name):
                self.assertNotEqual(FullDump().build(), dump)
                data = excerpt(dump)
                self.assertNotIn(14, streams(data))
                self.assertEqual((0,), struct.unpack_from("<Q", data, 24))

    def test_a_service_pack_s_bad_name_is_an_empty_one(self) -> None:
        good = FullDump().build()
        bad = good.replace(b"\x1c\0\0\0S\0e\0r", b"\x1d\0\0\0S\0e\0r")
        self.assertNotEqual(good, bad)
        data = excerpt(bad)
        (at,) = struct.unpack_from("<I", streams(data)[7], 24)
        self.assertEqual("", string_at(data, at))

    def test_a_long_misc_info_is_cut_and_says_so(self) -> None:
        dump = FullDump(sizes={15: 4096}).build()
        at = dump.index(struct.pack("<IIII", 24, 3, 4242, STAMP - 9))
        stated = dump[:at] + struct.pack("<I", 4096) + dump[at + 4 :]
        misc = streams(excerpt(stated))[15]
        self.assertEqual((1364, 1364), (len(misc), struct.unpack_from("<I", misc)[0]))
        self.assertEqual(b"", streams(excerpt(FullDump(sizes={15: 0}).build()))[15])


class RefusedTest(unittest.TestCase):
    """What gives no excerpt, and says why."""

    def assert_refused(self, dump: bytes, why: str) -> None:
        """`dump` gives no excerpt, for `why`."""
        with self.assertRaises(ExcerptError) as got:
            excerpt(dump)
        self.assertIn(why, str(got.exception))

    def test_a_dump_that_is_malformed_is_refused(self) -> None:
        good = FullDump().build()
        many = struct.pack("<I", 2000)
        for dump, why in (
            (b"", "truncated header"),
            (b"MDMP", "truncated header"),
            (b"PMDM" + good[4:], "not a minidump"),
            (good[:4] + bytes(4) + good[8:], "not a minidump"),
            (good[:8] + many + good[12:], "2000 streams"),
            (good[:40], "truncated stream directory"),
            (FullDump(omit=frozenset({6})).build(), "no exception stream"),
            (FullDump(sizes={6: 167}).build(), "exception stream too short"),
            (FullDump(sizes={7: 55}).build(), "system info too short"),
            (FullDump(parameter_count=16).build(), "too many exception parameters"),
            (FullDump(crash_context=bytes(65537)).build(), "context too long"),
            (FullDump(sizes={3: 99}).build(), "too many for the thread list"),
            (FullDump(sizes={4: 3}).build(), "too many for the module list"),
        ):
            with self.subTest(why):
                self.assert_refused(dump, why)

    def test_names_too_long_one_by_one_or_in_all_are_refused(self) -> None:
        self.assert_refused(FullDump(modules=("m" * 4097,)).build(), "bad name length")
        with mock.patch.object(ck_excerpt, "MAX_NAMES_BYTES", 100):
            self.assert_refused(FullDump().build(), "names over 100 bytes")

    def test_a_dump_that_ends_before_its_size_says_is_refused(self) -> None:
        # Its end is asked for once, and the bytes are read after that.
        class Shrunk(io.BytesIO):
            def read(self, size: int | None = -1, /) -> bytes:
                return super().read(size)[:-1]

        with self.assertRaises(ExcerptError) as got:
            build_excerpt(Shrunk(FullDump().build()))
        self.assertIn("truncated header", str(got.exception))

    def test_an_excerpt_over_its_own_cap_is_refused(self) -> None:
        with mock.patch.object(ck_excerpt, "MAX_EXCERPT_BYTES", 5000):
            self.assert_refused(FullDump().build(), "over 5000 bytes")

    def test_unloaded_modules_are_dropped_when_they_would_exceed_cap(self) -> None:
        base_len = len(excerpt(FullDump(unloaded=0).build()))
        with_unloaded = FullDump(unloaded=3).build()
        with mock.patch.object(ck_excerpt, "MAX_EXCERPT_BYTES", base_len):
            got = excerpt(with_unloaded)
        self.assertNotIn(ck_excerpt.UNLOADED_MODULE_LIST, streams(got))
        self.assertLessEqual(len(got), base_len)

    def test_the_caps_add_up_to_less_than_the_excerpt_s(self) -> None:
        padded = 4 + 2 + 15  # what a name takes beside its text, at most
        total = (
            ck_excerpt.MAX_NAMES_BYTES
            + ck_excerpt.MAX_MODULES * (108 + padded)
            + ck_excerpt.MAX_UNLOADED * (ck_excerpt.MAX_NAME_BYTES + 24 + padded)
            + ck_excerpt.MAX_STACK_BYTES
            + 2 * ck_excerpt.MAX_CONTEXT_BYTES
            + 64 * 1024  # the header, the small streams, and a service pack's name
        )
        self.assertLess(total, ck_excerpt.MAX_EXCERPT_BYTES)


class HugeDump:
    """A dump said to be gigabytes, its bytes after the real ones all zero; counts its reads."""

    def __init__(self, data: bytes, size: int) -> None:
        """`data`, then zeros up to `size`."""
        self._data = data
        self._size = size
        self._at = 0
        self.asked = 0

    def seek(self, offset: int, whence: int = 0, /) -> int:
        """Move, from the start or the end."""
        self._at = offset + (self._size if whence else 0)
        return self._at

    def read(self, size: int = -1, /) -> bytes:
        """Read, noting how much."""
        self.asked += size
        return self._data[self._at : self._at + size].ljust(size, b"\0")


class HugeTest(unittest.TestCase):
    """A dump of gigabytes costs no more than what is kept of it."""

    def test_only_what_is_needed_is_read(self) -> None:
        dump = FullDump().build()
        huge = HugeDump(dump, 20 * 1024**3)
        self.assertEqual(excerpt(dump), build_excerpt(huge))
        self.assertLess(huge.asked, 2 * STACK_BYTES)

    def test_a_list_of_a_billion_ranges_is_searched_only_so_far(self) -> None:
        forged = bytearray(FullDump(sizes={9: 0xFFFF_FFFF}).build())
        at, _ = places(forged)[9]
        struct.pack_into("<Q", forged, at, 1 << 60)
        # The stack's own range, the second one, now ends before the stack pointer.
        struct.pack_into("<Q", forged, at + 16 + 16 + 8, 1)
        huge = HugeDump(bytes(forged), 20 * 1024**3)
        self.assertEqual(b"", stack_of(build_excerpt(huge))[1])
        listed = 16 * ck_excerpt.MAX_RANGES
        self.assertLess(listed, huge.asked)
        self.assertLess(huge.asked, listed + 2 * STACK_BYTES)


@st.composite
def _spoiled(draw: st.DrawFn) -> bytes:
    """A sound dump with a few of its numbers replaced, and perhaps its end cut off."""
    data = bytearray(FullDump(unloaded=draw(st.integers(0, 3))).build())
    number = st.sampled_from([0, 1, 7, 0xFFFF, 0x7FFF_FFFF, 0xFFFF_FFFF]) | (
        st.integers(0, len(data))
    )
    # Anywhere but the plain bytes of the memory at the end, where nothing is a number.
    where = st.integers(0, (len(data) - STACK_BYTES) // 4 - 1)
    for at, value in draw(st.lists(st.tuples(where, number), max_size=6)):
        struct.pack_into("<I", data, 4 * at, value)
    return bytes(data[: draw(st.just(len(data)) | st.integers(0, len(data)))])


class PropertyTest(unittest.TestCase):
    """Whatever the bytes, an excerpt is refused by name or sound."""

    @settings(max_examples=300)
    @given(st.binary(max_size=512) | _spoiled())
    def test_fuzz_build_excerpt(self, dump: bytes) -> None:
        try:
            data = excerpt(dump)
        except ExcerptError:
            return
        self.assertLessEqual(len(data), ck_excerpt.MAX_EXCERPT_BYTES)
        # The same exception, modules, thread, and stack, once more.
        self.assertEqual(data, excerpt(data))
        got = READER.parse_minidump(data)
        try:
            whole = READER.parse_minidump(dump)
        except READER.MinidumpError:
            return  # crashsieve would sign neither by it
        self.assertEqual(whole, got)


if __name__ == "__main__":
    unittest.main()

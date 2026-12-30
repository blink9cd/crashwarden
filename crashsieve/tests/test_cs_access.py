"""Tests for cs_access: which kind of access faulted, from a report's own ESR fields.

Every ESR value is built from the ARM architecture's layout (exception class in bits 26
to 31, IL in bit 25, WnR in bit 6, CM in bit 8); every description is in the form the
invented fixtures beside crashwarden's other readers hold.
"""

from __future__ import annotations

import unittest

from hypothesis import given
from hypothesis import strategies as st

import _cs_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import cs_access
from cs_access import ACCESSES, EXEC, READ, UNKNOWN, WRITE

#: Data abort from a lower exception level (user space), WnR clear: a read.
READ_VALUE = 0x92000006
#: The same with WnR set: a write.
WRITE_VALUE = 0x92000046
#: Instruction abort from a lower exception level.
EXEC_VALUE = 0x82000006
#: Data and instruction aborts taken at the same exception level.
SAME_EL_WRITE = 0x96000046
SAME_EL_EXEC = 0x86000006
#: A data abort with CM set: a cache-maintenance fault, which sets WnR for any access.
CACHE_VALUE = 0x92000146
#: A `brk` trap (exception class 0x3C).
BRK_VALUE = 0xF2000001
READ_TEXT = "(Data Abort) byte read Translation fault"
WRITE_TEXT = "(Data Abort) byte write Permission fault"
EXEC_TEXT = "(Instruction Abort) Translation fault"
BAD_ACCESS = {"type": "EXC_BAD_ACCESS", "signal": "SIGSEGV"}


def _thread(esr: object) -> dict[str, object]:
    """A triggered thread whose thread state holds *esr*."""
    return {"threadState": {"esr": esr}}


class DescriptionTest(unittest.TestCase):
    def test_each_description_names_its_access(self) -> None:
        cases = {
            READ_TEXT: READ,
            WRITE_TEXT: WRITE,
            EXEC_TEXT: EXEC,
            "(Data Abort) read": READ,
            "  (Data Abort) halfword write Translation fault": WRITE,
            "(Data Abort) Translation fault": UNKNOWN,
            "(Data Abort) byte Read Translation fault": UNKNOWN,
            "(Breakpoint) brk 1": UNKNOWN,
            "": UNKNOWN,
        }
        for text, access in cases.items():
            with self.subTest(text):
                self.assertEqual(cs_access.access_from_description(text), access)

    def test_a_long_description_is_cut_before_it_is_matched(self) -> None:
        padded = "(Data Abort) byte " + " " * cs_access.MAX_DESCRIPTION_CHARS + "write"
        self.assertEqual(cs_access.access_from_description(padded), UNKNOWN)


class ValueTest(unittest.TestCase):
    def test_each_exception_class_decodes(self) -> None:
        cases = {
            READ_VALUE: READ,
            WRITE_VALUE: WRITE,
            EXEC_VALUE: EXEC,
            SAME_EL_WRITE: WRITE,
            SAME_EL_EXEC: EXEC,
            CACHE_VALUE: UNKNOWN,
            BRK_VALUE: UNKNOWN,
            0: UNKNOWN,
        }
        for value, access in cases.items():
            with self.subTest(hex(value)):
                self.assertEqual(cs_access.access_from_value(value), access)


class AccessOfTest(unittest.TestCase):
    def test_the_description_decides_when_present(self) -> None:
        esr = {"value": WRITE_VALUE, "description": READ_TEXT}
        self.assertEqual(cs_access.access_of(BAD_ACCESS, _thread(esr)), READ)

    def test_an_unrecognized_description_falls_back_to_the_value(self) -> None:
        # Regression: a present but unrecognized description used to shadow a valid
        # register, so a decodable write read as `unknown`.
        for text in (
            "(Data Abort) Translation fault",
            "(Data Abort) 4 byte write Translation fault",
            "(Breakpoint) brk 1",
        ):
            with self.subTest(text):
                esr = {"value": WRITE_VALUE, "description": text}
                self.assertEqual(cs_access.access_of(BAD_ACCESS, _thread(esr)), WRITE)

    def test_an_unrecognized_description_without_a_good_value_is_unknown(self) -> None:
        for esr in (
            {"description": "(Data Abort) Translation fault"},
            {"value": -1, "description": "(Data Abort) Translation fault"},
            {"value": BRK_VALUE, "description": "(Breakpoint) brk 1"},
        ):
            with self.subTest(esr=esr):
                self.assertEqual(cs_access.access_of(BAD_ACCESS, _thread(esr)), UNKNOWN)

    def test_the_value_decides_without_a_description(self) -> None:
        for esr in (
            {"value": WRITE_VALUE},
            {"value": WRITE_VALUE, "description": ""},
            {"value": WRITE_VALUE, "description": 7},
        ):
            with self.subTest(esr=esr):
                self.assertEqual(cs_access.access_of(BAD_ACCESS, _thread(esr)), WRITE)

    def test_a_bad_value_is_unknown(self) -> None:
        for value in (
            True,
            -1,
            1 << 64,
            WRITE_VALUE | (1 << 64),
            WRITE_VALUE - (1 << 64),
            "0x92000046",
            None,
            3.5,
        ):
            with self.subTest(value=value):
                esr = {"value": value}
                self.assertEqual(cs_access.access_of(BAD_ACCESS, _thread(esr)), UNKNOWN)

    def test_only_a_bad_access_is_classified(self) -> None:
        esr = {"value": WRITE_VALUE, "description": WRITE_TEXT}
        for exception in (
            {"type": "EXC_CRASH", "signal": "SIGABRT"},
            {"type": "EXC_BAD_ACCESS "},
            {"signal": "SIGSEGV"},
            ["EXC_BAD_ACCESS"],
            None,
        ):
            with self.subTest(exception=exception):
                self.assertEqual(cs_access.access_of(exception, _thread(esr)), UNKNOWN)

    def test_a_missing_field_on_the_way_is_unknown(self) -> None:
        threads: tuple[object, ...] = (
            None,
            {},
            {"threadState": ["esr"]},
            {"threadState": {}},
            {"threadState": {"esr": "write"}},
            _thread({}),
        )
        for thread in threads:
            with self.subTest(thread=thread):
                self.assertEqual(cs_access.access_of(BAD_ACCESS, thread), UNKNOWN)

    # Property: whatever JSON the report holds, the class is one of the four.
    @given(
        st.fixed_dictionaries(
            {"type": st.sampled_from(["EXC_BAD_ACCESS", "EXC_CRASH"])}
        )
        | st.recursive(
            st.none() | st.booleans() | st.integers() | st.text(max_size=8),
            lambda inner: (
                st.lists(inner, max_size=3)
                | st.dictionaries(st.text(max_size=8), inner, max_size=3)
            ),
            max_leaves=8,
        ),
        st.builds(
            _thread,
            st.fixed_dictionaries(
                {},
                optional={
                    "value": st.integers() | st.booleans() | st.none(),
                    "description": st.text(max_size=300)
                    | st.sampled_from([READ_TEXT, WRITE_TEXT, EXEC_TEXT]),
                },
            ),
        )
        | st.recursive(
            st.none() | st.integers() | st.text(max_size=8),
            lambda inner: st.dictionaries(
                st.sampled_from(["threadState", "esr", "value", "description"]),
                inner,
                max_size=3,
            ),
            max_leaves=8,
        ),
    )
    def test_fuzz_access_of(self, exception: object, thread: object) -> None:
        self.assertIn(cs_access.access_of(exception, thread), ACCESSES)


class RankTest(unittest.TestCase):
    def test_strongest_is_the_first_held_in_rank_order(self) -> None:
        self.assertEqual(cs_access.strongest([READ, UNKNOWN, WRITE]), WRITE)
        self.assertEqual(cs_access.strongest([READ, EXEC]), EXEC)
        self.assertEqual(cs_access.strongest([UNKNOWN]), UNKNOWN)
        self.assertEqual(cs_access.strongest([]), UNKNOWN)

    def test_rank_orders_exec_write_read_unknown_and_anything_else_last(self) -> None:
        ranks = [cs_access.access_rank(a) for a in (EXEC, WRITE, READ, UNKNOWN)]
        self.assertEqual(ranks, [0, 1, 2, 3])
        self.assertEqual(cs_access.access_rank("store"), len(ACCESSES))


if __name__ == "__main__":
    unittest.main()

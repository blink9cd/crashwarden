"""Tests for the triage order: severity, then access, then 1st-party before 3rd-party."""

from __future__ import annotations

import unittest
from dataclasses import replace
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_size  # noqa: E402 - needs the library path installed above
from cs_access import ACCESSES, EXEC, READ, UNKNOWN, WRITE  # noqa: E402 - as above
from cs_party import APPLE, MICROSOFT, THIRD_PARTY  # noqa: E402 - as above
from cs_size import CRITICAL, HIGH, LOW, MEDIUM, SIZES  # noqa: E402 - as above
from test_cs_error import BLANK  # noqa: E402 - as above

_HIGH = "KERN_INVALID_ADDRESS at 0x00006000041a2010"


class TriageKeyTest(unittest.TestCase):
    def test_severity_then_access_then_party(self) -> None:
        items = [
            (LOW, WRITE, THIRD_PARTY),
            (MEDIUM, READ, THIRD_PARTY),
            (MEDIUM, READ, APPLE),
            (HIGH, UNKNOWN, THIRD_PARTY),
            (CRITICAL, EXEC, THIRD_PARTY),
            (CRITICAL, EXEC, APPLE),
            (MEDIUM, WRITE, MICROSOFT),
            (HIGH, READ, THIRD_PARTY),
            (HIGH, EXEC, THIRD_PARTY),
            (HIGH, WRITE, THIRD_PARTY),
            (LOW, UNKNOWN, THIRD_PARTY),
        ]
        ranked = sorted(items, key=lambda item: cs_size.triage_key(*item))
        self.assertEqual(
            ranked,
            [
                (CRITICAL, EXEC, APPLE),
                (CRITICAL, EXEC, THIRD_PARTY),
                (HIGH, EXEC, THIRD_PARTY),
                (HIGH, WRITE, THIRD_PARTY),
                (HIGH, READ, THIRD_PARTY),
                (HIGH, UNKNOWN, THIRD_PARTY),
                (MEDIUM, WRITE, MICROSOFT),
                (MEDIUM, READ, APPLE),
                (MEDIUM, READ, THIRD_PARTY),
                (LOW, WRITE, THIRD_PARTY),
                (LOW, UNKNOWN, THIRD_PARTY),
            ],
        )

    def test_an_unknown_size_sorts_after_every_size(self) -> None:
        self.assertEqual(cs_size.size_rank("Huge"), len(SIZES))
        self.assertEqual(
            cs_size.triage_key("Huge", "store"), (len(SIZES), len(ACCESSES), 1)
        )


class SignatureTriageTest(unittest.TestCase):
    def test_the_largest_size_strongest_access_and_best_party_of_all_rows(self) -> None:
        high_read = replace(
            BLANK, signal="SIGSEGV", subtype=_HIGH, access=READ, party=THIRD_PARTY
        )
        medium_write = replace(BLANK, signal="SIGTRAP", access=WRITE, party=APPLE)
        self.assertEqual(
            cs_size.signature_triage([medium_write, high_read]),
            (HIGH, WRITE, APPLE),
        )

    def test_one_plain_row(self) -> None:
        self.assertEqual(
            cs_size.signature_triage([BLANK]), (MEDIUM, UNKNOWN, THIRD_PARTY)
        )


if __name__ == "__main__":  # pragma: no cover - run under unittest discovery
    unittest.main()

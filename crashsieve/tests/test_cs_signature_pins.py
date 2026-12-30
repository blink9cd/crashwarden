"""Pins on recorded macOS signatures: the IDs a store already holds must never move.

Each expected ID is a literal taken from the code before Windows signing existed. A change
that moves one would orphan every verdict recorded against it, so fix the change, never the
literal.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from typing import Any

import _cs_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import cs_libs

cs_libs.install(Path(cs_libs.__file__))

from _cs_dump_fixtures import dump_bytes  # noqa: E402 - needs the library path above
from _cs_fixtures import report_bytes  # noqa: E402 - as above
from cs_dump_row import row_from_dump  # noqa: E402 - as above
from cs_group import signature_id  # noqa: E402 - as above
from cs_minidump import parse_minidump  # noqa: E402 - as above
from cs_row import row_from_body  # noqa: E402 - as above

#: An address outside every module, inside the second one, and an unknown architecture.
_DUMPS: tuple[tuple[dict[str, Any], str], ...] = (
    ({}, "17d38cee0669"),
    ({"code": 0xC000_0005}, "d2477028bb82"),
    ({"pc": 0x10}, "2f9394687600"),
    ({"arch": 9, "pc": 0x1_8000_0040}, "391eef4fcf18"),
    ({"arch": 0}, "2f9394687600"),
    ({"omit": frozenset({4})}, "c5a9ad0d12af"),
    ({"omit": frozenset({7})}, "2f9394687600"),
)


class MacSignaturePinTest(unittest.TestCase):
    def test_minidump_signatures_do_not_move(self) -> None:
        for options, expected in _DUMPS:
            with self.subTest(options=options):
                dump = parse_minidump(dump_bytes(**options))
                self.assertEqual(signature_id(row_from_dump("a.dmp", dump)), expected)

    def test_a_crash_report_signature_does_not_move(self) -> None:
        body = json.loads(report_bytes().decode().split("\n", 1)[1])
        self.assertEqual(signature_id(row_from_body("a.ips", body)), "6af7910a9b63")


if __name__ == "__main__":
    unittest.main()

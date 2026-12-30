"""Tests for the access a row carries: read from the triggered thread's syndrome.

Every report is invented, in a temporary folder; the syndrome values follow the ARM
layout `test_cs_access` documents.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_group  # noqa: E402 - needs the library path installed above
import cs_row  # noqa: E402 - as above
from _cs_fixtures import report_bytes, write_report  # noqa: E402 - as above
from cs_access import EXEC, READ, UNKNOWN, WRITE  # noqa: E402 - as above
from cs_row import Row  # noqa: E402 - as above

WRITE_ESR: dict[str, object] = {
    "value": 0x92000046,
    "description": "(Data Abort) byte write Translation fault",
}


class RowAccessTest(unittest.TestCase):
    """The triggered thread's ESR becomes the row's access; anything else is unknown."""

    def read(self, data: bytes) -> Row:
        """Write `data` as a report and read it back as a row."""
        with tempfile.TemporaryDirectory() as tmp:
            row = cs_row.read_row(write_report(Path(tmp), "a.ips", data))
        assert isinstance(row, Row)
        return row

    def test_each_access_reads_from_the_report(self) -> None:
        cases: dict[str, dict[str, object]] = {
            READ: {
                "value": 0x92000006,
                "description": "(Data Abort) byte read Translation fault",
            },
            WRITE: WRITE_ESR,
            EXEC: {
                "value": 0x82000006,
                "description": "(Instruction Abort) Translation fault",
            },
        }
        for access, esr in cases.items():
            with self.subTest(access):
                self.assertEqual(self.read(report_bytes(esr=esr)).access, access)

    def test_a_report_without_a_syndrome_is_unknown(self) -> None:
        self.assertEqual(self.read(report_bytes()).access, UNKNOWN)

    def test_another_exception_is_unknown_whatever_its_syndrome(self) -> None:
        data = report_bytes(exception="EXC_CRASH", signal="SIGABRT", esr=WRITE_ESR)
        self.assertEqual(self.read(data).access, UNKNOWN)

    def test_a_syndrome_on_another_thread_is_not_read(self) -> None:
        body: dict[str, object] = {
            "exception": {"type": "EXC_BAD_ACCESS"},
            "threads": [
                {"threadState": {"esr": WRITE_ESR}},
                {"triggered": True, "frames": []},
            ],
        }
        self.assertEqual(cs_row.row_from_body("a.ips", body).access, UNKNOWN)

    def test_the_access_is_not_part_of_the_signature(self) -> None:
        plain = self.read(report_bytes())
        written = self.read(report_bytes(esr=WRITE_ESR))
        self.assertEqual(cs_group.signature_id(plain), cs_group.signature_id(written))

    def test_a_hang_row_is_unknown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            name = "SampleApp_2021-03-04-050607_samplehost.hang"
            path = write_report(Path(tmp), name, b"Command: SampleApp\n")
            self.assertEqual(cs_row.hang_row(path).access, UNKNOWN)


if __name__ == "__main__":
    unittest.main()

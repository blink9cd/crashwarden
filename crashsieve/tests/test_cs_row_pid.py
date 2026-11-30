"""Tests for the pid a row carries: the report's own `pid`, read back as text.

A claim matches a report on its pid (with the process and the time), so the row keeps the
report's pid as the claim reader compares it. Every report is invented, in a temporary
folder.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_row  # noqa: E402 - needs the library path installed above
from _cs_fixtures import report_bytes, write_report  # noqa: E402 - as above
from cs_row import Row  # noqa: E402 - as above


class PidTest(unittest.TestCase):
    """The report's `pid` becomes the row's `pid`, empty when the report has none."""

    def read(self, data: bytes) -> Row:
        """Write `data` as a report and read it back as a row."""
        with tempfile.TemporaryDirectory() as tmp:
            row = cs_row.read_row(write_report(Path(tmp), "a.ips", data))
        assert isinstance(row, Row)
        return row

    def test_pid_read_back_as_text(self) -> None:
        self.assertEqual(self.read(report_bytes(pid=4321)).pid, "4321")

    def test_no_pid_reads_empty(self) -> None:
        self.assertEqual(self.read(report_bytes()).pid, "")

    def test_mistyped_pid_reads_empty(self) -> None:
        self.assertEqual(cs_row.row_from_body("a.ips", {"pid": True}).pid, "")


if __name__ == "__main__":
    unittest.main()

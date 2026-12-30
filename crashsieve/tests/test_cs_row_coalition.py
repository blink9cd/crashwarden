"""Tests for the coalition a row carries: the `.ips` body's `coalitionName`, as text.

A launchd job's crash names its launchd label as its coalition, even when a shared
launcher started it, so a bucket rule can sort a job's reports by it (`cs_buckets`). Only
a crash report states one. Every report and label is invented, in a temporary folder.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_buckets  # noqa: E402 - needs the library path installed above
import cs_row  # noqa: E402 - as above
import cs_sweep  # noqa: E402 - as above
from _cs_fixtures import report_bytes, write_report  # noqa: E402 - as above
from cs_row import Row  # noqa: E402 - as above
from cs_store import Store  # noqa: E402 - as above

LABEL = "local.example.job"
RULES = cs_buckets.parse_buckets(
    '[[rule]]\nbucket = "job"\ndisplay = "quiet"\ncoalition = "local.example.*"\n'
)


def _folder(case: unittest.TestCase) -> Path:
    """A temporary folder removed after the test."""
    tmp = tempfile.TemporaryDirectory()
    case.addCleanup(tmp.cleanup)
    return Path(tmp.name)


class CoalitionRowTest(unittest.TestCase):
    """The body's `coalitionName` becomes the row's `coalition`, empty when absent."""

    def read(self, data: bytes) -> Row:
        """Write `data` as a report and read it back as a row."""
        row = cs_row.read_row(write_report(_folder(self), "a.ips", data))
        assert isinstance(row, Row)
        return row

    def test_the_coalition_is_read_from_the_body(self) -> None:
        self.assertEqual(self.read(report_bytes(coalition=LABEL)).coalition, LABEL)

    def test_no_coalition_reads_empty(self) -> None:
        self.assertEqual(self.read(report_bytes()).coalition, "")

    def test_a_mistyped_coalition_reads_empty(self) -> None:
        for value in (True, None, 1.5, [LABEL], {"name": LABEL}):
            with self.subTest(value=value):
                row = cs_row.row_from_body("a.ips", {"coalitionName": value})
                self.assertEqual(row.coalition, "")

    def test_a_hang_states_no_coalition(self) -> None:
        path = write_report(_folder(self), "x.hang", b"Command:  sampletool\n")
        self.assertEqual(cs_row.hang_row(path).coalition, "")


class CoalitionBucketTest(unittest.TestCase):
    """A coalition rule sorts a job's crash reports, and never a report without one."""

    def test_a_crash_report_of_the_job_takes_the_rules_bucket(self) -> None:
        path = write_report(_folder(self), "a.ips", report_bytes(coalition=LABEL))
        row = cs_row.read_row(path)
        assert isinstance(row, Row)
        self.assertEqual(cs_buckets.assign(row, RULES, claim_bucket=None).name, "job")

    def test_a_crash_report_of_another_job_is_wild(self) -> None:
        data = report_bytes(coalition="local.other.job")
        row = cs_row.read_row(write_report(_folder(self), "a.ips", data))
        assert isinstance(row, Row)
        self.assertIs(cs_buckets.assign(row, RULES, claim_bucket=None), cs_buckets.WILD)

    def test_a_hang_report_is_wild(self) -> None:
        path = write_report(_folder(self), "x.hang", b"Command:  sampletool\n")
        row = cs_row.hang_row(path)
        self.assertIs(cs_buckets.assign(row, RULES, claim_bucket=None), cs_buckets.WILD)


class CoalitionDetailTest(unittest.TestCase):
    """A report's detail block names its coalition, after its responsible process."""

    def test_the_coalition_is_listed_after_the_responsible_process(self) -> None:
        row = cs_row.row_from_body(
            "a.ips", {"responsibleProc": "sampleterm", "coalitionName": LABEL}
        )
        lines = cs_sweep.render_signature_detail("s", [row], Store(())).splitlines()
        labels = [line.split()[0] for line in lines[2:]]
        self.assertEqual(labels[-3:], ["responsible", "coalition", "access"])
        self.assertIn(LABEL, lines[-2])

    def test_no_coalition_gives_no_line(self) -> None:
        row = cs_row.row_from_body("a.ips", {"procName": "p"})
        text = cs_sweep.render_signature_detail("s", [row], Store(()))
        self.assertNotIn("coalition", text)


if __name__ == "__main__":
    unittest.main()

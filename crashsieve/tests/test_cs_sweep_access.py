"""Tests for the sweep's access column: shown on each new signature, ranked, and in JSON.

Rows are invented in memory; the store is empty unless a test says otherwise.
"""

from __future__ import annotations

import json
import unittest
from dataclasses import replace
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_group  # noqa: E402 - needs the library path installed above
import cs_sweep  # noqa: E402 - as above
from _cs_alert_fixtures import store_of  # noqa: E402 - as above
from cs_access import READ, UNKNOWN, WRITE  # noqa: E402 - as above
from cs_buckets import HEADLINE, Bucket  # noqa: E402 - as above
from cs_row import Row  # noqa: E402 - as above
from test_cs_error import BLANK  # noqa: E402 - as above

_HIGH = "KERN_INVALID_ADDRESS at 0x00006000041a2010"
#: Inserted first: Medium, a read.
MEDIUM_READ = replace(BLANK, process="aproc", signal="SIGSEGV", access=READ)
#: Inserted second: Large, unknown.
LARGE_UNKNOWN = replace(BLANK, process="bproc", signal="SIGSEGV", subtype=_HIGH)
#: Inserted third: Medium, a write.
MEDIUM_WRITE = replace(BLANK, process="cproc", signal="SIGSEGV", access=WRITE)


def _sweep(*rows: Row, buckets: dict[str, Bucket] | None = None) -> cs_sweep.Sweep:
    """A sweep of *rows* alone, with *buckets* when given."""
    return cs_sweep.Sweep(rows, (), (), buckets=buckets or {})


def _new_processes(table: str) -> list[str]:
    """Each NEW line's process, in table order."""
    return [line.split()[4] for line in table.splitlines() if line.startswith("NEW")]


class SweepAccessTest(unittest.TestCase):
    def test_a_new_line_shows_the_size_and_the_access(self) -> None:
        table = cs_sweep.render_table(_sweep(MEDIUM_WRITE), store_of())
        sig = cs_group.signature_id(MEDIUM_WRITE)
        self.assertIn(f"NEW    {sig}  Medium write  cproc  /SIGSEGV", table)

    def test_an_unclassified_signature_says_unknown(self) -> None:
        table = cs_sweep.render_table(_sweep(LARGE_UNKNOWN), store_of())
        self.assertIn(f"  High {UNKNOWN}  bproc", table)

    def test_new_signatures_rank_by_size_then_access(self) -> None:
        result = _sweep(MEDIUM_READ, LARGE_UNKNOWN, MEDIUM_WRITE)
        table = cs_sweep.render_table(result, store_of())
        self.assertEqual(_new_processes(table), ["bproc", "cproc", "aproc"])

    def test_mixed_access_across_reports_shows_and_ranks_as_write(self) -> None:
        mixed_read = replace(BLANK, process="dproc", signal="SIGSEGV", access=READ)
        mixed_write = replace(mixed_read, file="later.ips", access=WRITE)
        table = cs_sweep.render_table(
            _sweep(MEDIUM_READ, mixed_read, mixed_write), store_of()
        )
        self.assertEqual(_new_processes(table), ["dproc", "aproc"])
        self.assertIn("  Medium write  dproc", table)

    def test_a_bucket_ranks_its_new_signatures_too(self) -> None:
        rows = (MEDIUM_READ, LARGE_UNKNOWN, MEDIUM_WRITE)
        fuzz = Bucket("fuzz", HEADLINE)
        buckets = {cs_group.signature_id(row): fuzz for row in rows}
        table = cs_sweep.render_table(_sweep(*rows, buckets=buckets), store_of())
        self.assertEqual(_new_processes(table), ["bproc", "cproc", "aproc"])

    def test_the_json_signature_carries_its_size_and_access(self) -> None:
        document = json.loads(cs_sweep.render_json(_sweep(MEDIUM_WRITE), store_of()))
        (record,) = document["signatures"]
        self.assertEqual(
            (
                record["size"],
                record["severity"],
                record["party"],
                record["party_label"],
                record["access"],
            ),
            ("Medium", "Medium", "third-party", "3rd-party", WRITE),
        )
        (row,) = document["rows"]
        self.assertEqual(row["access"], WRITE)
        self.assertEqual(row["severity"], "Medium")
        self.assertEqual(row["party"], "third-party")
        self.assertEqual(row["party_label"], "3rd-party")

    def test_the_detail_view_names_the_access(self) -> None:
        sig = cs_group.signature_id(MEDIUM_WRITE)
        text = cs_sweep.render_signature_detail(sig, [MEDIUM_WRITE], store_of())
        self.assertIn("    access       write\n", text)


if __name__ == "__main__":
    unittest.main()

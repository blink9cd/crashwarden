"""Tests for cs_bucketing: each report's bucket, and each signature's most visible one.

Every rule, process, and tool name here is invented.
"""

from __future__ import annotations

import dataclasses
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_bucketing  # noqa: E402 - needs the library path installed above
import cs_buckets  # noqa: E402 - as above
import cs_claims  # noqa: E402 - as above
import cs_row  # noqa: E402 - as above
from cs_buckets import WILD, Bucket, Rules  # noqa: E402 - as above
from cs_config import SieveConfig  # noqa: E402 - as above

RULES = cs_buckets.parse_buckets(
    """
[[rule]]
bucket = "lab"
display = "quiet"
process = "lab_*"

[[rule]]
bucket = "agent"
display = "quiet"
responsible = ["ExampleAgent"]

[[rule]]
bucket = "build"
display = "silent"
process = "probe_*"

[[rule]]
bucket = "fuzz"
display = "headline"
producer = "example-fuzzer"
"""
)
TIME = "2021-03-04 05:06:07.0000 +0000"


def row(**over: str) -> cs_row.Row:
    """A minimal row; only the matched fields vary."""
    fields: dict[str, Any] = {
        "file": "f.ips",
        "time": TIME,
        "process": "p",
        "path": "",
        "parent": "",
        "responsible": "",
        "exception": "",
        "signal": "",
        "subtype": "",
        "termination": "",
        "thread": "",
        "build": "",
        "os_version": "",
        "pid": "",
    }
    fields.update(over)
    return cs_row.Row(**fields, abort=(), frames=(), symbols=())


def claim(*, link: str = "bug_reports/example/") -> cs_claims.Claim:
    """A claim covering a `lab_reader` report with pid 7 at TIME, asking for `fuzz`."""
    return cs_claims.Claim(
        producer="example-tool",
        process="lab_reader",
        pid=7,
        started=datetime(2021, 3, 4, 5, 0, tzinfo=timezone.utc),
        ended=datetime(2021, 3, 4, 5, 10, tzinfo=timezone.utc),
        bucket="fuzz",
        link=link,
    )


class SignatureBucketsTest(unittest.TestCase):
    def test_one_wild_report_keeps_a_shared_signature_wild(self) -> None:
        groups = {"s": [row(process="lab_reader"), row(process="plain")]}
        self.assertEqual(cs_bucketing.signature_buckets(groups, RULES, ()), {"s": WILD})

    def test_quiet_beats_silent(self) -> None:
        groups = {"s": [row(process="probe_one"), row(process="lab_reader")]}
        tagged = cs_bucketing.signature_buckets(groups, RULES, ())
        self.assertEqual(tagged["s"], Bucket("lab", "quiet"))

    def test_a_tie_goes_to_the_first_rows_bucket(self) -> None:
        groups = {
            "s": [row(process="x", responsible="ExampleAgent"), row(process="lab_x")]
        }
        tagged = cs_bucketing.signature_buckets(groups, RULES, ())
        self.assertEqual(tagged["s"].name, "agent")

    def test_a_tie_goes_to_the_first_row_carrying_a_claim_link(self) -> None:
        groups = {
            "s": [
                row(process="plain"),
                row(process="lab_reader", pid="7"),
                row(process="other"),
            ]
        }
        tagged = cs_bucketing.signature_buckets(groups, RULES, (claim(),))
        self.assertEqual(
            tagged["s"], Bucket("fuzz", "headline", "bug_reports/example/")
        )

    def test_a_tie_with_no_link_keeps_the_first_row(self) -> None:
        groups = {"s": [row(process="plain"), row(process="lab_reader", pid="7")]}
        tagged = cs_bucketing.signature_buckets(groups, RULES, (claim(link=""),))
        self.assertEqual(tagged["s"], WILD)

    def test_a_link_on_a_less_visible_row_does_not_win(self) -> None:
        groups = {"s": [row(process="plain"), row(process="lab_reader", pid="7")]}
        quiet = dataclasses.replace(claim(), bucket="lab")
        tagged = cs_bucketing.signature_buckets(groups, RULES, (quiet,))
        self.assertEqual(tagged["s"], WILD)

    def test_a_claimed_row_takes_the_claims_bucket_and_link(self) -> None:
        groups = {"s": [row(process="lab_reader", pid="7")]}
        tagged = cs_bucketing.signature_buckets(groups, RULES, (claim(),))
        self.assertEqual(
            tagged["s"], Bucket("fuzz", "headline", "bug_reports/example/")
        )

    def test_a_claim_without_a_link_lends_none(self) -> None:
        bucket = cs_bucketing.row_bucket(
            row(process="lab_reader", pid="7"), RULES, (claim(link=""),)
        )
        self.assertEqual(bucket, Bucket("fuzz", "headline"))

    def test_an_unmatched_claim_leaves_the_rules_to_decide(self) -> None:
        bucket = cs_bucketing.row_bucket(
            row(process="lab_reader", pid="8"), RULES, (claim(),)
        )
        self.assertEqual(bucket, Bucket("lab", "quiet"))

    def test_no_rules_makes_every_signature_wild(self) -> None:
        groups = {
            "s": [row(process="lab_reader", pid="7")],
            "t": [row(process="probe_one")],
        }
        tagged = cs_bucketing.signature_buckets(groups, Rules(), ())
        self.assertEqual(tagged, {"s": WILD, "t": WILD})

    def test_a_claim_naming_no_ruled_bucket_still_lends_its_link(self) -> None:
        # The spec: the rules apply when the claim's bucket is not one they name, and
        # the claim's link is still shown.
        bucket = cs_bucketing.row_bucket(
            row(process="lab_reader", pid="7"), Rules(), (claim(),)
        )
        self.assertEqual(bucket, Bucket("wild", "headline", "bug_reports/example/"))


class RulesForTest(unittest.TestCase):
    def test_no_buckets_key_is_no_rules(self) -> None:
        self.assertEqual(cs_bucketing.rules_for(SieveConfig(None, None, None)), Rules())

    def test_the_configured_file_is_read(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "buckets.toml"
            path.write_text(
                '[[rule]]\nbucket = "lab"\ndisplay = "quiet"\nprocess = "lab_*"\n',
                encoding="utf-8",
                newline="\n",
            )
            rules = cs_bucketing.rules_for(SieveConfig(None, None, None, buckets=path))
        self.assertEqual([r.bucket for r in rules.rules], ["lab"])


if __name__ == "__main__":
    unittest.main()

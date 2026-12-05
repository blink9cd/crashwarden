"""Tests for the sweep's buckets: tagging, the grouped table, the JSON key, and filtering.

The no-rules goldens in `golden/` were captured from the sweep before buckets existed, so
a sweep with no rules file and no claims must still print them byte for byte.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_claims  # noqa: E402 - needs the library path installed above
import cs_group  # noqa: E402 - as above
import cs_sweep  # noqa: E402 - as above
from _cs_bucket_fixtures import CLAIM_LINK, RULES, write_archive  # noqa: E402 - as above
from cs_buckets import WILD, Bucket, BucketsError, Rules  # noqa: E402 - as above
from cs_store import Entry, Store  # noqa: E402 - as above

GOLDEN = Path(__file__).resolve().parent / "golden"
#: Where each fixture report's file name puts it, by the bucket the rules give it.
EXPECTED = {
    "a.ips": "wild",
    "b.ips": "wild",
    "c.ips": "lab",
    "d.ips": "fuzz",
    "e.ips": "build",
}


def _known(signature: str) -> Store:
    """A store whose one entry covers `signature`, as the goldens were captured with."""
    entry = Entry(
        "sample-overflow",
        "an invented overflow",
        "fixed-upstream",
        "2021-03-05",
        "fixed in a later release",
        "",
        (signature,),
    )
    return Store((entry,))


class _ArchiveCase(unittest.TestCase):
    """The invented archive in a temporary folder."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        write_archive(self.root)

    def masked(self, text: str) -> str:
        """`text` with the temporary root spelled `<root>`, as the goldens hold it."""
        text = text.replace(json.dumps(str(self.root))[1:-1], "<root>")
        text = text.replace(str(self.root), "<root>")
        if os.sep != "/":
            text = re.sub(
                r"<root>[^\s\"]*",
                lambda m: m.group(0).replace("\\\\", "/").replace("\\", "/"),
                text,
            )
        return text

    def signature_of(self, result: cs_sweep.Sweep, name: str) -> str:
        """The signature ID of the report file `name`."""
        (found,) = [r for r in result.rows if Path(r.file).name == name]
        return cs_group.signature_id(found)


class NoRulesGoldenTest(_ArchiveCase):
    """With no rules and no claims read, the output is today's, byte for byte."""

    def check(self, result: cs_sweep.Sweep) -> None:
        store = _known(self.signature_of(result, "a.ips"))
        golden_table = (GOLDEN / "no_rules.table.txt").read_text(encoding="utf-8")
        golden_json = (GOLDEN / "no_rules.json").read_text(encoding="utf-8")
        self.assertEqual(
            self.masked(cs_sweep.render_table(result, store)), golden_table
        )
        self.assertEqual(self.masked(cs_sweep.render_json(result, store)), golden_json)

    def test_the_default_sweep_matches_the_goldens(self) -> None:
        self.check(cs_sweep.sweep([self.root], since=None))

    def test_empty_rules_match_the_goldens_and_read_no_claim(self) -> None:
        with mock.patch.object(
            cs_claims, "collect_claims", side_effect=AssertionError("claims read")
        ):
            result = cs_sweep.sweep([self.root], since=None, rules=Rules())
        self.assertEqual((result.buckets, result.bad_claims), ({}, ()))
        self.check(result)


class BucketedSweepTest(_ArchiveCase):
    """The fixture rules over the archive: every signature tagged, bad claims listed."""

    def setUp(self) -> None:
        super().setUp()
        self.result = cs_sweep.sweep([self.root], since=None, rules=RULES)

    def test_every_signature_is_tagged(self) -> None:
        for name, bucket in EXPECTED.items():
            signature = self.signature_of(self.result, name)
            self.assertEqual(cs_sweep.bucket_of(self.result, signature).name, bucket)

    def test_the_claimed_report_carries_the_claims_link(self) -> None:
        signature = self.signature_of(self.result, "d.ips")
        self.assertEqual(
            cs_sweep.bucket_of(self.result, signature),
            Bucket("fuzz", "headline", CLAIM_LINK),
        )

    def test_a_bad_claim_is_listed_and_the_sweep_goes_on(self) -> None:
        (bad,) = self.result.bad_claims
        self.assertEqual(Path(bad.file).name, "bad.claim.json")
        self.assertTrue(bad.reason)
        self.assertEqual(len(self.result.rows), 5)

    def test_an_absent_signature_is_wild(self) -> None:
        self.assertEqual(cs_sweep.bucket_of(self.result, "000000000000"), WILD)

    def test_the_json_gives_each_signature_its_bucket(self) -> None:
        data = json.loads(cs_sweep.render_json(self.result, Store(())))
        by_process = {s["process"]: s["bucket"] for s in data["signatures"]}
        self.assertEqual(
            by_process["claimedproc"],
            {"name": "fuzz", "display": "headline", "link": CLAIM_LINK},
        )
        self.assertEqual(by_process["samplecrash"]["name"], "wild")
        (bad,) = data["bad_claims"]
        self.assertEqual(Path(bad["file"]).name, "bad.claim.json")

    def test_the_table_groups_new_signatures_by_bucket(self) -> None:
        lines = cs_sweep.render_table(self.result, Store(())).splitlines()
        headings = [
            line
            for line in lines
            if not line.startswith(("NEW", " ", "BURST", "UNREADABLE", "SIMULATED"))
        ][1:]
        self.assertEqual(
            headings,
            [
                "wild: 2 report(s), 1 signature(s)",
                "fuzz: 1 report(s), 1 signature(s)",
                "lab: 1 report(s), 1 signature(s)",
                "build: 1 report(s), 1 signature(s)",
            ],
        )
        new = [line for line in lines if line.startswith("NEW")]
        self.assertEqual(len(new), 3)
        self.assertFalse(any("probe_one" in line for line in new))
        (fuzz,) = [line for line in new if "claimedproc" in line]
        self.assertTrue(fuzz.endswith(f"  link: {CLAIM_LINK}"))
        (bad,) = [line for line in lines if "bad.claim.json" in line]
        self.assertTrue(bad.startswith("UNREADABLE  "))

    def test_a_known_signature_stays_known_whatever_its_bucket(self) -> None:
        store = _known(self.signature_of(self.result, "c.ips"))
        lines = cs_sweep.render_table(self.result, store).splitlines()
        self.assertNotIn("lab: 1 report(s), 1 signature(s)", lines)
        self.assertTrue(any(line.startswith("KNOWN") for line in lines))

    def test_restrict_keeps_the_tags(self) -> None:
        files = {r.file for r in self.result.rows if Path(r.file).name == "d.ips"}
        chosen = cs_sweep.restrict(self.result, files)
        self.assertEqual(chosen.buckets, self.result.buckets)
        self.assertEqual(chosen.bad_claims, self.result.bad_claims)


class OnlyBucketTest(_ArchiveCase):
    def test_a_bucket_keeps_only_its_reports(self) -> None:
        result = cs_sweep.sweep([self.root], since=None, rules=RULES)
        lab = cs_sweep.only_bucket(result, "lab", RULES)
        self.assertEqual([Path(r.file).name for r in lab.rows], ["c.ips"])
        wild = cs_sweep.only_bucket(result, "wild", RULES)
        self.assertEqual([Path(r.file).name for r in wild.rows], ["a.ips", "b.ips"])

    def test_wild_without_rules_keeps_every_report(self) -> None:
        result = cs_sweep.sweep([self.root], since=None)
        self.assertEqual(
            len(cs_sweep.only_bucket(result, "wild", Rules()).rows), len(result.rows)
        )

    def test_an_unknown_bucket_is_refused(self) -> None:
        result = cs_sweep.sweep([self.root], since=None, rules=RULES)
        with self.assertRaisesRegex(BucketsError, "unknown bucket `nope`"):
            cs_sweep.only_bucket(result, "nope", RULES)


if __name__ == "__main__":
    unittest.main()

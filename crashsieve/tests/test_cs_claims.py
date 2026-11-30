"""Tests for cs_claims: reading a claim file strictly, and matching it to a report.

`VectorTest` holds the reader to the published contract vectors in `samples/claims`, so
the samples other tools test against cannot drift from it.

Every claim and report is invented, in a temporary folder; every home-folder path is
assembled at run time, so none appears in this file as written.
"""

from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

import _cs_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_claims  # noqa: E402 - needs the library path installed above
import cs_row  # noqa: E402 - as above

#: The published contract vectors: claim files, and the table of what each must give.
VECTORS = Path(__file__).resolve().parents[1] / "samples" / "claims"
#: A table row of `vectors.md`: a cell in a code span, then the rest of the row.
_ROW = re.compile(r"^\| `([^`]+)` \| (.+?) \|$")
#: A refused vector's outcome: the exact refusal in a code span, whose fence may be
#: doubled (with a space inside) when the refusal itself holds a backtick.
_REFUSED = re.compile(r"^refused: (`+) ?(.+?) ?\1$")

#: A claim every refusal case varies one key of.
GOOD: dict[str, object] = {
    "format": 1,
    "producer": "tool",
    "process": "lab_reader",
    "pid": 4321,
    "started": "2026-11-27T20:00:00+00:00",
    "ended": "2026-11-27T20:05:00+00:00",
    "bucket": "lab",
    "link": "bug_reports/example/",
}


def data(**over: object) -> bytes:
    """The good claim with `over` laid over it, as a claim file's bytes."""
    return json.dumps({**GOOD, **over}).encode()


def good_claim() -> cs_claims.Claim:
    """The good claim, parsed."""
    claim = cs_claims.parse_claim(data())
    assert isinstance(claim, cs_claims.Claim)
    return claim


def report_row(*, pid: str, process: str, time: str) -> cs_row.Row:
    """A report row holding only the three fields a claim matches on."""
    return cs_row.Row(
        file="f.ips",
        time=time,
        process=process,
        path="",
        parent="",
        responsible="",
        exception="",
        signal="",
        subtype="",
        termination="",
        abort=(),
        thread="",
        frames=(),
        build="",
        os_version="",
        symbols=(),
        pid=pid,
    )


class ParseTest(unittest.TestCase):
    """`parse_claim` takes a good claim and names why it refuses any other."""

    def test_good_claim(self) -> None:
        claim = good_claim()
        self.assertEqual(
            (claim.producer, claim.process, claim.pid, claim.bucket, claim.link),
            ("tool", "lab_reader", 4321, "lab", "bug_reports/example/"),
        )
        self.assertEqual(claim.started, datetime(2026, 11, 27, 20, tzinfo=timezone.utc))
        self.assertEqual(
            claim.ended, datetime(2026, 11, 27, 20, 5, tzinfo=timezone.utc)
        )

    def test_link_may_be_absent(self) -> None:
        raw = {key: value for key, value in GOOD.items() if key != "link"}
        claim = cs_claims.parse_claim(json.dumps(raw).encode())
        assert isinstance(claim, cs_claims.Claim)
        self.assertEqual(claim.link, "")

    def test_refusals(self) -> None:
        home = "/" + "home/example/report"
        mac_home = "/" + "Users/example/x"
        cases = {
            b"not json": "not JSON",
            b"\xff\xfe\x00": "not JSON",
            b"[" * 60_000: "not JSON",
            b"[]": "an object",
            data(format=2): "`format`",
            data(format=True): "`format`",
            data(format=1.0): "`format`",
            data(pid=4321.0): "`pid`",
            data(extra=1): "unknown key",
            data(pid="4321"): "`pid`",
            data(pid=True): "`pid`",
            data(pid=0): "`pid`",
            data(process=""): "`process`",
            data(process=5): "`process`",
            data(producer="a\x00b"): "`producer`",
            data(bucket="\ud800"): "`bucket`",
            data(started="yesterday"): "`started`",
            data(started=5): "`started`",
            data(started="2026-11-27T20:00:00"): "ISO 8601 time with an offset",
            data(ended="2026-11-27T21:00:00"): "`ended`",
            data(ended="2026-11-27T19:00:00+00:00"): "before",
            data(link=home): "home-folder",
            data(producer=mac_home): "`producer`",
            data(process=mac_home): "`process`",
            data(bucket=mac_home): "`bucket`",
            b'{"pid": 4321, "pid": 99}': "repeated key",
            data()[:-1] + b', "pid": 99}': "repeated key",
            data(pid=float("nan")): "not JSON",
            data(pid=float("inf")): "not JSON",
            data(link=7): "`link`",
            data(link="a\x00b"): "`link`",
            data(link="\udfff"): "`link`",
            b"x" * (cs_claims.MAX_CLAIM_BYTES + 1): "larger",
        }
        for raw, needle in cases.items():
            with self.subTest(raw=raw[:40]):
                got = cs_claims.parse_claim(raw)
                self.assertIsInstance(got, str)
                self.assertIn(needle, str(got))

    @given(st.binary(max_size=256))
    def test_fuzz_parse_claim(self, raw: bytes) -> None:
        got = cs_claims.parse_claim(raw)
        self.assertIsInstance(got, (cs_claims.Claim, str))

    @given(
        st.dictionaries(
            st.sampled_from([*GOOD, "other"]),
            st.one_of(
                st.none(),
                st.booleans(),
                st.integers(),
                st.text(max_size=40),
                st.sampled_from([GOOD["started"], GOOD["ended"]]),
            ),
        )
    )
    def test_parse_claim_objects_never_raise(self, over: dict[str, object]) -> None:
        got = cs_claims.parse_claim(data(**over))
        self.assertIsInstance(got, (cs_claims.Claim, str))


class MatchTest(unittest.TestCase):
    """`claim_for` matches on pid, process, and time together, never on one alone."""

    def setUp(self) -> None:
        self.claim = good_claim()

    def row(
        self,
        *,
        pid: str = "4321",
        process: str = "lab_reader",
        time: str = "2026-11-27 20:03:00.0000 +0000",
    ) -> cs_row.Row:
        """A report row; only the matched fields vary."""
        return report_row(pid=pid, process=process, time=time)

    def test_matches_on_pid_name_and_window(self) -> None:
        self.assertIs(cs_claims.claim_for(self.row(), [self.claim]), self.claim)

    def test_first_matching_claim_wins(self) -> None:
        other = cs_claims.parse_claim(data(pid=9))
        assert isinstance(other, cs_claims.Claim)
        self.assertIs(cs_claims.claim_for(self.row(), [other, self.claim]), self.claim)

    def test_each_mismatch_refuses(self) -> None:
        for row in (
            self.row(pid="9"),
            self.row(process="other"),
            self.row(time="2026-11-27 19:59:59.0000 +0000"),
            self.row(time="2026-11-27 20:06:01.0000 +0000"),
            self.row(pid=""),
            self.row(time=""),
        ):
            with self.subTest(row=row):
                self.assertIsNone(cs_claims.claim_for(row, [self.claim]))

    def test_grace_after_ended(self) -> None:
        self.assertIsNotNone(
            cs_claims.claim_for(
                self.row(time="2026-11-27 20:05:59.0000 +0000"), [self.claim]
            )
        )

    def test_ended_near_datetime_max_does_not_overflow(self) -> None:
        # Adding the grace to an `ended` this late overflowed past `datetime.max`.
        late = cs_claims.parse_claim(data(ended="9999-12-31T23:59:30+00:00"))
        assert isinstance(late, cs_claims.Claim)
        self.assertIs(cs_claims.claim_for(self.row(), [late]), late)
        before = self.row(time="2026-11-27 19:59:59.0000 +0000")
        self.assertIsNone(cs_claims.claim_for(before, [late]))

    def test_report_near_datetime_min_does_not_overflow(self) -> None:
        # Taking the grace off a capture time this early would underflow `datetime.min`.
        early = cs_claims.parse_claim(
            data(started="0001-01-01T00:00:00+00:00", ended="0001-01-01T00:00:00+00:00")
        )
        assert isinstance(early, cs_claims.Claim)
        row = self.row(time="0001-01-01 00:00:30.0000 +0000")
        self.assertIs(cs_claims.claim_for(row, [early]), early)

    def test_other_offset_same_moment_matches(self) -> None:
        row = self.row(time="2026-11-27 15:03:00.0000 -0500")
        self.assertIs(cs_claims.claim_for(row, [self.claim]), self.claim)


class CollectTest(unittest.TestCase):
    """`collect_claims` reads every claim file under the paths; a bad one is reported."""

    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def write(self, name: str, raw: bytes) -> Path:
        """Write `raw` at `name` under the temporary folder, making its folders."""
        path = self.tmp / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        return path

    def test_folder_good_bad_ignored_and_nested(self) -> None:
        self.write("a.claim.json", data())
        bad = self.write("b.claim.json", data(pid=0))
        self.write("c.json", data())
        self.write("2026-11/d.claim.json", data(pid=77))
        claims, bad_files = cs_claims.collect_claims([self.tmp])
        self.assertEqual([c.pid for c in claims], [77, 4321])  # sorted by path
        self.assertEqual([u.file for u in bad_files], [str(bad)])
        self.assertIn("`pid`", bad_files[0].reason)

    def test_files_named_directly(self) -> None:
        claim = self.write("a.claim.json", data())
        other = self.write("a.ips", data())
        claims, bad_files = cs_claims.collect_claims([claim, other])
        self.assertEqual(len(claims), 1)
        self.assertEqual(bad_files, ())

    def test_over_cap_file_refused_by_size(self) -> None:
        self.write("big.claim.json", b" " * (cs_claims.MAX_CLAIM_BYTES + 1))
        claims, bad_files = cs_claims.collect_claims([self.tmp])
        self.assertEqual(claims, ())
        self.assertIn("larger than", bad_files[0].reason)

    @unittest.skipIf(sys.platform == "win32", "symbolic links need a privilege there")
    def test_link_refused_not_followed(self) -> None:
        target = self.write("real.json", data())
        os.symlink(target, self.tmp / "l.claim.json")
        claims, bad_files = cs_claims.collect_claims([self.tmp])
        self.assertEqual(claims, ())
        self.assertTrue(bad_files[0].reason.startswith("could not read: "))

    def test_pipe_refused_not_waited_on(self) -> None:
        # Skipped in the body, not by decorator, so mypy narrows past the platform test.
        if sys.platform == "win32":
            self.skipTest("Windows has no named pipes in the file system")
        # The pipe has no writer: a reader that opened it blocking would hang here.
        os.mkfifo(self.tmp / "p.claim.json")
        claims, bad_files = cs_claims.collect_claims([self.tmp])
        self.assertEqual(claims, ())
        self.assertTrue(bad_files[0].reason.startswith("could not read: "))

    def test_missing_file_named_directly(self) -> None:
        claims, bad_files = cs_claims.collect_claims([self.tmp / "gone.claim.json"])
        self.assertEqual(claims, ())
        self.assertIn("could not read: ", bad_files[0].reason)


def _vector_tables() -> tuple[dict[str, str], dict[str, str]]:
    """`vectors.md`'s two tables: the reference report's fields, then each claim's outcome."""
    text = (VECTORS / "vectors.md").read_text(encoding="utf-8")
    report, claims = text.split("## The report", 1)[1].split("## The claims", 1)
    return _rows(report), _rows(claims)


def _rows(section: str) -> dict[str, str]:
    """Each `| `key` | value |` row of `section`, by key."""
    found = (_ROW.match(line) for line in section.splitlines())
    return {m.group(1): m.group(2) for m in found if m is not None}


class VectorTest(unittest.TestCase):
    """Every published claim vector gives the outcome `vectors.md` states for it."""

    def setUp(self) -> None:
        fields, self.outcomes = _vector_tables()
        self.report = report_row(
            pid=fields["pid"].strip("`"),
            process=fields["process"].strip("`"),
            time=fields["time"].strip("`"),
        )

    def test_every_file_has_one_outcome(self) -> None:
        files = sorted(p.name for p in VECTORS.glob(f"*{cs_claims.CLAIM_SUFFIX}"))
        self.assertEqual(files, sorted(self.outcomes))

    def test_each_vector_gives_its_outcome(self) -> None:
        for name, outcome in self.outcomes.items():
            with self.subTest(vector=name):
                parsed = cs_claims.parse_claim((VECTORS / name).read_bytes())
                refused = _REFUSED.match(outcome)
                if refused is not None:
                    self.assertEqual(parsed, refused.group(2))
                    continue
                self.assertIn(outcome, ("matches", "no match"))
                assert isinstance(parsed, cs_claims.Claim), parsed
                matched = cs_claims.claim_for(self.report, [parsed])
                self.assertEqual(matched is not None, outcome == "matches")


if __name__ == "__main__":
    unittest.main()

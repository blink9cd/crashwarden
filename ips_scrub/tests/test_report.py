"""Grouped suite: reading, bounding, walking and writing a crash report (``ips_report``)."""

from __future__ import annotations

import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import _ips_fixture as fx
import ips_report


class ParseReportTest(unittest.TestCase):
    """parse_report accepts exactly a JSON-object header line and a JSON-object body."""

    def test_parses_header_and_body(self) -> None:
        report = ips_report.parse_report(fx.ips_text().encode("utf-8"))
        self.assertEqual(report.head["name"], "demo_tool")
        self.assertEqual(report.body["procName"], "demo_tool")

    def _refused(self, data: bytes) -> str:
        with self.assertRaises(ips_report.IpsError) as caught:
            ips_report.parse_report(data)
        return str(caught.exception)

    def test_header_only_is_refused(self) -> None:
        self.assertIn("no body", self._refused(b'{"name": "x"}'))

    def test_undecodable_bytes_are_refused(self) -> None:
        self.assertIn("UTF-8", self._refused(b'{"a": 1}\n\xff\xfe'))

    def test_malformed_json_is_refused(self) -> None:
        self.assertIn("header", self._refused(b"{nope\n{}"))
        self.assertIn("body", self._refused(b"{}\n{nope"))

    def test_non_object_parts_are_refused(self) -> None:
        self.assertIn("header", self._refused(b"[1]\n{}"))
        self.assertIn("body", self._refused(b"{}\n[1]"))

    def test_huge_integer_is_refused_not_raised(self) -> None:
        # CPython caps int-from-text conversion; that ValueError must become a refusal.
        self.assertIn("body", self._refused(b'{}\n{"a": ' + b"9" * 5000 + b"}"))

    def test_too_deep_nesting_is_refused(self) -> None:
        deep = "[" * (ips_report.MAX_DEPTH + 1) + "]" * (ips_report.MAX_DEPTH + 1)
        self.assertIn("nested", self._refused(('{}\n{"a": ' + deep + "}").encode()))

    def test_nesting_beyond_the_parser_is_refused(self) -> None:
        # Deep enough that the JSON parser itself gives up with a RecursionError.
        deep = "[" * 200_000 + "]" * 200_000
        self.assertIn("body", self._refused(("{}\n" + deep).encode()))

    def test_duplicate_keys_are_refused_at_any_depth(self) -> None:
        for data in (
            b'{"a": 1, "a": 1}\n{}',
            b'{}\n{"userID": 501, "userID": "<redacted>"}',
            b'{}\n{"threads": [{"queue": "q", "queue": "q"}]}',
        ):
            self.assertIn("duplicate key", self._refused(data), data)

    def test_non_finite_numbers_are_refused(self) -> None:
        for token in (b"NaN", b"Infinity", b"-Infinity", b"1e999", b"-1e999"):
            self.assertIn(
                "holds NaN, Infinity, or a number too large for a float",
                self._refused(b'{}\n{"a": ' + token + b"}"),
            )

    def test_finite_floats_are_accepted(self) -> None:
        self.assertEqual(ips_report.parse_report(b'{}\n{"a": 1.5}').body["a"], 1.5)

    def test_depth_at_the_bound_is_accepted(self) -> None:
        nested: object = 1
        for _ in range(ips_report.MAX_DEPTH - 1):
            nested = [nested]
        report = ips_report.parse_report(b"{}\n" + json.dumps({"a": nested}).encode())
        self.assertIn("a", report.body)


class ReadReportTest(unittest.TestCase):
    """read_report bounds the read and separates an unreadable file from a bad one."""

    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        self.base = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_reads_a_report(self) -> None:
        path = fx.write_ips(self.base / "a.ips")
        self.assertEqual(ips_report.read_report(path).body["pid"], 4321)

    def test_missing_file_is_a_read_error(self) -> None:
        with self.assertRaises(ips_report.ReadError):
            ips_report.read_report(self.base / "missing.ips")

    def test_oversized_file_is_refused(self) -> None:
        path = fx.write_ips(self.base / "a.ips")
        with self.assertRaises(ips_report.IpsError) as caught:
            ips_report.read_report(path, max_bytes=10)
        self.assertIn("larger than", str(caught.exception))


class DumpAndWriteTest(unittest.TestCase):
    """dump_report keeps the two-part shape, and write_atomic replaces in one step."""

    def test_dump_round_trips(self) -> None:
        report = ips_report.parse_report(fx.ips_text().encode())
        text = ips_report.dump_report(report)
        self.assertEqual(text.count("\n", 0, text.index("{\n")), 1)
        again = ips_report.parse_report(text.encode())
        self.assertEqual(again, report)

    def test_write_atomic_replaces_and_leaves_no_temp(self) -> None:
        with TemporaryDirectory() as tmp:
            target = Path(tmp) / "out.ips"
            target.write_text("old", encoding="utf-8", newline="\n")
            ips_report.write_atomic(target, "new\n")
            self.assertEqual(target.read_text(encoding="utf-8"), "new\n")
            self.assertEqual(os.listdir(tmp), ["out.ips"])

    def test_write_atomic_ignores_a_stale_fixed_name_temp(self) -> None:
        # A fixed temp name collides with a leftover; a unique one cannot.
        with TemporaryDirectory() as tmp:
            target = Path(tmp) / "out.ips"
            (Path(tmp) / ".out.ips.new").mkdir()
            ips_report.write_atomic(target, "new\n")
            self.assertEqual(target.read_text(encoding="utf-8"), "new\n")

    def test_write_atomic_failure_leaves_no_temp_and_the_old_file(self) -> None:
        with TemporaryDirectory() as tmp:
            target = Path(tmp) / "out.ips"
            target.write_text("old", encoding="utf-8", newline="\n")
            with (
                mock.patch.object(ips_report.os, "replace", side_effect=OSError("x")),
                self.assertRaises(OSError),
            ):
                ips_report.write_atomic(target, "new\n")
            self.assertEqual(os.listdir(tmp), ["out.ips"])
            self.assertEqual(target.read_text(encoding="utf-8"), "old")


class ShapePathTest(unittest.TestCase):
    """shape_path names every item of a list alike."""

    def test_shape_path_drops_indices(self) -> None:
        self.assertEqual(
            ips_report.shape_path("body.usedImages[12].uuid"), "body.usedImages[].uuid"
        )

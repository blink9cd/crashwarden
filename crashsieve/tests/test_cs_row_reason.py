"""Tests for cs_row's exception reason: its text, its fallbacks and its cap."""

from __future__ import annotations

import json
import unittest
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_row  # noqa: E402 - needs the library path installed above
from _cs_fixtures import report_bytes  # noqa: E402 - as above


def body_of(data: bytes) -> dict[str, object]:
    body = json.loads(data.split(b"\n", 1)[1])
    assert isinstance(body, dict)
    return body


class ReasonTest(unittest.TestCase):
    def test_the_exception_reason_is_its_name_and_composed_message(self) -> None:
        body = body_of(report_bytes())
        body["exceptionReason"] = {
            "name": "NSInvalidArgumentException",
            "composed_message": "-[Sample ping:]: unrecognized selector",
            "format_string": "-[%s %s]: unrecognized selector",
        }
        row = cs_row.row_from_body("a.ips", body)
        self.assertEqual(
            row.reason,
            "NSInvalidArgumentException: -[Sample ping:]: unrecognized selector",
        )

    def test_the_exception_reason_falls_back_to_whichever_half_is_text(self) -> None:
        cases: tuple[tuple[object, str], ...] = (
            ({"name": "SampleException"}, "SampleException"),
            ({"composed_message": "only a message"}, "only a message"),
            ({"name": 5, "composed_message": "kept"}, "kept"),
            ({"name": "kept", "composed_message": ["x"]}, "kept"),
            ({"name": "", "composed_message": ""}, ""),
            ({}, ""),
            ("text", ""),
            (None, ""),
            ([1], ""),
        )
        for value, expected in cases:
            with self.subTest(value=value):
                row = cs_row.row_from_body("a.ips", {"exceptionReason": value})
                self.assertEqual(row.reason, expected)
        self.assertEqual(cs_row.row_from_body("a.ips", {}).reason, "")

    def test_a_long_exception_reason_is_cut_with_an_ellipsis(self) -> None:
        message = "m" * (cs_row.MAX_REASON_CHARS * 2)
        body: dict[str, object] = {"exceptionReason": {"composed_message": message}}
        reason = cs_row.row_from_body("a.ips", body).reason
        self.assertEqual(len(reason), cs_row.MAX_REASON_CHARS)
        self.assertTrue(reason.endswith("..."))
        exact = "e" * cs_row.MAX_REASON_CHARS
        body = {"exceptionReason": {"composed_message": exact}}
        self.assertEqual(cs_row.row_from_body("a.ips", body).reason, exact)


if __name__ == "__main__":
    unittest.main()

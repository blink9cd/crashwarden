"""Tests for ck_classify: real crash reports kept, everything else skipped."""

from __future__ import annotations

import json
import unittest

from hypothesis import given
from hypothesis import strategies as st

import _ck_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
from _ck_fixtures import crash_ips
from ck_classify import Kind, Verdict, classify, classify_by_name


class ClassifyTest(unittest.TestCase):
    """Which files are kept as crashes or hangs, and why the rest are skipped."""

    def test_a_crash_report_is_kept(self) -> None:
        self.assertIs(classify("x-2026-01-01-000000.ips", crash_ips()).kind, Kind.CRASH)

    def test_a_numeric_bug_type_is_read_like_the_string(self) -> None:
        data = (json.dumps({"bug_type": 309}) + "\n{}\n").encode()
        self.assertIs(classify("x.ips", data).kind, Kind.CRASH)

    def test_a_hang_report_is_kept_by_extension(self) -> None:
        self.assertIs(classify("App_2026-01-01.hang", b"not json").kind, Kind.HANG)

    def test_dmp_is_kept_by_name(self) -> None:
        self.assertEqual(classify_by_name("0b1c.dmp"), Verdict(Kind.DUMP, "minidump"))

    def test_the_name_alone_decides_every_type_but_ips(self) -> None:
        by_name = {
            "App_2026-01-01.hang": Kind.HANG,
            "0b1c.dmp": Kind.DUMP,
            "x.cpu_resource.diag": Kind.SKIP,
            "x.ips": None,
        }
        for name, kind in by_name.items():
            with self.subTest(name=name):
                verdict = classify_by_name(name)
                self.assertEqual(None if verdict is None else verdict.kind, kind)
                if verdict is not None:
                    # The by-name verdict is exactly the one classify gives, unread.
                    self.assertEqual(classify(name, b"\xff"), verdict)

    def test_each_non_crash_is_skipped_with_its_reason(self) -> None:
        cases = {
            "memory-pressure record": (
                "JetsamEvent-1.ips",
                crash_ips(bug_type="298"),
                "bug_type 298",
            ),
            "simulated fault": (
                "ExcUserFault_x.ips",
                crash_ips(simulated=True),
                "simulated",
            ),
            "telemetry": ("x.cpu_resource.diag", b"{}", "not a crash report type"),
            "no header line": ("x.ips", b'{"bug_type": "309"}', "no header line"),
            "header not JSON": ("x.ips", b"nope\n{}", "unparsable header"),
            "header not an object": ("x.ips", b"[1]\n{}", "unparsable header"),
            "header not UTF-8": ("x.ips", b"\xff\xfe\n{}", "unparsable header"),
        }
        for label, (name, data, reason) in cases.items():
            with self.subTest(label):
                verdict = classify(name, data)
                self.assertIs(verdict.kind, Kind.SKIP)
                self.assertIn(reason, verdict.reason)

    def test_the_simulated_flag_is_read_in_every_form_macos_writes(self) -> None:
        """Regression: real reports write the flag as `1`, not `true`.

        The fixtures wrote `true` while macOS writes `"isSimulated" : 1`, so every real
        simulated fault was archived as a crash.
        """
        header = b'{"bug_type": "309"}\n'
        forms = {
            b'{"isSimulated" : 1}': Kind.SKIP,
            b'{"isSimulated": true}': Kind.SKIP,
            b'{"isSimulated" : 0}': Kind.CRASH,
            b'{"isSimulated": false}': Kind.CRASH,
            b'{"isSimulated" : 10}': Kind.CRASH,
        }
        for body, kind in forms.items():
            with self.subTest(body=body):
                self.assertIs(classify("a.ips", header + body).kind, kind)

    # Property: any bytes under any name give a Verdict and never raise.
    @given(
        st.sampled_from(["a.ips", "a.hang", "a.dmp", "a.diag", "a"]),
        st.binary(max_size=2048),
    )
    def test_fuzz_classify(self, name: str, prefix: bytes) -> None:
        self.assertIsInstance(classify(name, prefix).kind, Kind)

    # Property: a valid crash header is always kept, whatever body follows (bar the flag).
    @given(st.text(max_size=200).filter(lambda s: "isSimulated" not in s))
    def test_a_crash_header_is_kept_whatever_the_body(self, body: str) -> None:
        data = b'{"bug_type": "309"}\n' + body.encode()
        self.assertIs(classify("a.ips", data).kind, Kind.CRASH)


if __name__ == "__main__":
    unittest.main()

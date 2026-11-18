"""Tests for ips_parse: the parsing half of ips_report, importable on its own."""

from __future__ import annotations

import subprocess
import sys
import unittest

import _ips_fixture as fx
import ips_parse
import ips_report


class SplitTest(unittest.TestCase):
    def test_ips_report_re_exports_the_very_same_objects(self) -> None:
        for name in (
            "MAX_BYTES",
            "MAX_DEPTH",
            "HEADER",
            "BODY",
            "IpsError",
            "ReadError",
            "Report",
            "parse_report",
            "read_report",
        ):
            with self.subTest(name=name):
                self.assertIs(getattr(ips_report, name), getattr(ips_parse, name))

    def test_ips_parse_imports_alone_without_the_keep_lists(self) -> None:
        code = "import ips_parse, sys; assert 'ips_report' not in sys.modules"
        # The child only imports a stdlib-only module, so it spawns no grandchild to hold
        # the captured pipes open past the timeout.
        # reliability: ignore[RL005] leaf: the child imports one module and spawns nothing
        done = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(fx.TOOL_DIR / "src"),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_a_parsed_fixture_round_trips_through_both_names(self) -> None:
        data = fx.ips_text().encode()
        self.assertEqual(ips_parse.parse_report(data), ips_report.parse_report(data))

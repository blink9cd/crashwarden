"""Sanitizer reports through crashsieve.main: sweep's JSON and detail, and capture's refusal.

The reports, sidecar, store and config are invented under the harness's temporary folder.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_group  # noqa: E402 - needs the library path installed above
import cs_sanitizer  # noqa: E402 - as above
from _cs_cli_harness import CliCase  # noqa: E402 - as above
from _cs_sanitizer_fixtures import REPORT, sidecar_json, write_pair  # noqa: E402 - as above
from cs_row import Row  # noqa: E402 - as above

SHOWN = {"producer": "samplefuzz", "target": "sample_decode", "link": "~/records/f-2"}


class SanitizerCliTest(CliCase):
    """A folder holding one sanitizer report with a sidecar."""

    def setUp(self) -> None:
        super().setUp()
        self.folder = self.root / "sanitizer"
        self.report = write_pair(
            self.folder, "tool.sanitizer", REPORT.encode(), sidecar_json(**SHOWN)
        )
        row = cs_sanitizer.sanitizer_row(self.report)
        assert isinstance(row, Row)
        self.signature = cs_group.signature_id(row)

    def test_sweep_json_carries_the_shown_fields(self) -> None:
        code = self.main(
            "--mode", "sweep", "--path", str(self.folder), "--format", "json"
        )
        self.assertEqual(code, 0)
        (row,) = json.loads(self.out.getvalue())["rows"]
        self.assertEqual({k: row[k] for k in SHOWN}, SHOWN)

    def test_the_detail_view_shows_them(self) -> None:
        argv = ("--mode", "sweep", "--path", str(self.folder))
        self.assertEqual(self.main(*argv, "--signature", self.signature), 0)
        out = self.out.getvalue()
        for key, value in SHOWN.items():
            self.assertIn(f"    {key:<13}{value}\n", out)

    def test_capture_refuses_it_at_exit_2_writing_nothing(self) -> None:
        root = self.root / "bugs"
        root.mkdir()
        self.write_config(f'evidence_root = "{root.as_posix()}"\n')
        code = self.main(
            "--mode",
            "capture",
            "--path",
            str(self.folder),
            "--signature",
            self.signature,
            "--entry",
            "sample-overflow",
        )
        self.assertEqual(code, 2)
        self.assertEqual(
            self.err.getvalue(),
            "crashsieve: a sanitizer report is not captured: it holds home-folder "
            "paths, and ips_scrub cannot scrub it\n",
        )
        self.assertEqual(list(root.iterdir()), [])


if __name__ == "__main__":
    unittest.main()

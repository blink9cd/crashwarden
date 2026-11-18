"""Grouped suite: the companion doc's key tables, and the hand-verification sample.

The keep-list is justified key by key in ``ips_scrub.md``. A key added to the code without a
reason, or a reason left behind for a key removed, would make that table a second source of
truth that has drifted, so it is held to the code here. The sample's expected outputs are
held the same way, so the files a person runs by hand always match what the tool writes.
"""

from __future__ import annotations

import contextlib
import io
import re
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

import _ips_fixture as fx
import ips_nested
import ips_report
import ips_scrub

_ROW = re.compile(
    r"^\| `([A-Za-z_]+)` \| (header|body) \| (kept|redacted) \|", re.MULTILINE
)
#: A nested-set row: the object's path, then its known keys, then the reason.
_NESTED_ROW = re.compile(
    r"^\| `(body\.[^`]+)` \| ((?:`[^`]+`(?:, )?)+) \|", re.MULTILINE
)
_SAMPLES = fx.TOOL_DIR / "samples"
#: The invented account the sample report's home paths stand for.
_SAMPLE_USER = "sample-user"


class KeyTableTest(unittest.TestCase):
    """Every key the code keeps or redacts by name has exactly one row in the doc."""

    def test_doc_rows_match_the_lists(self) -> None:
        text = (fx.TOOL_DIR / "ips_scrub.md").read_text(encoding="utf-8")
        rows = _ROW.findall(text)
        self.assertEqual(len(rows), len(set(rows)), "a key is listed twice")
        expected = (
            {(k, "header", "kept") for k in ips_report.HEADER_KEEP}
            | {(k, "header", "redacted") for k in ips_report.HEADER_REDACT}
            | {(k, "body", "kept") for k in ips_report.BODY_KEEP}
            | {(k, "body", "redacted") for k in ips_report.BODY_REDACT}
        )
        self.assertEqual(set(rows), expected)

    def test_doc_nested_rows_match_the_nested_sets(self) -> None:
        text = (fx.TOOL_DIR / "ips_scrub.md").read_text(encoding="utf-8")
        rows = {
            path: frozenset(re.findall(r"`([^`]+)`", keys))
            for path, keys in _NESTED_ROW.findall(text)
        }
        self.assertEqual(rows, dict(ips_nested.NESTED_KEEP))


class SampleTest(unittest.TestCase):
    """The sample's committed outputs are what the tool writes from its input."""

    def _run(self, *argv: str) -> None:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = ips_scrub.main(list(argv), user_names=(_SAMPLE_USER,))
        self.assertEqual(code, 0, err.getvalue())

    def test_scrub_and_excerpt_match_the_committed_outputs(self) -> None:
        with TemporaryDirectory() as tmp:
            scrubbed = Path(tmp) / "scrubbed.ips"
            excerpt = Path(tmp) / "excerpt.txt"
            self._run(
                "--mode",
                "scrub",
                "--ips",
                str(_SAMPLES / "demo.ips"),
                "--out",
                str(scrubbed),
            )
            self._run(
                "--mode", "excerpt", "--ips", str(scrubbed), "--out", str(excerpt)
            )
            for made, kept in (
                (scrubbed, "demo-scrubbed.ips"),
                (excerpt, "demo-excerpt.txt"),
            ):
                self.assertEqual(
                    made.read_text(encoding="utf-8"),
                    (_SAMPLES / kept).read_text(encoding="utf-8"),
                    kept,
                )

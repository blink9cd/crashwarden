"""A real (not simulated) minidump's row, shown on the sweep page and in a signature's detail.

A dump row leaves most fields empty and has one unsymbolized frame, so both views are
checked to render it whole. Every dump is invented (`_cs_dump_fixtures`).
"""

from __future__ import annotations

import tempfile
import unittest
from datetime import UTC, datetime
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_sweep  # noqa: E402 - needs the library path installed above
from _cs_dump_fixtures import dump_bytes  # noqa: E402 - as above
from cs_alert_record import AlertRecord  # noqa: E402 - as above
from cs_group import signature_id  # noqa: E402 - as above
from cs_page_cap import render_page  # noqa: E402 - as above
from cs_page_model import build_model  # noqa: E402 - as above
from cs_store import Store  # noqa: E402 - as above

#: The invented dump's process and its one frame, as its row names them.
_PROCESS = "Sample"
_FRAME = "Sample:+0x4010"
_BUILT = datetime(2021, 3, 6, 7, 8, tzinfo=UTC)


class DumpViewsTest(unittest.TestCase):
    def setUp(self) -> None:
        """Sweep a folder holding one real dump."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        (root / "a.dmp").write_bytes(dump_bytes())
        self.result = cs_sweep.sweep([root], since=None)
        (self.row,) = self.result.rows

    def test_the_page_shows_a_dump_row(self) -> None:
        model = build_model(
            self.result, Store(()), AlertRecord(), built=_BUILT, archive=("dumps",)
        )
        page = render_page(model, ())
        self.assertIn(_PROCESS, page)
        self.assertIn(_FRAME, page)

    def test_the_signature_detail_shows_a_dump_row(self) -> None:
        signature = signature_id(self.row)
        text = cs_sweep.render_signature_detail(signature, [self.row], Store(()))
        self.assertIn(f"SIGNATURE  {signature}  {_PROCESS}  1 report(s)  NEW", text)
        self.assertIn(f"frame 0      {_FRAME}\n", text)
        self.assertNotIn("signal", text)


if __name__ == "__main__":
    unittest.main()

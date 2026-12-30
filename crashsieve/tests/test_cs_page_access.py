"""Tests for the page's access pill and the model's access, from invented views and rows."""

from __future__ import annotations

import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import _cs_page_fixtures as fx  # noqa: E402 - needs the library path installed above
import cs_page_entry  # noqa: E402 - as above
import cs_page_model  # noqa: E402 - as above
import cs_page_rows  # noqa: E402 - as above
import cs_sweep  # noqa: E402 - as above
from _cs_alert_fixtures import store_of  # noqa: E402 - as above
from cs_access import EXEC, READ, UNKNOWN, WRITE  # noqa: E402 - as above
from cs_alert_record import AlertRecord  # noqa: E402 - as above
from test_cs_error import BLANK  # noqa: E402 - as above

BUILT = datetime(2021, 3, 6, 7, 8, tzinfo=timezone.utc)


class PillTest(unittest.TestCase):
    def test_a_known_access_shows_a_pill_beside_the_size(self) -> None:
        view = replace(fx.signature(fx.NEW_SIG, None), access=WRITE)
        markup = str(cs_page_rows.signature_row(view, waiting=False))
        self.assertIn(
            '<span class="size size-high">High</span> '
            '<span class="party party-third">3rd-party</span> '
            '<span class="access access-write">write</span>',
            markup,
        )

    def test_an_unknown_access_shows_no_pill(self) -> None:
        markup = str(
            cs_page_rows.signature_row(fx.signature(fx.NEW_SIG, None), waiting=False)
        )
        self.assertNotIn('class="access', markup)

    def test_a_word_outside_the_access_classes_shows_no_pill(self) -> None:
        view = replace(fx.signature(fx.NEW_SIG, None), access='x" onload')
        markup = str(cs_page_rows.signature_row(view, waiting=False))
        self.assertNotIn('class="access', markup)

    def test_an_entry_row_and_its_signature_list_show_it(self) -> None:
        row = fx.entry_row("reported")
        listed = tuple(replace(v, access=EXEC) for v in row.signatures)
        markup = str(
            cs_page_rows.entry_row(replace(row, access=EXEC, signatures=listed))
        )
        self.assertEqual(
            markup.count('<span class="access access-exec">exec</span>'), 2
        )


class ModelTest(unittest.TestCase):
    def test_a_signature_takes_the_strongest_access_of_its_reports(self) -> None:
        rows = (replace(BLANK, access=READ), replace(BLANK, file="b.ips", access=WRITE))
        result = cs_sweep.Sweep(rows, (), ())
        model = cs_page_model.build_model(
            result, store_of(), AlertRecord(), built=BUILT, archive=()
        )
        views = [v for group in model.groups for v in group.signatures]
        self.assertEqual([v.access for v in views], [WRITE])

    def test_an_entry_takes_the_strongest_access_of_its_signatures(self) -> None:
        known = fx.entry("reported", "")
        read = replace(fx.signature("000000000001", known), access=READ)
        write = replace(fx.signature("000000000002", known), access=WRITE)
        held = [(known, (None, read)), (known, (None, write))]
        ((_, row),) = cs_page_entry.entry_rows(held, cap=5)
        self.assertEqual(row.access, WRITE)

    def test_a_view_defaults_to_unknown(self) -> None:
        self.assertEqual(fx.signature(fx.NEW_SIG, None).access, UNKNOWN)


if __name__ == "__main__":
    unittest.main()

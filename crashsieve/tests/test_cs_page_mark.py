"""Tests for cs_page_mark: crashwarden's mark as inline SVG, and its one source, mark.json."""

from __future__ import annotations

import json
import re
import unittest
import urllib.parse
from pathlib import Path
from typing import Final, TypedDict

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_page_mark  # noqa: E402 - needs the library path installed above
from cs_page_mark import Shape  # noqa: E402 - as above

#: The mark's geometry file, in crashsieve's own folder.
_MARK_FILE: Final = Path(__file__).resolve().parent.parent / "mark.json"


class _ShapeFile(TypedDict):
    """One of mark.json's shape objects, as the file holds it."""

    start: list[float]
    steps: list[list[float]]


def _shape(raw: _ShapeFile) -> Shape:
    """A ``Shape`` from one of mark.json's shape objects."""
    start = raw["start"]
    return Shape(
        start=(float(start[0]), float(start[1])),
        steps=tuple(tuple(float(n) for n in step) for step in raw["steps"]),
    )


class SourceTests(unittest.TestCase):
    """The constants restate mark.json exactly."""

    def setUp(self) -> None:
        """Read the geometry file once per test."""
        self.raw = json.loads(_MARK_FILE.read_text(encoding="utf-8"))

    def test_the_shapes_match_the_file(self) -> None:
        """The shield and the eye are the file's, step for step."""
        self.assertEqual(cs_page_mark.SHIELD, _shape(self.raw["shield"]))
        self.assertEqual(cs_page_mark.EYE, _shape(self.raw["eye"]))

    def test_the_pupil_cracks_and_grid_match_the_file(self) -> None:
        """Every other key is the file's too, and there are no others."""
        self.assertEqual(
            set(self.raw),
            {"grid", "shield", "eye", "pupil", "cracks", "crack_width", "tile_color"},
        )
        self.assertEqual(cs_page_mark.GRID, self.raw["grid"])
        self.assertEqual(cs_page_mark.PUPIL_CENTER, tuple(self.raw["pupil"]["center"]))
        self.assertEqual(cs_page_mark.PUPIL_RADIUS, self.raw["pupil"]["radius"])
        self.assertEqual(cs_page_mark.CRACK_WIDTH, self.raw["crack_width"])
        cracks = tuple(tuple(tuple(p) for p in crack) for crack in self.raw["cracks"])
        self.assertEqual(cs_page_mark.CRACKS, cracks)

    def test_the_tile_color_matches_the_file(self) -> None:
        """The tile's teal is the file's, so every drawing of the mark agrees on it."""
        self.assertEqual(self.raw["tile_color"], cs_page_mark.TILE_COLOR)


class PathTests(unittest.TestCase):
    """A shape becomes SVG path data: two numbers a line, six a curve, always closed."""

    def test_lines_and_curves_are_spelled_out(self) -> None:
        """Integral values drop their ``.0``, so the markup stays short and stable."""
        shape = Shape(
            start=(1.0, 2.5), steps=((3.0, 4.0), (5.0, 6.0, 7.0, 8.0, 9.0, 10.5))
        )
        self.assertEqual(cs_page_mark.path_data(shape), "M1 2.5L3 4C5 6 7 8 9 10.5Z")

    def test_a_step_of_another_length_is_refused(self) -> None:
        """A mistyped step (not 2 or 6 numbers) fails loudly instead of drawing nonsense."""
        bad = Shape(start=(0.0, 0.0), steps=((1.0, 2.0, 3.0),))
        with self.assertRaisesRegex(ValueError, "2 or 6 numbers"):
            cs_page_mark.path_data(bad)

    def test_a_crack_is_an_open_polyline(self) -> None:
        """A crack is never closed: it is a stroke, not an area."""
        self.assertEqual(
            cs_page_mark.polyline_data(((1.0, 2.0), (3.5, 4.0))), "M1 2L3.5 4"
        )


class MarkupTests(unittest.TestCase):
    """The inline SVG: decorative, self-contained, and in the text color."""

    def test_the_mark_is_hidden_from_assistive_technology(self) -> None:
        """The heading's text already names the page, so the picture is decoration."""
        svg = cs_page_mark.MARK
        self.assertTrue(svg.startswith('<svg class="mark"'))
        self.assertIn('aria-hidden="true"', svg)
        self.assertIn('focusable="false"', svg)
        self.assertIn('viewBox="0 0 24 24"', svg)

    def test_the_mark_fills_in_the_text_color(self) -> None:
        """``currentColor`` follows the heading, so light and dark need nothing more."""
        self.assertIn('fill="currentColor"', cs_page_mark.MARK)
        self.assertNotIn("#", cs_page_mark.MARK.replace("url(#", ""))

    def test_the_cuts_are_a_mask_referenced_by_its_own_id(self) -> None:
        """The eye and the cracks are cut from the shield by one mask, defined in place."""
        ids = re.findall(r' id="([^"]+)"', cs_page_mark.MARK)
        self.assertEqual(ids, [cs_page_mark.MASK_ID])
        self.assertIn(f'mask="url(#{cs_page_mark.MASK_ID})"', cs_page_mark.MARK)

    def test_every_shape_is_drawn(self) -> None:
        """The shield, the eye, the pupil and both cracks all reach the markup."""
        svg = cs_page_mark.MARK
        self.assertIn(cs_page_mark.path_data(cs_page_mark.SHIELD), svg)
        self.assertIn(cs_page_mark.path_data(cs_page_mark.EYE), svg)
        self.assertIn('<circle cx="12" cy="11" r="2.5"', svg)
        for crack in cs_page_mark.CRACKS:
            self.assertIn(cs_page_mark.polyline_data(crack), svg)

    def test_the_markup_is_ascii_and_one_line(self) -> None:
        """No newline splits the heading, and nothing needs an encoding to read."""
        self.assertTrue(cs_page_mark.MARK.isascii())
        self.assertNotIn("\n", cs_page_mark.MARK)


class TileTests(unittest.TestCase):
    """The tile: the mark in white on a rounded teal square, one standalone document."""

    def test_the_tile_is_a_standalone_svg_document(self) -> None:
        """It names the SVG namespace, so it opens on its own, outside any page."""
        svg = cs_page_mark.tile_svg()
        self.assertTrue(svg.startswith('<svg xmlns="http://www.w3.org/2000/svg"'))
        self.assertIn('viewBox="0 0 24 24"', svg)

    def test_the_tile_fills_the_square_in_the_tile_color(self) -> None:
        """The whole grid is the teal square, its corners rounded as an app icon's."""
        self.assertIn(
            '<rect width="24" height="24" rx="5.4" fill="#008080"/>',
            cs_page_mark.tile_svg(),
        )

    def test_the_mark_is_white_inset_and_cut_by_its_own_mask(self) -> None:
        """The mark sits at 80%, centered, white, cut by a mask the page's never meets."""
        svg = cs_page_mark.tile_svg()
        self.assertIn('transform="translate(2.4 2.4) scale(0.8)"', svg)
        self.assertIn('fill="#ffffff" mask="url(#cw-tile-cut)"', svg)
        self.assertIn('<mask id="cw-tile-cut"', svg)

    def test_the_page_mark_keeps_its_own_mask_and_no_color(self) -> None:
        """The heading's mark is unchanged: its own mask id, and the tile's not in it."""
        self.assertIn("cw-mark-cut", cs_page_mark.MARK)
        self.assertNotIn("cw-tile-cut", cs_page_mark.MARK)

    def test_the_favicon_is_the_tile_as_a_data_uri(self) -> None:
        """The favicon is the tile itself, encoded to sit in a quoted attribute."""
        href = cs_page_mark.favicon_href()
        self.assertTrue(href.startswith("data:image/svg+xml,"))
        self.assertEqual(
            cs_page_mark.tile_svg(),
            urllib.parse.unquote(href.removeprefix("data:image/svg+xml,")),
        )
        self.assertNotIn('"', href)

    def test_the_committed_icon_is_a_fresh_render(self) -> None:
        """icon/tile.svg is exactly what the module draws."""
        committed = (_MARK_FILE.parent / "icon" / "tile.svg").read_text(
            encoding="utf-8"
        )
        self.assertEqual(
            cs_page_mark.tile_svg(),
            committed,
            "regenerate with: crashsieve.py --mode icon --out icon/tile.svg",
        )


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest discovery
    unittest.main()

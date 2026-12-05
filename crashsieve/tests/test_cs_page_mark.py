"""Tests for cs_page_mark: crashwarden's mark as inline SVG, and its one source, mark.json."""

from __future__ import annotations

import json
import math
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

    def test_the_shield_matches_the_file(self) -> None:
        """The shield is the file's, step for step."""
        self.assertEqual(cs_page_mark.SHIELD, _shape(self.raw["shield"]))

    def test_the_burst_matches_the_file(self) -> None:
        """The burst's center, point count, radii and start angle are the file's."""
        burst = self.raw["burst"]
        self.assertEqual(set(burst), {"center", "points", "radii", "start_angle"})
        self.assertEqual(cs_page_mark.BURST.center, tuple(burst["center"]))
        self.assertEqual(cs_page_mark.BURST.points, burst["points"])
        self.assertEqual(cs_page_mark.BURST.radii, tuple(burst["radii"]))
        self.assertEqual(cs_page_mark.BURST.start_angle, burst["start_angle"])

    def test_the_cracks_and_grid_match_the_file(self) -> None:
        """Every other key is the file's too, and there are no others."""
        self.assertEqual(
            set(self.raw),
            {
                "grid",
                "shield",
                "burst",
                "cracks",
                "crack_width",
                "crack_cap",
                "crack_join",
                "tile_color",
            },
        )
        self.assertEqual(cs_page_mark.GRID, self.raw["grid"])
        self.assertEqual(cs_page_mark.CRACK_WIDTH, self.raw["crack_width"])
        cracks = tuple(tuple(tuple(p) for p in crack) for crack in self.raw["cracks"])
        self.assertEqual(cs_page_mark.CRACKS, cracks)

    def test_the_crack_cap_and_join_match_the_file(self) -> None:
        """The cracks' round caps and joins are the file's, as the tray's MarkTests hold."""
        self.assertEqual(self.raw["crack_cap"], cs_page_mark.CRACK_CAP)
        self.assertEqual(self.raw["crack_join"], cs_page_mark.CRACK_JOIN)

    def test_the_tile_color_matches_the_file(self) -> None:
        """The page's accent teal is the file's `tile_color`, so the two agree on it."""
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

    def test_a_polygon_is_closed_through_every_vertex(self) -> None:
        """A burst's outline is an area: every vertex in order, then closed."""
        self.assertEqual(
            cs_page_mark.polygon_data(((1.0, 2.0), (3.5, 4.0), (5.0, 0.0))),
            "M1 2L3.5 4L5 0Z",
        )

    def test_a_crack_is_an_open_polyline(self) -> None:
        """A crack is never closed: it is a stroke, not an area."""
        self.assertEqual(
            cs_page_mark.polyline_data(((1.0, 2.0), (3.5, 4.0))), "M1 2L3.5 4"
        )


class BurstTests(unittest.TestCase):
    """The burst: an eight-point star whose long points fall on the diagonals."""

    def setUp(self) -> None:
        """The burst's vertices, as the page draws them."""
        self.vertices = cs_page_mark.burst_vertices(cs_page_mark.BURST)

    def test_the_star_has_two_vertices_per_point(self) -> None:
        """Eight points and eight notches between them."""
        self.assertEqual(len(self.vertices), 16)

    def test_the_first_vertex_is_the_long_upper_right_point(self) -> None:
        """At -45 degrees and radius 5.4 from (12, 11), y running down."""
        x, y = self.vertices[0]
        offset = 5.4 / math.sqrt(2)
        self.assertAlmostEqual(x, 12 + offset)
        self.assertAlmostEqual(y, 11 - offset)

    def test_the_radii_cycle_through_the_vertices(self) -> None:
        """Long, notch, short, notch, around the star."""
        radii = [math.dist((12.0, 11.0), vertex) for vertex in self.vertices]
        for index, radius in enumerate(radii):
            self.assertAlmostEqual(radius, (5.4, 2.1, 3.7, 2.1)[index % 4])

    def test_the_long_points_fall_on_the_diagonals(self) -> None:
        """Vertices 0, 4, 8 and 12 sit at -45, 45, 135 and 225 degrees."""
        for index, degrees in ((0, -45), (4, 45), (8, 135), (12, 225)):
            x, y = self.vertices[index]
            angle = math.degrees(math.atan2(y - 11, x - 12)) % 360
            self.assertAlmostEqual(angle, degrees % 360)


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
        """The burst and the cracks are cut from the shield by one mask, defined in place."""
        ids = re.findall(r' id="([^"]+)"', cs_page_mark.MARK)
        self.assertEqual(ids, [cs_page_mark.MASK_ID])
        self.assertIn(f'mask="url(#{cs_page_mark.MASK_ID})"', cs_page_mark.MARK)

    def test_every_shape_is_drawn(self) -> None:
        """The shield, the burst and both cracks all reach the markup."""
        svg = cs_page_mark.MARK
        self.assertIn(cs_page_mark.path_data(cs_page_mark.SHIELD), svg)
        burst = cs_page_mark.polygon_data(
            cs_page_mark.burst_vertices(cs_page_mark.BURST)
        )
        self.assertIn(f'<path d="{burst}" fill="black"/>', svg)
        for crack in cs_page_mark.CRACKS:
            self.assertIn(cs_page_mark.polyline_data(crack), svg)

    def test_the_eye_and_pupil_are_gone(self) -> None:
        """The burst replaced the eye: no almond, and no pupil filled back."""
        svg = cs_page_mark.MARK
        self.assertNotIn("M5.8 11", svg)
        self.assertNotIn("<circle", svg)
        self.assertFalse(hasattr(cs_page_mark, "EYE"))
        self.assertFalse(hasattr(cs_page_mark, "PUPIL_CENTER"))

    def test_the_cracks_are_cut_with_round_caps_and_joins(self) -> None:
        """The tray's kit cuts the cracks round, so the heading's mark does too."""
        svg = cs_page_mark.MARK
        cap, join = cs_page_mark.CRACK_CAP, cs_page_mark.CRACK_JOIN
        self.assertEqual(svg.count(f'stroke-linecap="{cap}"'), 2)
        self.assertEqual(svg.count(f'stroke-linejoin="{join}"'), 2)

    def test_the_markup_is_ascii_and_one_line(self) -> None:
        """No newline splits the heading, and nothing needs an encoding to read."""
        self.assertTrue(cs_page_mark.MARK.isascii())
        self.assertNotIn("\n", cs_page_mark.MARK)


class FaviconTests(unittest.TestCase):
    """The tab's icon: Crashwarden.app's small icon, inline as a data URI."""

    def test_the_favicon_is_the_tray_s_small_icon(self) -> None:
        """The file sits in the menu-bar tray's icon folder, beside crashsieve's."""
        expected = _MARK_FILE.parent.parent / "menubar" / "icon" / "app-icon-small.svg"
        self.assertEqual(cs_page_mark.FAVICON_FILE, expected)
        self.assertTrue(expected.is_file())

    def test_the_href_is_the_file_as_a_data_uri(self) -> None:
        """The favicon is the file itself, encoded to sit in a quoted attribute."""
        href = cs_page_mark.favicon_href()
        self.assertTrue(href.startswith("data:image/svg+xml,"))
        self.assertEqual(
            cs_page_mark.FAVICON_FILE.read_text(encoding="utf-8"),
            urllib.parse.unquote(href.removeprefix("data:image/svg+xml,")),
        )
        self.assertNotIn('"', href)
        self.assertNotIn("<", href)

    def test_the_page_mark_keeps_its_own_mask_and_no_color(self) -> None:
        """The heading's mark is unchanged: its own mask id, filled in currentColor."""
        self.assertIn("cw-mark-cut", cs_page_mark.MARK)
        self.assertNotIn(cs_page_mark.TILE_COLOR, cs_page_mark.MARK)

    def test_the_tile_drawing_is_gone(self) -> None:
        """The family's icons replaced the tile; nothing draws it anymore."""
        for name in (
            "tile_svg",
            "TILE_RADIUS",
            "TILE_SCALE",
            "TILE_INSET",
            "TILE_MASK_ID",
        ):
            with self.subTest(name=name):
                self.assertFalse(hasattr(cs_page_mark, name))
        self.assertFalse((_MARK_FILE.parent / "icon" / "tile.svg").exists())


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest discovery
    unittest.main()

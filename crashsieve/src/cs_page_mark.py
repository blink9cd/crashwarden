"""crashwarden's mark, a cracked shield with an eye, as inline SVG for the page's heading.

The geometry's one source is ``mark.json`` in crashsieve's folder, on a 24-unit grid with y
running down; any other drawing of the mark, such as a menu-bar app's, reads the same file.
This module restates it as constants, and its test fails when the two disagree. A shape
is a start point and steps: two numbers are a line to a point, six a cubic curve (two
control points, then the end), and every shape closes. The shield is filled; a mask cuts the eye and both cracks out of it, then
puts the pupil back.

The same mark also has a tile form (``tile_svg``): white on a rounded teal square, one
standalone SVG document, for the app icon and the page's favicon. It is drawn with its own
mask id, so a page holding both the heading's mark and the favicon never repeats an id.

The markup is built only from these numeric constants, never from report text, so it is
the one element the page writes without ``cs_page_text.element``: SVG's ``viewBox`` fails
that builder's lower-case name check. It fills in ``currentColor`` and is hidden from
assistive technology, since the heading's text already names the page.
"""

from __future__ import annotations

import urllib.parse
from collections.abc import Sequence
from typing import Final, NamedTuple

from cs_page_text import Markup

#: A point on the grid, (x, y).
Point = tuple[float, float]


class Shape(NamedTuple):
    """A closed outline: a start point, then line (2 numbers) or curve (6 numbers) steps."""

    start: Point
    steps: tuple[tuple[float, ...], ...]


#: The grid's side: the SVG's viewBox, and a menu-bar glyph's design size.
GRID: Final = 24
#: The shield: a flat top rising to a point, straight sides, curving to a point below.
SHIELD: Final = Shape(
    start=(12.0, 1.5),
    steps=(
        (20.5, 4.6),
        (20.5, 11.0),
        (20.5, 16.2, 17.0, 20.1, 12.0, 22.5),
        (7.0, 20.1, 3.5, 16.2, 3.5, 11.0),
        (3.5, 4.6),
    ),
)
#: The eye: an almond, cut out of the shield.
EYE: Final = Shape(
    start=(5.8, 11.0),
    steps=(
        (8.4, 6.4, 15.6, 6.4, 18.2, 11.0),
        (15.6, 15.6, 8.4, 15.6, 5.8, 11.0),
    ),
)
#: The pupil, filled back inside the eye.
PUPIL_CENTER: Final = (12.0, 11.0)
PUPIL_RADIUS: Final = 2.5
#: The fracture, above the eye and below it: open polylines cut out of the shield.
CRACKS: Final = (
    ((13.2, 0.5), (10.8, 4.6), (12.6, 8.0)),
    ((11.4, 14.0), (13.4, 18.2), (11.8, 23.5)),
)
#: The width of each crack's cut, in grid units.
CRACK_WIDTH: Final = 1.7
#: The mask's id: the page holds one mark, so one fixed id cannot collide.
MASK_ID: Final = "cw-mark-cut"

#: The tile behind the mark in the app icon and favicon; the same value as mark.json's
#: `tile_color`, pinned by SourceTests.
TILE_COLOR: Final = "#008080"
#: 22.5% of the 24-unit side, the macOS app-icon corner.
TILE_RADIUS: Final = 5.4
#: The mark drawn at 80% of the tile, centered: (24 - 24 * 0.8) / 2 = 2.4.
TILE_SCALE: Final = 0.8
TILE_INSET: Final = 2.4
#: The tile's own mask id, distinct from the page mark's.
TILE_MASK_ID: Final = "cw-tile-cut"
_SVG_NS: Final = "http://www.w3.org/2000/svg"
_DATA_SVG: Final = "data:image/svg+xml,"

#: The number of values in a line step and in a curve step.
_LINE: Final = 2
_CURVE: Final = 6


def _number(value: float) -> str:
    """*value* as short SVG text: ``12`` rather than ``12.0``, ``2.5`` as it is."""
    return format(value, "g")


def _numbers(values: Sequence[float]) -> str:
    """*values* joined by single spaces."""
    return " ".join(_number(v) for v in values)


def path_data(shape: Shape) -> str:
    """*shape* as a closed SVG path; ``ValueError`` for a step of neither 2 nor 6 numbers."""
    parts = [f"M{_numbers(shape.start)}"]
    for step in shape.steps:
        if len(step) == _LINE:
            parts.append(f"L{_numbers(step)}")
        elif len(step) == _CURVE:
            parts.append(f"C{_numbers(step)}")
        else:
            raise ValueError(f"a step holds 2 or 6 numbers, not {len(step)}")
    return "".join(parts) + "Z"


def polyline_data(points: Sequence[Point]) -> str:
    """*points* as an open SVG path: a crack is a stroke, never an area."""
    head, *rest = points
    return f"M{_numbers(head)}" + "".join(f"L{_numbers(p)}" for p in rest)


def _mask(mask_id: str) -> str:
    """The mask *mask_id*: the shield shown, the eye and cracks cut, the pupil shown again."""
    cracks = "".join(
        f'<path d="{polyline_data(crack)}" fill="none" stroke="black" '
        f'stroke-width="{_number(CRACK_WIDTH)}"/>'
        for crack in CRACKS
    )
    cx, cy = PUPIL_CENTER
    return (
        f'<mask id="{mask_id}" maskUnits="userSpaceOnUse" x="0" y="0" '
        f'width="{GRID}" height="{GRID}">'
        f'<path d="{path_data(SHIELD)}" fill="white"/>'
        f'<path d="{path_data(EYE)}" fill="black"/>'
        f"{cracks}"
        f'<circle cx="{_number(cx)}" cy="{_number(cy)}" r="{_number(PUPIL_RADIUS)}" fill="white"/>'
        "</mask>"
    )


def _mark() -> Markup:
    """The whole mark: one grid-sized rectangle in the text color, seen through the mask."""
    return Markup(
        f'<svg class="mark" viewBox="0 0 {GRID} {GRID}" aria-hidden="true" '
        'focusable="false">'
        f"<defs>{_mask(MASK_ID)}</defs>"
        f'<rect width="{GRID}" height="{GRID}" fill="currentColor" mask="url(#{MASK_ID})"/>'
        "</svg>"
    )


#: The mark's markup, built once: the page heading puts it before the title.
MARK: Final = _mark()


def tile_svg() -> str:
    """The mark in white on a rounded teal square, as one standalone SVG document."""
    return (
        f'<svg xmlns="{_SVG_NS}" viewBox="0 0 {GRID} {GRID}">'
        f"<defs>{_mask(TILE_MASK_ID)}</defs>"
        f'<rect width="{GRID}" height="{GRID}" rx="{_number(TILE_RADIUS)}" '
        f'fill="{TILE_COLOR}"/>'
        f'<g transform="translate({_number(TILE_INSET)} {_number(TILE_INSET)}) '
        f'scale({_number(TILE_SCALE)})">'
        f'<rect width="{GRID}" height="{GRID}" fill="#ffffff" mask="url(#{TILE_MASK_ID})"/>'
        "</g></svg>\n"
    )


def favicon_href() -> str:
    """`tile_svg()` as a `data:` URI, percent-encoded so it sits in a quoted attribute."""
    return _DATA_SVG + urllib.parse.quote(tile_svg(), safe="")

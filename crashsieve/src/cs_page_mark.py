"""crashwarden's mark, a cracked shield with a burst, as inline SVG for the page's heading.

The geometry's one source is ``mark.json`` in crashsieve's folder, on a 24-unit grid with y
running down; any other drawing of the mark, such as the menu-bar app's, is held to the same
file by its own tests. This module restates it as constants, and its test fails when the two
disagree. A shape is a start point and steps: two numbers are a line to a point, six a cubic
curve (two control points, then the end), and every shape closes. The burst is an
eight-point star built from its center, point count, radii and start angle. The shield is
filled; a mask cuts the burst and both cracks out of it, the cracks with round caps and
joins, as the menu-bar kit's warden frame cuts them, so the page's mark and the tray's are
one picture.

The page's tab icon is not drawn here: it is Crashwarden.app's small icon
(``FAVICON_FILE``), shipped in ``menubar/icon/``, inline as a ``data:`` URI.

The markup is built only from these numeric constants, never from report text, so it is
the one element the page writes without ``cs_page_text.element``: SVG's ``viewBox`` fails
that builder's lower-case name check. It fills in ``currentColor`` and is hidden from
assistive technology, since the heading's text already names the page.
"""

from __future__ import annotations

import math
import urllib.parse
from collections.abc import Sequence
from functools import cache
from pathlib import Path
from typing import Final, NamedTuple

from cs_page_text import Markup

#: A point on the grid, (x, y).
Point = tuple[float, float]


class Shape(NamedTuple):
    """A closed outline: a start point, then line (2 numbers) or curve (6 numbers) steps."""

    start: Point
    steps: tuple[tuple[float, ...], ...]


class Burst(NamedTuple):
    """A star: twice *points* vertices about *center*, evenly spaced from *start_angle*.

    Each vertex's distance from the center cycles through *radii*; the angle is in degrees,
    clockwise from the positive x axis because y runs down.
    """

    center: Point
    points: int
    radii: tuple[float, ...]
    start_angle: float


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
#: The burst, cut out of the shield: its long points fall on the diagonals, clear of both
#: cracks' ends.
BURST: Final = Burst(
    center=(12.0, 11.0), points=8, radii=(5.4, 2.1, 3.7, 2.1), start_angle=-45.0
)
#: The fracture, above the burst and below it, each stopping short of it: open polylines
#: cut out of the shield.
CRACKS: Final = (
    ((13.2, 0.5), (10.8, 4.0), (12.2, 5.9)),
    ((11.8, 16.3), (13.4, 18.6), (11.8, 23.5)),
)
#: The width of each crack's cut, in grid units.
CRACK_WIDTH: Final = 1.7
#: How each crack's cut ends and turns, in SVG's names: round, as the kit cuts it.
CRACK_CAP: Final = "round"
CRACK_JOIN: Final = "round"
#: The mask's id: the page holds one mark, so one fixed id cannot collide.
MASK_ID: Final = "cw-mark-cut"

#: The page's accent teal; the same value as mark.json's `tile_color`, pinned by
#: SourceTests, and the page's style takes its accent from it (test_cs_page_style).
TILE_COLOR: Final = "#008080"
#: The tab's icon: Crashwarden.app's small icon, in the menu-bar tray's icon folder
#: beside crashsieve's.
FAVICON_FILE: Final = (
    Path(__file__).resolve().parents[2] / "menubar" / "icon" / "app-icon-small.svg"
)
_DATA_SVG: Final = "data:image/svg+xml,"

#: The decimal places a burst vertex keeps in the markup: far finer than any pixel.
_VERTEX_PLACES: Final = 3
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


def burst_vertices(burst: Burst) -> tuple[Point, ...]:
    """*burst*'s vertices in order around the star, the first at its start angle."""
    count = burst.points * 2
    cx, cy = burst.center
    vertices = []
    for index in range(count):
        radians = math.radians(burst.start_angle + 360.0 * index / count)
        radius = burst.radii[index % len(burst.radii)]
        vertices.append(
            (cx + radius * math.cos(radians), cy + radius * math.sin(radians))
        )
    return tuple(vertices)


def polygon_data(points: Sequence[Point]) -> str:
    """*points* as a closed SVG path, each coordinate rounded for short, stable markup."""
    head, *rest = (
        (round(x, _VERTEX_PLACES), round(y, _VERTEX_PLACES)) for x, y in points
    )
    return f"M{_numbers(head)}" + "".join(f"L{_numbers(p)}" for p in rest) + "Z"


def polyline_data(points: Sequence[Point]) -> str:
    """*points* as an open SVG path: a crack is a stroke, never an area."""
    head, *rest = points
    return f"M{_numbers(head)}" + "".join(f"L{_numbers(p)}" for p in rest)


def _mask(mask_id: str) -> str:
    """The mask *mask_id*: the shield shown, the cracks and the burst cut."""
    cracks = "".join(
        f'<path d="{polyline_data(crack)}" fill="none" stroke="black" '
        f'stroke-width="{_number(CRACK_WIDTH)}" stroke-linecap="{CRACK_CAP}" '
        f'stroke-linejoin="{CRACK_JOIN}"/>'
        for crack in CRACKS
    )
    return (
        f'<mask id="{mask_id}" maskUnits="userSpaceOnUse" x="0" y="0" '
        f'width="{GRID}" height="{GRID}">'
        f'<path d="{path_data(SHIELD)}" fill="white"/>'
        f"{cracks}"
        f'<path d="{polygon_data(burst_vertices(BURST))}" fill="black"/>'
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


@cache
def favicon_href() -> str:
    """The favicon file as a `data:` URI, percent-encoded so it sits in a quoted attribute.

    Read once per process: every page a run writes carries the same icon.

    :raises OSError: the file cannot be read, or is not UTF-8; either way the message names
        it, and `main` prints that one line and exits 2 before any page is written.
    """
    try:
        text = FAVICON_FILE.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        # A ValueError, which main does not report as one line; the page cannot be built
        # without its icon, so it is refused like any other unreadable input file.
        raise OSError(
            f"favicon file {FAVICON_FILE} is not UTF-8: {exc.reason}"
        ) from exc
    return _DATA_SVG + urllib.parse.quote(text, safe="")

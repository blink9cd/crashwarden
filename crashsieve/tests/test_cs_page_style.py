"""Tests for cs_page_style: the sweep page's constant style block and its palettes."""

from __future__ import annotations

import re
import unittest
from collections.abc import Mapping
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_page_mark  # noqa: E402 - needs the library path installed above
import cs_page_style  # noqa: E402 - as above

#: WCAG AA: body text against its background.
_BODY_CONTRAST = 4.5
#: WCAG 1.4.11: a graphical object (a health dot) against what it sits on.
_NON_TEXT_CONTRAST = 3.0
#: The background the sidebar's health dots are drawn on: the page's own.
_SIDEBAR_BACK = "bg"
_DOTS = ("dot-ok", "dot-warn", "dot-bad")
#: Each text token and the background it is drawn on, as the style pairs them.
_TEXT_PAIRS = (
    ("fg", "bg"),
    ("fg", "card"),
    ("muted", "bg"),
    ("muted", "card"),
    ("muted", "pill-bg"),
    ("muted", "code-bg"),
    ("fg", "pill-bg"),
    ("accent-fg", "accent-bg"),
    ("accent-fg", "card"),
    ("on-accent", "accent"),
    ("ok-fg", "ok-bg"),
    ("warn-fg", "warn-bg"),
    ("warn-fg", "card"),
    ("bad-fg", "bad-bg"),
    ("on-accent", "bad-fg"),
)
#: A six-digit hex color.
_HEX = re.compile(r"#[0-9a-f]{6}\b")
#: The sRGB transfer function's linear segment, as WCAG defines relative luminance.
_LINEAR_LIMIT = 0.03928
_LINEAR_DIVISOR = 12.92
_LUMA = (0.2126, 0.7152, 0.0722)
_FLARE = 0.05


def _channel(value: int) -> float:
    """One 0-255 channel, linearized."""
    srgb = value / 255
    if srgb <= _LINEAR_LIMIT:
        return srgb / _LINEAR_DIVISOR
    return float(((srgb + 0.055) / 1.055) ** 2.4)


def _luminance(color: str) -> float:
    """The WCAG relative luminance of a ``#rrggbb`` color."""
    channels = [int(color[i : i + 2], 16) for i in (1, 3, 5)]
    return sum(w * _channel(c) for w, c in zip(_LUMA, channels, strict=True))


def _contrast(palette: Mapping[str, str], text: str, back: str) -> float:
    """The contrast ratio of token *text* over token *back* in *palette*."""
    a, b = sorted((_luminance(palette[text]), _luminance(palette[back])), reverse=True)
    return (a + _FLARE) / (b + _FLARE)


def _rule(selector: str) -> str:
    """The declarations of the first rule whose selector is exactly *selector*."""
    match = re.search(re.escape(selector) + r" \{([^}]*)\}", cs_page_style.STYLE)
    assert match is not None, selector
    return match.group(1)


class PaletteTests(unittest.TestCase):
    """Both palettes: the same tokens, readable pairs, colors only in tokens."""

    def test_dark_redefines_every_light_token(self) -> None:
        """No token falls back to the light value in dark mode."""
        self.assertEqual(set(cs_page_style.LIGHT), set(cs_page_style.DARK))
        dark = cs_page_style.STYLE.split("prefers-color-scheme: dark", 1)[1]
        for name in cs_page_style.DARK:
            with self.subTest(name=name):
                self.assertIn(f"--{name}: {cs_page_style.DARK[name]};", dark)

    def test_every_text_pair_reads_in_both_palettes(self) -> None:
        """Each text and background pair clears 4.5:1, light and dark."""
        for name, palette in (
            ("light", cs_page_style.LIGHT),
            ("dark", cs_page_style.DARK),
        ):
            for text, back in _TEXT_PAIRS:
                with self.subTest(palette=name, text=text, back=back):
                    ratio = _contrast(palette, text, back)
                    self.assertGreaterEqual(ratio, _BODY_CONTRAST)

    def test_every_health_dot_stands_out_on_the_sidebar(self) -> None:
        """Each dot color clears 3:1 against the sidebar's background, light and dark."""
        for name, palette in (
            ("light", cs_page_style.LIGHT),
            ("dark", cs_page_style.DARK),
        ):
            for dot in _DOTS:
                with self.subTest(palette=name, dot=dot):
                    ratio = _contrast(palette, dot, _SIDEBAR_BACK)
                    self.assertGreaterEqual(ratio, _NON_TEXT_CONTRAST)

    def test_the_sidebar_draws_on_the_page_background(self) -> None:
        """The dots' contrast check holds only while nothing repaints the sidebar."""
        self.assertIn("background: var(--bg);", _rule("body"))
        self.assertNotIn(".side {", cs_page_style.STYLE)
        self.assertNotIn("background", _rule(".h"))

    def test_colors_appear_only_as_tokens(self) -> None:
        """Every hex color in the style is a token's definition, so dark mode reaches it."""
        style = cs_page_style.STYLE
        defined = re.findall(r"--[a-z-]+: (#[0-9a-f]{6});", style)
        self.assertEqual(sorted(_HEX.findall(style)), sorted(defined))

    def test_the_contrast_helper_knows_black_on_white(self) -> None:
        """The helper's own anchor: black on white is 21:1."""
        palette = {"t": "#000000", "b": "#ffffff"}
        self.assertAlmostEqual(_contrast(palette, "t", "b"), 21.0, places=3)

    def test_the_accent_is_the_tile_color(self) -> None:
        """The page's accent is the teal mark.json records as `tile_color`."""
        self.assertEqual(cs_page_mark.TILE_COLOR, cs_page_style.LIGHT["accent"])

    def test_the_teal_values_are_the_specs(self) -> None:
        """Each accent token holds the design's teal, light and dark."""
        keys = ("accent", "on-accent", "accent-bg", "accent-fg")
        self.assertEqual(
            ("#008080", "#ffffff", "#e0f4f4", "#007373"),
            tuple(cs_page_style.LIGHT[k] for k in keys),
        )
        self.assertEqual(
            ("#2bb5b5", "#0d1117", "#132b2b", "#2bb5b5"),
            tuple(cs_page_style.DARK[k] for k in keys),
        )


class RuleTests(unittest.TestCase):
    """The rules the page's behavior depends on."""

    def test_the_radios_are_hidden_unclickable_and_still_focusable(self) -> None:
        """A 1px clipped box with no pointer events, never display: none."""
        rule = _rule(".tab-input")
        for declaration in (
            "position: absolute;",
            "width: 1px;",
            "height: 1px;",
            "overflow: hidden;",
            "clip: rect(0 0 0 0);",
            "white-space: nowrap;",
            "pointer-events: none;",
        ):
            with self.subTest(declaration=declaration):
                self.assertIn(declaration, rule)
        self.assertNotIn("display: none", rule)
        self.assertNotIn("visibility", rule)

    def test_the_command_wraps_and_never_scrolls_sideways(self) -> None:
        """The command block wraps anywhere, so no part of the page scrolls sideways."""
        rule = _rule("pre.cmd")
        for declaration in ("white-space: pre-wrap;", "overflow-wrap: anywhere;"):
            with self.subTest(declaration=declaration):
                self.assertIn(declaration, rule)
        for gone in ("overflow-x", "user-select", "white-space: pre;"):
            with self.subTest(gone=gone):
                self.assertNotIn(gone, cs_page_style.STYLE)

    def test_an_os_heading_keeps_the_os_names_own_case(self) -> None:
        """macOS and iOS are spelled by their case; an uppercased heading reads MACOS."""
        self.assertNotIn("text-transform", _rule("h3.os"))

    def test_each_size_is_a_labeled_pill_on_a_readable_pair(self) -> None:
        """Critical, High, Medium, Low, and party pills draw on held contrast pairs."""
        for size, pair in (
            ("critical", "var(--bad-fg); color: var(--on-accent)"),
            ("high", "var(--bad-bg); color: var(--bad-fg)"),
            ("medium", "var(--warn-bg); color: var(--warn-fg)"),
            ("low", "var(--pill-bg); color: var(--muted)"),
        ):
            with self.subTest(size=size):
                self.assertIn(pair, _rule(f".size-{size}"))
        self.assertIn(
            "var(--accent-bg); color: var(--accent-fg)", _rule(".party-first")
        )
        self.assertIn("var(--pill-bg); color: var(--muted)", _rule(".party-third"))

    def test_an_off_or_waiting_row_draws_muted_on_held_pairs(self) -> None:
        """Both are neutral: a muted dot, and a pill on the muted pair already held."""
        for row in (".hoff", ".hwait"):
            with self.subTest(row):
                self.assertIn("background: var(--muted)", _rule(f"{row} .dot"))
                pill = "var(--pill-bg); color: var(--muted)"
                self.assertIn(pill, _rule(f"{row} .state"))

    def test_the_disclosure_chevron_replaces_the_marker(self) -> None:
        """The default marker is gone; the chevron points right, and down when open."""
        self.assertIn("list-style: none;", _rule(".sig > summary"))
        self.assertIn("display: none;", _rule(".sig > summary::-webkit-details-marker"))
        closed = _rule(".sig > summary::before")
        # The top and right borders make a corner that points right at 45 degrees.
        self.assertIn("border-width: 2px 2px 0 0;", closed)
        self.assertIn("transform: rotate(45deg);", closed)
        opened = _rule(".sig[open] > summary::before")
        self.assertIn("transform: rotate(135deg);", opened)

    def test_the_chevron_turns_only_when_motion_is_welcome(self) -> None:
        """The transition sits under the no-preference query and nowhere else."""
        self.assertEqual(cs_page_style.STYLE.count("transition"), 1)
        motion = cs_page_style.STYLE.split(
            "@media (prefers-reduced-motion: no-preference) {", 1
        )
        self.assertEqual(len(motion), 2)
        block = motion[1].split("\n}\n", 1)[0]
        self.assertIn(".sig > summary::before { transition: transform 0.15s; }", block)

    def test_the_build_time_is_prominent_and_the_archive_muted(self) -> None:
        """Built is larger, bold and in the body color; Swept stays muted."""
        built = _rule(".built")
        self.assertIn("font-size: 1.05rem;", built)
        self.assertIn("font-weight: 600;", built)
        self.assertIn("color: var(--fg);", built)
        self.assertIn("color: var(--muted);", _rule(".swept"))

    def test_the_page_stacks_and_wraps_at_phone_width(self) -> None:
        """Below 48rem one column, and the group tabs wrap."""
        phone = cs_page_style.STYLE.split("@media (max-width: 48rem) {", 1)[1]
        self.assertIn("grid-template-columns: minmax(0, 1fr);", phone)
        self.assertIn("flex-wrap: wrap;", phone)

    def test_the_header_lines_up_with_the_body_column(self) -> None:
        """The header's band spans the window, its contents the body's centered column.

        On a window wider than the column, a full-width header would put the title at the
        left edge while the sidebar and cards sit centered below it, so both read one width
        and one gutter, and the header pads its sides out to the column's edge.
        """
        frame = _rule("body")
        self.assertIn("--frame: 80rem;", frame)
        self.assertIn("--gutter: 1.5rem;", frame)
        shell = _rule(".shell")
        self.assertIn("max-width: var(--frame);", shell)
        self.assertIn("padding: var(--gutter);", shell)
        self.assertIn(
            "max(var(--gutter), calc((100% - var(--frame)) / 2 + var(--gutter)))",
            _rule(".top"),
        )

    def test_the_phone_gutter_is_shared_too(self) -> None:
        """At phone width the narrower gutter moves the header and the body together."""
        phone = cs_page_style.STYLE.split("@media (max-width: 48rem) {", 1)[1]
        phone = phone.split("\n}\n", 1)[0]
        self.assertIn("body { --gutter: 1rem; }", phone)
        self.assertNotIn("padding: 1rem", phone)

    def test_long_values_wrap(self) -> None:
        """The main column, the health line and the archive path wrap long values.

        The archive path is one unbroken word, which at phone width would run off the screen.
        """
        self.assertIn("overflow-wrap: anywhere;", _rule("main"))
        self.assertIn("overflow-wrap: anywhere;", _rule(".swept"))
        self.assertIn("overflow-wrap: anywhere;", _rule(".hline"))


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest discovery
    unittest.main()

"""Tests for cs_page_text: the one display step every untrusted page value passes."""

from __future__ import annotations

import html
import unicodedata
import unittest
from pathlib import Path
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

import _cs_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import cs_libs

# cs_page_text imports stdio_utf8, which only cs_libs' bounded search puts on sys.path.
# The aggregator installs it before any suite loads; this suite installs it too, so it
# also imports alone in a fresh interpreter. install adds each folder once.
cs_libs.install(Path(cs_libs.__file__))

import cs_page_text  # noqa: E402 - needs the library path installed above
from cs_page_text import Markup  # noqa: E402 - as above

#: The categories shown() must never let through: they hide, reorder or break text, or
#: (unassigned) may render as anything a later font decides.
_HIDDEN = frozenset({"Cc", "Cf", "Cs", "Co", "Zl", "Zp", "Cn"})
#: The one blank shown() keeps: every other space separator is spelled.
_SPACE = " "
#: The default-ignorable and blank code points the page spells out, written out again so
#: the suite does not read the subject's own set.
_BLANKS = frozenset(
    (
        0x034F,
        0x115F,
        0x1160,
        0x17B4,
        0x17B5,
        *range(0x180B, 0x1810),
        0x2800,
        0x3164,
        *range(0xFE00, 0xFE10),
        0xFFA0,
        *range(0xE0100, 0xE01F0),
    )
)
#: Combining marks, enclosing included: a long run of them overdraws neighboring rows.
_MARKS = frozenset({"Mn", "Me"})
#: The most combining marks shown() lets stand in a row.
_MARK_RUN = 3

#: Any text at all: the default ``st.text()`` excludes surrogates, which a page value can
#: still hold (a report decoded with surrogateescape), so no category is excluded here.
_ANY_TEXT = st.text(st.characters(exclude_categories=()))


class ShownTests(unittest.TestCase):
    """shown(): every hidden or unencodable code point is spelled out."""

    def test_a_lone_surrogate_is_spelled_and_encodes(self) -> None:
        """A lone surrogate becomes text that strict UTF-8 encodes."""
        out = cs_page_text.shown("a\ud800b")
        out.encode("utf-8")  # strict: raises if a surrogate survived
        self.assertNotIn("\ud800", out)

    def test_bidi_override_nul_and_zero_width_are_spelled(self) -> None:
        """A bidi override, NUL, zero-width marks, private use and LS are spelled."""
        for raw in ("\u202e", "\x00", "\u200b", "\ufeff", "\ue000", "\u2028"):
            with self.subTest(code=hex(ord(raw))):
                self.assertNotIn(raw, cs_page_text.shown(f"x{raw}y"))

    def test_a_hidden_character_past_the_bmp_takes_the_long_escape(self) -> None:
        """A supplementary private-use character is spelled with eight hex digits."""
        self.assertEqual(cs_page_text.shown("\U000f0000"), "\\U000f0000")

    def test_a_hidden_character_in_the_bmp_takes_the_short_escape(self) -> None:
        """A zero-width space is spelled with four hex digits."""
        self.assertEqual(cs_page_text.shown("\u200b"), "\\u200b")

    def test_unassigned_code_points_are_spelled(self) -> None:
        """An unassigned code point (Cn) is spelled, in the BMP and past it."""
        self.assertEqual(cs_page_text.shown("a\u0378b"), "a\\u0378b")
        self.assertEqual(cs_page_text.shown("\U0010fffd"), "\\U0010fffd")

    def test_every_space_but_the_ascii_space_is_spelled(self) -> None:
        """NBSP, an ideographic space and the other Zs blanks are spelled; a space is not."""
        for raw in ("\u00a0", "\u2000", "\u202f", "\u3000"):
            with self.subTest(code=hex(ord(raw))):
                self.assertEqual(
                    cs_page_text.shown(f"x{raw} y"), f"x\\u{ord(raw):04x} y"
                )

    def test_the_named_blanks_are_spelled(self) -> None:
        """Every default-ignorable and blank code point listed above is spelled."""
        for code in sorted(_BLANKS):
            with self.subTest(code=hex(code)):
                self.assertNotIn(chr(code), cs_page_text.shown(f"a{chr(code)}b"))

    def test_combining_marks_past_the_third_in_a_row_are_spelled(self) -> None:
        """Three marks in a row stand; the fourth and every later one are spelled."""
        self.assertEqual(cs_page_text.shown("e" + "\u0301" * 3), "e" + "\u0301" * 3)
        self.assertEqual(
            cs_page_text.shown("e" + "\u0301" * 5 + "\u20dd"),
            "e" + "\u0301" * 3 + "\\u0301" * 2 + "\\u20dd",
        )

    def test_a_base_character_starts_a_new_run(self) -> None:
        """Marks on two base characters are counted apart."""
        value = "a" + "\u0301" * 3 + "b" + "\u0301" * 3
        self.assertEqual(cs_page_text.shown(value), value)

    def test_a_spelled_mark_breaks_the_run(self) -> None:
        """A named blank among marks is spelled, and the marks after it start afresh."""
        value = "a\u0301\u034f" + "\u0301" * 3
        self.assertEqual(cs_page_text.shown(value), "a\u0301\\u034f" + "\u0301" * 3)

    def test_ordinary_text_is_unchanged(self) -> None:
        """Accents, CJK and emoji pass through untouched."""
        self.assertEqual(
            cs_page_text.shown("Caf\u00e9 \u6771\u4eac \U0001f642"),
            "Caf\u00e9 \u6771\u4eac \U0001f642",
        )


class ClipTests(unittest.TestCase):
    """clip(): a value past its cap ends in the truncation mark."""

    def test_a_value_at_the_cap_is_kept(self) -> None:
        """A value exactly at the cap comes back whole."""
        self.assertEqual(cs_page_text.clip("a" * 5, 5), "a" * 5)

    def test_a_value_past_the_cap_ends_in_the_mark(self) -> None:
        """A value one past the cap keeps cap - 1 characters and the mark."""
        self.assertEqual(cs_page_text.clip("a" * 6, 5), "aaaa\u2026")

    def test_a_cap_below_one_is_refused(self) -> None:
        """A cap with no room for the mark is a caller error, not a short value."""
        for cap in (0, -1):
            with self.subTest(cap=cap), self.assertRaises(ValueError):
                cs_page_text.clip("abc", cap)

    def test_a_cap_of_one_keeps_only_the_mark(self) -> None:
        """The smallest cap holds just the truncation mark."""
        self.assertEqual(cs_page_text.clip("ab", 1), "\u2026")

    def test_the_caps_are_the_spec_values(self) -> None:
        """The named caps and mark are the ones crashsieve-page.md documents."""
        self.assertEqual(
            (cs_page_text.FIELD_CAP, cs_page_text.FRAME_CAP, cs_page_text.STATUS_CAP),
            (256, 512, 255),
        )
        self.assertEqual(cs_page_text.TRUNCATED, "\u2026")


class TextTests(unittest.TestCase):
    """text(): shown, clipped, escaped and isolated in <bdi>."""

    def test_markup_is_escaped_inside_bdi(self) -> None:
        """Tags, quotes and ampersands are escaped inside one <bdi>."""
        self.assertEqual(
            cs_page_text.text('<b a="1">&'),
            "<bdi>&lt;b a=&quot;1&quot;&gt;&amp;</bdi>",
        )

    def test_the_cap_applies_after_the_display_step(self) -> None:
        """The cap counts the spelled-out escapes, not the raw characters."""
        self.assertEqual(
            cs_page_text.text("\x00" * 10, cap=8), "<bdi>\\x00\\x0\u2026</bdi>"
        )

    def test_only_the_first_cap_plus_one_characters_are_shown(self) -> None:
        """A long value is cut before the display step, so its cost is the cap's."""
        with mock.patch.object(
            cs_page_text, "shown", wraps=cs_page_text.shown
        ) as shown:
            out = cs_page_text.text("a" * 10_000, cap=8)
        self.assertEqual(out, "<bdi>aaaaaaa\u2026</bdi>")
        shown.assert_called_once_with("a" * 9)

    def test_plain_escapes_without_bdi(self) -> None:
        """A constant is escaped but not isolated."""
        self.assertEqual(cs_page_text.plain("a < b"), "a &lt; b")


class ElementTests(unittest.TestCase):
    """element() and join(): markup built only from checked names and Markup."""

    def test_an_element_with_class_and_attributes(self) -> None:
        """A class and an attribute render double-quoted, class first."""
        body = cs_page_text.plain("hi")
        self.assertEqual(
            cs_page_text.element("label", body, cls="tab", attrs={"for": "g-waiting"}),
            '<label class="tab" for="g-waiting">hi</label>',
        )

    def test_an_element_with_neither_class_nor_attributes(self) -> None:
        """A bare element has no attribute text at all."""
        self.assertEqual(cs_page_text.element("p", cs_page_text.plain("x")), "<p>x</p>")

    def test_a_blank_class_renders_no_class_attribute(self) -> None:
        """A class of only spaces names no class, so no empty class="" appears."""
        self.assertEqual(
            cs_page_text.element("p", cs_page_text.plain("x"), cls=" "), "<p>x</p>"
        )

    def test_a_class_of_two_names_checks_each(self) -> None:
        """Two class names are each checked and kept, space-separated."""
        self.assertEqual(
            cs_page_text.element("h2", cs_page_text.plain("x"), cls="h h0"),
            '<h2 class="h h0">x</h2>',
        )
        with self.assertRaises(ValueError):
            cs_page_text.element("h2", cs_page_text.plain("x"), cls="h H0")

    def test_a_bad_tag_is_refused(self) -> None:
        """A tag holding a space is refused."""
        with self.assertRaises(ValueError):
            cs_page_text.element("a b", cs_page_text.plain("x"))

    def test_a_bad_class_is_refused(self) -> None:
        """A class holding a quote is refused."""
        with self.assertRaises(ValueError):
            cs_page_text.element("p", cs_page_text.plain("x"), cls='x"y')

    def test_a_bad_attribute_name_is_refused(self) -> None:
        """An attribute name holding a space is refused."""
        with self.assertRaises(ValueError):
            cs_page_text.element("p", cs_page_text.plain("x"), attrs={"on click": "1"})

    def test_attribute_values_are_escaped(self) -> None:
        """An attribute value cannot close its quote or open a tag."""
        out = cs_page_text.element(
            "a", cs_page_text.plain("x"), attrs={"href": 'https://e.test/"><x'}
        )
        self.assertIn('href="https://e.test/&quot;&gt;&lt;x"', out)

    def test_join(self) -> None:
        """Parts join on the separator."""
        parts = [Markup("<i>a</i>"), Markup("<i>b</i>")]
        self.assertEqual(cs_page_text.join(parts, Markup("\n")), "<i>a</i>\n<i>b</i>")


class ShownPropertyTests(unittest.TestCase):
    """Properties over arbitrary text, surrogates included."""

    @given(_ANY_TEXT)
    def test_fuzz_shown(self, value: str) -> None:
        """shown() always encodes, lets no hidden character through, is a fixed point."""
        out = cs_page_text.shown(value)
        out.encode("utf-8")
        self.assertFalse(any(unicodedata.category(c) in _HIDDEN for c in out))
        self.assertFalse(any(ord(c) in _BLANKS for c in out))
        spaces = {c for c in out if unicodedata.category(c) == "Zs"}
        self.assertLessEqual(spaces, {_SPACE})
        self.assertLessEqual(_longest_mark_run(out), _MARK_RUN)
        self.assertEqual(cs_page_text.shown(out), out)

    @given(_ANY_TEXT, st.integers(min_value=1, max_value=40))
    def test_slicing_before_the_display_step_changes_nothing(
        self, value: str, cap: int
    ) -> None:
        """Cut to cap + 1 raw characters first, the clipped display value is the same."""
        whole = cs_page_text.clip(cs_page_text.shown(value), cap)
        sliced = cs_page_text.clip(cs_page_text.shown(value[: cap + 1]), cap)
        self.assertEqual(sliced, whole)
        inner = cs_page_text.text(value, cap)[len("<bdi>") : -len("</bdi>")]
        self.assertEqual(html.unescape(inner), whole)

    @given(_ANY_TEXT, st.integers(min_value=1, max_value=40))
    def test_shown_clipped_is_the_whole_display_step(
        self, value: str, cap: int
    ) -> None:
        """shown_clipped is clip of shown, and shown_over says whether the clip cut."""
        whole = cs_page_text.shown(value)
        self.assertEqual(
            cs_page_text.shown_clipped(value, cap), cs_page_text.clip(whole, cap)
        )
        self.assertEqual(cs_page_text.shown_over(value, cap), len(whole) > cap)

    @given(_ANY_TEXT)
    def test_text_never_holds_raw_markup(self, value: str) -> None:
        """text() holds no raw markup and unescapes to the clipped display value."""
        inner = cs_page_text.text(value)[len("<bdi>") : -len("</bdi>")]
        self.assertFalse(set(inner) & {"<", ">", '"'})
        expected = cs_page_text.clip(cs_page_text.shown(value), cs_page_text.FIELD_CAP)
        self.assertEqual(html.unescape(inner), expected)


def _longest_mark_run(value: str) -> int:
    """The most combining marks in a row anywhere in *value*."""
    longest = run = 0
    for char in value:
        run = run + 1 if unicodedata.category(char) in _MARKS else 0
        longest = max(longest, run)
    return longest


if __name__ == "__main__":
    unittest.main()

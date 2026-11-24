"""Tests for cs_page_inline: a store value's inline code and bold spans as markup."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

import _cs_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_page_inline  # noqa: E402 - needs the library path installed above

#: The only tags inline() may emit; anything else would be markup from the value.
_OWN_TAGS = re.compile(r"</?(?:bdi|code|strong)>")


class InlineTests(unittest.TestCase):
    def test_a_backtick_span_is_code(self) -> None:
        self.assertEqual(
            cs_page_inline.inline("`zsh`, SIGSEGV in `bin_read`"),
            "<bdi><code>zsh</code>, SIGSEGV in <code>bin_read</code></bdi>",
        )

    def test_a_double_star_span_is_strong(self) -> None:
        self.assertEqual(
            cs_page_inline.inline("**Filed upstream.** Still reproduces"),
            "<bdi><strong>Filed upstream.</strong> Still reproduces</bdi>",
        )

    def test_stars_inside_code_stay_literal(self) -> None:
        self.assertEqual(
            cs_page_inline.inline("`a**b**c` and **d**"),
            "<bdi><code>a**b**c</code> and <strong>d</strong></bdi>",
        )

    def test_an_unpaired_mark_stays_literal(self) -> None:
        self.assertEqual(
            cs_page_inline.inline("one ` tick and ** stars"),
            "<bdi>one ` tick and ** stars</bdi>",
        )

    def test_an_empty_span_renders_nothing_extra(self) -> None:
        self.assertEqual(cs_page_inline.inline("a``b"), "<bdi>ab</bdi>")

    def test_every_part_is_escaped(self) -> None:
        self.assertEqual(
            cs_page_inline.inline("`<script>` & **<b>**"),
            "<bdi><code>&lt;script&gt;</code> &amp; <strong>&lt;b&gt;</strong></bdi>",
        )

    def test_the_value_is_clipped_before_spans_are_found(self) -> None:
        """A clip that cuts a span in half leaves its opening mark literal."""
        out = cs_page_inline.inline("`abcdef`", cap=4)
        self.assertEqual(out, "<bdi>`ab\u2026</bdi>")

    def test_hidden_characters_are_spelled_as_text_spells_them(self) -> None:
        self.assertIn("\\u202e", cs_page_inline.inline("`a\u202eb`"))


class InlinePropertyTests(unittest.TestCase):
    @given(st.text(alphabet=st.sampled_from("`*<>&\"'ab \u202e"), max_size=60))
    def test_fuzz_inline(self, value: str) -> None:
        """No markup but inline()'s own tags, whatever the value, and tags balance."""
        out = cs_page_inline.inline(value)
        rest = _OWN_TAGS.sub("", out)
        self.assertNotIn("<", rest)
        self.assertNotIn(">", rest)
        for tag in ("bdi", "code", "strong"):
            self.assertEqual(out.count(f"<{tag}>"), out.count(f"</{tag}>"))


if __name__ == "__main__":  # pragma: no cover - run through the aggregator
    unittest.main()

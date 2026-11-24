"""Property tests for cs_page_render: a hostile value changes the page's text, never its shape.

The oracle parses each page with the standard library's HTML parser and compares every
start tag, with its attributes, and every end tag against the page rendered from a benign
value. An href value is ignored (it legitimately carries the value), but the tags around it
are not. Every value is invented.
"""

from __future__ import annotations

import html.parser
import unittest
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

import _cs_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import _cs_page_fixtures as fx  # noqa: E402 - needs the library path installed above
import cs_page_cap  # noqa: E402 - as above
import cs_page_render  # noqa: E402 - as above
import cs_page_text  # noqa: E402 - as above

_Attrs = tuple[tuple[str, "str | None"], ...]
_Shape = list[tuple[str, _Attrs]]

#: Hostile values, written with chr() so the source stays ASCII: markup that would close a
#: bdi or open a tag, an attribute breakout, a lone surrogate, a bidi override, NUL, a
#: comment opener, a CDATA closer and a pre-escaped entity.
_SEEDS = [
    "</bdi><script>x</script>",
    '"><img src=x>',
    chr(0xD800),
    chr(0x202E),
    chr(0),
    "<!--",
    "]]>",
    "&amp;",
    "x" * 2000,
]
#: Any text at all, surrogates included, or one of the seeds.
_HOSTILE = st.text(
    st.characters(exclude_categories=()), max_size=600
) | st.sampled_from(_SEEDS)


class _ShapeParser(html.parser.HTMLParser):
    """Every start tag with its attributes, every end tag: the page's structure."""

    def __init__(self) -> None:
        """Start with an empty shape; character references are decoded as text."""
        super().__init__(convert_charrefs=True)
        self.shape: _Shape = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Record the tag and its attributes, an href's value blanked."""
        self.shape.append(
            (tag, tuple((k, None if k == "href" else v) for k, v in attrs))
        )

    def handle_endtag(self, tag: str) -> None:
        """Record the end tag."""
        self.shape.append(("/" + tag, ()))


def _shape(page: str) -> _Shape:
    """The structure of *page*."""
    parser = _ShapeParser()
    parser.feed(page)
    parser.close()
    return parser.shape


def _render(value: str, *, http: bool = False) -> str:
    """The page with *value* in every untrusted field and every health line."""
    return cs_page_cap.render_page(
        fx.model_with(value, http=http), fx.health_with(value)
    )


def _benign(value: str) -> str:
    """A harmless value as long as *value* is once shown.

    Length alone may change the shape, and lawfully: an empty signal drops its part, and a
    store link whose shown form passes the field cap is text, not an anchor. So the benign
    page compared against holds a value of the same shown length.
    """
    return "b" * len(cs_page_text.shown(value))


class StructureTests(unittest.TestCase):
    """Hostile values never change the page's structure."""

    @given(_HOSTILE)
    def test_hostile_values_change_text_only(self, value: str) -> None:
        """A file: link shown as text: the structure matches the benign page's."""
        hostile = _render(value)
        hostile.encode("utf-8")  # strict: a surrogate surviving to the page raises
        self.assertEqual(_shape(hostile), _shape(_render(_benign(value))))

    @given(_HOSTILE)
    def test_hostile_values_in_an_http_link_change_text_only(self, value: str) -> None:
        """An http link with the value appended stays one anchor, its href escaped."""
        hostile = _render(value, http=True)
        hostile.encode("utf-8")
        self.assertEqual(_shape(hostile), _shape(_render(_benign(value), http=True)))

    # The oracle's own sanity: a tag smuggled past the escaper would show here.
    def test_the_oracle_sees_an_injected_tag(self) -> None:
        """Two pages differing by one raw tag have different shapes."""
        self.assertNotEqual(_shape("<p>x</p>"), _shape("<p><b>x</b></p>"))

    @given(_HOSTILE)
    def test_fuzz_render_page(self, value: str) -> None:
        """Any value renders a strictly encodable page that keeps its fixed opening."""
        page = _render(value)
        page.encode("utf-8")
        self.assertTrue(page.startswith(cs_page_render.PAGE_OPENING))
        self.assertEqual(page.count("<script"), 0)


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest discovery
    unittest.main()

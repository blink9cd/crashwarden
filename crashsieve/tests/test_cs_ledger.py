"""Tests for cs_ledger: the generated block between the ledger's markers."""

from __future__ import annotations

import re
import unittest

from hypothesis import given
from hypothesis import strategies as st

import _cs_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import cs_ledger
from cs_ledger import BEGIN, END, LedgerError
from cs_store import VERDICTS, Entry, Store

A = Entry(
    "a",
    "`x`, SIGSEGV",
    "fixed-upstream",
    "2021-03-04",
    "Fixed | upstream",
    "https://example.invalid/1",
    (),
)
B = Entry("b", "`y`", "ours", "2021-03-05", "A deliberate stub", "", ())
LEDGER = f"# Ledger\n\nIntro prose.\n\n{BEGIN}\nold\n{END}\n\nOutro prose.\n"
# A table line's unescaped pipes: one before each of the three cells and one after the last.
ROW_PIPES = 4
# Each table carries a header row and a separator row above its entries.
TABLE_HEAD_ROWS = 2
# A pipe and the run of backslashes before it; finditer takes each run whole, because a
# match resumes just past the previous pipe and a run's leftmost backslash is tried first.
_PIPE_AFTER_BACKSLASHES = re.compile(r"(\\*)\|")


def _unescaped_pipes(line: str) -> int:
    """Count the pipes in `line` that are column separators, not escaped cell content.

    GFM reads a pipe as a separator when an even run of backslashes (none included) precedes
    it: each pair is one escaped backslash, and only an odd one left over escapes the pipe.
    """
    return sum(
        len(match.group(1)) % 2 == 0 for match in _PIPE_AFTER_BACKSLASHES.finditer(line)
    )


def _row_of(entry: Entry) -> str:
    """Return the one table row `entry` renders to."""
    block = cs_ledger.render_block(Store((entry,)))
    return [line for line in block.splitlines() if line.startswith("| ")][-1]


def _with_link(link: str) -> Entry:
    """Return an entry with `link`, everything else plain."""
    return Entry("c", "label", "ours", "2021-03-06", "summary", link, ())


class BlockTest(unittest.TestCase):
    def test_entries_are_grouped_by_verdict_in_verdict_order_with_pipes_escaped(
        self,
    ) -> None:
        block = cs_ledger.render_block(Store((B, A)))
        # By design, the ledger's own order puts fixed-upstream before ours.
        self.assertLess(
            block.index(cs_ledger.HEADINGS["fixed-upstream"]),
            block.index(cs_ledger.HEADINGS["ours"]),
        )
        self.assertIn("Fixed \\| upstream", block)
        self.assertIn("[reference](https://example.invalid/1)", block)
        self.assertNotIn(cs_ledger.HEADINGS["candidate"], block)

    def test_a_row_without_a_link_has_no_link(self) -> None:
        block = cs_ledger.render_block(Store((B,)))
        self.assertIn("| `y` | 2021-03-05 | A deliberate stub |", block)
        self.assertNotIn("](", block)

    def test_entries_within_a_verdict_keep_store_order(self) -> None:
        first = Entry("c", "first", "ours", "2021-03-06", "s", "", ())
        block = cs_ledger.render_block(Store((first, B)))
        self.assertLess(block.index("| first |"), block.index("| `y` |"))

    def test_a_line_break_in_a_cell_cannot_break_the_table(self) -> None:
        entry = Entry("c", "two\nlines", "ours", "2021-03-06", "a\r\nb", "", ())
        block = cs_ledger.render_block(Store((entry,)))
        self.assertIn("| two lines | 2021-03-06 | a b |", block)

    def test_a_pipe_after_backslashes_stays_escaped(self) -> None:
        # The source `\|` must not render as `\\|`: an escaped backslash, then a separator.
        entry = Entry("c", r"`a\|b`", "ours", "2021-03-06", r"x\\|y", "", ())
        row = _row_of(entry)
        self.assertEqual(row, r"| `a\\\|b` | 2021-03-06 | x\\\\\|y |")
        self.assertEqual(_unescaped_pipes(row), ROW_PIPES)

    def test_a_plain_web_address_is_a_link(self) -> None:
        link = "https://example.invalid/a?b=1&c=2#d"
        self.assertIn(f"summary ([reference]({link})) |", _row_of(_with_link(link)))

    def test_a_plain_relative_path_is_a_link(self) -> None:
        for link in ("open.md", "../x/y.md#a", "sub/dir/", "a_b-c~d.md"):
            with self.subTest(link=link):
                row = _row_of(_with_link(link))
                self.assertIn(f"summary ([reference]({link})) |", row)

    def test_a_link_that_is_not_a_plain_web_address_is_inert_text(self) -> None:
        cases = {
            "javascript:x": r"javascript\:x",
            "a)b": r"a\)b",
            "/abs/x.md": r"\/abs\/x\.md",
            "//host/x": r"\/\/host\/x",
            "a b.md": r"a b\.md",
            "x.md#a#b": r"x\.md\#a\#b",
            "https://example.invalid/a b": r"https\:\/\/example\.invalid\/a b",
            "https://example.invalid/a)b": r"https\:\/\/example\.invalid\/a\)b",
            "x) [y](z": r"x\) \[y\]\(z",
            "<a>\nb\\|": r"\<a\> b\\\|",
        }
        for link, text in cases.items():
            row = _row_of(_with_link(link))
            with self.subTest(link=link):
                self.assertIn(f"summary (reference: {text}) |", row)
                self.assertNotIn("](", row)
                self.assertEqual(_unescaped_pipes(row), ROW_PIPES)

    def test_every_verdict_has_a_heading_and_a_place_in_the_order(self) -> None:
        self.assertEqual(set(cs_ledger.HEADINGS), set(VERDICTS))
        self.assertEqual(sorted(cs_ledger._ORDER), sorted(VERDICTS))

    def test_an_empty_store_says_so(self) -> None:
        self.assertIn("No signatures", cs_ledger.render_block(Store(())))

    def test_the_block_is_padded_by_blank_lines_for_markdownlint(self) -> None:
        for store in (Store(()), Store((A, B))):
            out = cs_ledger.replace_block(LEDGER, cs_ledger.render_block(store))
            with self.subTest(entries=len(store.entries)):
                self.assertIn(f"{BEGIN}\n\n", out)
                self.assertIn(f"\n\n{END}\n", out)
                self.assertNotIn("\n\n\n", out)

    def test_replace_block_keeps_everything_outside_the_markers(self) -> None:
        text = f"intro\n{BEGIN}\nold\n{END}\noutro\n"
        out = cs_ledger.replace_block(text, "new\n")
        self.assertEqual(out, f"intro\n{BEGIN}\nnew\n{END}\noutro\n")

    def test_replacing_twice_gives_the_same_text(self) -> None:
        block = cs_ledger.render_block(Store((A, B)))
        once = cs_ledger.replace_block(LEDGER, block)
        self.assertEqual(cs_ledger.replace_block(once, block), once)

    def test_a_block_without_a_final_newline_gets_one(self) -> None:
        text = f"{BEGIN}\nold\n{END}\n"
        self.assertEqual(cs_ledger.replace_block(text, "new"), f"{BEGIN}\nnew\n{END}\n")

    def test_a_crlf_ledger_keeps_crlf_inside_the_block(self) -> None:
        text = f"intro\r\n{BEGIN}\r\nold\r\n{END}\r\noutro\r\n"
        out = cs_ledger.replace_block(text, "a\n\nb\n")
        self.assertEqual(out, f"intro\r\n{BEGIN}\r\na\r\n\r\nb\r\n{END}\r\noutro\r\n")

    def test_a_block_holding_a_marker_line_is_refused(self) -> None:
        for block in (f"x\n{BEGIN}\n", f"{END}\n", f"x\n{END}"):
            with self.subTest(block=block), self.assertRaises(LedgerError):
                cs_ledger.replace_block(LEDGER, block)

    def test_missing_repeated_or_reversed_markers_are_refused(self) -> None:
        for text in (
            "no markers",
            f"{BEGIN}\n",
            f"{END}\n{BEGIN}\n",
            f"{BEGIN}\n{BEGIN}\n{END}\n",
            f"{BEGIN}\n{END}\n{END}\n",
        ):
            with self.subTest(text=text), self.assertRaises(LedgerError):
                cs_ledger.replace_block(text, "x\n")


# Arbitrary text, and text dense in the characters that interact: backslash runs before
# pipes, code spans, line breaks, and the link syntax a destination could inject.
_TEXT = st.text(min_size=1, max_size=40) | st.text("ab|\\` \n", min_size=1, max_size=40)
_LINK = st.text(max_size=20) | st.text("ab|\\<>()[] \n:/", max_size=20)
_ENTRY = st.builds(
    Entry,
    slug=st.just("s"),
    label=_TEXT,
    verdict=st.sampled_from(VERDICTS),
    first_seen=st.just("2021-03-04"),
    summary=_TEXT,
    link=_LINK,
    signatures=st.just(()),
)


class BlockPropertyTest(unittest.TestCase):
    @given(st.lists(_ENTRY, max_size=6))
    def test_fuzz_render_block(self, entries: list[Entry]) -> None:
        """Any store renders to whole table rows, and replacing its block is idempotent."""
        block = cs_ledger.render_block(Store(tuple(entries)))
        rows = [line for line in block.splitlines() if line.startswith("| ")]
        tables = len({entry.verdict for entry in entries})
        self.assertEqual(len(rows), len(entries) + TABLE_HEAD_ROWS * tables)
        for row in rows:
            self.assertEqual(_unescaped_pipes(row), ROW_PIPES, row)
        once = cs_ledger.replace_block(LEDGER, block)
        self.assertEqual(cs_ledger.replace_block(once, block), once)


if __name__ == "__main__":
    unittest.main()

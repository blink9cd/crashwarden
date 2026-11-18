"""Tests for cs_store: the known-signature store."""

from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from hypothesis import assume, given
from hypothesis import strategies as st

import _cs_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import cs_store
from cs_store import Entry, Store, StoreError

ENTRY = Entry(
    "sample-overflow",
    "`samplecrash`, SIGSEGV in `sample_free`",
    "fixed-upstream",
    "2021-03-04",
    "One overflow, | pipes kept",
    "",
    ("aaaaaaaaaaaa",),
)
# Split so the PII scan does not flag the test itself.
HOME_PATH_PREFIXES = ("/" + "Users/", "/" + "home/")
# Text that holds a lone surrogate about two times in three, so the property exercises it.
_TEXT = st.one_of(
    st.text(max_size=40),
    st.tuples(
        st.text(max_size=20), st.characters(categories=["Cs"]), st.text(max_size=20)
    ).map("".join),
)


def _has_surrogate(text: str) -> bool:
    return any(0xD800 <= ord(char) <= 0xDFFF for char in text)


class StoreTest(unittest.TestCase):
    def test_render_then_parse_round_trips(self) -> None:
        store = Store((ENTRY, Entry("other", "x", "ours", "2021-03-05", "y", "z", ())))
        self.assertEqual(cs_store.parse_store(cs_store.render_store(store)), store)

    def test_an_empty_file_is_an_empty_store(self) -> None:
        self.assertEqual(cs_store.parse_store(""), Store(()))

    def test_lookup_finds_the_entry_covering_a_signature(self) -> None:
        store = Store((ENTRY,))
        self.assertIs(store.lookup("aaaaaaaaaaaa"), ENTRY)
        self.assertIsNone(store.lookup("bbbbbbbbbbbb"))

    def test_each_invalid_store_raises(self) -> None:
        good = cs_store.render_store(Store((ENTRY,)))
        for text in (
            "entry = ",
            "entry = 1",
            "entry = [1]",  # an entry that is not a table
            "[[entry]]\nslug = 'x'",  # missing keys
            good.replace("[[entry]]", "[[entry]]\nextra = 1"),  # an unknown entry key
            good.replace('"fixed-upstream"', '"maybe"'),
            good.replace('"2021-03-04"', '"March"'),
            good.replace('["aaaaaaaaaaaa"]', '["not-hex"]'),
            good + good,  # a duplicate slug
            good.replace('"sample-overflow"', '"Bad Slug"'),
            good.replace("pipes kept", HOME_PATH_PREFIXES[0] + "someone/x"),
            "other = 1",
            "entry = " + "[" * 5000 + "]" * 5000,  # nests past the recursion limit
        ):
            with self.subTest(text=text[:40]), self.assertRaises(StoreError):
                cs_store.parse_store(text)

    def test_one_signature_in_two_entries_is_refused(self) -> None:
        twice = Store(
            (ENTRY, Entry("b", "x", "ours", "2021-03-05", "y", "", ENTRY.signatures))
        )
        with self.assertRaises(StoreError):
            cs_store.parse_store(cs_store.render_store(twice))

    def test_render_escapes_what_toml_basic_strings_forbid(self) -> None:
        # U+007F and a non-BMP character are the two json.dumps gets wrong for TOML.
        odd = 'q"b\\s\b\t\n\f\r\x00\x1f\x7f\U0001f600 é'
        store = Store((Entry("odd", odd, "ours", "2021-03-05", odd, odd, ()),))
        rendered = cs_store.render_store(store)
        self.assertIn("\\u007F", rendered)
        self.assertIn("\\U0001F600", rendered)
        self.assertEqual(cs_store.parse_store(rendered), store)

    @given(st.text(max_size=300))
    def test_fuzz_parse_store(self, text: str) -> None:
        try:
            cs_store.parse_store(text)
        except StoreError:
            pass

    def test_a_lone_surrogate_is_refused(self) -> None:
        # TOML cannot hold one, and encoding the rendered store would crash on it.
        store = Store((Entry("odd", "a\ud800b", "ours", "2021-03-05", "y", "", ()),))
        with self.assertRaisesRegex(StoreError, "surrogate"):
            cs_store.parse_store(cs_store.render_store(store))

    @given(
        st.lists(
            st.tuples(_TEXT, _TEXT, _TEXT, st.sampled_from(cs_store.VERDICTS)),
            max_size=4,
        )
    )
    def test_any_rendered_store_parses_back_to_an_equal_store(
        self, rows: list[tuple[str, str, str, str]]
    ) -> None:
        # Label and summary must be non-empty; link may be empty.
        texts = [text for row in rows for text in row[:3]]
        assume(all(row[0] and row[1] for row in rows))
        assume(not any(cs_store._HOME_PATH.search(t) for t in texts))
        store = Store(
            tuple(
                Entry(
                    f"entry-{i}",
                    label,
                    verdict,
                    "2021-03-04",
                    summary,
                    link,
                    (f"{i:012x}",),
                )
                for i, (label, summary, link, verdict) in enumerate(rows)
            )
        )
        rendered = cs_store.render_store(store)
        if any(_has_surrogate(t) for t in texts):
            with self.assertRaises(StoreError):
                cs_store.parse_store(rendered)
        else:
            self.assertEqual(cs_store.parse_store(rendered), store)


class HomePathTest(unittest.TestCase):
    """Each home-folder path form is refused; a URL that merely contains one is not."""

    def _summary(self, summary: str) -> Store:
        entry = Entry("e", "x", "ours", "2021-03-05", summary, "", ())
        return cs_store.parse_store(cs_store.render_store(Store((entry,))))

    def test_each_home_path_form_is_refused(self) -> None:
        # Each literal is split so the PII scan does not flag the test itself.
        for path in (
            "/" + "Users/someone/x",
            "/" + "users/someone",
            "/" + "USERS/someone",
            "/" + "home/someone/x",
            "C:" + "\\Users\\someone\\x",
            "c:" + "/users/someone",
            "\\" + "Users\\someone",
            "/" + "root/x",
            "/" + "var/root/x",
            "/" + "Var/Root/x",
        ):
            for text in (
                path,
                f"see {path}",
                f'"{path}"',
                f"p={path}",
                f"({path})",
                f"`{path}`",
            ):
                with self.subTest(text=text), self.assertRaises(StoreError):
                    self._summary(text)

    def test_a_path_after_list_or_markup_punctuation_is_refused(self) -> None:
        path = "/" + "Users/someone/x"
        for opener in (",", ";", "[", "<", "{"):
            with self.subTest(opener=opener), self.assertRaises(StoreError):
                self._summary(f"a{opener}{path}")
        # Any character but a letter, digit, `.`, `~` or `-` starts a path: markup, a
        # pipe, an underscore, a scheme's colon, or a file URL's third slash.
        users, home = "/" + "Users/bob", "/" + "home/"
        for text in (
            f"**{users}/x**",
            f"_{users}_",
            f"see|{users}",
            f"x>{users}",
            f"!{users[:-3]}x",
            f"path:{users}",
            f"file://{users}",
            "C:" + "\\Users\\bob",
            f"{home}al",
            f"?u={home}x",
        ):
            with self.subTest(text=text), self.assertRaises(StoreError):
                self._summary(text)

    def test_a_url_path_or_a_lookalike_word_is_kept(self) -> None:
        for text in (
            "https://example.com/" + "home/someone",
            "https://example.com/" + "Users/someone",
            "https://example.com/" + "root/x",
            "the " + "home/someone folder",
            "/" + "rooted/x",
            "/" + "homes/x",
            "https://github.com/" + "users/x",
            "https://example.com/x/" + "home/y",
            "open.md",
            "../README.md",
        ):
            with self.subTest(text=text):
                self.assertEqual(self._summary(text).entries[0].summary, text)

    def test_a_link_holding_a_url_with_a_home_segment_is_kept(self) -> None:
        link = "https://example.com/" + "home/someone"
        entry = Entry("e", "x", "ours", "2021-03-05", "y", link, ())
        store = Store((entry,))
        self.assertEqual(cs_store.parse_store(cs_store.render_store(store)), store)


class RecordTest(unittest.TestCase):
    def test_record_adds_a_signature_to_an_existing_entry(self) -> None:
        store = cs_store.record(
            Store((ENTRY,)), signature="bbbbbbbbbbbb", slug="sample-overflow"
        )
        self.assertEqual(store.entries[0].signatures, ("aaaaaaaaaaaa", "bbbbbbbbbbbb"))

    def test_record_creates_a_new_entry_when_given_one(self) -> None:
        new = Entry("new-one", "x", "candidate", "2021-03-06", "y", "", ())
        store = cs_store.record(
            Store((ENTRY,)), signature="cccccccccccc", slug="new-one", new=new
        )
        self.assertEqual(store.entries[1].signatures, ("cccccccccccc",))

    def test_record_refuses_an_unknown_slug_and_a_signature_known_elsewhere(
        self,
    ) -> None:
        with self.assertRaises(StoreError):
            cs_store.record(Store((ENTRY,)), signature="cccccccccccc", slug="nope")
        other = Entry("other", "x", "ours", "2021-03-05", "y", "", ())
        with self.assertRaises(StoreError):
            cs_store.record(
                Store((ENTRY, other)), signature="aaaaaaaaaaaa", slug="other"
            )

    def test_record_refuses_a_new_entry_whose_slug_exists(self) -> None:
        with self.assertRaisesRegex(StoreError, "already exists"):
            cs_store.record(
                Store((ENTRY,)),
                signature="cccccccccccc",
                slug=ENTRY.slug,
                new=ENTRY,
            )

    def test_recording_a_signature_already_in_that_entry_changes_nothing(
        self,
    ) -> None:
        store = Store((ENTRY,))
        self.assertEqual(
            cs_store.record(store, signature="aaaaaaaaaaaa", slug="sample-overflow"),
            store,
        )


class RecordValidatesTest(unittest.TestCase):
    """record refuses any result the store file could not hold."""

    def test_record_refuses_a_new_entry_named_other_than_slug(self) -> None:
        new = Entry("new-one", "x", "candidate", "2021-03-06", "y", "", ())
        with self.assertRaisesRegex(StoreError, "new-one"):
            cs_store.record(Store(()), signature="cccccccccccc", slug="other", new=new)

    def test_record_refuses_an_invalid_new_entry(self) -> None:
        good = Entry("new-one", "x", "candidate", "2021-03-06", "y", "", ())
        for new in (
            replace(good, slug="Bad Slug"),
            replace(good, verdict="maybe"),
            replace(good, first_seen="March"),
            replace(good, summary="/" + "Users/someone/x"),
            replace(good, label=""),
            replace(good, signatures=("not-hex",)),
        ):
            with self.subTest(new=new), self.assertRaises(StoreError):
                cs_store.record(
                    Store(()), signature="cccccccccccc", slug=new.slug, new=new
                )

    def test_record_refuses_a_signature_that_is_not_hex(self) -> None:
        for signature in ("not-hex", "AAAAAAAAAAAA", "aaaa"):
            with self.subTest(signature=signature), self.assertRaises(StoreError):
                cs_store.record(Store((ENTRY,)), signature=signature, slug=ENTRY.slug)


class LoadStoreTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)

    def test_load_store_reads_a_file_and_a_missing_one_is_empty(self) -> None:
        self.assertEqual(cs_store.load_store(self.folder / "none.toml"), Store(()))
        (self.folder / "s.toml").write_text(
            cs_store.render_store(Store((ENTRY,))), encoding="utf-8", newline="\n"
        )
        self.assertEqual(cs_store.load_store(self.folder / "s.toml"), Store((ENTRY,)))

    def test_an_unreadable_store_raises(self) -> None:
        # A folder at the path raises an OSError that is not FileNotFoundError.
        (self.folder / "dir.toml").mkdir()
        with self.assertRaisesRegex(StoreError, "cannot read"):
            cs_store.load_store(self.folder / "dir.toml")

    def test_a_store_that_is_not_utf8_raises(self) -> None:
        (self.folder / "bad.toml").write_bytes(b'x = "\xff"\n')
        with self.assertRaisesRegex(StoreError, "cannot read"):
            cs_store.load_store(self.folder / "bad.toml")


if __name__ == "__main__":
    unittest.main()

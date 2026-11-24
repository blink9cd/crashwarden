"""Tests for cs_sidecar: a sanitizer report's optional JSON sidecar, read strictly.

The rules are `sanitizer-reports.md`, "The sidecar" and "Refusals". Every sidecar here is
invented.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

import _cs_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import cs_libs

# cs_sidecar reads through the shared atomic_write library, which only cs_libs' bounded
# search puts on sys.path; installing it here lets this suite import alone.
cs_libs.install(Path(cs_libs.__file__))

import atomic_write  # noqa: E402 - needs the library path installed above
import cs_sidecar  # noqa: E402 - as above
from _cs_sanitizer_fixtures import sidecar_json  # noqa: E402 - as above
from cs_sidecar import Sidecar  # noqa: E402 - as above


def _parse(text: str) -> Sidecar | str:
    """The parse of `text`'s UTF-8 bytes."""
    return cs_sidecar.parse_sidecar(text.encode("utf-8"))


class ParseTest(unittest.TestCase):
    """parse_sidecar: what it accepts and gives."""

    def test_every_known_key_is_read_and_an_unknown_one_ignored(self) -> None:
        data = sidecar_json(
            producer="p",
            program="prog",
            target="t",
            build="b",
            time="2021-03-04T05:06:07Z",
            link="~/r",
            extra={"nested": [1.5, None, True]},
        )
        self.assertEqual(
            cs_sidecar.parse_sidecar(data),
            Sidecar("p", "prog", "t", "b", "2021-03-04T05:06:07Z", "~/r"),
        )

    def test_absent_keys_are_empty_and_program_and_time_none(self) -> None:
        self.assertEqual(_parse('{"schema": 1}'), Sidecar())
        self.assertEqual(Sidecar().program, None)
        self.assertEqual(_parse('{"schema": 1, "program": ""}'), Sidecar(program=""))

    def test_whitespace_around_the_document_is_json(self) -> None:
        self.assertEqual(_parse(' \r\n\t{"schema" : 1 }\n'), Sidecar())

    def test_a_huge_number_under_an_unknown_key_is_ignored(self) -> None:
        self.assertEqual(_parse('{"schema": 1, "n": ' + "9" * 5000 + "}"), Sidecar())
        self.assertEqual(_parse('{"schema": 1, "n": 1e999}'), Sidecar())

    def test_a_valid_surrogate_pair_is_one_character(self) -> None:
        parsed = _parse('{"schema": 1, "producer": "\\ud835\\udd38"}')
        self.assertEqual(parsed, Sidecar(producer="\U0001d538"))

    def test_strings_are_counted_in_code_points(self) -> None:
        self.assertEqual(
            _parse('{"schema": 1, "link": "' + "\U0001d538" * 1024 + '"}'),
            Sidecar(link="\U0001d538" * 1024),
        )
        self.assertEqual(
            _parse('{"schema": 1, "link": "' + "a" * 1025 + '"}'),
            "sidecar: link over 1024 characters",
        )

    # Property: any bytes give a Sidecar or a reason starting "sidecar: ", never raise.
    @given(
        st.binary(max_size=200)
        | st.builds(
            lambda key, value: sidecar_json(**{key: value}),
            st.sampled_from(["producer", "program", "time", "x", "schema"]),
            st.recursive(
                st.none() | st.booleans() | st.integers() | st.text(max_size=8),
                lambda inner: (
                    st.lists(inner, max_size=3)
                    | st.dictionaries(st.text(max_size=4), inner, max_size=3)
                ),
                max_leaves=6,
            ),
        )
    )
    def test_fuzz_parse_sidecar(self, data: bytes) -> None:
        result = cs_sidecar.parse_sidecar(data)
        if isinstance(result, str):
            self.assertTrue(result.startswith("sidecar: "))
        else:
            self.assertIsInstance(result, Sidecar)


class RefusalTest(unittest.TestCase):
    """Each sidecar refusal, and the first failing check giving the reason."""

    def assert_refused(self, text: str | bytes, reason: str) -> None:
        """`text` is refused with `reason`."""
        data = text.encode("utf-8") if isinstance(text, str) else text
        self.assertEqual(cs_sidecar.parse_sidecar(data), reason)

    def test_not_utf8(self) -> None:
        self.assert_refused(b'{"schema": 1, "x": "\xff"}', "sidecar: not UTF-8")
        self.assert_refused(b'{"x": "\xed\xa0\x80"', "sidecar: not UTF-8")

    def test_bad_json(self) -> None:
        for text in (
            '{"schema": 1,}',
            "\ufeff" + '{"schema": 1}',
            '{"schema": 1, "x": NaN}',
            '{"schema": 1, "x": -Infinity}',
            '{"schema": 1, "x": Infinity}',
            '{"schema": 1, "x": "\\ud800"}',
            '{"schema": 1, "x": "\\udc00\\ud800"}',
            '{"schema": 1, "\\udfff": 1}',
            '{"schema": 1, "x": ["\\ud800x"]}',
            '{"schema": 1, "x": "\x01"}',
            '{"schema": 1} {}',
            "",
            "[" * 100_000,
        ):
            with self.subTest(text=text[:40]):
                self.assert_refused(text, "sidecar: bad JSON")

    def test_nesting_of_64_levels_is_read(self) -> None:
        # The top object is level 1, so 63 more levels under an unknown key make 64.
        text = '{"schema": 1, "x": ' + "[" * 63 + "]" * 63 + "}"
        self.assertEqual(_parse(text), Sidecar())
        mixed = '{"schema": 1, "x": ' + '{"k": ' * 63 + "1" + "}" * 63 + "}"
        self.assertEqual(_parse(mixed), Sidecar())

    def test_nesting_of_65_levels_is_bad_json(self) -> None:
        self.assert_refused(
            '{"schema": 1, "x": ' + "[" * 64 + "]" * 64 + "}", "sidecar: bad JSON"
        )
        self.assert_refused(
            '{"schema": 1, "x": ' + '{"k": ' * 64 + "1" + "}" * 64 + "}",
            "sidecar: bad JSON",
        )
        # A top-level array is nesting too, refused before it is found not an object.
        self.assert_refused("[" * 65 + "]" * 65, "sidecar: bad JSON")

    def test_brackets_inside_strings_do_not_nest(self) -> None:
        brackets = "[{" * 100
        for value in (
            '"' + brackets + '"',
            '"\\\\", "y": "' + brackets + '"',
            '"\\\\\\"' + brackets + '"',
        ):
            with self.subTest(value=value[:12]):
                self.assertEqual(_parse('{"schema": 1, "x": ' + value + "}"), Sidecar())

    def test_a_string_ending_in_an_escaped_backslash_closes(self) -> None:
        # `"\\"` is a whole string, so the brackets after it count.
        head = '{"schema": 1, "x": "\\\\", "y": '
        self.assertEqual(_parse(head + "[" * 63 + "]" * 63 + "}"), Sidecar())
        self.assert_refused(head + "[" * 64 + "]" * 64 + "}", "sidecar: bad JSON")

    def test_a_million_levels_are_refused_before_the_json_reader(self) -> None:
        # The depth scan refuses it, so the reader never sees the depth.
        depth = 1_000_000
        with mock.patch.object(
            cs_sidecar.json, "loads", side_effect=AssertionError("reader reached")
        ):
            self.assert_refused("[" * depth + "]" * depth, "sidecar: bad JSON")

    def test_a_lone_surrogate_at_the_deepest_level_is_bad_json(self) -> None:
        text = '{"schema": 1, "x": ' + "[" * 63 + '"\\\\ud800"' + "]" * 63 + "}"
        self.assertEqual(_parse(text), Sidecar())
        lone = '{"schema": 1, "x": ' + "[" * 63 + '"\\ud800"' + "]" * 63 + "}"
        self.assert_refused(lone, "sidecar: bad JSON")

    def test_bad_json_comes_before_a_duplicate_key(self) -> None:
        self.assert_refused('{"schema": 1, "a": 1, "a": 2, }', "sidecar: bad JSON")
        self.assert_refused('{"a": 1, "a": "\\ud800"}', "sidecar: bad JSON")

    def test_a_key_repeated_in_any_object_after_unescaping(self) -> None:
        for text in (
            '{"schema": 1, "program": "a", "pro\\u0067ram": "b"}',
            '{"schema": 1, "x": {"k": 1, "k": 1}}',
            '{"schema": 1, "x": [{"k": 1, "k": 1}]}',
            '[{"k": 1, "k": 1}]',
        ):
            with self.subTest(text=text):
                self.assert_refused(text, "sidecar: duplicate key")

    def test_not_an_object(self) -> None:
        for text in ("[]", "1", '"x"', "null"):
            with self.subTest(text=text):
                self.assert_refused(text, "sidecar: not an object")

    def test_no_schema_comes_before_the_keys(self) -> None:
        self.assert_refused('{"producer": 1}', "sidecar: no schema")

    def test_only_the_token_1_is_a_supported_schema(self) -> None:
        for token in ("1.0", "1e0", "1E0", '"1"', "true", "2", "-1", "10", "1.00"):
            with self.subTest(token=token):
                self.assert_refused(
                    '{"schema": ' + token + ', "producer": 1}',
                    "sidecar: unsupported schema",
                )

    def test_keys_are_checked_in_table_order_type_then_length(self) -> None:
        long = "x" * 1025
        cases = (
            ({"producer": 1, "program": 2}, "sidecar: producer is not a string"),
            (
                {"producer": long, "program": 1},
                "sidecar: producer over 1024 characters",
            ),
            ({"link": 1, "target": long}, "sidecar: target over 1024 characters"),
            ({"time": "bad", "link": 1}, "sidecar: link is not a string"),
            ({"build": None}, "sidecar: build is not a string"),
            ({"time": ["x"]}, "sidecar: time is not a string"),
            ({"time": "bad"}, "sidecar: time is not ISO 8601 with a zone"),
        )
        for fields, reason in cases:
            with self.subTest(fields=fields):
                self.assert_refused(sidecar_json(**fields), reason)


class TimeTest(unittest.TestCase):
    """is_iso_time and capture_text: the time's form and calendar, and the row's text."""

    def test_valid_times(self) -> None:
        for value in (
            "2021-03-04T05:06:07Z",
            "2024-02-29T00:00:00.123456789+05:30",
            "2000-02-29T23:59:59-23:59",
            "0000-02-29T00:00:00+00:00",
            "2021-12-31T23:59:59.0Z",
        ):
            with self.subTest(value=value):
                self.assertTrue(cs_sidecar.is_iso_time(value))

    def test_invalid_times(self) -> None:
        for value in (
            "1900-02-29T00:00:00Z",
            "2021-02-29T00:00:00Z",
            "2021-04-31T00:00:00Z",
            "2021-00-01T00:00:00Z",
            "2021-13-01T00:00:00Z",
            "2021-01-00T00:00:00Z",
            "2021-01-01T24:00:00Z",
            "2021-01-01T00:60:00Z",
            "2021-01-01T00:00:60Z",
            "2021-01-01T00:00:00+24:00",
            "2021-01-01T00:00:00+00:60",
            "2021-01-01t00:00:00Z",
            "2021-01-01T00:00:00z",
            "2021-01-01T00:00:00",
            "2021-01-01T00:00:00.Z",
            "2021-01-01T00:00:00Z\n",
            "2021-01-01 00:00:00Z",
            "\uff12021-01-01T00:00:00Z",
            "2021-01-01T00:00:00+0000",
        ):
            with self.subTest(value=value):
                self.assertFalse(cs_sidecar.is_iso_time(value))

    def test_capture_text_of_a_malformed_time_is_empty(self) -> None:
        self.assertEqual(cs_sidecar.capture_text("2021-03-04"), "")

    def test_capture_text_is_the_ips_capture_format(self) -> None:
        self.assertEqual(
            cs_sidecar.capture_text("2021-03-04T05:06:07Z"),
            "2021-03-04 05:06:07.000000 +0000",
        )
        self.assertEqual(
            cs_sidecar.capture_text("2024-02-29T00:01:02.1234567-05:30"),
            "2024-02-29 00:01:02.123456 -0530",
        )
        self.assertEqual(
            cs_sidecar.capture_text("2024-02-29T00:01:02.5+05:30"),
            "2024-02-29 00:01:02.500000 +0530",
        )


class ReadTest(unittest.TestCase):
    """read_sidecar: absent, read, over its cap, or unreadable as a file."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.path = self.folder / "a.sanitizer.json"

    def test_an_absent_sidecar_is_none(self) -> None:
        self.assertIsNone(cs_sidecar.read_sidecar(self.path))

    def test_a_sidecar_at_its_cap_is_read_and_one_byte_more_refused(self) -> None:
        head = b'{"schema": 1}'
        self.path.write_bytes(head + b" " * (65536 - len(head)))
        self.assertEqual(cs_sidecar.read_sidecar(self.path), Sidecar())
        self.path.write_bytes(head + b" " * (65537 - len(head)))
        self.assertEqual(
            cs_sidecar.read_sidecar(self.path), "sidecar: over 65536 bytes"
        )

    def test_over_its_cap_comes_before_its_text(self) -> None:
        self.path.write_bytes(b"\xff" * 70000)
        self.assertEqual(
            cs_sidecar.read_sidecar(self.path), "sidecar: over 65536 bytes"
        )

    def test_a_folder_or_a_link_is_unreadable(self) -> None:
        self.path.mkdir()
        self.assertEqual(cs_sidecar.read_sidecar(self.path), "sidecar: unreadable")
        self.path.rmdir()
        target = self.folder / "real.json"
        target.write_bytes(sidecar_json())
        os.symlink(target, self.path)
        self.assertEqual(cs_sidecar.read_sidecar(self.path), "sidecar: unreadable")

    def test_a_refused_read_of_a_file_gone_since_is_unreadable(self) -> None:
        # The file is removed between the refused read and the size check.
        refused = atomic_write.ReadRefused("a.sanitizer.json is not a regular file")
        with mock.patch.object(
            atomic_write, "read_bytes_nofollow", side_effect=refused
        ):
            self.assertEqual(cs_sidecar.read_sidecar(self.path), "sidecar: unreadable")

    def test_a_dangling_link_is_unreadable_not_absent(self) -> None:
        os.symlink(self.folder / "missing.json", self.path)
        self.assertEqual(cs_sidecar.read_sidecar(self.path), "sidecar: unreadable")


if __name__ == "__main__":
    unittest.main()

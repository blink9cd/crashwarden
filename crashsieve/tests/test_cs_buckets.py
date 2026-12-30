"""Tests for cs_buckets: the bucket-rules file, read strictly, and each row's bucket.

Every rule, process, and tool name here is invented.
"""

from __future__ import annotations

import re
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

import _cs_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import cs_libs

# cs_buckets imports cs_row, which imports ips_parse, which only cs_libs' bounded search
# puts on sys.path; installing it here lets this suite import alone.
cs_libs.install(Path(cs_libs.__file__))

import cs_buckets  # noqa: E402 - needs the library path installed above
import cs_row  # noqa: E402 - as above
from cs_buckets import BucketsError, Rules  # noqa: E402 - as above

SAMPLE = """
[[rule]]
bucket = "fuzz"
display = "headline"
producer = ["example-fuzzer", "example-fuzzer-old"]

[[rule]]
bucket = "lab"
display = "quiet"
process = "lab_*"

[[rule]]
bucket = "build"
display = "silent"
process = "probe_*"
parent = "example-make"

[[rule]]
bucket = "agent"
display = "quiet"
responsible = ["ExampleAgent", "example-cli"]
"""
# Split so the PII scan does not flag the test itself.
HOME_PATH = "/" + "home/example/y"
_RULE_HEAD = '[[rule]]\nbucket = "a"\ndisplay = "quiet"\n'


def row(**over: str) -> cs_row.Row:
    """A minimal .ips row; only the matched fields vary."""
    fields: dict[str, Any] = {
        "file": "f.ips",
        "time": "",
        "process": "p",
        "path": "",
        "parent": "",
        "responsible": "",
        "exception": "",
        "signal": "",
        "subtype": "",
        "termination": "",
        "thread": "",
        "build": "",
        "os_version": "",
    }
    fields.update(over)
    return cs_row.Row(**fields, abort=(), frames=(), symbols=())


class ParseTest(unittest.TestCase):
    def test_sample_parses_in_order(self) -> None:
        rules = cs_buckets.parse_buckets(SAMPLE)
        self.assertEqual(
            [r.bucket for r in rules.rules], ["fuzz", "lab", "build", "agent"]
        )
        self.assertEqual(rules.display_of("build"), "silent")
        self.assertIsNone(rules.display_of("wild"))

    def test_empty_text_is_no_rules(self) -> None:
        self.assertEqual(cs_buckets.parse_buckets(""), Rules())

    def test_a_bucket_repeated_with_one_display_is_kept(self) -> None:
        text = _RULE_HEAD + 'process = "x"\n' + _RULE_HEAD + 'process = "y"\n'
        self.assertEqual(len(cs_buckets.parse_buckets(text).rules), 2)

    def test_refusals(self) -> None:
        cases = {
            "x = 1": "unknown top-level key",
            "rule = 1": "array of tables",
            "rule = [1]": "must be a table",
            _RULE_HEAD + "zap = 1": "unknown rule key",
            '[[rule]]\nbucket = "A"\ndisplay = "headline"': "`bucket`",
            '[[rule]]\ndisplay = "headline"': "`bucket`",
            '[[rule]]\nbucket = "wild"\ndisplay = "headline"': "reserved",
            '[[rule]]\nbucket = "a"\ndisplay = "loud"': "`display`",
            _RULE_HEAD + "responsible = []": "`responsible`",
            _RULE_HEAD + "responsible = 3": "`responsible`",
            _RULE_HEAD + 'responsible = [""]': "`responsible`",
            _RULE_HEAD + "producer = [1]": "`producer`",
            _RULE_HEAD + 'producer = "a\\u0000b"': "`producer`",
            _RULE_HEAD + f'producer = ["x", "{HOME_PATH}"]': "home-folder",
            _RULE_HEAD + 'claimed = "yes"': "`claimed`",
            _RULE_HEAD + f'process = "{HOME_PATH}"': "home-folder",
            _RULE_HEAD + 'process = ""': "`process`",
            _RULE_HEAD + "process = 1": "`process`",
            _RULE_HEAD + 'parent = "a\\u0000b"': "`parent`",
            _RULE_HEAD + 'coalition = ""': "`coalition`",
            _RULE_HEAD + "coalition = []": "`coalition`",
            _RULE_HEAD + 'coalition = [""]': "`coalition`",
            _RULE_HEAD + "coalition = 3": "`coalition`",
            _RULE_HEAD + "coalition = [1]": "`coalition`",
            _RULE_HEAD + "coalition = true": "`coalition`",
            _RULE_HEAD + 'coalition = "a\\u0000b"': "`coalition`",
            _RULE_HEAD + f'coalition = "{HOME_PATH}"': "home-folder",
            _RULE_HEAD + f'coalition = ["local.*", "{HOME_PATH}"]': "home-folder",
            _RULE_HEAD + '[[rule]]\nbucket = "a"\ndisplay = "silent"': "two displays",
            _RULE_HEAD + 'process = "x"\n' + _RULE_HEAD + 'process = "x"\n': (
                "bucket `a` repeats a rule"
            ),
            "[[rule]": "not TOML",
            "rule = " + "[" * 5000 + "]" * 5000: "nested too deeply",
        }
        for text, needle in cases.items():
            with (
                self.subTest(text=text[:80]),
                self.assertRaisesRegex(BucketsError, needle),
            ):
                cs_buckets.parse_buckets(text)

    def test_a_lone_surrogate_is_refused(self) -> None:
        # tomllib passes a raw lone surrogate through inside a string; the store refuses
        # one, so the rules file does too.
        for key in ("process", "producer", "coalition"):
            with (
                self.subTest(key=key),
                self.assertRaisesRegex(BucketsError, "surrogate"),
            ):
                cs_buckets.parse_buckets(_RULE_HEAD + f'{key} = "a\ud800b"')

    def test_a_bare_string_is_a_one_name_list(self) -> None:
        one = cs_buckets.parse_buckets(_RULE_HEAD + 'producer = "x"')
        self.assertEqual(one.rules[0].producer, ("x",))
        glob = cs_buckets.parse_buckets(_RULE_HEAD + 'coalition = "local.*"')
        self.assertEqual(glob.rules[0].coalition, ("local.*",))

    def test_a_rule_without_a_coalition_leaves_it_open(self) -> None:
        rules = cs_buckets.parse_buckets(_RULE_HEAD + 'process = "x"')
        self.assertIsNone(rules.rules[0].coalition)

    @given(st.text(max_size=300))
    def test_fuzz_parse_buckets(self, text: str) -> None:
        try:
            self.assertIsInstance(cs_buckets.parse_buckets(text), Rules)
        except BucketsError:
            pass

    @given(
        st.lists(
            st.dictionaries(
                st.sampled_from(cs_buckets._RULE_KEYS + ("zap",)),
                st.one_of(
                    st.text(max_size=12),
                    st.booleans(),
                    st.integers(),
                    st.lists(st.text(max_size=8), max_size=3),
                    st.sampled_from(cs_buckets.DISPLAYS + ("lab", "wild")),
                ),
            ),
            max_size=4,
        )
    )
    def test_any_generated_rule_table_parses_or_is_refused(
        self, tables: list[dict[str, object]]
    ) -> None:
        text = "".join("[[rule]]\n" + _toml_pairs(t) for t in tables)
        try:
            self.assertIsInstance(cs_buckets.parse_buckets(text), Rules)
        except BucketsError:
            pass


def _toml_value(value: object) -> str:
    """One generated value as TOML; every string through \\u escapes, so any text fits."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, list):
        return "[" + ", ".join(_toml_value(v) for v in value) + "]"
    return '"' + "".join(_escape(c) for c in str(value)) + '"'


def _escape(char: str) -> str:
    """A character as a TOML basic-string escape; a surrogate stays raw (TOML refuses it)."""
    code = ord(char)
    if 0xD800 <= code <= 0xDFFF:
        return char
    return f"\\U{code:08X}"


def _toml_pairs(table: dict[str, object]) -> str:
    """A table's key-value lines."""
    return "".join(f"{key} = {_toml_value(value)}\n" for key, value in table.items())


class AssignTest(unittest.TestCase):
    rules = cs_buckets.parse_buckets(SAMPLE)

    def bucket_of(self, claim_bucket: str | None = None, **over: str) -> str:
        """The bucket name the sample rules give a row with these fields."""
        return cs_buckets.assign(
            row(**over), self.rules, claim_bucket=claim_bucket
        ).name

    def test_first_match_wins_and_default_is_wild(self) -> None:
        self.assertEqual(
            self.bucket_of(producer="example-fuzzer", process="lab_x"), "fuzz"
        )
        # An archived report keeps its producer's old name; the list still matches it.
        self.assertEqual(self.bucket_of(producer="example-fuzzer-old"), "fuzz")
        self.assertEqual(self.bucket_of(process="lab_reader"), "lab")
        self.assertEqual(
            self.bucket_of(process="probe_1a", parent="example-make"), "build"
        )
        self.assertEqual(self.bucket_of(process="probe_1a", parent="make"), "wild")
        self.assertEqual(self.bucket_of(responsible="ExampleAgent"), "agent")
        self.assertEqual(
            cs_buckets.assign(row(), self.rules, claim_bucket=None), cs_buckets.WILD
        )

    def test_the_process_glob_is_case_sensitive(self) -> None:
        self.assertEqual(self.bucket_of(process="LAB_reader"), "wild")

    def test_claim_bucket_wins_when_the_rules_name_it(self) -> None:
        got = cs_buckets.assign(row(), self.rules, claim_bucket="lab")
        self.assertEqual((got.name, got.display), ("lab", "quiet"))

    def test_unknown_claim_bucket_falls_back_to_the_rules(self) -> None:
        self.assertEqual(self.bucket_of(claim_bucket="nope"), "wild")
        self.assertEqual(self.bucket_of(claim_bucket="nope", process="lab_x"), "lab")

    def test_claimed_key(self) -> None:
        rules = cs_buckets.parse_buckets(
            _RULE_HEAD.replace('"a"', '"c"') + "claimed = true"
        )
        self.assertEqual(
            cs_buckets.assign(row(), rules, claim_bucket="other").name, "c"
        )
        self.assertEqual(
            cs_buckets.assign(row(), rules, claim_bucket=None), cs_buckets.WILD
        )
        unclaimed = cs_buckets.parse_buckets(_RULE_HEAD + "claimed = false")
        self.assertEqual(
            cs_buckets.assign(row(), unclaimed, claim_bucket=None).name, "a"
        )
        self.assertEqual(
            cs_buckets.assign(row(), unclaimed, claim_bucket="other"), cs_buckets.WILD
        )


_COALITION_RULES = cs_buckets.parse_buckets(
    """
[[rule]]
bucket = "audit"
display = "silent"
coalition = "local.example.audit-*"
process = "sh"

[[rule]]
bucket = "jobs"
display = "quiet"
coalition = ["local.example.nightly", "local.other.*"]

[[rule]]
bucket = "any-job"
display = "quiet"
coalition = "*"
"""
)


class CoalitionAssignTest(unittest.TestCase):
    """`coalition` globs the report's coalition, case-sensitively, as `process` does."""

    def bucket_of(self, rules: Rules = _COALITION_RULES, **over: str) -> str:
        """The bucket name `rules` give a row with these fields."""
        return cs_buckets.assign(row(**over), rules, claim_bucket=None).name

    def test_a_glob_matches(self) -> None:
        self.assertEqual(
            self.bucket_of(coalition="local.example.audit-sweeps", process="sh"),
            "audit",
        )

    def test_any_glob_of_a_list_matches(self) -> None:
        self.assertEqual(self.bucket_of(coalition="local.example.nightly"), "jobs")
        self.assertEqual(self.bucket_of(coalition="local.other.x"), "jobs")

    def test_every_key_of_the_rule_must_hold(self) -> None:
        # The audit rule also asks for process `sh`; another process falls through.
        self.assertEqual(
            self.bucket_of(coalition="local.example.audit-sweeps", process="py"),
            "any-job",
        )

    def test_the_coalition_glob_is_case_sensitive(self) -> None:
        self.assertEqual(
            self.bucket_of(coalition="LOCAL.EXAMPLE.NIGHTLY", process="py"),
            "any-job",
        )

    def test_no_glob_matches_and_the_report_is_wild(self) -> None:
        rules = cs_buckets.parse_buckets(_RULE_HEAD + 'coalition = "local.*"')
        self.assertEqual(self.bucket_of(rules, coalition="com.example.x"), "wild")

    def test_a_report_without_a_coalition_never_matches_a_coalition_rule(
        self,
    ) -> None:
        # Even `*`: a hang, a dump, a sanitizer report, or an .ips lacking the field
        # states no coalition, so no rule that asks for one can claim it.
        self.assertEqual(self.bucket_of(process="sh"), "wild")

    def test_a_rule_without_a_coalition_matches_any_report(self) -> None:
        rules = cs_buckets.parse_buckets(_RULE_HEAD + 'process = "sh"')
        self.assertEqual(self.bucket_of(rules, process="sh"), "a")
        self.assertEqual(self.bucket_of(rules, process="sh", coalition="local.x"), "a")


class LoadTest(unittest.TestCase):
    def test_load_missing_or_none_is_empty(self) -> None:
        self.assertEqual(cs_buckets.load_buckets(None), Rules())
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(cs_buckets.load_buckets(Path(tmp) / "none.toml"), Rules())

    def test_load_reads_the_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "buckets.toml"
            path.write_text(SAMPLE, encoding="utf-8", newline="\n")
            self.assertEqual(
                cs_buckets.load_buckets(path), cs_buckets.parse_buckets(SAMPLE)
            )

    def test_a_file_not_utf8_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "buckets.toml"
            path.write_bytes(b"\xff\xfe")
            needle = "cannot read " + re.escape(str(path))
            with self.assertRaisesRegex(BucketsError, needle):
                cs_buckets.load_buckets(path)

    def test_a_directory_is_refused(self) -> None:
        # A path that is not a file must not read as "no rules": that would drop every
        # rule silently and show all reports as wild.
        with (
            tempfile.TemporaryDirectory() as tmp,
            self.assertRaisesRegex(BucketsError, "cannot read"),
        ):
            cs_buckets.load_buckets(Path(tmp))

    def test_an_unreadable_file_is_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "buckets.toml"
            path.write_text(SAMPLE, encoding="utf-8", newline="\n")
            denied = PermissionError("denied")
            with (
                mock.patch.object(
                    cs_buckets.atomic_write,
                    "read_bytes_nofollow",
                    side_effect=denied,
                ),
                self.assertRaisesRegex(BucketsError, "cannot read"),
            ):
                cs_buckets.load_buckets(path)


class SampleTest(unittest.TestCase):
    """The shipped sample rules file loads, and sorts as its comments say."""

    def test_the_sample_loads_and_sorts(self) -> None:
        sample = Path(__file__).resolve().parents[1] / "samples" / "buckets.toml"
        rules = cs_buckets.load_buckets(sample)
        lab = row(process="lab_reader")
        self.assertEqual(cs_buckets.assign(lab, rules, claim_bucket=None).name, "lab")
        plain = row(process="sampletool")
        self.assertIs(
            cs_buckets.assign(plain, rules, claim_bucket=None), cs_buckets.WILD
        )


class DisplayNameTest(unittest.TestCase):
    """Each display has one named constant, the one every other module imports."""

    def test_the_named_displays_are_the_displays(self) -> None:
        named = (cs_buckets.HEADLINE, cs_buckets.QUIET, cs_buckets.SILENT)
        self.assertEqual(named, ("headline", "quiet", "silent"))
        self.assertEqual(cs_buckets.DISPLAYS, named)

    def test_load_buckets_refuses_oversized_file(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            big = Path(td) / "big.toml"
            big.write_bytes(b"#" * (cs_buckets.MAX_BUCKETS_BYTES + 1))
            with self.assertRaisesRegex(BucketsError, "cannot read"):
                cs_buckets.load_buckets(big)


if __name__ == "__main__":
    unittest.main()

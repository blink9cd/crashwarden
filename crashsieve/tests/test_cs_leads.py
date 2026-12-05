"""Tests for cs_leads: reading sourcewarden's leads file, and matching a crash to a lead.

Every lead, function name and report is invented; the files live in a temporary folder.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

import _cs_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_leads  # noqa: E402 - needs the library path installed above
import cs_row  # noqa: E402 - as above
from cs_leads import LeadsError, SourcewardenLead  # noqa: E402 - as above
from cs_notify import BURST, LEAD, NEW, Finding  # noqa: E402 - as above

ID_A = "0123456789abcdef"
ID_B = "fedcba9876543210"
SIG = "0123456789ab"


def lead(
    lead_id: object = ID_A, function: object = "parse_header", **over: object
) -> dict[str, object]:
    """One invented lead as the contract writes it; `over` replaces or adds fields."""
    fields: dict[str, object] = {
        "id": lead_id,
        "target": "lab_bench",
        "path": "src/parse.c",
        "function": function,
        "class": "heap-overflow",
        "state": "believed",
    }
    fields.update(over)
    return fields


def document(*leads: object, **over: object) -> bytes:
    """An invented leads file holding `leads`; `over` replaces a top-level field."""
    top: dict[str, object] = {
        "format": 2,
        "kind": "sourcewarden.leads",
        "generated": "2021-03-04T05:06:07Z",
        "leads": list(leads),
    }
    top.update(over)
    return json.dumps(top).encode()


def row(*symbols: str) -> cs_row.Row:
    """A minimal row whose frames carry `symbols`, top first."""
    return cs_row.Row(
        file="f.ips",
        time="",
        process="p",
        path="",
        parent="",
        responsible="",
        exception="",
        signal="",
        subtype="",
        termination="",
        abort=(),
        thread="",
        frames=tuple(f"lib:{s or '?'}" for s in symbols),
        build="",
        os_version="",
        symbols=symbols,
    )


class NormalizeTest(unittest.TestCase):
    """normalize_function: parameters, trailing qualifiers and ABI tags dropped."""

    def test_each_form_reduces_to_the_bare_name(self) -> None:
        for given_name, expected in (
            ("parse_header", "parse_header"),
            ("lean::buffer::back()", "lean::buffer::back"),
            ("lean::buffer::back() const", "lean::buffer::back"),
            ("lean::buffer::back() const &", "lean::buffer::back"),
            ("lean::buffer::back() &&", "lean::buffer::back"),
            ("lean::buffer::back() const noexcept", "lean::buffer::back"),
            ("f(int, char const*) volatile", "f"),
            ("f(void (*)(int))", "f"),
            ("name[abi:cxx11]()", "name"),
            ("ns::name[abi:cxx11][abi:v2](int)", "ns::name"),
            ("  spaced ( int )  ", "spaced"),
            ("(anonymous namespace)::go()", "(anonymous namespace)::go"),
            # An operator keeps its own token: the first `()` after `operator` is the name,
            # and an `&`, `&&` or other symbol right after it is never a qualifier.
            ("S::operator()", "S::operator()"),
            ("S::operator()(int) const", "S::operator()"),
            ("S::operator() const", "S::operator()"),
            ("S::operator ()", "S::operator ()"),
            ("X::operator&&", "X::operator&&"),
            ("X::operator&&(bool)", "X::operator&&"),
            ("X::operator&", "X::operator&"),
            ("X::operator&(int) const &", "X::operator&"),
            ("X::operator<", "X::operator<"),
            ("X::operator<(X const&) const", "X::operator<"),
            ("X::operator<<", "X::operator<<"),
            ("X::operator<<(int)", "X::operator<<"),
            ("X::operator->", "X::operator->"),
            ("X::operator->() const", "X::operator->"),
            ("operator new[]", "operator new[]"),
            ("operator new[](unsigned long)", "operator new[]"),
            ("X::operator bool", "X::operator bool"),
            ("X::operator bool() const", "X::operator bool"),
            # A function template keeps its arguments, and any return type the symbol has.
            ("int f<int>(int)", "int f<int>"),
        ):
            with self.subTest(name=given_name):
                self.assertEqual(cs_leads.normalize_function(given_name), expected)

    def test_an_operator_lead_matches_its_frame_symbol(self) -> None:
        for function, symbol in (
            ("S::operator()", "S::operator()"),
            ("S::operator()", "S::operator()(int) const"),
            ("X::operator&&", "X::operator&&(bool)"),
            ("X::operator&", "X::operator&(int) const &"),
            ("X::operator<", "X::operator<(X const&) const"),
            ("X::operator<<", "X::operator<<(int)"),
            ("X::operator->", "X::operator->() const"),
            ("operator new[]", "operator new[](unsigned long)"),
            ("X::operator bool", "X::operator bool() const"),
        ):
            with self.subTest(function=function, symbol=symbol):
                normalized = cs_leads.normalize_function(function)
                self.assertEqual(normalized, cs_leads.normalize_function(symbol))
                leads = (SourcewardenLead(ID_A, normalized),)
                self.assertEqual(cs_leads.matching_leads([row(symbol)], leads), leads)

    def test_unbalanced_or_bare_parentheses_are_left_alone(self) -> None:
        self.assertEqual(cs_leads.normalize_function("f(int"), "f(int")
        self.assertEqual(cs_leads.normalize_function("g)"), "g)")
        self.assertEqual(cs_leads.normalize_function("()"), "")
        self.assertEqual(cs_leads.normalize_function("const"), "")

    def test_a_name_ending_in_a_qualifier_word_keeps_it(self) -> None:
        self.assertEqual(cs_leads.normalize_function("make_const"), "make_const")
        self.assertEqual(cs_leads.normalize_function("a::const"), "a::const")


class ParseTest(unittest.TestCase):
    """parse_leads: the contract's shape, refusing a wrong file and skipping a bad lead."""

    def test_a_good_file_gives_each_lead_in_order(self) -> None:
        got = cs_leads.parse_leads(
            document(lead(), lead(ID_B, "lean::buffer::back() const", state="waiting"))
        )
        self.assertEqual(
            got,
            (
                SourcewardenLead(ID_A, "parse_header"),
                SourcewardenLead(ID_B, "lean::buffer::back"),
            ),
        )

    def test_a_wrong_file_is_refused(self) -> None:
        for data, needle in (
            (b"\xff", "not JSON"),
            (b"{", "not JSON"),
            (b"[" * 100000 + b"]" * 100000, "not (a )?JSON"),
            (b"[]", "not a JSON object"),
            (document(format=1), "format"),
            (document(format=True), "format"),
            (document(format="2"), "format"),
            (document(kind="sourcewarden.other"), "kind"),
            (document(leads={}), "`leads`"),
        ):
            with self.subTest(needle=needle, data=data[:20]):
                with self.assertRaisesRegex(LeadsError, needle):
                    cs_leads.parse_leads(data)

    def test_nesting_too_deep_for_the_parser_is_refused(self) -> None:
        # Older interpreters' JSON scanner recurses, so deep nesting exhausts the stack.
        with (
            mock.patch.object(cs_leads.json, "loads", side_effect=RecursionError),
            self.assertRaisesRegex(LeadsError, "not JSON"),
        ):
            cs_leads.parse_leads(b"[]")

    def test_a_malformed_lead_is_skipped_and_the_rest_kept(self) -> None:
        bad = (
            "not a lead",
            lead("0123456789ABCDEF"),
            lead("0123"),
            lead(7),
            lead(ID_A, ""),
            lead(ID_A, 7),
            lead(ID_A, "f\x00"),
            lead(ID_A, "f\nforged"),
            lead(ID_A, "\ud800"),
            lead(ID_A, "x" * (cs_leads.MAX_FUNCTION_CHARS + 1)),
            lead(ID_A, "()"),
            lead(ID_A, state="dismissed"),
            lead(ID_A, state=None),
        )
        got = cs_leads.parse_leads(document(*bad, lead(ID_B)))
        self.assertEqual(got, (SourcewardenLead(ID_B, "parse_header"),))

    def test_a_lead_without_a_state_is_kept(self) -> None:
        fields = lead()
        del fields["state"]
        self.assertEqual(len(cs_leads.parse_leads(document(fields))), 1)

    @given(st.binary(max_size=256))
    def test_fuzz_parse_leads(self, data: bytes) -> None:
        try:
            got = cs_leads.parse_leads(data)
        except LeadsError:
            return
        self.assertIsInstance(got, tuple)

    @given(
        st.lists(
            st.dictionaries(
                st.sampled_from(["id", "function", "state", "other"]),
                st.one_of(
                    st.none(),
                    st.integers(),
                    st.text(max_size=30),
                    st.sampled_from([ID_A, "believed", "waiting", "f() const"]),
                ),
            ),
            max_size=5,
        )
    )
    def test_odd_entries_only_ever_give_well_formed_leads(
        self, leads: list[dict[str, object]]
    ) -> None:
        got = cs_leads.parse_leads(document(*leads))
        for parsed in got:
            self.assertRegex(parsed.id, "^[0-9a-f]{16}$")
            self.assertTrue(parsed.function)


class LoadTest(unittest.TestCase):
    """load_leads: a missing, unreadable, oversized or refused file is a LeadsError."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "leads.json"

    def test_a_good_file_loads(self) -> None:
        self.path.write_bytes(document(lead()))
        self.assertEqual(
            cs_leads.load_leads(self.path), (SourcewardenLead(ID_A, "parse_header"),)
        )

    def test_a_missing_file_is_refused_naming_it(self) -> None:
        with self.assertRaisesRegex(LeadsError, "is missing"):
            cs_leads.load_leads(self.path)

    def test_a_folder_or_link_is_refused(self) -> None:
        self.path.mkdir()
        with self.assertRaisesRegex(LeadsError, "cannot be read"):
            cs_leads.load_leads(self.path)
        real = self.path.parent / "real.json"
        real.write_bytes(document(lead()))
        link = self.path.parent / "link.json"
        os.symlink(real, link)
        with self.assertRaisesRegex(LeadsError, "cannot be read"):
            cs_leads.load_leads(link)

    def test_an_oversized_file_is_refused_by_its_size(self) -> None:
        with self.path.open("wb") as handle:
            handle.truncate(cs_leads.MAX_LEADS_BYTES + 1)
        with self.assertRaisesRegex(LeadsError, "larger than"):
            cs_leads.load_leads(self.path)

    def test_a_refused_file_names_the_path_and_why(self) -> None:
        self.path.write_bytes(document(format=3))
        with self.assertRaisesRegex(LeadsError, "cannot be used: .*format"):
            cs_leads.load_leads(self.path)
        try:
            cs_leads.load_leads(self.path)
        except LeadsError as exc:
            self.assertIn(str(self.path), str(exc))


class MatchTest(unittest.TestCase):
    """matching_leads, annotate and confirm_lines."""

    A = SourcewardenLead(ID_A, "parse_header")
    B = SourcewardenLead(ID_B, "lean::buffer::back")

    def test_a_lead_matches_on_any_of_the_top_five_frames(self) -> None:
        rows = [row("a", "b", "c", "d", "lean::buffer::back() const")]
        self.assertEqual(cs_leads.matching_leads(rows, (self.A, self.B)), (self.B,))

    def test_a_sixth_frame_and_an_unknown_symbol_never_match(self) -> None:
        rows = [row("", "b", "c", "d", "e", "parse_header")]
        self.assertEqual(cs_leads.matching_leads(rows, (self.A,)), ())

    def test_the_topmost_frame_comes_first_then_file_order(self) -> None:
        again = SourcewardenLead(ID_B, "parse_header")
        rows = [row("x", "parse_header", "lean::buffer::back()")]
        got = cs_leads.matching_leads(rows, (self.B, self.A, again))
        self.assertEqual(got, (self.A, again, self.B))

    def test_every_reports_frames_count_and_a_lead_is_named_once(self) -> None:
        rows = [row("x", "y"), row("x", "parse_header"), row("parse_header")]
        self.assertEqual(cs_leads.matching_leads(rows, (self.A,)), (self.A,))

    def test_annotate_marks_only_new_findings_that_match(self) -> None:
        groups = {
            SIG: [row("parse_header")],
            "aaaaaaaaaaaa": [row("other")],
        }
        new = Finding(NEW, SIG, "p", "EXC", 1)
        findings = (
            new,
            Finding(NEW, "aaaaaaaaaaaa", "p", "EXC", 1),
            Finding(LEAD, SIG, "p", "EXC", 2),
            Finding(BURST, "bbbbbbbbbbbb", "p", "", 2),
        )
        got = cs_leads.annotate(findings, groups, (self.A,))
        self.assertEqual(got[0].sourcewarden_lead, "parse_header")
        self.assertEqual(got[1:], findings[1:])

    def test_annotate_with_no_leads_changes_nothing(self) -> None:
        findings = (Finding(NEW, SIG, "p", "EXC", 1),)
        self.assertEqual(
            cs_leads.annotate(findings, {SIG: [row("parse_header")]}, ()), findings
        )

    def test_confirm_lines_name_each_match_and_its_command(self) -> None:
        rows = [row("parse_header", "lean::buffer::back()")]
        self.assertEqual(
            cs_leads.confirm_lines(SIG, rows, (self.A, self.B)),
            [
                f"MAY MATCH  sourcewarden lead {ID_A} in parse_header; if it is the "
                f"same bug, run: sourcewarden.py --mode confirm --lead {ID_A} "
                f"--crash-id {SIG}",
                f"MAY MATCH  sourcewarden lead {ID_B} in lean::buffer::back; if it is "
                f"the same bug, run: sourcewarden.py --mode confirm --lead {ID_B} "
                f"--crash-id {SIG}",
            ],
        )
        self.assertEqual(cs_leads.confirm_lines(SIG, [row("other")], (self.A,)), [])


class DetailNotesTest(unittest.TestCase):
    """detail_notes: the sweep detail's lines, and why the file was not read."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "leads.json"

    def test_no_file_named_is_nothing(self) -> None:
        self.assertEqual(cs_leads.detail_notes(None, SIG, [row("a")]), ([], ""))

    def test_a_good_file_gives_the_lines(self) -> None:
        self.path.write_bytes(document(lead()))
        lines, problem = cs_leads.detail_notes(self.path, SIG, [row("parse_header")])
        self.assertEqual((len(lines), problem), (1, ""))

    def test_a_refused_file_gives_why(self) -> None:
        lines, problem = cs_leads.detail_notes(self.path, SIG, [row("parse_header")])
        self.assertEqual(lines, [])
        self.assertIn("is missing", problem)


if __name__ == "__main__":
    unittest.main()

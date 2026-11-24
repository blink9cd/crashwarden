"""Grouped suite: property tests for the two functions that read untrusted text.

``parse_report`` and ``rewrite_paths`` carry the ``# fuzz-target`` marker that names a property-test
subject; ``test_fuzz_parse_report`` and ``test_fuzz_rewrite_paths`` are their properties. A crash report is a third party's output, so the whole contract is held over input the
parser was never shown: it raises nothing but ``IpsError``, whatever it accepts scrubs without
raising, and the scrub leaves no key outside the keep-list holding a value. The rewrite must
leave no home or temp path behind, however the paths are nested or glued together, or refuse
the string with ``IpsError``.
"""

from __future__ import annotations

import json
import unittest

import _ips_fixture  # noqa: F401 - puts the tool's src/ on sys.path
import ips_check
import ips_redact
import ips_report
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

# Deterministic by convention: a registered profile loaded at import.
# deadline=None: a wall-clock deadline measures machine load, not correctness.
settings.register_profile(
    "deterministic",
    derandomize=True,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
)
settings.load_profile("deterministic")

#: Fragments that build home and temp paths, glued in any order the strategy picks.
_PATH_BITS = st.sampled_from(
    [
        "/Users/",
        "/Users",
        "Shared",
        ".",
        "..",
        "~",
        "~a",
        "x",
        "/",
        "/private",
        "/var/folders/",
        "a",
        "<home>",
        " ",
        '"',
    ]
)
_JSON = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(max_size=12),
    lambda inner: (
        st.lists(inner, max_size=3)
        | st.dictionaries(st.text(max_size=6), inner, max_size=3)
    ),
    max_leaves=12,
)
_BODY_KEYS = st.sampled_from(
    sorted(ips_report.BODY_KEEP | ips_report.BODY_REDACT) + ["unknownKey", ""]
)
_HEAD_KEYS = st.sampled_from(
    sorted(ips_report.HEADER_KEEP | ips_report.HEADER_REDACT) + ["unknownKey", ""]
)
#: Every spelling of an invented account's home and temp folders the rewrite must catch.
#: Written out by hand, not derived from the tool's own patterns, so the property tests
#: the patterns against an independent list instead of against themselves.
_SECRET = "fakeperson"
_TEMP_SECRET = "zyxwtemp"
_HOME_SPELLINGS = [
    "/" + "Users/" + _SECRET,
    "/" + "users/" + _SECRET.upper(),
    "//" + "Users//" + _SECRET,
    "/" + "USERS/FakePerson",
    "/" + "home/" + _SECRET,
    "~" + _SECRET,
    "~" + _SECRET + ")",
    "(~" + _SECRET + ",",
    "/" + "Users/./" + _SECRET,
    "/" + "Users/.//./" + _SECRET,
    "/" + "Users/Shared/../" + _SECRET,
    "/" + "Users/x/../" + _SECRET,
    "/" + "Users/other " + _SECRET,
    "/private/var/folders/zz/" + _TEMP_SECRET + "/T",
    "/var/folders/zz/" + _TEMP_SECRET,
    "/PRIVATE//var/FOLDERS/ab/" + _TEMP_SECRET + "/C",
]
_FILLER = ["plain", "/usr/lib/dyld", "<home>", "x", ""]
_SEPARATORS = st.sampled_from([" ", "\n", "\t", '"', "'"])
_SUFFIXES = st.sampled_from(["", "/", "/doc", "/a b"])


def _ips_bytes(head: dict[str, object], body: dict[str, object]) -> bytes:
    return (json.dumps(head) + "\n" + json.dumps(body)).encode("utf-8")


@st.composite
def _duplicated(draw: st.DrawFn) -> str:
    """A JSON body text holding one object with a repeated key, nested at any depth."""
    key = draw(st.text(max_size=6))
    first, second = draw(_JSON), draw(_JSON)
    text = "{" + f"{json.dumps(key)}: {json.dumps(first)}, "
    text += f"{json.dumps(key)}: {json.dumps(second)}" + "}"
    for wrapper in draw(st.lists(st.text(max_size=4) | st.none(), max_size=6)):
        text = (
            f"[{text}]"
            if wrapper is None
            else "{" + json.dumps(wrapper) + f": {text}" + "}"
        )
    return "{" + f'"a": {text}' + "}"


class ParseReportPropertyTest(unittest.TestCase):
    """parse_report refuses or accepts; it never raises anything else."""

    @given(st.one_of(st.binary(max_size=200), st.text(max_size=200).map(str.encode)))
    def test_fuzz_parse_report(self, data: bytes) -> None:
        try:
            report = ips_report.parse_report(data)
        except ips_report.IpsError:
            return
        self.assertIsInstance(report.head, dict)
        self.assertIsInstance(report.body, dict)

    @given(_duplicated())
    def test_a_duplicate_key_at_any_depth_is_refused(self, body: str) -> None:
        with self.assertRaises(ips_report.IpsError) as caught:
            ips_report.parse_report(("{}\n" + body).encode("utf-8"))
        self.assertIn("duplicate key", str(caught.exception))

    @given(
        st.dictionaries(_BODY_KEYS, _JSON, max_size=6),
        st.dictionaries(_HEAD_KEYS, _JSON, max_size=4),
    )
    def test_accepted_reports_scrub_to_the_keep_list(
        self, body: dict[str, object], head: dict[str, object]
    ) -> None:
        try:
            report = ips_report.parse_report(_ips_bytes(head, body))
        except ips_report.IpsError:
            return
        out = ips_redact.scrub(report).report
        for key, value in out.body.items():
            if key not in ips_report.BODY_KEEP:
                self.assertEqual(value, ips_report.REDACTED)
        for key, value in out.head.items():
            if key not in ips_report.HEADER_KEEP:
                self.assertEqual(value, ips_report.REDACTED)


#: A home's separators as a report can write them: plain, doubled, or JSON-escaped.
_HOME_SEPARATORS = st.sampled_from(["/", "//", "\\/", "\\/\\/"])
#: Folder names below a home, distinct from every token the rewrite writes.
_FOLDERS = st.text(alphabet="qxzk -_.", min_size=1, max_size=6).map(lambda t: "zq" + t)


@st.composite
def _home_path(draw: st.DrawFn) -> tuple[str, list[str], str]:
    """A home path: its text, the folders it passes through, and its last component."""
    sep = draw(_HOME_SEPARATORS)
    folders = draw(st.lists(_FOLDERS, min_size=1, max_size=4))
    last = draw(st.sampled_from(["main.c", "Foo", "a b.txt"]))
    text = sep + draw(st.sampled_from(["Users", "users", "home"])) + sep + _SECRET
    return text + "".join(sep + f for f in folders) + sep + last, folders, last


class RewritePathsPropertyTest(unittest.TestCase):
    """No home or per-user temp path survives a rewrite, however it was assembled."""

    @given(
        st.lists(
            st.tuples(
                st.sampled_from(_HOME_SPELLINGS + _FILLER), _SUFFIXES, _SEPARATORS
            ),
            max_size=8,
        )
    )
    def test_fuzz_rewrite_paths(self, pieces: list[tuple[str, str, str]]) -> None:
        text = "".join(f"{sep}{word}{suffix}" for word, suffix, sep in pieces)
        try:
            out = ips_redact.rewrite_paths(text).casefold()
        except ips_report.IpsError:
            return  # refused: nothing is written, so nothing survives
        self.assertNotIn(_SECRET, out)
        self.assertNotIn(_TEMP_SECRET, out)

    @given(_home_path(), _SEPARATORS)
    def test_no_name_or_folder_below_a_home_survives(
        self, path: tuple[str, list[str], str], sep: str
    ) -> None:
        text, folders, last = path
        out = ips_redact.rewrite_paths(f"at{sep}{text}{sep}end")
        self.assertNotIn(_SECRET, out.casefold())
        for folder in folders:
            self.assertNotIn(folder, out)
        self.assertIn(last, out)

    # Seeds: long slash runs and tilde chains, which a quadratic pattern or a pass per
    # rewrite turned into a hang.
    @example("/" * 4096 + "Users/x" + "/" * 4096)
    @example("~a" * 2048)
    @example("(~a~b~c)" + "/" * 4096 + "var/folders/a")
    @given(st.lists(_PATH_BITS, max_size=12).map("".join))
    def test_rewrite_reaches_a_fixed_point(self, text: str) -> None:
        try:
            out = ips_redact.rewrite_paths(text)
        except ips_report.IpsError:
            return  # a string still changing after the pass bound is refused
        self.assertEqual(ips_redact.rewrite_paths(out), out)


#: The text the scrub writes itself, glued with separators and lone bracket characters.
_OWN_PIECES = st.sampled_from(
    [
        ips_report.REDACTED,
        ips_redact.HOME_TOKEN,
        ips_redact.TEMP_TOKEN,
        "<unknown-key-1>",
        "<unknown-key-700>",
        "/*/",
        " ",
        "<",
        ">",
        "-",
    ]
)
#: Names made of the words inside the scrub's own text, in either case.
_NAMES = st.sampled_from(["home", "HOME", "temp", "dir", "redacted", "key", "unknown"])


class OwnTextPropertyTest(unittest.TestCase):
    """The scrub's own text never fails the name check; a name beside it always does."""

    @given(st.lists(_OWN_PIECES, max_size=8).map("".join), _NAMES)
    def test_own_text_alone_passes(self, text: str, name: str) -> None:
        report = ips_report.Report({}, {"ktriageinfo": text})
        self.assertEqual(ips_check.leftover_problems(report, (name,)), [])

    @given(
        st.lists(_OWN_PIECES, max_size=4).map("".join),
        st.lists(_OWN_PIECES, max_size=4).map("".join),
        _NAMES,
    )
    def test_a_name_beside_own_text_fails(
        self, before: str, after: str, name: str
    ) -> None:
        report = ips_report.Report({}, {"ktriageinfo": before + name + after})
        # Assembled pieces can also spell a home path (``/*/home/*/``), a second finding.
        self.assertIn(
            "body.ktriageinfo: the current user name survives",
            ips_check.leftover_problems(report, (name,)),
        )

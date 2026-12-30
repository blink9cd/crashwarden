"""Tests for cs_sanitizer_text: a sanitizer report's text into its tool, kind and frames.

The rule is `sanitizer-reports.md`; the vectors are tested against the reader in
test_cs_sanitizer. These tests pin each rule apart, the refusal order, and that the
normalizer agrees with the contract's own regular expressions, applied literally.
"""

from __future__ import annotations

import re
import unittest

from hypothesis import given
from hypothesis import strategies as st

import _cs_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import cs_sanitizer_text as text
from _cs_sanitizer_fixtures import (
    REPORT,
    REPORT_FRAMES,
    REPORT_KIND,
    report_with_frames,
)
from cs_sanitizer_text import Parsed

#: The contract's normalization patterns, written as it states them, its `$` (the end
#: only) as Python's `\Z`: Python's `$` also matches before a final line feed.
_MODULE = re.compile(r"\s*\(([^()]+)\+0x[0-9a-fA-F]+\)\Z", re.ASCII | re.DOTALL)
_LOCATION = re.compile(r"\s+\S+:\d+(:\d+)?\Z", re.ASCII | re.DOTALL)
_OFFSET = re.compile(r"\+0x[0-9a-fA-F]+\Z", re.ASCII | re.DOTALL)
_WS = " \t\n\r\v\f"


def _base(name: str) -> str:
    """The contract's base name, cut at its first `:`."""
    return name.rsplit("/", 1)[-1].split(":", 1)[0]


def reference_normalize(frame: str) -> str:
    """The contract's four normalization steps, by its regular expressions, literally."""
    start = frame.strip(_WS)
    rest, module = start, None
    match = _MODULE.search(rest)
    if match:
        rest, module = rest[: match.start()], match.group(1)
    match = _LOCATION.search(rest)
    if match:
        rest = rest[: match.start()]
    match = _OFFSET.search(rest)
    if match:
        rest = rest[: match.start()]
    rest = rest.strip(_WS)
    if rest:
        return rest
    return _base(module if module is not None else start)


def _parsed(report: str) -> Parsed | str:
    """The parse of `report`'s UTF-8 bytes."""
    return text.parse_report(report.encode("utf-8"))


class NormalizeTest(unittest.TestCase):
    """normalize_frame: module, source location, offset, then the frame."""

    def test_the_contracts_examples(self) -> None:
        cases = {
            "read_rows+0x40 (/<build>/lib/libsample.1.dylib:arm64+0x8b00)": "read_rows",
            "sample::Reader::parse(char const*, unsigned long) "
            "/<build>/src/reader.cc:12:3": "sample::Reader::parse(char const*, "
            "unsigned long)",
            "(/<build>/bin/sampletool:arm64+0x100003f2c)": "sampletool",
            "(+0x10)": "(+0x10)",
            "read_cell /<build>/src/cell.c:4": "read_cell",
        }
        for frame, expected in cases.items():
            with self.subTest(frame=frame):
                self.assertEqual(text.normalize_frame(frame), expected)

    def test_an_unsymbolized_frame_without_a_module_is_its_own_base_name(self) -> None:
        # Only an empty frame falls back; a path with an offset keeps the rest.
        self.assertEqual(text.normalize_frame("+0x10"), "+0x10")
        self.assertEqual(text.normalize_frame("/b/tool:arm64+0x10"), "/b/tool:arm64")
        self.assertEqual(text.normalize_frame(""), "")

    def test_each_step_is_applied_once(self) -> None:
        self.assertEqual(text.normalize_frame("f+0x1+0x2"), "f+0x1")
        self.assertEqual(text.normalize_frame("f a.c:1 b.c:2"), "f a.c:1")
        self.assertEqual(text.normalize_frame("f (m+0x1) (n+0x2)"), "f (m+0x1)")

    def test_whitespace_is_ascii_only(self) -> None:
        self.assertEqual(text.normalize_frame("f\u00a0a.c:1"), "f\u00a0a.c:1")
        self.assertEqual(text.normalize_frame("f\u2028 \t"), "f\u2028")
        self.assertEqual(text.normalize_frame("f\x0ba.c:1"), "f")

    def test_a_module_needs_its_offset_and_no_parenthesis_inside(self) -> None:
        self.assertEqual(text.normalize_frame("f (a(b)+0x1)"), "f (a(b)+0x1)")
        self.assertEqual(text.normalize_frame("f (m+0xg)"), "f (m+0xg)")
        self.assertEqual(text.normalize_frame("f (m)+0x1)"), "f (m)+0x1)")

    # Property: the linear-time normalizer agrees with the contract's patterns.
    @given(
        st.text(
            alphabet=" \t\r\n\x0b\x0c\u00a0\u0085\u2028\u0661()+0x1gAF_:a/.#",
            max_size=40,
        )
    )
    def test_fuzz_normalize_frame(self, frame: str) -> None:
        self.assertEqual(text.normalize_frame(frame), reference_normalize(frame))


class CutTest(unittest.TestCase):
    """cut_frames: runtime frames on top, the harness, then three."""

    def test_runtime_frames_on_top_are_dropped_and_lower_ones_kept(self) -> None:
        frames = ("__asan_memcpy", "wrap_read", "_sigtramp", "copy", "wrap_x", "f")
        self.assertEqual(text.cut_frames(frames), ("copy", "wrap_x", "f"))

    def test_every_prefix_is_a_runtime_frame(self) -> None:
        for prefix in text.RUNTIME_PREFIXES:
            with self.subTest(prefix=prefix):
                self.assertEqual(text.cut_frames((prefix + "x", "f")), ("f",))

    def test_the_prefixes_are_case_sensitive(self) -> None:
        self.assertEqual(text.cut_frames(("__ASAN_x", "f")), ("__ASAN_x", "f"))

    def test_the_harness_ends_the_stack_and_is_kept(self) -> None:
        frames = ("f", text.HARNESS, "fuzzer::Run", "main")
        self.assertEqual(text.cut_frames(frames), ("f", text.HARNESS))
        near = ("f", text.HARNESS + "2", "g", "h")
        self.assertEqual(text.cut_frames(near), ("f", text.HARNESS + "2", "g"))

    def test_fewer_than_three_and_none(self) -> None:
        self.assertEqual(text.cut_frames(("__asan_x",)), ())
        self.assertEqual(text.cut_frames(()), ())


#: The contract's abort frames, rule version 3, written out as it lists them.
_ABORT_NAMES = (
    "abort",
    "__assert_rtn",
    "pthread_kill",
    "__pthread_kill",
    "__pthread_kill_implementation",
    "__pthread_kill_internal",
    "__GI___pthread_kill",
    "raise",
    "__GI_raise",
    "__GI_abort",
    "__assert_fail",
    "__assert_fail_base",
)
_ABORT_MODULES = (
    "libsystem_c.dylib",
    "libsystem_kernel.dylib",
    "libsystem_pthread.dylib",
    "libc.so.6",
)


class AbortCutTest(unittest.TestCase):
    """cut_frames: the abort machinery on top, dropped with the runtime frames."""

    def test_the_abort_frames_are_the_contracts_exactly(self) -> None:
        self.assertEqual(text.ABORT_FRAMES, frozenset(_ABORT_NAMES + _ABORT_MODULES))

    def test_every_abort_frame_on_top_is_dropped(self) -> None:
        for frame in _ABORT_NAMES + _ABORT_MODULES:
            with self.subTest(frame=frame):
                self.assertEqual(text.cut_frames((frame, "f")), ("f",))

    def test_runtime_and_abort_frames_drop_in_one_loop(self) -> None:
        frames = ("pthread_kill", "_sigtramp", "abort", "__asan_x", "f", "g")
        self.assertEqual(text.cut_frames(frames), ("f", "g"))

    def test_an_abort_frame_below_a_kept_frame_is_kept(self) -> None:
        frames = ("f", "abort", "libsystem_c.dylib", "main")
        self.assertEqual(text.cut_frames(frames), ("f", "abort", "libsystem_c.dylib"))

    def test_the_names_match_exactly_and_case_sensitively(self) -> None:
        for near in (
            "abortTransaction",
            "Abort",
            "raise_error",
            "libc.so.6.1",
            "_abort",
        ):
            with self.subTest(frame=near):
                self.assertEqual(text.cut_frames((near, "f")), (near, "f"))

    def test_the_live_macos_assert_stack_signs_the_asserting_function(self) -> None:
        # The live stb_vorbis seek assert abort: runtime frames, then the abort path.
        frames = (
            "__sanitizer_print_stack_trace",
            "fuzzer::PrintStackTrace()",
            "fuzzer::Fuzzer::CrashCallback()",
            "_sigtramp",
            "pthread_kill",
            "libsystem_c.dylib",
            "libsystem_c.dylib",
            "stb_vorbis_seek",
            "ma_stbvorbis_seek_to_pcm_frame",
            "ma_decoder_seek_to_pcm_frame",
        )
        self.assertEqual(
            text.cut_frames(frames),
            (
                "stb_vorbis_seek",
                "ma_stbvorbis_seek_to_pcm_frame",
                "ma_decoder_seek_to_pcm_frame",
            ),
        )


class ProgramTest(unittest.TestCase):
    def test_the_name_up_to_its_first_dot(self) -> None:
        self.assertEqual(text.program_from_name("tool.4242.sanitizer"), "tool")
        self.assertEqual(text.program_from_name("tool"), "tool")
        self.assertEqual(text.program_from_name(".hidden.sanitizer"), "")


class StartTest(unittest.TestCase):
    def test_either_start_pattern_anywhere_in_a_line(self) -> None:
        for line in (
            "==1==ERROR: AddressSanitizer: x",
            "ERROR: libFuzzer: timeout",
            "a.c:1:2: runtime error: shift",
            "ERROR: Sanitizer9Sanitizer: x",
        ):
            with self.subTest(line=line):
                self.assertTrue(text.holds_start_line(line))

    def test_other_lines_hold_no_start(self) -> None:
        for line in (
            "ERROR: Sanitizer: x",
            "ERROR: \u00e9Sanitizer: x",
            "ERROR:  AddressSanitizer: x",
            "runtime error",
            "error: AddressSanitizer: x",
        ):
            with self.subTest(line=line):
                self.assertFalse(text.holds_start_line(line))


class ParseTest(unittest.TestCase):
    """parse_report: the text rules, the start, the kind and the stack."""

    def test_a_report_gives_its_tool_kind_and_frames(self) -> None:
        self.assertEqual(
            _parsed(REPORT),
            Parsed(
                "AddressSanitizer",
                REPORT_KIND,
                REPORT_FRAMES,
                ("read_cell cell.c:4:2", "main main.c:9:5"),
                "==1==ERROR: AddressSanitizer: heap-buffer-overflow on address 0x1",
            ),
        )

    def test_the_kind_ends_at_a_space_only(self) -> None:
        report = REPORT.replace(
            "SUMMARY: AddressSanitizer: heap", "SUMMARY: Tool:x: a\tb c"
        )
        parsed = _parsed(report)
        assert isinstance(parsed, Parsed)
        self.assertEqual((parsed.tool, parsed.kind), ("Tool:x", "a\tb"))

    def test_the_summary_must_follow_the_start(self) -> None:
        report = "SUMMARY: A: before\n" + REPORT.replace("SUMMARY:", "NOTE:")
        self.assertEqual(_parsed(report), text.NO_SUMMARY)
        indented = REPORT.replace("SUMMARY:", " SUMMARY:")
        self.assertEqual(_parsed(indented), text.NO_SUMMARY)

    def test_a_summary_on_the_start_line_does_not_count(self) -> None:
        report = "ERROR: AddressSanitizer: x SUMMARY: A: k\n"
        self.assertEqual(_parsed("SUMMARY: A: k " + report), text.NO_SUMMARY)

    def test_the_first_frame_line_opens_the_stack_whatever_its_number(self) -> None:
        parsed = _parsed(report_with_frames("f", "g", number_from=3))
        assert isinstance(parsed, Parsed)
        self.assertEqual(parsed.frames, ("f", "g"))

    def test_a_frame_numbered_zero_ends_the_stack(self) -> None:
        report = report_with_frames("f", "g") + "    #000 0x1 in h\n"
        parsed = _parsed(report.replace("    #1 ", "    #000 "))
        assert isinstance(parsed, Parsed)
        self.assertEqual(parsed.frames, ("f",))

    def test_a_frame_line_needs_its_address_and_a_space(self) -> None:
        report = REPORT.replace("#1 0x100003e10 in main", "#1 0x in main")
        parsed = _parsed(report.replace("#0 0x100003f2c in", "#0 0x1f\tin"))
        assert isinstance(parsed, Parsed)
        self.assertEqual(parsed.frames, ("read_cell",))

    def test_a_frame_line_without_in_keeps_its_text(self) -> None:
        parsed = _parsed(report_with_frames("f").replace(" in f", "   g"))
        assert isinstance(parsed, Parsed)
        self.assertEqual(parsed.frames, ("g",))

    def test_unicode_digits_are_no_frame_number(self) -> None:
        parsed = _parsed(report_with_frames("f", "g").replace("#1 ", "#\u0661 "))
        assert isinstance(parsed, Parsed)
        self.assertEqual(parsed.frames, ("f",))

    def test_lines_split_on_line_feed_with_one_carriage_return_dropped(self) -> None:
        parsed = _parsed(REPORT.replace("\n", "\r\n"))
        assert isinstance(parsed, Parsed)
        self.assertEqual(parsed.kind, REPORT_KIND)
        lone_cr = REPORT.replace("main /<build>/src/main.c:9:5\n", "main\rx\n")
        parsed = _parsed(lone_cr)
        assert isinstance(parsed, Parsed)
        self.assertEqual(parsed.frames, ("read_cell", "main\rx"))

    def test_a_report_without_frames_is_valid(self) -> None:
        report = "a.c:1: runtime error: x\nSUMMARY: UndefinedBehaviorSanitizer: ub\n"
        self.assertEqual(
            _parsed(report),
            Parsed(
                "UndefinedBehaviorSanitizer",
                "ub",
                (),
                (),
                "a.c:1: runtime error: x",
            ),
        )

    def test_display_frames_keep_basename_offset_and_stop_at_harness(self) -> None:
        report = (
            "src/foo.c:12:3: runtime error: bad\n"
            "    #0 0x1 in __asan_report (/usr/lib/asan+0x1)\n"
            "    #1 0x2 in f0 (/abs/build/fz_bin:arm64+0x10)\n"
            "    #2 0x3 in f1 src/foo.c:12:3\n"
            "    #3 0x4 in f2 /abs/src/bar.c:99:1\n"
            "    #4 0x5 in (/abs/lib/libx.dylib+0x20)\n"
            "    #5 0x6 in LLVMFuzzerTestOneInput (/abs/build/fz_bin:arm64+0x30)\n"
            "    #6 0x7 in after_harness (/abs/build/fz_bin:arm64+0x40)\n"
            "SUMMARY: UndefinedBehaviorSanitizer: ub src/foo.c:12:3\n"
        )
        parsed = _parsed(report)
        assert isinstance(parsed, Parsed)
        self.assertEqual(parsed.frames, ("f0", "f1", "f2"))
        self.assertEqual(
            parsed.display_frames,
            (
                "f0 (fz_bin:arm64+0x10)",
                "f1 src/foo.c:12:3",
                "f2 bar.c:99:1",
                "libx.dylib+0x20",
                "LLVMFuzzerTestOneInput (fz_bin:arm64+0x30)",
            ),
        )
        self.assertEqual(parsed.headline, "src/foo.c:12:3: runtime error: bad")


class RefusalTest(unittest.TestCase):
    """Each refusal, and the first failing check giving the reason."""

    def test_more_than_65536_lines_comes_first(self) -> None:
        # 65,535 line feeds make 65,536 lines, the last one empty: accepted.
        at_cap = "\n" * (65535 - REPORT.count("\n")) + REPORT
        self.assertEqual(_parsed(at_cap), _parsed(REPORT))
        self.assertEqual(_parsed("\n" + at_cap), text.TOO_MANY_LINES)
        self.assertEqual(text.TOO_MANY_LINES, "more than 65536 lines")
        # Counted on the bytes, before the UTF-8 check and before any line is made.
        self.assertEqual(
            text.parse_report(b"\xff" + b"\n" * 65536), text.TOO_MANY_LINES
        )
        self.assertEqual(
            text.parse_report(b"x" * 5000 + b"\n" * 65536), text.TOO_MANY_LINES
        )

    def test_not_utf8_comes_first(self) -> None:
        data = b"\xff" + b"x" * 5000 + b"\n"
        self.assertEqual(text.parse_report(data), text.NOT_UTF8)
        for bad in (b"\xc0\xaf", b"\xed\xa0\x80", b"\xf4\x90\x80\x80"):
            with self.subTest(bad=bad):
                data = REPORT.encode() + bad
                self.assertEqual(text.parse_report(data), text.NOT_UTF8)

    def test_a_long_line_anywhere_before_the_start(self) -> None:
        self.assertEqual(_parsed("x" * 4097), text.LONG_LINE)
        self.assertEqual(_parsed("x" * 4096 + "\r\n" + REPORT), _parsed(REPORT))
        self.assertEqual(_parsed("x" * 4096 + "\r\r\n" + REPORT), text.LONG_LINE)
        self.assertEqual(_parsed(REPORT + "\u00e9" * 2049), text.LONG_LINE)

    def test_no_start_then_no_summary(self) -> None:
        self.assertEqual(_parsed("just output\n"), text.NO_START)
        self.assertEqual(_parsed(""), text.NO_START)
        no_summary = REPORT.replace("SUMMARY: AddressSanitizer: ", "SUMMARY: A:")
        self.assertEqual(_parsed(no_summary), text.NO_SUMMARY)

    def test_a_missing_summary_is_reported_before_too_many_frames(self) -> None:
        report = report_with_frames(*["f"] * 300).replace("SUMMARY", "NOTE")
        self.assertEqual(_parsed(report), text.NO_SUMMARY)

    def test_more_than_256_frame_lines_in_the_stack(self) -> None:
        self.assertEqual(
            _parsed(report_with_frames(*["f"] * 257)), text.TOO_MANY_FRAMES
        )
        accepted = _parsed(report_with_frames(*["f"] * 256))
        self.assertIsInstance(accepted, Parsed)

    def test_frame_lines_after_the_stack_do_not_count(self) -> None:
        second = report_with_frames(*["g"] * 300).split("\n", 1)[1]
        parsed = _parsed(report_with_frames("f", "h") + second)
        assert isinstance(parsed, Parsed)
        self.assertEqual(parsed.frames, ("f", "h"))


if __name__ == "__main__":
    unittest.main()

"""Tests for cs_size: how much a crash is worth a look, from its newest report."""

from __future__ import annotations

import dataclasses
import unittest
from dataclasses import replace
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_size  # noqa: E402 - needs the library path installed above
from cs_row import HANG, Row, SanitizerRow  # noqa: E402 - as above
from cs_size import LARGE, MEDIUM, SMALL  # noqa: E402 - as above
from test_cs_error import BLANK, UBSAN_FRAMES  # noqa: E402 - as above

_HIGH = "KERN_INVALID_ADDRESS at 0x00006000041a2010"
_NULL = "KERN_INVALID_ADDRESS at 0x0000000000000010"
_OOM = "out-of-memory"


def _sanitizer(tool: str, kind: str) -> SanitizerRow:
    """A sanitizer report's row: its tool as the termination and its kind as exception."""
    fields = {f.name: getattr(BLANK, f.name) for f in dataclasses.fields(BLANK)}
    fields.update(file="a.sanitizer", termination=tool, exception=kind)
    return SanitizerRow(**fields)


class SizeTest(unittest.TestCase):
    def _check(self, cases: dict[str, tuple[str, Row]]) -> None:
        for label, (size, row) in cases.items():
            with self.subTest(label):
                self.assertEqual(cs_size.size_of(row), size)

    def test_large(self) -> None:
        self._check(
            {
                "segv high": (LARGE, replace(BLANK, signal="SIGSEGV", subtype=_HIGH)),
                "bus high": (
                    LARGE,
                    replace(BLANK, signal="SIGBUS", subtype="x at 0x1000"),
                ),
                "asan": (
                    LARGE,
                    replace(
                        BLANK, abort=("libclang_rt: ERROR: AddressSanitizer: overflow",)
                    ),
                ),
                "ubsan": (
                    LARGE,
                    replace(BLANK, abort=("x: UndefinedBehaviorSanitizer: y",)),
                ),
                "tsan": (
                    LARGE,
                    replace(BLANK, abort=("x: ThreadSanitizer: data race",)),
                ),
                "sanitizer only in the stack": (
                    LARGE,
                    replace(
                        BLANK,
                        signal="SIGABRT",
                        abort=("libsystem_c.dylib: abort() called",),
                        frames=UBSAN_FRAMES,
                    ),
                ),
                "msan": (
                    LARGE,
                    replace(BLANK, abort=("x: MemorySanitizer: use-of-uninitialized",)),
                ),
                "lsan": (
                    LARGE,
                    replace(BLANK, abort=("x: LeakSanitizer: detected memory leaks",)),
                ),
                "freed checksum": (
                    LARGE,
                    replace(
                        BLANK,
                        abort=("m: incorrect checksum for freed object 0x1",),
                    ),
                ),
                "heap": (
                    LARGE,
                    replace(
                        BLANK,
                        signal="SIGABRT",
                        abort=("m: memory corruption of free block",),
                    ),
                ),
                "double free": (
                    LARGE,
                    replace(BLANK, abort=("m: Double free of object",)),
                ),
                "bad instruction": (
                    LARGE,
                    replace(BLANK, exception="EXC_BAD_INSTRUCTION"),
                ),
                "sigill": (LARGE, replace(BLANK, signal="SIGILL")),
            }
        )

    def test_medium(self) -> None:
        self._check(
            {
                "null page": (MEDIUM, replace(BLANK, signal="SIGSEGV", subtype=_NULL)),
                "just under": (
                    MEDIUM,
                    replace(BLANK, signal="SIGBUS", subtype="x at 0xfff"),
                ),
                "no address": (MEDIUM, replace(BLANK, signal="SIGSEGV")),
                "breakpoint": (MEDIUM, replace(BLANK, exception="EXC_BREAKPOINT")),
                "sigtrap": (MEDIUM, replace(BLANK, signal="SIGTRAP")),
                "abort message": (
                    MEDIUM,
                    replace(BLANK, signal="SIGABRT", abort=("m: x",)),
                ),
                "guard": (
                    MEDIUM,
                    replace(BLANK, exception="EXC_GUARD", signal="SIGKILL"),
                ),
                "bare abort": (MEDIUM, replace(BLANK, signal="SIGABRT")),
                "unknown": (MEDIUM, BLANK),
            }
        )

    def test_small(self) -> None:
        self._check(
            {
                "sigkill": (SMALL, replace(BLANK, signal="SIGKILL")),
                "code signing": (
                    SMALL,
                    replace(
                        BLANK,
                        exception="EXC_BAD_ACCESS",
                        signal="SIGKILL",
                        subtype=_HIGH,
                    ),
                ),
                "self signal": (
                    SMALL,
                    replace(BLANK, signal="SIGTERM", symbols=("__kill",)),
                ),
                "hang": (SMALL, replace(BLANK, exception=HANG)),
            }
        )

    def test_large_rules_win_over_the_rest(self) -> None:
        row = replace(
            BLANK,
            signal="SIGKILL",
            abort=("m: AddressSanitizer: x",),
            symbols=("kill",),
        )
        self.assertEqual(cs_size.size_of(row), LARGE)

    def test_a_sanitizer_report_is_sized_by_its_tool_and_kind(self) -> None:
        cases: dict[str, tuple[str, Row]] = {
            "asan": (LARGE, _sanitizer("AddressSanitizer", "heap-buffer-overflow")),
            "ubsan": (LARGE, _sanitizer("UndefinedBehaviorSanitizer", "x")),
            "tsan": (LARGE, _sanitizer("ThreadSanitizer", "data")),
            "msan": (LARGE, _sanitizer("MemorySanitizer", "use-of-uninitialized")),
            "lsan": (LARGE, _sanitizer("LeakSanitizer", "detected")),
            "asan out of memory": (LARGE, _sanitizer("AddressSanitizer", _OOM)),
            "fuzzer timeout": (SMALL, _sanitizer("libFuzzer", "timeout")),
            "fuzzer out of memory": (SMALL, _sanitizer("libFuzzer", _OOM)),
            "fuzzer deadly signal": (MEDIUM, _sanitizer("libFuzzer", "deadly")),
            "other tool timeout": (MEDIUM, _sanitizer("SampleTool", "timeout")),
            "tool in any case": (MEDIUM, _sanitizer("addresssanitizer", "x")),
        }
        self._check(cases)

    def test_a_sanitizer_reports_own_text_never_sizes_it(self) -> None:
        # The kind is the report's text: a forged `.ips` word moves nothing.
        cases: dict[str, tuple[str, Row]] = {
            "kind hang": (MEDIUM, _sanitizer("SampleTool", HANG)),
            "kind bad instruction": (
                MEDIUM,
                _sanitizer("SampleTool", "EXC_BAD_INSTRUCTION"),
            ),
            "kind breakpoint": (MEDIUM, _sanitizer("libFuzzer", "EXC_BREAKPOINT")),
            "sanitizer frames": (
                MEDIUM,
                replace(_sanitizer("SampleTool", "x"), frames=UBSAN_FRAMES),
            ),
            "signal field": (
                MEDIUM,
                replace(_sanitizer("SampleTool", "x"), signal="SIGKILL"),
            ),
        }
        self._check(cases)

    def test_largest_picks_the_biggest_size(self) -> None:
        self.assertEqual(cs_size.largest((SMALL, LARGE, MEDIUM)), LARGE)
        self.assertEqual(cs_size.largest((SMALL, MEDIUM)), MEDIUM)
        self.assertEqual(cs_size.largest((SMALL,)), SMALL)

    def test_the_sizes_are_largest_first(self) -> None:
        self.assertEqual(cs_size.SIZES, (LARGE, MEDIUM, SMALL))


if __name__ == "__main__":
    unittest.main()

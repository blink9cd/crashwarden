"""Tests for cs_size: CVSS-style severity (Critical, High, Medium, Low) from one report."""

from __future__ import annotations

import dataclasses
import unittest
from dataclasses import replace
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_size  # noqa: E402 - needs the library path installed above
from _cs_dump_fixtures import windows_dump  # noqa: E402 - as above
from cs_access import EXEC, READ, WRITE  # noqa: E402 - as above
from cs_dump_row import row_from_dump  # noqa: E402 - as above
from cs_kernel_dump import WindowsKernelDumpRow  # noqa: E402 - as above
from cs_minidump import parse_minidump  # noqa: E402 - as above
from cs_panic import PANIC_EXCEPTION, PanicRow  # noqa: E402 - as above
from cs_party import APPLE, MICROSOFT, THIRD_PARTY  # noqa: E402 - as above
from cs_row import HANG, Row, SanitizerRow  # noqa: E402 - as above
from cs_size import CRITICAL, HIGH, LOW, MEDIUM  # noqa: E402 - as above
from test_cs_error import BLANK, UBSAN_FRAMES  # noqa: E402 - as above

_HIGH = "KERN_INVALID_ADDRESS at 0x00006000041a2010"
_NULL = "KERN_INVALID_ADDRESS at 0x0000000000000010"
_OOM = "out-of-memory"


def _sanitizer(tool: str, kind: str, *, party: str = THIRD_PARTY) -> SanitizerRow:
    """A sanitizer report's row: its tool as the termination and its kind as exception."""
    fields = {f.name: getattr(BLANK, f.name) for f in dataclasses.fields(BLANK)}
    fields.update(file="a.sanitizer", termination=tool, exception=kind, party=party)
    return SanitizerRow(**fields)


def _windows(code: int, *parameters: int, path: str = r"C:\App\a.exe") -> Row:
    """The row of an invented Windows dump with this exception and these parameters."""
    data = windows_dump(
        code=code,
        parameters=parameters,
        modules=((path, 0x1_4000_0000, 0x10_0000),),
    )
    return row_from_dump("a.dmp", parse_minidump(data))


def _panic() -> PanicRow:
    """A minimal Apple kernel panic row."""
    fields = {f.name: getattr(BLANK, f.name) for f in dataclasses.fields(BLANK)}
    fields.update(
        file="panic-full.ips",
        process="kernel",
        exception=PANIC_EXCEPTION,
        party=APPLE,
    )
    return PanicRow(**fields)


def _kernel_dump(bugcheck_code: int) -> WindowsKernelDumpRow:
    """A minimal Windows kernel dump row with `bugcheck_code`."""
    fields = {f.name: getattr(BLANK, f.name) for f in dataclasses.fields(BLANK)}
    fields.update(file="010126-1234-01.dmp", process="ntoskrnl.exe", party=MICROSOFT)
    return WindowsKernelDumpRow(**fields, bugcheck_code=bugcheck_code, dump_type=1)


class SizeTest(unittest.TestCase):
    def _check(self, cases: dict[str, tuple[str, Row]]) -> None:
        for label, (size, row) in cases.items():
            with self.subTest(label):
                self.assertEqual(cs_size.size_of(row), size)

    def test_critical(self) -> None:
        self._check(
            {
                "segv high exec": (
                    CRITICAL,
                    replace(BLANK, signal="SIGSEGV", subtype=_HIGH, access=EXEC),
                ),
                "segv high write": (
                    CRITICAL,
                    replace(BLANK, signal="SIGSEGV", subtype=_HIGH, access=WRITE),
                ),
                "first-party apple high segv": (
                    CRITICAL,
                    replace(
                        BLANK,
                        signal="SIGSEGV",
                        subtype=_HIGH,
                        access=READ,
                        party=APPLE,
                    ),
                ),
                "first-party apple heap corruption": (
                    CRITICAL,
                    replace(
                        BLANK,
                        signal="SIGABRT",
                        abort=("m: memory corruption of free block",),
                        party=APPLE,
                    ),
                ),
                "first-party microsoft bad instruction": (
                    CRITICAL,
                    replace(BLANK, exception="EXC_BAD_INSTRUCTION", party=MICROSOFT),
                ),
            }
        )

    def test_high(self) -> None:
        self._check(
            {
                "segv high": (HIGH, replace(BLANK, signal="SIGSEGV", subtype=_HIGH)),
                "segv high read": (
                    HIGH,
                    replace(BLANK, signal="SIGSEGV", subtype=_HIGH, access=READ),
                ),
                "bus high": (
                    HIGH,
                    replace(BLANK, signal="SIGBUS", subtype="x at 0x1000"),
                ),
                "asan": (
                    HIGH,
                    replace(
                        BLANK, abort=("libclang_rt: ERROR: AddressSanitizer: overflow",)
                    ),
                ),
                "ubsan": (
                    HIGH,
                    replace(BLANK, abort=("x: UndefinedBehaviorSanitizer: y",)),
                ),
                "tsan": (
                    HIGH,
                    replace(BLANK, abort=("x: ThreadSanitizer: data race",)),
                ),
                "sanitizer only in the stack": (
                    HIGH,
                    replace(
                        BLANK,
                        signal="SIGABRT",
                        abort=("libsystem_c.dylib: abort() called",),
                        frames=UBSAN_FRAMES,
                    ),
                ),
                "msan": (
                    HIGH,
                    replace(BLANK, abort=("x: MemorySanitizer: use-of-uninitialized",)),
                ),
                "lsan": (
                    HIGH,
                    replace(BLANK, abort=("x: LeakSanitizer: detected memory leaks",)),
                ),
                "freed checksum": (
                    HIGH,
                    replace(
                        BLANK,
                        abort=("m: incorrect checksum for freed object 0x1",),
                    ),
                ),
                "heap": (
                    HIGH,
                    replace(
                        BLANK,
                        signal="SIGABRT",
                        abort=("m: memory corruption of free block",),
                    ),
                ),
                "double free": (
                    HIGH,
                    replace(BLANK, abort=("m: Double free of object",)),
                ),
                "bad instruction": (
                    HIGH,
                    replace(BLANK, exception="EXC_BAD_INSTRUCTION"),
                ),
                "sigill": (HIGH, replace(BLANK, signal="SIGILL")),
            }
        )

    def test_medium(self) -> None:
        self._check(
            {
                "null page": (MEDIUM, replace(BLANK, signal="SIGSEGV", subtype=_NULL)),
                "null page write": (
                    MEDIUM,
                    replace(BLANK, signal="SIGSEGV", subtype=_NULL, access=WRITE),
                ),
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
                "first-party null page stays medium": (
                    MEDIUM,
                    replace(BLANK, signal="SIGSEGV", subtype=_NULL, party=APPLE),
                ),
            }
        )

    def test_low(self) -> None:
        self._check(
            {
                "sigkill": (LOW, replace(BLANK, signal="SIGKILL")),
                "code signing": (
                    LOW,
                    replace(
                        BLANK,
                        exception="EXC_BAD_ACCESS",
                        signal="SIGKILL",
                        subtype=_HIGH,
                    ),
                ),
                "self signal": (
                    LOW,
                    replace(BLANK, signal="SIGTERM", symbols=("__kill",)),
                ),
                "hang": (LOW, replace(BLANK, exception=HANG)),
            }
        )

    def test_high_rules_win_over_the_rest(self) -> None:
        row = replace(
            BLANK,
            signal="SIGKILL",
            abort=("m: AddressSanitizer: x",),
            symbols=("kill",),
        )
        self.assertEqual(cs_size.size_of(row), HIGH)

    def test_a_sanitizer_report_is_sized_by_its_tool_and_kind(self) -> None:
        cases: dict[str, tuple[str, Row]] = {
            "asan": (HIGH, _sanitizer("AddressSanitizer", "heap-buffer-overflow")),
            "asan first-party": (
                CRITICAL,
                _sanitizer("AddressSanitizer", "heap-buffer-overflow", party=APPLE),
            ),
            "ubsan": (HIGH, _sanitizer("UndefinedBehaviorSanitizer", "x")),
            "tsan": (HIGH, _sanitizer("ThreadSanitizer", "data")),
            "msan": (HIGH, _sanitizer("MemorySanitizer", "use-of-uninitialized")),
            "lsan": (HIGH, _sanitizer("LeakSanitizer", "detected")),
            "asan out of memory": (HIGH, _sanitizer("AddressSanitizer", _OOM)),
            "fuzzer timeout": (LOW, _sanitizer("libFuzzer", "timeout")),
            "fuzzer out of memory": (LOW, _sanitizer("libFuzzer", _OOM)),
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

    def test_a_windows_dump_is_sized_by_its_exception(self) -> None:
        access, fail_fast = 0xC000_0005, 0xC000_0409
        ms_path = r"C:\Windows\System32\svchost.exe"
        cases: dict[str, tuple[str, Row]] = {
            "illegal instruction": (HIGH, _windows(0xC000_001D)),
            "illegal instruction first-party": (
                CRITICAL,
                _windows(0xC000_001D, path=ms_path),
            ),
            "heap corruption": (HIGH, _windows(0xC000_0374, 1)),
            "stack cookie": (CRITICAL, _windows(fail_fast, 2)),
            "other fail-fast reason": (MEDIUM, _windows(fail_fast, 0x20)),
            "fail-fast with no reason": (MEDIUM, _windows(fail_fast)),
            "fail-fast exception": (MEDIUM, _windows(0xC000_0602, 2)),
            "access read past null page": (HIGH, _windows(access, 0, 0x1000)),
            "access write past null page": (CRITICAL, _windows(access, 1, 0x1000)),
            "access exec past null page": (CRITICAL, _windows(access, 8, 0x1000)),
            "access read first-party past null page": (
                CRITICAL,
                _windows(access, 0, 0x1000, path=ms_path),
            ),
            "access in the null page": (MEDIUM, _windows(access, 1, 0xFFF)),
            "access at no stated address": (MEDIUM, _windows(access, 1)),
            "a large first parameter": (MEDIUM, _windows(access, 0x1000, 0)),
            "page not read in": (MEDIUM, _windows(0xC000_0006, 0, 0x1000)),
            "breakpoint": (MEDIUM, _windows(0x8000_0003)),
            "unnamed code": (MEDIUM, _windows(0x99)),
        }
        self._check(cases)

    def test_a_kernel_panic_is_always_critical(self) -> None:
        self.assertEqual(cs_size.size_of(_panic()), CRITICAL)

    def test_a_windows_kernel_dump_is_sized_by_its_bugcheck(self) -> None:
        critical_codes = (
            0xA,
            0x19,
            0x1A,
            0x1E,
            0x3B,
            0x3D,
            0x50,
            0x7E,
            0xC2,
            0xC5,
            0xD1,
            0x139,
        )
        medium_codes = (0x9F, 0x116, 0x117, 0x124, 0x133, 0x141, 0x15F, 0x999)
        cases: dict[str, tuple[str, Row]] = {
            **{
                f"critical 0x{code:X}": (CRITICAL, _kernel_dump(code))
                for code in critical_codes
            },
            **{
                f"medium 0x{code:X}": (MEDIUM, _kernel_dump(code))
                for code in medium_codes
            },
        }
        self._check(cases)

    def test_largest_picks_the_biggest_size(self) -> None:
        self.assertEqual(cs_size.largest((LOW, CRITICAL, HIGH, MEDIUM)), CRITICAL)
        self.assertEqual(cs_size.largest((LOW, HIGH, MEDIUM)), HIGH)
        self.assertEqual(cs_size.largest((LOW, MEDIUM)), MEDIUM)
        self.assertEqual(cs_size.largest((LOW,)), LOW)

    def test_the_sizes_are_largest_first(self) -> None:
        self.assertEqual(cs_size.SIZES, (CRITICAL, HIGH, MEDIUM, LOW))


if __name__ == "__main__":  # pragma: no cover - the suite runs under unittest discovery
    unittest.main()

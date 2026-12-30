"""Tests for cs_windows and Windows dump rows: every dump, name, and path invented."""

from __future__ import annotations

import time
import unittest
from dataclasses import replace
from pathlib import Path
from typing import Any

import _cs_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_windows  # noqa: E402 - needs the library path installed above
from _cs_dump_fixtures import (  # noqa: E402 - as above
    RAISED_PC,
    WINDOWS_MODULES,
    WINDOWS_STAMP,
    dump_bytes,
    windows_dump,
)
from cs_access import EXEC, READ, UNKNOWN, WRITE  # noqa: E402 - as above
from cs_dump_row import row_from_dump  # noqa: E402 - as above
from cs_group import drop_twin_dumps, signature_id  # noqa: E402 - as above
from cs_minidump import (  # noqa: E402 - as above
    SIMULATED,
    SIMULATED_CODE,
    Minidump,
    parse_minidump,
)
from cs_row import Row, WindowsDumpRow  # noqa: E402 - as above

_ACCESS_VIOLATION = 0xC000_0005
_FAIL_FAST = 0xC000_0409
_CLR = 0xE043_4352
_CPP = 0xE06D_7363
_FAIL_FAST_EXCEPTION = 0xC000_0602
_CRASHPAD_SIMULATED = 0x0517_A7ED
#: The main module's stamp and size as a coarse signature takes them.
_BUILD = f"{WINDOWS_STAMP:x}-100000"
_NAMES = {
    0xC000_0005: "ACCESS_VIOLATION",
    0xC000_0006: "IN_PAGE_ERROR",
    0xC000_001D: "ILLEGAL_INSTRUCTION",
    0xC000_0094: "INTEGER_DIVIDE_BY_ZERO",
    0xC000_00FD: "STACK_OVERFLOW",
    0xC000_0374: "HEAP_CORRUPTION",
    0xC000_0409: "FAIL_FAST",
    0xC000_0602: "FAIL_FAST_EXCEPTION",
    0x8000_0003: "BREAKPOINT",
    0xE043_4352: "CLR_EXCEPTION",
    0xE06D_7363: "CPP_EXCEPTION",
    0x0CCA_11ED: "CRASHPAD_TRIGGERED",
    _CRASHPAD_SIMULATED: SIMULATED,
}


def _with_library(path: str) -> dict[str, Any]:
    """Options adding a last module at `path`, 0x3000 bytes, whose build stamp is 0xAB."""
    return {
        "modules": (*WINDOWS_MODULES, (path, 0x7FF_2000_0000, 0x3000)),
        "stamps": (WINDOWS_STAMP, 0, 0, 0xAB),
    }


def _parsed(**options: Any) -> Minidump:
    """The invented Windows dump, parsed."""
    return parse_minidump(windows_dump(**options))


def _row(**options: Any) -> Row:
    """The row of the invented Windows dump."""
    return row_from_dump("x.dmp", _parsed(**options))


def _signed(**options: Any) -> str:
    """The signature of the invented Windows dump."""
    return signature_id(_row(**options))


class HelpersTest(unittest.TestCase):
    def test_only_the_windows_platform_is_windows(self) -> None:
        self.assertTrue(cs_windows.is_windows(_parsed()))
        self.assertFalse(cs_windows.is_windows(parse_minidump(dump_bytes())))
        self.assertFalse(cs_windows.is_windows(_parsed(omit=frozenset({7}))))

    def test_every_named_code(self) -> None:
        for code, name in _NAMES.items():
            with self.subTest(name=name):
                self.assertEqual(cs_windows.exception_name(code), name)

    def test_other_codes_are_hex_a_mach_type_included(self) -> None:
        self.assertEqual(cs_windows.exception_name(1), "0x1")
        self.assertEqual(cs_windows.exception_name(0xC000_0135), "0xc0000135")

    def test_the_mac_marker_means_nothing_on_windows(self) -> None:
        self.assertEqual(cs_windows.exception_name(SIMULATED_CODE), "0x43507378")

    def test_basename_splits_on_either_separator(self) -> None:
        cases = {
            "C:\\Apps\\sample.exe": "sample.exe",
            "C:/Apps/sample.exe": "sample.exe",
            "C:\\Apps/sample.exe": "sample.exe",
            "sample.exe": "sample.exe",
            "C:\\Apps\\": "?",
            "": "?",
        }
        for path, name in cases.items():
            with self.subTest(path=path):
                self.assertEqual(cs_windows.basename(path), name)

    def test_access_is_the_first_parameter(self) -> None:
        for code in (_ACCESS_VIOLATION, 0xC000_0006):
            for value, access in ((0, READ), (1, WRITE), (8, EXEC), (2, UNKNOWN)):
                with self.subTest(code=code, value=value):
                    dump = _parsed(code=code, parameters=(value, 0x10))
                    self.assertEqual(cs_windows.access(dump), access)

    def test_access_is_unknown_without_a_parameter_or_for_another_code(self) -> None:
        self.assertEqual(cs_windows.access(_parsed(parameters=())), UNKNOWN)
        fail_fast = _parsed(code=_FAIL_FAST, parameters=(1,))
        self.assertEqual(cs_windows.access(fail_fast), UNKNOWN)

    def test_coarse_frames(self) -> None:
        for frame in (
            "?",
            "?:+0x1",
            "ntdll.dll:+0x1",
            "KERNELBASE.dll:+0x1",
            "KERNEL32.DLL:+0x1",
            "ucrtbase.dll:+0x1",
            "combase.dll:+0x1",
            "ucrtbased.dll:+0x1",
            "msvcrt.dll:+0x1",
            "clr.dll:+0x1",
            "coreclr.dll:+0x1",
            "VCRUNTIME140_1.dll:+0x1",
            "MSVCP140.dll:+0x1",
        ):
            with self.subTest(frame=frame):
                self.assertTrue(cs_windows.is_coarse(frame))
        for frame in (
            "sample.exe:+0x1",
            "ntdll.dll.exe:+0x1",
            "myntdll.dll:+0x1",
            "myvcruntime140.dll:+0x1",
            "clrjit.dll:+0x1",
        ):
            with self.subTest(frame=frame):
                self.assertFalse(cs_windows.is_coarse(frame))

    def test_discriminator(self) -> None:
        coarse = "ntdll.dll:+0x1"
        for code in (_FAIL_FAST, _CLR):
            dump = _parsed(code=code, parameters=(0x1F, 2))
            self.assertEqual(
                cs_windows.discriminator(dump, coarse), ("0x1f", _BUILD, "")
            )
        empty = _parsed(code=_FAIL_FAST, parameters=())
        self.assertEqual(cs_windows.discriminator(empty, coarse), ("", _BUILD, ""))
        other = _parsed(code=_CPP, parameters=(0x1F,))
        self.assertEqual(cs_windows.discriminator(other, coarse), ("", _BUILD, ""))
        self.assertEqual(cs_windows.discriminator(other, "sample.exe:+0x1"), ())

    def test_discriminator_without_modules_is_still_not_empty(self) -> None:
        dump = _parsed(omit=frozenset({4}))
        self.assertEqual(cs_windows.discriminator(dump, "?"), ("", "", ""))

    def test_every_fail_fast_is_coarse_wherever_it_was_raised(self) -> None:
        own = "sample.exe:+0x1"
        for code, reason in ((_FAIL_FAST, "0x7"), (_FAIL_FAST_EXCEPTION, "")):
            with self.subTest(code=code):
                dump = _parsed(code=code, parameters=(7,))
                extra = cs_windows.discriminator(dump, own)
                self.assertEqual(extra, (reason, _BUILD, ""))

    def test_the_programs_own_library_gives_its_build(self) -> None:
        # Windows names ignore case, and a path may use either separator.
        for path in (
            "C:\\Apps\\Sample 1.0\\sample.dll",
            "c:/apps/sample 1.0/SAMPLE.DLL",
        ):
            with self.subTest(path=path):
                dump = _parsed(**_with_library(path))
                extra = cs_windows.discriminator(dump, "?")
                self.assertEqual(extra, ("", _BUILD, "ab-3000"))

    def test_no_other_library_gives_a_build(self) -> None:
        for path in (
            "C:\\Windows\\System32\\sample.dll",
            "C:\\Apps\\Sample 1.0\\plugins\\sample.dll",
            "C:\\Apps\\Sample 1.0\\hosted.dll",
            "C:\\Apps\\Sample 1.0\\sample.exe.dll",
            "sample.dll",
        ):
            with self.subTest(path=path):
                dump = _parsed(**_with_library(path))
                extra = cs_windows.discriminator(dump, "?")
                self.assertEqual(extra, ("", _BUILD, ""))

    def test_a_program_in_no_stated_folder_has_no_library(self) -> None:
        names = (("sample.exe", 0x1000, 0x1000), ("sample.dll", 0x2000, 0x1000))
        dump = _parsed(modules=names)
        extra = cs_windows.discriminator(dump, "?")
        self.assertEqual(extra, ("", f"{WINDOWS_STAMP:x}-1000", ""))

    def test_a_program_with_no_suffix_still_has_its_library(self) -> None:
        names = (
            ("C:\\Apps\\sample", 0x1000, 0x1000),
            ("C:\\Apps\\sample.dll", 0x2000, 0x20),
        )
        dump = _parsed(modules=names, stamps=(1, 2))
        self.assertEqual(cs_windows.discriminator(dump, "?"), ("", "1-1000", "2-20"))

    def test_a_library_run_as_the_program_is_not_its_own_library(self) -> None:
        dump = _parsed(modules=(("C:\\Apps\\sample.dll", 0x1000, 0x1000),))
        extra = cs_windows.discriminator(dump, "?")
        self.assertEqual(extra, ("", f"{WINDOWS_STAMP:x}-1000", ""))


class WindowsRowTest(unittest.TestCase):
    def test_fields(self) -> None:
        row = _row(parameters=(1, 0x10))
        assert isinstance(row, WindowsDumpRow)
        self.assertEqual((row.parameters, row.created), (("0x1", "0x10"), ""))
        self.assertEqual((row.process, row.path), ("sample.exe", WINDOWS_MODULES[0][0]))
        self.assertEqual(row.exception, "ACCESS_VIOLATION")
        self.assertEqual(row.frames, ("sample.exe:+0x2040",))
        self.assertEqual((row.access, row.pid), (WRITE, "4242"))
        self.assertEqual((row.signed_extra, row.coarse), ((), False))

    def test_no_misc_info_gives_no_pid(self) -> None:
        self.assertEqual(_row(pid=None).pid, "")

    def test_process_id_zero_counts_as_missing(self) -> None:
        self.assertEqual(_row(pid=0).pid, "")

    def test_the_create_time_is_carried_as_text(self) -> None:
        row = _row(created=77)
        assert isinstance(row, WindowsDumpRow)
        self.assertEqual(row.created, "77")

    def test_a_coarse_row(self) -> None:
        row = _row(pc=RAISED_PC, code=_FAIL_FAST, parameters=(5,))
        self.assertEqual(row.frames, ("KERNELBASE.dll:+0x1234",))
        self.assertEqual((row.signed_extra, row.coarse), (("0x5", _BUILD, ""), True))

    def test_a_32_bit_dump_signs_by_the_exception_address(self) -> None:
        row = _row(arch=0, address=0x1_4000_3000)
        self.assertEqual(row.frames, ("sample.exe:+0x3000",))
        self.assertFalse(row.coarse)

    def test_the_address_is_only_a_fallback(self) -> None:
        self.assertEqual(_row(address=RAISED_PC).frames, ("sample.exe:+0x2040",))
        # A known program counter outside every module is not replaced by the address.
        self.assertEqual(_row(pc=0x10, address=0x1_4000_3000).frames, ("?",))

    def test_a_mac_dump_keeps_its_reading(self) -> None:
        options: dict[str, Any] = {
            "code": _ACCESS_VIOLATION,
            "parameters": (1,),
            "pid": 7,
            "arch": 0,
        }
        row = row_from_dump("x.dmp", parse_minidump(dump_bytes(**options)))
        self.assertNotIsInstance(row, WindowsDumpRow)
        self.assertEqual((row.exception, row.frames), ("0xc0000005", ("?",)))
        self.assertEqual((row.pid, row.access, row.coarse), ("", UNKNOWN, False))


class WindowsSignatureTest(unittest.TestCase):
    def test_the_signature_ignores_the_case_windows_ignores(self) -> None:
        def modules(program: str, library: str) -> tuple[tuple[str, int, int], ...]:
            return (
                (f"C:\\Apps\\{program}", 0x1_4000_0000, 0x10_0000),
                (f"C:\\Apps\\{library}", 0x7FF_0000_0000, 0x20_0000),
            )

        mixed = _row(modules=modules("App.exe", "Engine.dll"), pc=RAISED_PC)
        upper = _row(modules=modules("APP.EXE", "ENGINE.DLL"), pc=RAISED_PC)
        self.assertEqual(signature_id(mixed), signature_id(upper))
        # What is shown keeps the dump's own spelling.
        self.assertEqual((mixed.process, upper.process), ("App.exe", "APP.EXE"))
        self.assertEqual(upper.frames, ("ENGINE.DLL:+0x1234",))

    def test_names_windows_tells_apart_stay_apart(self) -> None:
        # str.casefold would merge both pairs, and merging hides a new bug.
        for one, other in (
            ("stra\N{LATIN SMALL LETTER SHARP S}e.exe", "strasse.exe"),
            ("\N{LATIN SMALL LETTER LONG S}ample.exe", "sample.exe"),
        ):
            with self.subTest(one=one):
                self.assertNotEqual(
                    cs_windows.fold_name(one), cs_windows.fold_name(other)
                )
        self.assertEqual(
            cs_windows.fold_name("\N{LATIN SMALL LETTER E WITH ACUTE}.exe"),
            cs_windows.fold_name("\N{LATIN CAPITAL LETTER E WITH ACUTE}.EXE"),
        )

    def test_the_longest_names_fold_quickly(self) -> None:
        # A dump picks its names, and every session start folds each of them.
        for letter in ("a", "\N{GREEK SMALL LETTER ALPHA}"):
            name = letter * 4096
            cs_windows.fold_name(name)
            began = time.thread_time()
            for _ in range(1000):
                cs_windows.fold_name(name)
            self.assertLess(time.thread_time() - began, 0.6, letter)

    def test_a_mac_dump_still_signs_by_case(self) -> None:
        def signed(name: str) -> str:
            dump = dump_bytes(modules=((name, 0x1_0000_0000, 0x10_0000),))
            return signature_id(row_from_dump("x.dmp", parse_minidump(dump)))

        self.assertNotEqual(signed("/opt/Sample"), signed("/opt/sample"))

    def test_twins_may_spell_the_program_in_two_cases(self) -> None:
        first = _row(pid=7)
        second = replace(first, file="y.dmp", process="SAMPLE.EXE")
        self.assertEqual(drop_twin_dumps([first, second]), [first])

    def test_an_app_version_in_the_folder_does_not_move_the_signature(self) -> None:
        moved = (("C:\\Apps\\Sample 2.0\\sample.exe", *WINDOWS_MODULES[0][1:]),)
        self.assertEqual(_signed(), _signed(modules=moved + WINDOWS_MODULES[1:]))

    def test_two_fail_fast_reasons_are_two_signatures(self) -> None:
        first = _signed(pc=RAISED_PC, code=_FAIL_FAST, parameters=(5,))
        second = _signed(pc=RAISED_PC, code=_FAIL_FAST, parameters=(7,))
        self.assertNotEqual(first, second)

    def test_a_fail_fast_in_the_program_signs_by_its_reason(self) -> None:
        # A module's own stack-cookie and abort routines fail fast at one fixed offset.
        same = {_signed(code=_FAIL_FAST, parameters=(2, extra)) for extra in (1, 9)}
        other = _signed(code=_FAIL_FAST, parameters=(7,))
        self.assertEqual(len(same), 1)
        self.assertNotIn(other, same)

    def test_a_new_build_of_the_programs_library_is_a_new_signature(self) -> None:
        library = _with_library("C:\\Apps\\Sample 1.0\\sample.dll")
        first = _signed(pc=RAISED_PC, **library)
        library["stamps"] = (WINDOWS_STAMP, 0, 0, 0xAC)
        self.assertNotEqual(first, _signed(pc=RAISED_PC, **library))

    def test_two_builds_differ_only_in_a_coarse_frame(self) -> None:
        stamps = ((1,), (2,))
        coarse = {_signed(pc=RAISED_PC, stamps=stamp) for stamp in stamps}
        plain = {_signed(stamps=stamp) for stamp in stamps}
        self.assertEqual((len(coarse), len(plain)), (2, 1))


if __name__ == "__main__":
    unittest.main()

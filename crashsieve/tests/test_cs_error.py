"""Tests for cs_error: the OS family, the fault address, and a report's error line."""

from __future__ import annotations

import unittest
from dataclasses import replace
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

import _cs_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_error  # noqa: E402 - needs the library path installed above
from cs_row import HANG, Row  # noqa: E402 - as above

#: An invented row with every field the error line reads empty.
BLANK = Row(
    file="a.ips",
    time="",
    process="sampleapp",
    path="",
    parent="",
    responsible="",
    exception="",
    signal="",
    subtype="",
    termination="",
    abort=(),
    thread="",
    frames=(),
    build="",
    os_version="",
    symbols=(),
)
#: A UBSan abort's top frames as a real report keeps them: libc's abort, then the runtime.
UBSAN_FRAMES = (
    "libsystem_kernel.dylib:__pthread_kill",
    "libsystem_pthread.dylib:pthread_kill",
    "libsystem_c.dylib:abort",
    "libclang_rt.ubsan_osx_dynamic.dylib:__sanitizer::Abort()",
    "libclang_rt.ubsan_osx_dynamic.dylib:__sanitizer::Die()",
)


class OsFamilyTest(unittest.TestCase):
    def test_each_family_and_its_spellings(self) -> None:
        cases = {
            "macOS 11.2 (20D64)": "macOS",
            "Mac OS X 10.15.7 (19H2)": "macOS",
            "iPhone OS 14.4 (18D52)": "iOS",
            "iPadOS 14.4 (18D52)": "iOS",
            "iOS 14.4": "iOS",
            "tvOS 14.4 (18K802)": "tvOS",
            # The spellings real device reports carry in their header.
            "Apple TVOS 17.1 (21K69)": "tvOS",
            "Watch OS 10.1 (21S71)": "watchOS",
            "watchOS 7.3 (18S178)": "watchOS",
            "visionOS 1.0 (21N305)": "visionOS",
            "xrOS 1.0": "visionOS",
            "macOS": "macOS",
            "Linux 5.10": "Other",
            "": "Other",
            "macOSX 1": "Other",
            " macOS 11": "Other",
        }
        for version, family in cases.items():
            with self.subTest(version=version):
                self.assertEqual(cs_error.os_family(version), family)

    def test_the_families_are_in_page_order_with_other_last(self) -> None:
        self.assertEqual(
            cs_error.OS_FAMILIES,
            ("macOS", "iOS", "tvOS", "watchOS", "visionOS", "Other"),
        )

    # Property: any text maps to one of the families, and never raises.
    @given(st.text(max_size=40))
    def test_fuzz_os_family(self, value: str) -> None:
        self.assertIn(cs_error.os_family(value), cs_error.OS_FAMILIES)


class FaultAddressTest(unittest.TestCase):
    def test_the_address_after_at(self) -> None:
        cases = {
            "KERN_INVALID_ADDRESS at 0x00006000041a2010": 0x6000041A2010,
            "KERN_INVALID_ADDRESS at 0x0000000000000010": 0x10,
            "KERN_PROTECTION_FAILURE at 0xABC": 0xABC,
            "KERN_INVALID_ADDRESS": None,
            "at 0x": None,
            "": None,
            "at 0x12345678901234567": None,
        }
        for subtype, address in cases.items():
            with self.subTest(subtype=subtype):
                self.assertEqual(cs_error.fault_address(subtype), address)

    # Property: any text gives None or a non-negative address of at most 64 bits.
    @given(st.text(max_size=60) | st.from_regex(r"at 0x[0-9a-fA-F]{1,20}"))
    def test_fuzz_fault_address(self, value: str) -> None:
        address = cs_error.fault_address(value)
        if address is not None:
            self.assertTrue(0 <= address < 2**64)


class SelfSignalTest(unittest.TestCase):
    def test_a_kill_on_top_without_abort_is_self_signaled(self) -> None:
        for top in sorted(cs_error.KILL_SYMBOLS):
            with self.subTest(top=top):
                self.assertTrue(cs_error.self_signaled((top, "sample_quit", "main")))

    def test_an_abort_beneath_or_another_top_is_not(self) -> None:
        for symbols in (
            ("__pthread_kill", "pthread_kill", "abort", "main"),
            ("sample_quit", "kill"),
            ("", "kill"),
            (),
        ):
            with self.subTest(symbols=symbols):
                self.assertFalse(cs_error.self_signaled(symbols))


class ErrorLineTest(unittest.TestCase):
    def test_the_short_error_joins_exception_and_signal(self) -> None:
        self.assertEqual(
            cs_error.short_error("EXC_BAD_ACCESS", "SIGSEGV"),
            "EXC_BAD_ACCESS / SIGSEGV",
        )
        self.assertEqual(cs_error.short_error(HANG, ""), HANG)
        self.assertEqual(cs_error.short_error("", "SIGKILL"), "SIGKILL")
        self.assertEqual(cs_error.short_error("", ""), "")

    def test_the_subtype_comes_first(self) -> None:
        row = replace(
            BLANK,
            subtype="KERN_INVALID_ADDRESS at 0x10",
            abort=("libsample.dylib: a message",),
            signal="SIGKILL",
        )
        self.assertEqual(cs_error.error_detail(row), "KERN_INVALID_ADDRESS at 0x10")

    def test_the_exception_reason_beats_the_generic_abort_message(self) -> None:
        row = replace(
            BLANK,
            reason="SampleException: bad selector",
            abort=("libsystem_c.dylib: abort() called",),
        )
        self.assertEqual(cs_error.error_detail(row), "SampleException: bad selector")

    def test_the_subtype_and_a_stack_sanitizer_beat_the_reason(self) -> None:
        with_subtype = replace(BLANK, reason="X: y", subtype="KERN_INVALID_ADDRESS")
        self.assertEqual(cs_error.error_detail(with_subtype), "KERN_INVALID_ADDRESS")
        sanitized = replace(BLANK, reason="X: y", frames=UBSAN_FRAMES)
        self.assertEqual(
            cs_error.error_detail(sanitized),
            "UndefinedBehaviorSanitizer stopped the process",
        )

    def test_then_the_first_abort_message(self) -> None:
        row = replace(BLANK, abort=("libsample.dylib: one", "libsample.dylib: two"))
        self.assertEqual(cs_error.error_detail(row), "libsample.dylib: one")

    def test_a_sanitizer_in_the_stack_beats_a_generic_abort_message(self) -> None:
        """A sanitizer that aborts through libc leaves only "abort() called" in asi."""
        row = replace(
            BLANK,
            signal="SIGABRT",
            abort=("libsystem_c.dylib: abort() called",),
            frames=UBSAN_FRAMES,
        )
        self.assertEqual(
            cs_error.error_detail(row), "UndefinedBehaviorSanitizer stopped the process"
        )

    def test_an_abort_message_naming_its_sanitizer_is_kept(self) -> None:
        message = "libclang_rt: ERROR: AddressSanitizer: heap-use-after-free"
        row = replace(BLANK, abort=(message,), frames=UBSAN_FRAMES)
        self.assertEqual(cs_error.error_detail(row), message)

    def test_the_stack_sanitizer_names_each_runtime(self) -> None:
        for image, name in (
            ("libclang_rt.asan_osx_dynamic.dylib", "AddressSanitizer"),
            ("libclang_rt.ubsan_osx_dynamic.dylib", "UndefinedBehaviorSanitizer"),
            ("libclang_rt.tsan_osx_dynamic.dylib", "ThreadSanitizer"),
            ("libclang_rt.lsan_osx_dynamic.dylib", "LeakSanitizer"),
            ("libclang_rt.msan.so", "MemorySanitizer"),
        ):
            with self.subTest(image=image):
                frames = ("libsystem_c.dylib:abort", f"{image}:__sanitizer::Die()")
                self.assertEqual(cs_error.stack_sanitizer(frames), name)
        self.assertEqual(cs_error.stack_sanitizer(("libsample.dylib:main",)), "")
        self.assertEqual(cs_error.stack_sanitizer(()), "")

    def test_then_a_self_signal_then_a_system_kill(self) -> None:
        own = replace(BLANK, signal="SIGKILL", symbols=("kill", "main"))
        self.assertEqual(cs_error.error_detail(own), cs_error.SENT_BY_ITSELF)
        killed = replace(BLANK, signal="SIGKILL")
        self.assertEqual(cs_error.error_detail(killed), cs_error.KILLED_BY_SYSTEM)

    def test_otherwise_there_is_no_detail(self) -> None:
        self.assertEqual(cs_error.error_detail(replace(BLANK, signal="SIGTRAP")), "")

    def test_the_sample_stack_skips_unknown_frames_and_stops_at_its_cap(self) -> None:
        frames = tuple(f"lib:f{i}" for i in range(8))
        symbols = ("", *(f"f{i}" for i in range(1, 8)))
        row = replace(BLANK, frames=frames, symbols=symbols)
        self.assertEqual(
            cs_error.sample_stack(row), frames[1 : 1 + cs_error.STACK_FRAMES]
        )

    def test_launched_by_is_a_different_responsible_process(self) -> None:
        self.assertEqual(
            cs_error.launched_by(replace(BLANK, responsible="sampleterm")),
            "sampleterm",
        )
        same = replace(BLANK, responsible=BLANK.process)
        self.assertEqual(cs_error.launched_by(same), "")
        self.assertEqual(cs_error.launched_by(BLANK), "")


if __name__ == "__main__":
    unittest.main()

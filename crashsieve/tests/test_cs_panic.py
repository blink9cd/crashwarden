"""Tests for cs_panic: Apple bug_type 210 and .panic kernel panic parsing and capture refusal."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

import _cs_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import cs_libs

# cs_panic imports cs_row / ips_parse; install shared libs so this suite imports cleanly
# when run standalone in a fresh interpreter.
cs_libs.install(Path(cs_libs.__file__))

import cs_capture  # noqa: E402 - needs the library path installed above
import cs_collect  # noqa: E402 - as above
import cs_group  # noqa: E402 - as above
import cs_panic  # noqa: E402 - as above
import cs_row  # noqa: E402 - as above
from _cs_cli_harness import CliCase  # noqa: E402 - as above
from _cs_fixtures import report_bytes, write_report  # noqa: E402 - as above
from cs_capture import CaptureError  # noqa: E402 - as above
from cs_panic import (  # noqa: E402 - as above
    PANIC_BUG_TYPE,
    PanicRow,
    is_panic_header,
    panic_row_from_body,
    panic_row_from_file,
    parse_panic_string,
)
from cs_row import MAX_REASON_CHARS, Unreadable  # noqa: E402 - as above

SAMPLE_PANIC_STRING = """\
panic(cpu 2 caller 0xfffffe0012345678): "LLC Bus error from cpu2: FAR=0x1234"
Debugger message: panic
Memory ID: 0x6
OS release type: User
OS version: 24A335
Kernel version: Darwin Kernel Version 24.0.0
Kernel Extensions in backtrace:
   com.apple.driver.AppleT8112CLPC(1.0)[00000000-0000-0000-0000-000000000001]@0xfffffe0010000000->0xfffffe001000ffff
      dependency: com.apple.driver.AppleARMPlatform(1.0.2)[00000000-0000-0000-0000-000000000002]@0xfffffe0010010000->0xfffffe001001ffff
   com.apple.iokit.IOUSBHostFamily(1.2)[00000000-0000-0000-0000-000000000003]@0xfffffe0010020000->0xfffffe001002ffff

Process name corresponding to current thread (0xfffffe0099990000): WindowServer
"""


def panic_ips_bytes(
    *,
    bug_type: str | int = "210",
    panic_key: str = "panicString",
    panic_text: str = SAMPLE_PANIC_STRING,
    date: str | None = "2026-01-15 12:30:45.0000 +0000",
    timestamp: str = "2026-01-15 12:30:45.00 +0000",
    build: str | None = "24A335",
    build_version: str = "24A335",
    os_version: str | None = "macOS 15.0 (24A335)",
    product: str | None = "Mac15,6",
) -> bytes:
    """Build a synthetic JSON-headed Apple bug_type 210 kernel panic report."""
    header: dict[str, object] = {
        "bug_type": bug_type,
        "timestamp": timestamp,
        "build_version": build_version,
    }
    if os_version is not None:
        header["os_version"] = os_version
    body: dict[str, object] = {panic_key: panic_text}
    if date is not None:
        body["date"] = date
    if build is not None:
        body["build"] = build
    if product is not None:
        body["product"] = product
    return (json.dumps(header) + "\n" + json.dumps(body, indent=2) + "\n").encode(
        "utf-8"
    )


class PanicHeaderTest(unittest.TestCase):
    def test_is_panic_header_matches_string_and_int_210(self) -> None:
        self.assertEqual(PANIC_BUG_TYPE, "210")
        self.assertTrue(is_panic_header({"bug_type": "210"}))
        self.assertTrue(is_panic_header({"bug_type": 210}))
        self.assertFalse(is_panic_header({"bug_type": "309"}))
        self.assertFalse(is_panic_header({}))


class ParsePanicStringTest(unittest.TestCase):
    def test_extracts_reason_process_and_kexts(self) -> None:
        details = parse_panic_string(SAMPLE_PANIC_STRING)
        self.assertEqual(
            details.reason,
            'panic(cpu 2 caller 0xfffffe0012345678): "LLC Bus error from cpu2: FAR=0x1234"',
        )
        self.assertEqual(details.process, "WindowServer")
        self.assertEqual(
            details.frames,
            (
                "com.apple.driver.AppleT8112CLPC(1.0)",
                "com.apple.iokit.IOUSBHostFamily(1.2)",
            ),
        )

    def test_process_without_thread_address_and_fallback_to_kernel(self) -> None:
        text = (
            "\n\n  panic(cpu 0): watchdog timeout  \n"
            "Process name corresponding to current thread: kernel_task\n"
            "Process name corresponding to current thread: ignored_second\n"
        )
        details = parse_panic_string(text)
        self.assertEqual(details.reason, "panic(cpu 0): watchdog timeout")
        self.assertEqual(details.process, "kernel_task")
        self.assertEqual(details.frames, ())

        fallback = parse_panic_string("panic(cpu 0): double fault\n")
        self.assertEqual(fallback.process, "kernel")
        self.assertEqual(fallback.frames, ())
        self.assertEqual(fallback.product, "")

    def test_extracts_system_model_name_first_match_only(self) -> None:
        text = (
            "panic(cpu 0): page fault\n"
            "System model name: Mac15,6 (Mac-0000000000000000)\n"
            "System model name: IgnoredModel,1\n"
        )
        details = parse_panic_string(text)
        self.assertEqual(details.product, "Mac15,6")

    def test_empty_text_and_long_reason_capped(self) -> None:
        empty = parse_panic_string("   \n\t\n")
        self.assertEqual(empty.reason, "")
        self.assertEqual(empty.process, "kernel")
        self.assertEqual(empty.frames, ())

        long_line = "x" * (MAX_REASON_CHARS + 50)
        capped = parse_panic_string(long_line)
        self.assertEqual(len(capped.reason), MAX_REASON_CHARS)
        self.assertTrue(capped.reason.endswith("..."))

    def test_backtrace_symbols_fallback_and_frame_cap(self) -> None:
        lines = ["panic(cpu 0): trap"]
        for idx in range(12):
            lines.append(
                f"0xffffff800000{idx:04x} : 0xffffff800010{idx:04x} "
                f"mach_kernel : _frame_{idx} + 0x10"
            )
        details = parse_panic_string("\n".join(lines))
        self.assertEqual(len(details.frames), cs_row.TOP_FRAMES)
        self.assertEqual(details.frames[0], "_frame_0 + 0x10")

    def test_kext_section_ends_on_non_indented_line_and_caps_frames(self) -> None:
        lines = ["panic(cpu 0): kext storm", "Kernel Extensions in backtrace:"]
        for idx in range(10):
            lines.append(f"   com.example.kext{idx}(1.{idx})[UUID]@0x1->0x2")
        lines.append("last started kext at 123: com.example.ignored(1.0)")
        details = parse_panic_string("\n".join(lines))
        self.assertEqual(len(details.frames), cs_row.TOP_FRAMES)
        self.assertEqual(details.frames[0], "com.example.kext0(1.0)")
        self.assertNotIn("com.example.ignored(1.0)", details.frames)


class PanicRowTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_panic_ips_210_parsed(self) -> None:
        path = write_report(
            self.root,
            "panic-full-2026-01-15-123045.ips",
            panic_ips_bytes(),
        )
        row = cs_row.read_row(path)
        self.assertIsInstance(row, PanicRow)
        assert isinstance(row, PanicRow)
        self.assertEqual(row.exception, "KERNEL_PANIC")
        self.assertEqual(row.process, "WindowServer")
        self.assertEqual(
            row.reason,
            'panic(cpu 2 caller 0xfffffe0012345678): "LLC Bus error from cpu2: FAR=0x1234"',
        )
        self.assertEqual(row.build, "24A335")
        self.assertEqual(row.os_version, "macOS 15.0 (24A335)")
        self.assertEqual(row.product, "Mac15,6")
        self.assertEqual(row.time, "2026-01-15 12:30:45.0000 +0000")
        self.assertEqual(
            row.frames,
            (
                "com.apple.driver.AppleT8112CLPC(1.0)",
                "com.apple.iokit.IOUSBHostFamily(1.2)",
            ),
        )
        self.assertEqual(len(row.symbols), len(row.frames))

    def test_panic_row_from_body_fallbacks(self) -> None:
        row = panic_row_from_body(
            "fallback.ips",
            {
                "macOSPanicString": "panic(cpu 0): macOS string\n",
                "build": "23G93",
                "date": True,
            },
            {"bug_type": "210", "timestamp": "2026-01-15 00:00:00 +0000"},
        )
        self.assertEqual(row.time, "2026-01-15 00:00:00 +0000")
        self.assertEqual(row.build, "23G93")
        self.assertEqual(row.os_version, "23G93")
        self.assertEqual(row.reason, "panic(cpu 0): macOS string")
        self.assertEqual(row.process, "kernel")

        row_hdr_build = panic_row_from_body(
            "hdr.ips",
            {"panicString": "panic(cpu 1): hdr build"},
            {
                "bug_type": "210",
                "build_version": "24B10",
                "os_version": "macOS 15.1",
                "product": "iPhone16,1",
            },
        )
        self.assertEqual(row_hdr_build.build, "24B10")
        self.assertEqual(row_hdr_build.os_version, "macOS 15.1")
        self.assertEqual(row_hdr_build.product, "iPhone16,1")

    def test_macos_dot_panic_falls_back_to_os_version_and_model_for_bursts(
        self,
    ) -> None:
        panic_text = (
            "panic(cpu 0 caller 0xffffff8000000000): Kernel trap\n"
            "Process name corresponding to current thread (0x1): kernel_task\n"
            "System model name: MacBookPro16,2 (Mac-0000000000000000)\n"
        )
        first = panic_row_from_body(
            "Kernel-2026-11-06-225630.panic",
            {"macOSPanicString": panic_text},
            {
                "bug_type": "210",
                "timestamp": "2026-11-06 22:56:30.00 +0000",
                "os_version": "macOS 15.8.2 (24H232)",
            },
        )
        second = panic_row_from_body(
            "Kernel-2026-11-06-230004.panic",
            {"macOSPanicString": panic_text},
            {
                "bug_type": "210",
                "timestamp": "2026-11-06 23:00:04.00 +0000",
                "os_version": "macOS 15.8.2 (24H232)",
            },
        )
        self.assertEqual(first.build, "macOS 15.8.2 (24H232)")
        self.assertEqual(first.os_version, "macOS 15.8.2 (24H232)")
        self.assertEqual(first.product, "MacBookPro16,2")
        found = cs_group.find_bursts([first, second])
        self.assertEqual(len(found), 1)
        self.assertEqual(len(found[0].files), 2)

    def test_plain_text_dot_panic_extracts_model_name(self) -> None:
        text = SAMPLE_PANIC_STRING + "System model name: Mac14,9\n"
        path = write_report(
            self.root,
            "Kernel_model.panic",
            text.encode("utf-8"),
        )
        row = panic_row_from_file(path)
        self.assertIsInstance(row, PanicRow)
        assert isinstance(row, PanicRow)
        self.assertEqual(row.product, "Mac14,9")

    def test_plain_text_dot_panic_parsed(self) -> None:
        path = write_report(
            self.root,
            "Kernel_2026-01-15.panic",
            SAMPLE_PANIC_STRING.encode("utf-8"),
        )
        row = panic_row_from_file(path)
        self.assertIsInstance(row, PanicRow)
        assert isinstance(row, PanicRow)
        self.assertEqual(row.exception, "KERNEL_PANIC")
        self.assertEqual(row.process, "WindowServer")
        self.assertEqual(row.product, "")
        self.assertIn("LLC Bus error", row.reason)
        self.assertEqual(
            row.frames,
            (
                "com.apple.driver.AppleT8112CLPC(1.0)",
                "com.apple.iokit.IOUSBHostFamily(1.2)",
            ),
        )

    def test_json_headed_dot_panic_parsed(self) -> None:
        path = write_report(
            self.root,
            "panic-full-2026-01-15.panic",
            panic_ips_bytes(),
        )
        row = panic_row_from_file(path)
        self.assertIsInstance(row, PanicRow)
        assert isinstance(row, PanicRow)
        self.assertEqual(row.build, "24A335")
        self.assertEqual(row.os_version, "macOS 15.0 (24A335)")

    def test_panic_row_from_file_over_cap_and_oserror(self) -> None:
        path = write_report(self.root, "big.panic", b"panic(cpu 0): huge")
        with mock.patch.object(cs_panic, "MAX_PANIC_BYTES", 4):
            over = panic_row_from_file(path)
        self.assertIsInstance(over, Unreadable)
        assert isinstance(over, Unreadable)
        self.assertIn("larger than 4 bytes", over.reason)

        missing = panic_row_from_file(self.root / "missing.panic")
        self.assertIsInstance(missing, Unreadable)
        assert isinstance(missing, Unreadable)
        self.assertIn("could not read", missing.reason)

    def test_collect_walks_dot_panic(self) -> None:
        write_report(
            self.root,
            "Kernel_2026-01-15.panic",
            SAMPLE_PANIC_STRING.encode("utf-8"),
        )
        write_report(
            self.root,
            "panic-full-2026-01-15.ips",
            panic_ips_bytes(),
        )
        rows, unreadable = cs_collect.collect([self.root], since=None)
        self.assertEqual(unreadable, ())
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(isinstance(r, PanicRow) for r in rows))


class CapturePanicRefusalTest(CliCase):
    def test_capture_refuses_panic_ips_and_dot_panic(self) -> None:
        dest = self.root / "evidence"
        normal = write_report(self.root / "src", "normal.ips", report_bytes("app"))
        panic_ips = write_report(
            self.root / "src",
            "panic-full-2026-01-15.ips",
            panic_ips_bytes(),
        )
        dot_panic = write_report(
            self.root / "src",
            "Kernel_2026-01-15.panic",
            SAMPLE_PANIC_STRING.encode("utf-8"),
        )

        # Direct cs_capture.capture refuses both before writing anything.
        for bad in (panic_ips, dot_panic):
            with self.subTest(bad=bad.name), self.assertRaises(CaptureError) as caught:
                cs_capture.capture([normal, bad], dest)
            self.assertEqual(str(caught.exception), cs_capture.PANIC_REFUSED)
            self.assertFalse(dest.exists())

        # CLI --mode capture exits 2 for both 210 .ips and .panic files.
        for folder_name, filename, content in (
            ("p_ips", "panic-full-2026-01-15.ips", panic_ips_bytes()),
            ("p_dot", "Kernel_2026-01-15.panic", SAMPLE_PANIC_STRING.encode("utf-8")),
        ):
            src_dir = self.root / folder_name
            write_report(src_dir, filename, content)
            rows, _ = cs_collect.collect([src_dir], since=None)
            sig = cs_group.signature_id(rows[0])
            self.out.seek(0)
            self.out.truncate(0)
            self.err.seek(0)
            self.err.truncate(0)
            code = self.main(
                "--mode",
                "capture",
                "--path",
                str(src_dir),
                "--signature",
                sig,
                "--to",
                str(dest),
            )
            self.assertEqual(code, 2, f"expected exit 2 for {filename}")
            self.assertIn(cs_capture.PANIC_REFUSED, self.err.getvalue())
            self.assertFalse(dest.exists())

    def test_capture_refuses_renamed_panic_txt_file(self) -> None:
        dest = self.root / "evidence"
        renamed = write_report(
            self.root / "renamed",
            "panic.txt",
            panic_ips_bytes(),
        )
        with self.assertRaises(CaptureError) as caught:
            cs_capture.capture([renamed], dest)
        self.assertEqual(str(caught.exception), cs_capture.PANIC_REFUSED)
        self.assertFalse(dest.exists())

        rows, _ = cs_collect.collect([renamed], since=None)
        sig = cs_group.signature_id(rows[0])
        self.out.seek(0)
        self.out.truncate(0)
        self.err.seek(0)
        self.err.truncate(0)
        code = self.main(
            "--mode",
            "capture",
            "--path",
            str(renamed),
            "--signature",
            sig,
            "--to",
            str(dest),
        )
        self.assertEqual(code, 2)
        self.assertIn(cs_capture.PANIC_REFUSED, self.err.getvalue())
        self.assertFalse(dest.exists())

    def test_is_panic_source_handles_recursion_error_and_overlong_header(self) -> None:
        deep = write_report(self.root / "edge", "deep.txt", b"[" * 2000 + b"]" * 2000)
        with mock.patch.object(
            cs_capture.json, "loads", side_effect=RecursionError("too deep")
        ):
            self.assertFalse(cs_capture._is_panic_source(deep))

        pad = b"x" * (cs_capture._PANIC_HEADER_BYTES + 128)
        long_panic = write_report(
            self.root / "edge",
            "long_panic.txt",
            b'{"bug_type":"210","pad":"' + pad + b'"}\n{}',
        )
        long_other = write_report(
            self.root / "edge",
            "long_other.txt",
            b'{"bug_type":"309","pad":"' + pad + b'"}\n{}',
        )
        self.assertTrue(cs_capture._is_panic_source(long_panic))
        self.assertFalse(cs_capture._is_panic_source(long_other))

    def test_is_panic_source_handles_unreadable_and_malformed_ips(self) -> None:
        bad_utf8 = write_report(self.root / "bad", "bad_utf8.ips", b"\xff\xfe\n{}")
        bad_json = write_report(self.root / "bad", "bad_json.ips", b"not json\n{}")
        list_hdr = write_report(self.root / "bad", "list_hdr.ips", b"[1, 2]\n{}")
        missing = self.root / "bad" / "missing.ips"
        folder = self.root / "bad" / "dir.ips"
        folder.mkdir(parents=True)

        for candidate in (bad_utf8, bad_json, list_hdr, missing, folder):
            self.assertFalse(cs_capture._is_panic_source(candidate))


class FuzzTest(unittest.TestCase):
    @given(st.text(max_size=4096))
    def test_fuzz_parse_panic_string(self, text: str) -> None:
        result = parse_panic_string(text)
        self.assertLessEqual(len(result.reason), MAX_REASON_CHARS)
        self.assertTrue(bool(result.process))
        self.assertLessEqual(len(result.frames), cs_row.TOP_FRAMES)


if __name__ == "__main__":
    unittest.main()

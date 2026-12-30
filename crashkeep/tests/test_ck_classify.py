"""Tests for ck_classify: real crash reports kept, everything else skipped."""

from __future__ import annotations

import json
import struct
import unittest

from hypothesis import given
from hypothesis import strategies as st

import _ck_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
from _ck_fixtures import crash_ips
from ck_classify import (
    PANIC_BUG_TYPE,
    PREFIX_BYTES,
    Kind,
    Verdict,
    classify,
    classify_by_name,
    is_simulated_minidump,
)

#: Crashpad's code for a dump taken with no crash, on each system, and the platform IDs.
MAC_CODE, WINDOWS_CODE = 0x43507378, 0x0517A7ED
MAC, WINDOWS = 0x8101, 2
#: The streams `system_dump` writes: the exception's type, and the system info's.
EXCEPTION, SYSTEM_INFO = 6, 7


def system_dump(
    platform: int | None,
    code: int,
    *,
    order: tuple[int, ...] = (SYSTEM_INFO, EXCEPTION),
    info_size: int = 56,
    pad: int = 0,
) -> bytes:
    """A minidump holding `code` and, unless `platform` is None, a system-info stream.

    The streams' content follows the directory in `order`, `pad` bytes before the last.
    """
    content = {
        EXCEPTION: struct.pack("<III", 1, 0, code) + bytes(156),
        SYSTEM_INFO: bytes(20) + struct.pack("<I", platform or 0) + bytes(32),
    }
    kinds = [kind for kind in order if kind != SYSTEM_INFO or platform is not None]
    directory, body = b"", b""
    start = 32 + 12 * len(kinds)
    for index, kind in enumerate(kinds):
        if index == len(kinds) - 1:
            body += bytes(pad)
        size = info_size if kind == SYSTEM_INFO else len(content[kind])
        directory += struct.pack("<III", kind, size, start + len(body))
        body += content[kind]
    header = struct.pack("<4sIIIIIQ", b"MDMP", 0xA793, len(kinds), 32, 0, 0, 0)
    return header + directory + body


class ClassifyTest(unittest.TestCase):
    """Which files are kept as crashes or hangs, and why the rest are skipped."""

    def test_a_crash_report_is_kept(self) -> None:
        self.assertIs(classify("x-2026-01-01-000000.ips", crash_ips()).kind, Kind.CRASH)

    def test_a_numeric_bug_type_is_read_like_the_string(self) -> None:
        data = (json.dumps({"bug_type": 309}) + "\n{}\n").encode()
        self.assertIs(classify("x.ips", data).kind, Kind.CRASH)

    def test_a_hang_report_is_kept_by_extension(self) -> None:
        self.assertIs(classify("App_2026-01-01.hang", b"not json").kind, Kind.HANG)

    def test_classify_accepts_panic_ips_210(self) -> None:
        self.assertEqual(PANIC_BUG_TYPE, "210")
        for header_bug_type in ("210", 210):
            with self.subTest(bug_type=header_bug_type):
                data = (json.dumps({"bug_type": header_bug_type}) + "\n{}\n").encode()
                verdict = classify("panic-full-2026-01-01-000000.ips", data)
                self.assertIs(verdict.kind, Kind.PANIC)

    def test_classify_accepts_dot_panic(self) -> None:
        json_headed = (
            json.dumps({"bug_type": "210"})
            + "\n"
            + json.dumps({"panicString": "panic"})
            + "\n"
        ).encode()
        plain_text = b"panic(cpu 0 caller 0xfffffe0012345678): kernel panic\n"
        for name, payload in (
            ("panic-full-2026-01-01-000000.panic", json_headed),
            ("Kernel_2026-01-01-000000.panic", plain_text),
        ):
            with self.subTest(name=name):
                by_name = classify_by_name(name)
                self.assertIsNotNone(by_name)
                assert by_name is not None
                self.assertIs(by_name.kind, Kind.PANIC)
                self.assertEqual(classify(name, payload), by_name)
        # Suffix matching is case-insensitive across .panic, .hang, .ips, and .dmp.
        upper_panic = classify_by_name("PANIC-FULL.PANIC")
        self.assertIsNotNone(upper_panic)
        assert upper_panic is not None
        self.assertIs(upper_panic.kind, Kind.PANIC)
        upper_hang = classify_by_name("APP.HANG")
        self.assertIsNotNone(upper_hang)
        assert upper_hang is not None
        self.assertIs(upper_hang.kind, Kind.HANG)
        self.assertIsNone(classify_by_name("CRASH.IPS"))

    def test_classify_still_skips_jetsam_298(self) -> None:
        verdict = classify(
            "JetsamEvent-2026-01-01-000000.ips", crash_ips(bug_type="298")
        )
        self.assertIs(verdict.kind, Kind.SKIP)
        self.assertIn("bug_type 298", verdict.reason)

    def test_dmp_needs_content_and_skips_simulated_minidumps(self) -> None:
        self.assertIsNone(classify_by_name("0b1c.dmp"))
        self.assertEqual(
            classify("0b1c.dmp", b"invented minidump"), Verdict(Kind.DUMP, "minidump")
        )

        def build_mdmp(
            *,
            version: int = 0xA793,
            streams: list[tuple[int, int, int]] | None = None,
            stream_count: int | None = None,
            dir_rva: int = 32,
            exc_code: int = 0x43507378,
            exc_rva: int = 64,
            truncate_at: int | None = None,
        ) -> bytes:
            entries = streams if streams is not None else [(6, 168, exc_rva)]
            count = len(entries) if stream_count is None else stream_count
            buf = bytearray(max(exc_rva + 16, dir_rva + len(entries) * 12, 32))
            struct.pack_into(
                "<4sIIIIIQ", buf, 0, b"MDMP", version, count, dir_rva, 0, 0, 0
            )
            for idx, (stype, size, rva) in enumerate(entries):
                struct.pack_into("<III", buf, dir_rva + idx * 12, stype, size, rva)
            if exc_rva + 12 <= len(buf):
                struct.pack_into("<I", buf, exc_rva + 8, exc_code)
            return bytes(buf[:truncate_at] if truncate_at is not None else buf)

        # Simulated Crashpad minidump -> skipped.
        self.assertEqual(
            classify("sim.dmp", build_mdmp(exc_code=0x43507378)),
            Verdict(Kind.SKIP, "simulated minidump"),
        )
        # Real crash minidump (EXC_BAD_ACCESS = 1) -> kept.
        self.assertIs(classify("real.dmp", build_mdmp(exc_code=1)).kind, Kind.DUMP)
        # Bad version, excessive stream count, truncated directory, truncated exception
        # stream, or missing exception stream -> conservatively kept.
        for label, payload in {
            "bad version": build_mdmp(version=0x1234),
            "too many streams": build_mdmp(stream_count=2000),
            "truncated directory": build_mdmp(dir_rva=100, truncate_at=64),
            "truncated exception": build_mdmp(exc_rva=100, truncate_at=104),
            "no exception stream": build_mdmp(streams=[(7, 56, 64)]),
        }.items():
            with self.subTest(label):
                self.assertIs(classify("x.dmp", payload).kind, Kind.DUMP)

    def test_each_systems_simulated_code_counts_in_its_own_dump(self) -> None:
        for platform, code, kind in (
            (WINDOWS, WINDOWS_CODE, Kind.SKIP),
            (WINDOWS, 0xC0000005, Kind.DUMP),
            # Crashpad's code for a crash an app asked for on Windows: a real one.
            (WINDOWS, 0x0CCA11ED, Kind.DUMP),
            (MAC, WINDOWS_CODE, Kind.DUMP),
            (0, WINDOWS_CODE, Kind.DUMP),
            (None, WINDOWS_CODE, Kind.DUMP),
            (MAC, MAC_CODE, Kind.SKIP),
            (None, MAC_CODE, Kind.SKIP),
        ):
            for order in ((SYSTEM_INFO, EXCEPTION), (EXCEPTION, SYSTEM_INFO)):
                with self.subTest(platform=platform, code=hex(code), order=order):
                    data = system_dump(platform, code, order=order)
                    self.assertIs(classify("a.dmp", data).kind, kind)

    def test_a_windows_stream_past_the_prefix_or_too_short_keeps_the_dump(self) -> None:
        for order in ((SYSTEM_INFO, EXCEPTION), (EXCEPTION, SYSTEM_INFO)):
            with self.subTest(order=order):
                whole = system_dump(
                    WINDOWS, WINDOWS_CODE, order=order, pad=PREFIX_BYTES
                )
                self.assertTrue(is_simulated_minidump(whole))
                got = classify("a.dmp", whole[:PREFIX_BYTES])
                self.assertIs(got.kind, Kind.DUMP)
        # A stream stated too short to hold the platform does not state it.
        for size, simulated in ((23, False), (24, True)):
            with self.subTest(size=size):
                short = system_dump(WINDOWS, WINDOWS_CODE, info_size=size)
                self.assertIs(is_simulated_minidump(short), simulated)

    def test_the_name_alone_decides_every_type_but_ips_and_dmp(self) -> None:
        by_name = {
            "App_2026-01-01.hang": Kind.HANG,
            "panic-full-2026-01-01.panic": Kind.PANIC,
            "0b1c.dmp": None,
            "x.cpu_resource.diag": Kind.SKIP,
            "x.ips": None,
        }
        for name, kind in by_name.items():
            with self.subTest(name=name):
                verdict = classify_by_name(name)
                self.assertEqual(None if verdict is None else verdict.kind, kind)
                if verdict is not None:
                    # The by-name verdict is exactly the one classify gives, unread.
                    self.assertEqual(classify(name, b"\xff"), verdict)

    def test_each_non_crash_is_skipped_with_its_reason(self) -> None:
        cases = {
            "memory-pressure record": (
                "JetsamEvent-1.ips",
                crash_ips(bug_type="298"),
                "bug_type 298",
            ),
            "simulated fault": (
                "ExcUserFault_x.ips",
                crash_ips(simulated=True),
                "simulated",
            ),
            "telemetry": ("x.cpu_resource.diag", b"{}", "not a crash report type"),
            "no header line": ("x.ips", b'{"bug_type": "309"}', "no header line"),
            "header not JSON": ("x.ips", b"nope\n{}", "unparsable header"),
            "header not an object": ("x.ips", b"[1]\n{}", "unparsable header"),
            "header not UTF-8": ("x.ips", b"\xff\xfe\n{}", "unparsable header"),
        }
        for label, (name, data, reason) in cases.items():
            with self.subTest(label):
                verdict = classify(name, data)
                self.assertIs(verdict.kind, Kind.SKIP)
                self.assertIn(reason, verdict.reason)

    def test_the_simulated_flag_is_read_in_every_form_macos_writes(self) -> None:
        """Regression: real reports write the flag as `1`, not `true`.

        The fixtures wrote `true` while macOS writes `"isSimulated" : 1`, so every real
        simulated fault was archived as a crash.
        """
        header = b'{"bug_type": "309"}\n'
        forms = {
            b'{"isSimulated" : 1}': Kind.SKIP,
            b'{"isSimulated": true}': Kind.SKIP,
            b'{"isSimulated" : 0}': Kind.CRASH,
            b'{"isSimulated": false}': Kind.CRASH,
            b'{"isSimulated" : 10}': Kind.CRASH,
        }
        for body, kind in forms.items():
            with self.subTest(body=body):
                self.assertIs(classify("a.ips", header + body).kind, kind)

    # Property: any bytes under any name give a Verdict and never raise.
    @given(
        st.sampled_from(
            ["a.ips", "a.hang", "a.panic", "a.PANIC", "a.dmp", "a.diag", "a"]
        ),
        st.binary(max_size=2048),
    )
    def test_fuzz_classify(self, name: str, prefix: bytes) -> None:
        self.assertIsInstance(classify(name, prefix).kind, Kind)

    # Property: whatever the directory points at, and wherever the prefix was cut, the reader
    # answers. The Windows code never counts without the Windows platform, whatever else the
    # dump says, and a cut never turns a dump that is kept into one that is skipped.
    @given(
        st.lists(
            st.tuples(
                st.sampled_from([3, EXCEPTION, SYSTEM_INFO]),
                st.integers(0, 200) | st.integers(0, 2**32 - 1),
                st.integers(0, 400) | st.integers(0, 2**32 - 1),
            ),
            max_size=6,
        ),
        st.integers(0, 2**32 - 1) | st.integers(0, 8),
        st.integers(0, 100) | st.integers(0, 2**32 - 1),
        st.lists(
            st.sampled_from([0, WINDOWS, MAC, WINDOWS_CODE, MAC_CODE, 1]), max_size=60
        ),
        st.integers(0, 400),
    )
    def test_fuzz_is_simulated_minidump(
        self,
        streams: list[tuple[int, int, int]],
        count: int,
        directory: int,
        words: list[int],
        cut: int,
    ) -> None:
        header = struct.pack("<4sIIIIIQ", b"MDMP", 0xA793, count, directory, 0, 0, 0)
        entries = b"".join(struct.pack("<III", *stream) for stream in streams)
        data = header + entries + struct.pack(f"<{len(words)}I", *words)
        whole = is_simulated_minidump(data)
        if whole and struct.pack("<I", MAC_CODE) not in data:
            self.assertIn(struct.pack("<I", WINDOWS), data)
        if is_simulated_minidump(data[:cut]):
            self.assertTrue(whole)

    # Property: a valid crash header is always kept, whatever body follows (bar the flag).
    @given(st.text(max_size=200).filter(lambda s: "isSimulated" not in s))
    def test_a_crash_header_is_kept_whatever_the_body(self, body: str) -> None:
        data = b'{"bug_type": "309"}\n' + body.encode()
        self.assertIs(classify("a.ips", data).kind, Kind.CRASH)


if __name__ == "__main__":
    unittest.main()

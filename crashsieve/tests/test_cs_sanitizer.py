"""Tests for cs_sanitizer: a sanitizer report file and its sidecar into one row.

The vectors test reads `samples/sanitizer/vectors.md` and holds the reader to every row of
it, so this implementation and any other agree with the contract, `sanitizer-reports.md`.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from hypothesis import assume, given
from hypothesis import strategies as st

import _cs_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import cs_libs

# cs_sanitizer builds cs_row rows, and cs_row imports ips_parse, which only cs_libs'
# bounded search puts on sys.path; installing it here lets this suite import alone.
cs_libs.install(Path(cs_libs.__file__))

import cs_group  # noqa: E402 - needs the library path installed above
import cs_read  # noqa: E402 - as above
import cs_row  # noqa: E402 - as above
import cs_sanitizer  # noqa: E402 - as above
from _cs_sanitizer_fixtures import (  # noqa: E402 - as above
    CASE_COUNT,
    REPORT,
    REPORT_FRAMES,
    SAMPLES,
    Vector,
    load_vectors,
    sidecar_json,
    write_pair,
)
from cs_row import Row, SanitizerRow, Unreadable  # noqa: E402 - as above
from cs_sanitizer_text import MAX_LINES, holds_start_line  # noqa: E402 - as above

#: The accepted vectors, read once for the property test's examples.
_ACCEPTED = [v for v in load_vectors() if v.refused is None]


def _temp_folder(case: unittest.TestCase) -> Path:
    """A temporary folder removed when `case` ends."""
    tmp = tempfile.TemporaryDirectory()
    case.addCleanup(tmp.cleanup)
    return Path(tmp.name)


class VectorsTest(unittest.TestCase):
    """Every row of the contract's vectors table."""

    def test_every_case_is_read(self) -> None:
        vectors = load_vectors()
        self.assertEqual(len(vectors), CASE_COUNT)
        self.assertEqual(len({v.case for v in vectors}), CASE_COUNT)

    def test_every_case_gives_its_row_or_its_refusal(self) -> None:
        for vector in load_vectors():
            with self.subTest(case=vector.case):
                sidecar = SAMPLES / f"{vector.case}.sanitizer.json"
                self.assertEqual(sidecar.exists(), vector.sidecar)
                result = cs_sanitizer.sanitizer_row(vector.report)
                if vector.refused is not None:
                    assert isinstance(result, Unreadable)
                    self.assertEqual(result.reason, vector.refused)
                    self.assertEqual(result.file, str(vector.report))
                    continue
                assert isinstance(result, Row)
                self.assertEqual(result.process, vector.program)
                self.assertEqual(result.exception, vector.kind)
                self.assertEqual(result.frames, vector.frames)
                self.assertEqual(cs_group.signature_id(result), vector.signature)


class GeneratedCapTest(unittest.TestCase):
    """The file cap, built rather than committed."""

    def setUp(self) -> None:
        self.folder = _temp_folder(self)
        self.base = (SAMPLES / "heap-overflow.sanitizer").read_bytes()

    def _padded(self, size: int) -> Path:
        """heap-overflow.sanitizer padded with output lines to exactly `size` bytes."""
        line = b"x" * 4095 + b"\n"
        need = size - len(self.base)
        data = self.base + line * (need // len(line))
        data += b"y" * (size - len(data))
        return write_pair(self.folder, "heap-overflow.sanitizer", data)

    def test_a_report_at_the_cap_is_read_and_one_byte_more_refused(self) -> None:
        at_cap = cs_sanitizer.sanitizer_row(self._padded(4 * 1024 * 1024))
        self.assertIsInstance(at_cap, Row)
        over = cs_sanitizer.sanitizer_row(self._padded(4 * 1024 * 1024 + 1))
        self.assertEqual(over, Unreadable(over.file, "report over 4194304 bytes"))

    def test_the_file_cap_comes_before_its_text(self) -> None:
        path = write_pair(self.folder, "a.sanitizer", b"\xff" * (4 * 1024 * 1024 + 1))
        result = cs_sanitizer.sanitizer_row(path)
        assert isinstance(result, Unreadable)
        self.assertEqual(result.reason, "report over 4194304 bytes")


class RowTest(unittest.TestCase):
    """The row's fields: from the report, the sidecar, the name and the file's time."""

    def setUp(self) -> None:
        self.folder = _temp_folder(self)

    def test_a_report_with_a_full_sidecar(self) -> None:
        sidecar = sidecar_json(
            producer="samplefuzz",
            program="tool",
            target="decode",
            build="b-1",
            time="2021-03-04T05:06:07.25+01:00",
            link="~/records/f-1",
        )
        path = write_pair(self.folder, "x.sanitizer", REPORT.encode(), sidecar)
        row = cs_sanitizer.sanitizer_row(path)
        assert isinstance(row, SanitizerRow)
        self.assertEqual(
            (row.file, row.time, row.process, row.exception, row.termination),
            (
                str(path),
                "2021-03-04 05:06:07.250000 +0100",
                "tool",
                "heap-buffer-overflow",
                "AddressSanitizer",
            ),
        )
        self.assertEqual((row.frames, row.symbols), (REPORT_FRAMES, REPORT_FRAMES))
        self.assertEqual(
            (row.build, row.producer, row.target, row.link),
            ("b-1", "samplefuzz", "decode", "~/records/f-1"),
        )
        empty = (row.path, row.parent, row.responsible, row.signal, row.subtype)
        self.assertEqual(empty + (row.thread, row.os_version, row.coalition), ("",) * 8)
        self.assertEqual(row.abort, ())
        self.assertEqual(
            cs_row.capture_time(row),
            datetime(2021, 3, 4, 4, 6, 7, 250000, tzinfo=timezone.utc),
        )

    def test_without_a_sidecar_the_name_and_modification_time(self) -> None:
        path = write_pair(self.folder, "tool.77.sanitizer", REPORT.encode())
        stamp = 1_600_000_000
        os.utime(path, (stamp, stamp))
        row = cs_sanitizer.sanitizer_row(path)
        assert isinstance(row, SanitizerRow)
        self.assertEqual(row.process, "tool")
        when = cs_row.capture_time(row)
        assert when is not None
        self.assertEqual(when.timestamp(), stamp)
        self.assertEqual((row.build, row.producer, row.target, row.link), ("",) * 4)

    def test_a_modification_time_past_the_calendar_gives_an_empty_time(self) -> None:
        # A volume can store an mtime past year 9999, which datetime cannot hold: the
        # report is still a row, with no time, and the reader does not raise.
        path = write_pair(self.folder, "tool.77.sanitizer", REPORT.encode())
        real = cs_sanitizer.read_capped

        def far_future(target: Path, cap: int) -> cs_read.atomic_write.NofollowRead:
            read = real(target, cap)
            return read._replace(status=mock.Mock(st_mtime=1e20))

        with mock.patch.object(cs_sanitizer, "read_capped", far_future):
            row = cs_sanitizer.sanitizer_row(path)
        assert isinstance(row, SanitizerRow)
        self.assertEqual((row.process, row.time), ("tool", ""))
        self.assertIsNone(cs_row.capture_time(row))

    def test_a_sidecar_without_time_or_program_falls_back_to_both(self) -> None:
        sidecar = sidecar_json(producer="p")
        path = write_pair(self.folder, "tool.sanitizer", REPORT.encode(), sidecar)
        os.utime(path, (1_600_000_000, 1_600_000_000))
        row = cs_sanitizer.sanitizer_row(path)
        assert isinstance(row, SanitizerRow)
        self.assertEqual((row.process, row.producer), ("tool", "p"))
        self.assertIsNotNone(cs_row.capture_time(row))

    def test_a_report_refusal_comes_before_its_sidecars(self) -> None:
        path = write_pair(self.folder, "a.sanitizer", b"no start\n", b"not json")
        result = cs_sanitizer.sanitizer_row(path)
        assert isinstance(result, Unreadable)
        self.assertEqual(result.reason, "no report start line")

    def test_a_missing_report_or_a_link_is_unreadable(self) -> None:
        missing = cs_sanitizer.sanitizer_row(self.folder / "gone.sanitizer")
        self.assertIsInstance(missing, Unreadable)
        target = write_pair(self.folder, "real.sanitizer", REPORT.encode())
        link = self.folder / "link.sanitizer"
        os.symlink(target, link)
        refused = cs_sanitizer.sanitizer_row(link)
        assert isinstance(refused, Unreadable)
        self.assertTrue(refused.reason)

    def test_the_sidecar_is_the_reports_own_name_plus_json(self) -> None:
        path = self.folder / "A.SANITIZER"
        self.assertEqual(
            cs_sanitizer.sidecar_path(path), self.folder / "A.SANITIZER.json"
        )


class SniffTest(unittest.TestCase):
    """is_sanitizer_file: by suffix, else by a start line in the first 64 KiB."""

    def setUp(self) -> None:
        self.folder = _temp_folder(self)

    def test_the_suffixes_decide_without_reading(self) -> None:
        for name, expected in (
            ("a.sanitizer", True),
            ("a.SANITIZER", True),
            ("a.ips", False),
            ("a.hang", False),
            ("a.DMP", False),
        ):
            with self.subTest(name=name):
                path = self.folder / name
                self.assertEqual(cs_sanitizer.is_sanitizer_file(path), expected)

    def test_another_name_is_read_for_a_start_line(self) -> None:
        report = write_pair(self.folder, "tool.4242", REPORT.encode())
        self.assertTrue(cs_sanitizer.is_sanitizer_file(report))
        late = write_pair(self.folder, "late", b"x\n" * 32768 + REPORT.encode())
        self.assertFalse(cs_sanitizer.is_sanitizer_file(late))
        edge = write_pair(self.folder, "edge", b"x" * 65000 + b"\n" + REPORT.encode())
        self.assertTrue(cs_sanitizer.is_sanitizer_file(edge))
        bad = write_pair(self.folder, "bad", b"\xff\n" + REPORT.encode())
        self.assertTrue(cs_sanitizer.is_sanitizer_file(bad))

    def test_a_missing_or_unreadable_file_is_not_one(self) -> None:
        self.assertFalse(cs_sanitizer.is_sanitizer_file(self.folder / "gone"))
        (self.folder / "dir").mkdir()
        self.assertFalse(cs_sanitizer.is_sanitizer_file(self.folder / "dir"))

    @unittest.skipUnless(hasattr(os, "O_NOFOLLOW"), "needs O_NOFOLLOW")
    def test_a_link_is_not_followed(self) -> None:
        report = write_pair(self.folder, "tool.4242", REPORT.encode())
        link = self.folder / "link"
        os.symlink(report, link)
        self.assertFalse(cs_sanitizer.is_sanitizer_file(link))

    def test_a_fifo_is_not_read_and_never_blocks(self) -> None:
        # Opening a FIFO with no writer for reading blocks unless it is non-blocking.
        # Skipped in the body, not by decorator, so mypy narrows past the platform test.
        if sys.platform == "win32":
            self.skipTest("Windows has no named pipes in the file system")
        fifo = self.folder / "pipe"
        os.mkfifo(fifo)
        self.assertFalse(cs_sanitizer.is_sanitizer_file(fifo))

    def test_only_the_first_64_kib_is_read(self) -> None:
        path = write_pair(self.folder, "big", b"x\n" * 65536 + REPORT.encode())
        real_read = os.read
        asked: list[int] = []

        def read(fd: int, size: int) -> bytes:
            asked.append(size)
            return real_read(fd, size)

        with mock.patch.object(cs_read.os, "read", side_effect=read):
            self.assertFalse(cs_sanitizer.is_sanitizer_file(path))
        self.assertTrue(asked)
        self.assertLessEqual(sum(asked), cs_sanitizer.SNIFF_BYTES)

    @unittest.skipIf(
        sys.platform == "win32" or os.geteuid() == 0,
        "POSIX modes deny a file's owner a read only on POSIX, and never root",
    )
    def test_a_file_that_cannot_be_opened_is_not_one(self) -> None:
        path = write_pair(self.folder, "locked", REPORT.encode())
        path.chmod(0)
        self.addCleanup(path.chmod, 0o600)
        self.assertFalse(cs_sanitizer.is_sanitizer_file(path))


class FuzzTest(unittest.TestCase):
    """Properties of the reader over arbitrary input."""

    def setUp(self) -> None:
        self.folder = _temp_folder(self)

    # Property: any bytes, with or without a sidecar, give a row or a reason; never a raise.
    @given(st.binary(max_size=300), st.none() | st.binary(max_size=60))
    def test_fuzz_sanitizer_row(self, data: bytes, sidecar: bytes | None) -> None:
        path = write_pair(self.folder, "fuzz.sanitizer", data, sidecar)
        if sidecar is None:
            cs_sanitizer.sidecar_path(path).unlink(missing_ok=True)
        result = cs_sanitizer.sanitizer_row(path)
        if isinstance(result, Unreadable):
            self.assertTrue(result.reason)
        else:
            self.assertLessEqual(len(result.frames), 3)

    # Property: text before the start line is ignored, so a line of anything that holds
    # no start pattern, put before an accepted vector's report, leaves its signature. The
    # vector already at the line-count cap is left out: one more line refuses it.
    @given(
        st.sampled_from(_ACCEPTED),
        st.text(
            st.characters(codec="utf-8", exclude_characters="\n"),
            max_size=80,
        ),
    )
    def test_text_before_the_start_leaves_the_signature(
        self, vector: Vector, prefix: str
    ) -> None:
        assume(not holds_start_line(prefix))
        case = vector.case
        folder = self.folder / "case"
        shutil.rmtree(folder, ignore_errors=True)
        folder.mkdir()
        name = f"{case}.sanitizer"
        data = prefix.encode("utf-8") + b"\n" + (SAMPLES / name).read_bytes()
        assume(data.count(b"\n") < MAX_LINES)
        path = write_pair(folder, name, data)
        if (SAMPLES / f"{name}.json").exists():
            shutil.copyfile(SAMPLES / f"{name}.json", folder / f"{name}.json")
        row = cs_sanitizer.sanitizer_row(path)
        assert isinstance(row, Row)
        self.assertEqual(cs_group.signature_id(row), vector.signature)


if __name__ == "__main__":
    unittest.main()

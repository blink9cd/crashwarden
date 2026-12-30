"""Tests for cs_row: one report into one row, never raising on a parsed body."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

import _cs_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import cs_libs

# cs_row imports ips_parse, which only cs_libs' bounded search puts on sys.path. The
# aggregator installs it before any suite loads; this suite installs it too, so it also
# imports alone in a fresh interpreter. install adds each folder once.
cs_libs.install(Path(cs_libs.__file__))

import cs_group  # noqa: E402 - needs the library path installed above
import cs_row  # noqa: E402 - as above
from _cs_fixtures import BUILD_A, report_bytes, write_report  # noqa: E402 - as above
from cs_row import Row, Unreadable  # noqa: E402 - as above


#: An invented hang file name in macOS's shape: process, timestamp, host name.
HANG_NAME = "SampleApp_2021-03-04-050607_samplehost.hang"
#: An invented hang header; the rest of a real hang file follows it.
HANG_HEADER = (
    b"Date/Time:        2021-03-04 05:06:07.123 -0500\n"
    b"Command:          SampleApp\n"
    b"Path:             /Applications/SampleApp.app/Contents/MacOS/SampleApp\n"
    b"Parent:           launchd [1]\n"
    b"Event:            hang\n"
    b"\n"
    b"Path:             /opt/later/section\n"
)


def body_of(data: bytes) -> dict[str, object]:
    body = json.loads(data.split(b"\n", 1)[1])
    assert isinstance(body, dict)
    return body


def _temp_folder(case: unittest.TestCase) -> Path:
    tmp = tempfile.TemporaryDirectory()
    case.addCleanup(tmp.cleanup)
    return Path(tmp.name)


def _is_complete(row: Row) -> bool:
    """Every text field is a string and every tuple holds only strings."""
    texts = (
        row.file,
        row.time,
        row.process,
        row.path,
        row.parent,
        row.responsible,
        row.coalition,
        row.exception,
        row.signal,
        row.subtype,
        row.termination,
        row.thread,
        row.build,
        row.os_version,
        row.reason,
    )
    tuples = row.frames + row.abort + row.symbols
    return all(isinstance(v, str) for v in texts + tuples) and len(row.symbols) == len(
        row.frames
    )


_JSON_VALUES = st.recursive(
    st.none() | st.booleans() | st.integers() | st.text(max_size=8),
    lambda inner: (
        st.lists(inner, max_size=3)
        | st.dictionaries(st.text(max_size=8), inner, max_size=3)
    ),
    max_leaves=12,
)
_BODY_KEYS = st.sampled_from(
    [
        "captureTime",
        "procName",
        "exception",
        "threads",
        "usedImages",
        "faultingThread",
        "asi",
        "termination",
        "exceptionReason",
        "coalitionName",
    ]
)

#: A modification time in seconds far past year 9999, which `datetime` cannot hold.
_PAST_CALENDAR = 1e20


class RowTest(unittest.TestCase):
    def test_a_report_gives_every_field(self) -> None:
        data = report_bytes(
            asi={"libsystem_malloc.dylib": ["corruption of free block"]}
        )
        row = cs_row.row_from_body("a.ips", body_of(data))
        self.assertEqual(row.file, "a.ips")
        self.assertEqual(row.time, "2021-03-04 05:06:07.0000 +0000")
        self.assertEqual(row.process, "samplecrash")
        self.assertEqual(row.path, "/opt/sample/bin/samplecrash")
        self.assertEqual(row.parent, "sampleshell")
        self.assertEqual(row.responsible, "sampleterm")
        self.assertEqual((row.exception, row.signal), ("EXC_BAD_ACCESS", "SIGSEGV"))
        self.assertEqual(row.subtype, "KERN_INVALID_ADDRESS")
        self.assertEqual(row.termination, "Segmentation fault: 11")
        self.assertEqual(
            row.abort, ("libsystem_malloc.dylib: corruption of free block",)
        )
        self.assertEqual(row.thread, "worker")
        self.assertEqual(
            row.frames[:2],
            ("libsample.dylib:sample_free", "libsample.dylib:sample_unref"),
        )
        self.assertEqual(row.build, BUILD_A)

    def test_an_unsymbolized_frame_and_a_bad_image_index_read_as_question_marks(
        self,
    ) -> None:
        body = body_of(report_bytes(frames=(("libsample.dylib", None),)))
        threads = body["threads"]
        assert isinstance(threads, list)
        threads[1]["frames"].append({"imageIndex": 99})
        row = cs_row.row_from_body("a.ips", body)
        self.assertEqual(row.frames, ("libsample.dylib:?", "?:?"))

    def test_an_image_without_a_name_reads_as_a_question_mark(self) -> None:
        body = body_of(report_bytes())
        body["usedImages"] = [{"uuid": "x"}, {"uuid": "y"}]
        row = cs_row.row_from_body("a.ips", body)
        self.assertEqual(row.frames[0], "?:sample_free")

    def test_without_a_triggered_mark_the_faulting_thread_index_is_used(self) -> None:
        row = cs_row.row_from_body("a.ips", body_of(report_bytes(mark_triggered=False)))
        self.assertEqual(row.thread, "worker")

    def test_an_unusable_faulting_thread_index_gives_no_thread(self) -> None:
        for index in (5, -1, True, "1"):
            with self.subTest(index=index):
                body = body_of(report_bytes(mark_triggered=False))
                body["faultingThread"] = index
                row = cs_row.row_from_body("a.ips", body)
                self.assertEqual((row.thread, row.frames), ("", ()))

    def test_frames_are_capped(self) -> None:
        frames = tuple(("libsample.dylib", f"f{i}") for i in range(20))
        row = cs_row.row_from_body("a.ips", body_of(report_bytes(frames=frames)))
        self.assertEqual(len(row.frames), cs_row.TOP_FRAMES)

    def test_without_an_indicator_the_termination_is_its_namespace_and_code(
        self,
    ) -> None:
        """Regression: an iOS kill has no indicator, only these fields.

        A row reading only `indicator` shows every RunningBoard or FrontBoard kill with a
        blank termination. The values here are invented in the shape iOS writes.
        """
        cases = {
            "namespace and code": (
                {"namespace": "SAMPLEBOARD", "code": 3735883980, "flags": 6},
                "SAMPLEBOARD 0xdead10cc",
            ),
            "with a reason": (
                {"namespace": "SAMPLEBOARD", "code": 1, "reasons": ["a reason", "b"]},
                "SAMPLEBOARD 0x1: a reason",
            ),
            "indicator wins": (
                {"namespace": "SIGNAL", "code": 11, "indicator": "Sample fault: 11"},
                "Sample fault: 11",
            ),
            "namespace only": ({"namespace": "SAMPLEBOARD"}, "SAMPLEBOARD"),
            "code only": ({"code": 255}, "0xff"),
            "mistyped fields": (
                {"namespace": 5, "code": "x", "reasons": [7]},
                "",
            ),
            "boolean code": ({"namespace": "N", "code": True}, "N"),
        }
        for label, (termination, expected) in cases.items():
            with self.subTest(label):
                row = cs_row.row_from_body("a.ips", {"termination": termination})
                self.assertEqual(row.termination, expected)

    def test_an_empty_body_gives_an_all_blank_row(self) -> None:
        row = cs_row.row_from_body("a.ips", {})
        self.assertEqual((row.process, row.frames, row.build), ("", (), ""))
        self.assertEqual((row.abort, row.thread, row.exception), ((), "", ""))

    def test_a_text_field_reads_strings_and_integers_only(self) -> None:
        for value, expected in (
            ("p", "p"),
            (7, "7"),
            (True, ""),
            (None, ""),
            (1.5, ""),
            (["p"], ""),
        ):
            with self.subTest(value=value):
                row = cs_row.row_from_body("a.ips", {"procName": value})
                self.assertEqual(row.process, expected)

    def test_abort_lines_skip_what_is_not_a_list_of_strings(self) -> None:
        body = body_of(report_bytes())
        body["asi"] = {"liba": "not a list", "libb": ["kept", 3, None]}
        row = cs_row.row_from_body("a.ips", body)
        self.assertEqual(row.abort, ("libb: kept",))
        body["asi"] = ["not", "an", "object"]
        self.assertEqual(cs_row.row_from_body("a.ips", body).abort, ())

    def test_the_build_is_the_main_binarys_else_the_first_images(self) -> None:
        body = body_of(report_bytes())
        body["procName"] = "elsewhere"
        images = body["usedImages"]
        assert isinstance(images, list)
        first = images[0]["uuid"]
        self.assertEqual(cs_row.row_from_body("a.ips", body).build, first)
        del body["procName"]
        self.assertEqual(cs_row.row_from_body("a.ips", body).build, first)
        body["usedImages"] = []
        self.assertEqual(cs_row.row_from_body("a.ips", body).build, "")

    def test_capture_time_parses_the_report_format_or_is_none(self) -> None:
        row = cs_row.row_from_body(
            "a.ips", body_of(report_bytes(time="2021-03-04 05:06:07.0000 -0500"))
        )
        self.assertEqual(
            cs_row.capture_time(row),
            datetime(2021, 3, 4, 5, 6, 7, tzinfo=timezone(timedelta(hours=-5))),
        )
        self.assertIsNone(
            cs_row.capture_time(cs_row.row_from_body("a.ips", {"captureTime": "soon"}))
        )

    def test_symbols_follow_the_frames_and_an_unknown_one_is_empty(self) -> None:
        frames = (("libsample.dylib", "sample_kill"), ("samplecrash", None))
        row = cs_row.row_from_body("a.ips", body_of(report_bytes(frames=frames)))
        self.assertEqual(row.symbols, ("sample_kill", ""))
        self.assertEqual(len(row.symbols), len(row.frames))

    def test_the_os_version_comes_from_the_header_and_is_empty_without_one(
        self,
    ) -> None:
        body = body_of(report_bytes())
        header = {"os_version": "macOS 11.2 (20D64)"}
        row = cs_row.row_from_body("a.ips", body, header=header)
        self.assertEqual(row.os_version, "macOS 11.2 (20D64)")
        self.assertEqual(cs_row.row_from_body("a.ips", body).os_version, "")
        for bad in ({"os_version": 3.5}, ["x"], None):
            with self.subTest(header=bad):
                row = cs_row.row_from_body("a.ips", body, header=bad)
                self.assertEqual(row.os_version, "")

    # Property: any JSON object body gives a Row whose fields are all strings.
    @given(st.dictionaries(_BODY_KEYS, _JSON_VALUES))
    def test_fuzz_row_from_body(self, body: dict[str, object]) -> None:
        self.assertTrue(_is_complete(cs_row.row_from_body("a.ips", body)))


class ReadTest(unittest.TestCase):
    def setUp(self) -> None:
        self.folder = _temp_folder(self)

    def test_read_row_parses_a_file_and_reports_an_unparsable_one(self) -> None:
        good = write_report(self.folder, "a.ips", report_bytes())
        bad = write_report(self.folder, "b.ips", b"not a report")
        row = cs_row.read_row(good)
        assert isinstance(row, Row)
        self.assertEqual((row.file, row.process), (str(good), "samplecrash"))
        result = cs_row.read_row(bad)
        self.assertIsInstance(result, Unreadable)
        self.assertEqual(result.file, str(bad))

    def test_read_row_takes_the_os_version_from_the_header_line(self) -> None:
        data = report_bytes(os_version="iPhone OS 14.4 (18D52)")
        row = cs_row.read_row(write_report(self.folder, "a.ips", data))
        assert isinstance(row, Row)
        self.assertEqual(row.os_version, "iPhone OS 14.4 (18D52)")

    def test_a_hang_reads_its_os_version_from_its_header(self) -> None:
        data = HANG_HEADER + b"OS Version:       macOS 11.2 (20D64)\n"
        row = cs_row.hang_row(write_report(self.folder, HANG_NAME, data))
        self.assertEqual(row.os_version, "macOS 11.2 (20D64)")
        self.assertEqual(row.exception, cs_row.HANG)

    def test_a_file_that_cannot_be_read_is_unreadable(self) -> None:
        # A folder at the path is no regular file, so the careful read refuses it.
        folder = self.folder / "c.ips"
        folder.mkdir()
        result = cs_row.read_row(folder)
        assert isinstance(result, Unreadable)
        self.assertEqual(result.file, str(folder))
        self.assertIn("could not read", result.reason)

    # Property: read_row never raises on any bytes, and a report it accepts
    # yields a complete row. Half the inputs are a header line and a JSON body, so the
    # accepting path is reached as well as the refusing one.
    @given(
        st.binary(max_size=200)
        | st.builds(
            lambda head, body: (json.dumps(head) + "\n" + json.dumps(body)).encode(),
            st.dictionaries(st.text(max_size=8), _JSON_VALUES, max_size=3),
            st.dictionaries(_BODY_KEYS, _JSON_VALUES),
        )
    )
    def test_read_row_never_raises_on_any_bytes(self, data: bytes) -> None:
        path = write_report(self.folder, "fuzz.ips", data)
        result = cs_row.read_row(path)
        if isinstance(result, Unreadable):
            self.assertTrue(result.reason)
        else:
            self.assertTrue(_is_complete(result))

    def test_a_hang_without_a_header_is_listed_by_name_and_modification_time(
        self,
    ) -> None:
        # The stem does not end in a timestamp, so it is the process as it is.
        path = write_report(self.folder, "App_2021-03-04.hang", b"invented")
        row = cs_row.hang_row(path)
        self.assertEqual((row.exception, row.process), ("hang", "App_2021-03-04"))
        self.assertEqual(row.file, str(path))
        self.assertEqual((row.path, row.parent), ("", ""))
        self.assertIsNotNone(cs_row.capture_time(row))

    def test_a_hangs_header_names_its_process_and_never_the_host(self) -> None:
        path = write_report(self.folder, HANG_NAME, HANG_HEADER)
        row = cs_row.hang_row(path)
        self.assertEqual(row.process, "SampleApp")
        self.assertEqual(
            row.path, "/Applications/SampleApp.app/Contents/MacOS/SampleApp"
        )
        self.assertEqual(row.parent, "launchd")
        self.assertEqual(row.time, "2021-03-04 05:06:07.123 -0500")
        others = [v for k, v in asdict(row).items() if k != "file"]
        self.assertNotIn("samplehost", repr(others))

    def test_a_hang_without_a_command_falls_back_to_the_stem_before_its_time(
        self,
    ) -> None:
        path = write_report(self.folder, HANG_NAME, b"invented, no header\n")
        row = cs_row.hang_row(path)
        self.assertEqual(row.process, "SampleApp")
        self.assertNotIn("samplehost", repr(row.time))
        self.assertIsNotNone(cs_row.capture_time(row))

    def test_two_hangs_of_one_process_share_a_signature(self) -> None:
        first = write_report(self.folder, HANG_NAME, b"")
        second = write_report(
            self.folder, "SampleApp_2021-03-05-010203_samplehost.hang", b""
        )
        self.assertEqual(
            cs_group.signature_id(cs_row.hang_row(first)),
            cs_group.signature_id(cs_row.hang_row(second)),
        )

    def test_an_unparsable_date_falls_back_to_the_modification_time(self) -> None:
        data = b"Command: SampleApp\nDate/Time: yesterday\n"
        row = cs_row.hang_row(write_report(self.folder, HANG_NAME, data))
        self.assertNotEqual(row.time, "yesterday")
        self.assertIsNotNone(cs_row.capture_time(row))

    def test_only_the_bounded_prefix_of_a_hang_is_read(self) -> None:
        padding = b"x" * cs_row.HANG_PREFIX_BYTES
        data = padding + b"\nCommand: Elsewhere\n"
        row = cs_row.hang_row(write_report(self.folder, HANG_NAME, data))
        self.assertEqual(row.process, "SampleApp")

    def test_a_hang_that_cannot_be_opened_raises_os_error(self) -> None:
        with self.assertRaises(OSError):
            cs_row.hang_row(self.folder / "gone.hang")

    def test_a_modification_time_past_the_calendar_gives_an_empty_time(self) -> None:
        # A volume can store an mtime past year 9999, which datetime cannot hold.
        data = b"Command: SampleApp\nDate/Time: yesterday\n"
        path = write_report(self.folder, HANG_NAME, data)
        real = os.lstat

        def past(target: Path, *args: object, **how: object) -> object:
            info = real(target)
            return mock.Mock(
                st_mode=info.st_mode,
                st_ino=info.st_ino,
                st_dev=info.st_dev,
                st_size=info.st_size,
                st_file_attributes=getattr(info, "st_file_attributes", 0),
                st_mtime=_PAST_CALENDAR,
            )

        with mock.patch.object(cs_row.os, "lstat", past):
            row = cs_row.hang_row(path)
        self.assertEqual((row.process, row.time), ("SampleApp", ""))
        self.assertIsNone(cs_row.capture_time(row))

    def test_modified_text_is_empty_for_a_time_it_cannot_write(self) -> None:
        for when in (_PAST_CALENDAR, -_PAST_CALENDAR, float("nan")):
            with self.subTest(when=when):
                self.assertEqual(cs_row.modified_text(when), "")
        written = cs_row.modified_text(1_600_000_000)
        parsed = datetime.strptime(written, cs_row.CAPTURE_FORMAT)
        self.assertEqual(parsed.timestamp(), 1_600_000_000)


class HangHeaderTest(unittest.TestCase):
    def test_the_first_occurrence_of_each_key_counts(self) -> None:
        header = cs_row.hang_header(
            b"Command: First\nPath: /opt/a\nCommand: Second\nPath: /opt/b\n"
        )
        self.assertEqual(header["Command"], "First")
        self.assertEqual(header["Path"], "/opt/a")

    def test_indented_lines_lines_without_a_colon_and_empty_values_are_skipped(
        self,
    ) -> None:
        header = cs_row.hang_header(
            b"  Command: Indented\nno colon here\nCommand:   \nCommand: Kept\n"
        )
        self.assertEqual(header, {"Command": "Kept"})

    def test_bytes_that_are_not_utf8_are_replaced(self) -> None:
        header = cs_row.hang_header(b"Command: Sample\xffApp\r\n")
        self.assertEqual(header["Command"], "Sample\ufffdApp")

    def test_a_parent_loses_its_pid_only_at_the_end(self) -> None:
        for parent, expected in (
            ("launchd [1]", "launchd"),
            ("launchd", "launchd"),
            ("odd [x]", "odd [x]"),
            ("[1]", "[1]"),
        ):
            with self.subTest(parent=parent):
                self.assertEqual(cs_row.parent_without_pid(parent), expected)

    def test_a_stem_loses_its_timestamp_and_everything_after_it(self) -> None:
        for stem, expected in (
            ("SampleApp_2021-03-04-050607_samplehost", "SampleApp"),
            ("SampleApp_2021-03-04-050607", "SampleApp"),
            ("Sample_App_2021-03-04-050607_host_x", "Sample_App"),
            ("SampleApp_2021-03-04-0506071", "SampleApp_2021-03-04-0506071"),
            ("_2021-03-04-050607_samplehost", "_2021-03-04-050607_samplehost"),
            ("SampleApp", "SampleApp"),
        ):
            with self.subTest(stem=stem):
                self.assertEqual(cs_row.process_from_stem(stem), expected)

    # Property: the header parser never raises on any bytes, and holds text only.
    @given(
        st.binary(max_size=300)
        | st.lists(
            st.sampled_from(
                [
                    b"Command: ",
                    b"Path:",
                    b"Parent: x [1]",
                    b"Date/Time: ",
                    b"\n",
                    b"\xff",
                ]
            )
            | st.binary(max_size=12),
            max_size=12,
        ).map(b"".join)
    )
    def test_fuzz_hang_header(self, data: bytes) -> None:
        header = cs_row.hang_header(data)
        self.assertTrue(all(isinstance(v, str) and v for v in header.values()))


if __name__ == "__main__":
    unittest.main()

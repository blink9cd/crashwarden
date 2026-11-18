"""Tests for _cs_fixtures: the invented reports parse as an `.ips` header and body."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import _cs_fixtures


def _body(data: bytes) -> dict[str, object]:
    """The parsed body that follows the header line."""
    head, _, rest = data.decode().partition("\n")
    json.loads(head)
    body = json.loads(rest)
    assert isinstance(body, dict)
    return body


def _thread(body: dict[str, object]) -> dict[str, object]:
    """The faulting thread of a parsed body."""
    threads = body["threads"]
    assert isinstance(threads, list)
    thread = threads[1]
    assert isinstance(thread, dict)
    return thread


class ReportBytesTest(unittest.TestCase):
    def test_the_default_report_names_the_process_and_marks_the_thread(self) -> None:
        body = _body(_cs_fixtures.report_bytes())
        self.assertEqual(body["procName"], "samplecrash")
        self.assertNotIn("asi", body)
        thread = _thread(body)
        self.assertIs(thread["triggered"], True)
        used = body["usedImages"]
        self.assertEqual(
            used,
            [
                {"name": "samplecrash", "uuid": _cs_fixtures.BUILD_A},
                {
                    "name": "libsample.dylib",
                    "uuid": "00000001-0000-0000-0000-000000000000",
                },
            ],
        )

    def test_an_unsymbolized_frame_has_no_symbol(self) -> None:
        data = _cs_fixtures.report_bytes(
            "other", frames=(("other", None),), build=_cs_fixtures.BUILD_B
        )
        frames = _thread(_body(data))["frames"]
        self.assertEqual(frames, [{"imageIndex": 0, "imageOffset": 16}])

    def test_libraries_follow_the_main_binary_in_name_order(self) -> None:
        frames = (("libzeta.dylib", "z"), ("libalpha.dylib", "a"), ("samplecrash", "m"))
        body = _body(_cs_fixtures.report_bytes(frames=frames))
        used = body["usedImages"]
        assert isinstance(used, list)
        names = [image["name"] for image in used]
        self.assertEqual(names, ["samplecrash", "libalpha.dylib", "libzeta.dylib"])
        frames_out = _thread(body)["frames"]
        assert isinstance(frames_out, list)
        frame_images = [frame["imageIndex"] for frame in frames_out]
        self.assertEqual(frame_images, [2, 1, 0])

    def test_options_reach_the_body(self) -> None:
        data = _cs_fixtures.report_bytes(
            asi={"libsample": ["note"]}, mark_triggered=False
        )
        body = _body(data)
        self.assertEqual(body["asi"], {"libsample": ["note"]})
        self.assertNotIn("triggered", _thread(body))


class WriteReportTest(unittest.TestCase):
    def test_writes_the_bytes_creating_the_folder(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name) / "new"
        path = _cs_fixtures.write_report(folder, "a.ips", b"x")
        self.assertEqual(path, folder / "a.ips")
        self.assertEqual(path.read_bytes(), b"x")


if __name__ == "__main__":
    unittest.main()

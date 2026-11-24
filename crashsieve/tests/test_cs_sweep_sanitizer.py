"""Sanitizer reports through the sweep: found, read, rendered, kept out of bursts and
capture, and never named beyond their process and kind in a notification.

Every report, sidecar and store here is invented, in temporary folders.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import _cs_page_fixtures as fx  # noqa: E402 - needs the library path installed above
import cs_alert  # noqa: E402 - as above
import cs_capture  # noqa: E402 - as above
import cs_group  # noqa: E402 - as above
import cs_notify  # noqa: E402 - as above
import cs_page_model  # noqa: E402 - as above
import cs_sweep  # noqa: E402 - as above
from _cs_fixtures import BUILD_A, report_bytes, write_report  # noqa: E402 - as above
from _cs_sanitizer_fixtures import REPORT, sidecar_json, write_pair  # noqa: E402 - as above
from cs_alert_record import AlertRecord  # noqa: E402 - as above
from cs_capture import CaptureError  # noqa: E402 - as above
import cs_page_cap  # noqa: E402 - as above
from cs_page_model import Group, SignatureView  # noqa: E402 - as above
from cs_row import SanitizerRow  # noqa: E402 - as above
from cs_store import Store  # noqa: E402 - as above

T0 = "2021-03-04T05:06:07Z"
T1 = "2021-03-04T05:07:07Z"
#: A sidecar's shown fields, each distinct, so a test can look for each.
SHOWN = {"producer": "samplefuzz", "target": "sample_decode", "link": "~/records/f-9"}


def _waiting(view: SignatureView) -> str:
    """The Waiting panel of an invented page whose Waiting holds `view` alone."""
    group = Group("waiting", "Needs triage", signatures=(view,))
    page = cs_page_cap.render_page(fx.with_group(fx.model(), group), ())
    return fx.panel(page, "waiting")


def _temp_folder(case: unittest.TestCase) -> Path:
    """A temporary folder removed when `case` ends."""
    tmp = tempfile.TemporaryDirectory()
    case.addCleanup(tmp.cleanup)
    return Path(tmp.name)


def _sidecar(time: str = T0, build: str = BUILD_A) -> bytes:
    """A sidecar with the shown fields, `time` and `build`."""
    return sidecar_json(time=time, build=build, **SHOWN)


class CollectTest(unittest.TestCase):
    """Which files a sweep reads as sanitizer reports."""

    def setUp(self) -> None:
        self.root = _temp_folder(self)

    def test_a_walked_folder_takes_sanitizer_reports_and_never_lists_a_sidecar(
        self,
    ) -> None:
        write_pair(self.root, "a.sanitizer", REPORT.encode(), _sidecar())
        write_pair(self.root / "deep", "B.SANITIZER", REPORT.encode())
        write_report(self.root, "orphan.sanitizer.json", b"not json")
        write_report(self.root, "c.ips", report_bytes())
        rows, unreadable = cs_sweep.collect([self.root], since=None)
        names = sorted(Path(r.file).name for r in rows)
        self.assertEqual(names, ["B.SANITIZER", "a.sanitizer", "c.ips"])
        self.assertEqual(unreadable, ())
        by_name = {Path(r.file).name: r for r in rows}
        self.assertEqual(by_name["a.sanitizer"].producer, "samplefuzz")

    def test_a_refused_sanitizer_report_is_unreadable_with_its_reason(self) -> None:
        write_pair(self.root, "a.sanitizer", b"output only\n")
        rows, unreadable = cs_sweep.collect([self.root], since=None)
        self.assertEqual(rows, ())
        self.assertEqual([u.reason for u in unreadable], ["no report start line"])

    def test_a_named_file_with_another_suffix_is_sniffed(self) -> None:
        report = write_pair(self.root, "tool.4242", REPORT.encode())
        ips = write_report(self.root, "copy.txt", report_bytes())
        rows, unreadable = cs_sweep.collect([report, ips], since=None)
        self.assertEqual(unreadable, ())
        self.assertIsInstance(rows[0], SanitizerRow)
        self.assertEqual(rows[0].process, "tool")
        self.assertEqual(rows[1].process, "samplecrash")

    def test_a_named_sidecar_is_read_through_its_report(self) -> None:
        report = write_pair(self.root, "a.sanitizer", REPORT.encode(), _sidecar())
        sidecar = self.root / "a.sanitizer.json"
        rows, unreadable = cs_sweep.collect([sidecar], since=None)
        self.assertEqual(([r.file for r in rows], unreadable), ([str(report)], ()))
        orphan = write_report(self.root, "b.sanitizer.JSON", b"{}")
        rows, unreadable = cs_sweep.collect([orphan], since=None)
        self.assertEqual(rows, ())
        self.assertEqual([u.file for u in unreadable], [str(self.root / "b.sanitizer")])


class BurstTest(unittest.TestCase):
    """A sanitizer report joins no burst, even with a sidecar's build."""

    def setUp(self) -> None:
        self.root = _temp_folder(self)

    def test_two_reports_of_one_build_minutes_apart_form_no_burst(self) -> None:
        write_pair(self.root, "a.sanitizer", REPORT.encode(), _sidecar(T0))
        other = REPORT.replace("read_cell", "write_cell")
        write_pair(self.root, "b.sanitizer", other.encode(), _sidecar(T1))
        result = cs_sweep.sweep([self.root], since=None)
        self.assertEqual(len(result.rows), 2)
        self.assertEqual({r.build for r in result.rows}, {BUILD_A})
        self.assertEqual(result.bursts, ())

    def test_nor_with_an_ips_report_of_the_same_build(self) -> None:
        write_pair(self.root, "a.sanitizer", REPORT.encode(), _sidecar(T0))
        write_report(
            self.root, "c.ips", report_bytes(time="2021-03-04 05:06:30.0000 +0000")
        )
        rows = cs_sweep.sweep([self.root], since=None).rows
        self.assertEqual(cs_group.find_bursts(rows), [])


class RenderTest(unittest.TestCase):
    """The shown fields reach the JSON and the detail view."""

    def setUp(self) -> None:
        self.root = _temp_folder(self)
        write_pair(self.root, "a.sanitizer", REPORT.encode(), _sidecar())
        self.result = cs_sweep.sweep([self.root], since=None)

    def test_the_json_rows_carry_the_shown_fields(self) -> None:
        document = json.loads(cs_sweep.render_json(self.result, Store(())))
        (row,) = document["rows"]
        self.assertEqual({k: row[k] for k in SHOWN}, SHOWN)
        self.assertEqual(row["exception"], "heap-buffer-overflow")

    def test_an_ips_rows_shown_fields_are_empty(self) -> None:
        write_report(self.root, "c.ips", report_bytes())
        result = cs_sweep.sweep([self.root], since=None)
        document = json.loads(cs_sweep.render_json(result, Store(())))
        ips = [r for r in document["rows"] if r["file"].endswith(".ips")]
        self.assertEqual({k: ips[0][k] for k in SHOWN}, dict.fromkeys(SHOWN, ""))

    def test_the_signature_detail_shows_each_field(self) -> None:
        (row,) = self.result.rows
        out = cs_sweep.render_signature_detail(
            cs_group.signature_id(row), self.result.rows, Store(())
        )
        for key, value in SHOWN.items():
            with self.subTest(key=key):
                self.assertIn(f"    {key:<13}{value}\n", out)
        self.assertIn(f"    {'termination':<13}AddressSanitizer\n", out)


class NotificationTest(unittest.TestCase):
    """A sanitizer report's notification names its process, kind and ID only."""

    def test_the_shown_fields_never_reach_a_notification(self) -> None:
        root = _temp_folder(self)
        write_pair(root, "tool.sanitizer", REPORT.encode(), _sidecar())
        result = cs_sweep.sweep([root], since=None)
        decision = cs_alert.decide(result, Store(()), AlertRecord())
        message = cs_notify.alert_message(decision.findings, fresh=False)
        self.assertIn("new: ", message)
        self.assertIn("heap-buffer-overflow", message)
        for value in (*SHOWN.values(), BUILD_A):
            self.assertNotIn(value, message)


class CaptureTest(unittest.TestCase):
    """capture refuses a sanitizer report before it writes anything."""

    def setUp(self) -> None:
        self.root = _temp_folder(self)
        self.dest = self.root / "dest"
        self.ips = write_report(self.root, "a.ips", report_bytes())

    def assert_refused(self, report: Path) -> None:
        """Capturing the .ips report and `report` is refused, and nothing is written."""
        with self.assertRaises(CaptureError) as caught:
            cs_capture.capture([self.ips, report], self.dest)
        self.assertEqual(str(caught.exception), cs_capture.SANITIZER_REFUSED)
        self.assertEqual(
            cs_capture.SANITIZER_REFUSED,
            "a sanitizer report is not captured: it holds home-folder paths, "
            "and ips_scrub cannot scrub it",
        )
        self.assertFalse(self.dest.exists())

    def test_a_sanitizer_report_is_refused(self) -> None:
        self.assert_refused(write_pair(self.root, "b.Sanitizer", REPORT.encode()))

    def test_a_named_report_read_as_one_is_refused(self) -> None:
        self.assert_refused(write_pair(self.root, "tool.4242", REPORT.encode()))


class PageTest(unittest.TestCase):
    """The page's report detail shows the shown fields, and nothing when they are empty."""

    def test_the_model_carries_the_shown_fields(self) -> None:
        root = _temp_folder(self)
        write_pair(root, "a.sanitizer", REPORT.encode(), _sidecar())
        result = cs_sweep.sweep([root], since=None)
        model = cs_page_model.build_model(
            result,
            Store(()),
            AlertRecord(),
            built=datetime(2021, 3, 6, 7, 8, tzinfo=timezone.utc),
            archive=(),
        )
        waiting = next(g for g in model.groups if g.key == "waiting")
        (report,) = waiting.signatures[0].reports
        self.assertEqual(
            (report.producer, report.target, report.link), tuple(SHOWN.values())
        )

    def test_the_report_detail_shows_them(self) -> None:
        view = fx.signature(fx.NEW_SIG, None)
        shown = replace(
            view.reports[0],
            producer=SHOWN["producer"],
            target=SHOWN["target"],
            link=SHOWN["link"],
        )
        panel = _waiting(replace(view, reports=(shown, view.reports[1])))
        self.assertIn('<span class="term">producer <bdi>samplefuzz</bdi></span>', panel)
        self.assertIn(
            '<span class="term">target <bdi>sample_decode</bdi></span>', panel
        )
        self.assertIn('<span class="term">link <bdi>~/records/f-9</bdi></span>', panel)

    def test_an_empty_field_is_left_out(self) -> None:
        panel = _waiting(fx.signature(fx.NEW_SIG, None))
        self.assertNotIn(">producer ", panel)
        self.assertNotIn(">link ", panel)


if __name__ == "__main__":
    unittest.main()

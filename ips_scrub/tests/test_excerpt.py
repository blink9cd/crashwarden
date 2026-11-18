"""Grouped suite: the plain-text excerpt built from a scrubbed report (``ips_excerpt``)."""

from __future__ import annotations

import unittest
from typing import Any

import _ips_fixture as fx
import ips_excerpt
import ips_redact
from ips_report import IpsError, Report

_EXPECTED = f"""\
Original crash: <home>/*/demo_tool on macOS 99.1, excerpt of the macOS crash report.
Machine, account, session, and device identifiers are removed, and the
parent process is not named. Values are copied from the report; frames it
gives no symbol for are shown by their offset in the image.

Process:          demo_tool
Path:             <home>/*/demo_tool
Code Signing ID:  demo_tool
Code Type:        ARM-64 (Native)
Binary UUID:      {fx.FAKE_BINARY_UUID} (arm64)
Hardware Model:   DemoModel1,1
OS Version:       macOS 99.1 (99A123)
Launch Time:      2001-02-03 04:05:05.1234 -0500
Date/Time:        2001-02-03 04:05:06.7890 -0500

Triggered by Thread:  0
Exception Type:       EXC_BAD_ACCESS (SIGSEGV)
Exception Subtype:    KERN_INVALID_ADDRESS at 0x000000000000000a
Termination Reason:   Namespace SIGNAL, Code 11, Segmentation fault: 11
ESR:                  (Data Abort) byte read Translation fault

VM Region Info:
  0xa is not in any region.
  REGION TYPE  START - END
  --->

Thread 0 Crashed:: Dispatch queue: com.apple.main-thread
0   demo_tool                    demo_crash + 8
1   demo_tool                    (image offset 200)
2   dyld                         start + 4

Thread 0 crashed with ARM Thread State (64-bit):
  x0: 0x0000000000000000  x1: 0x0000000000000001  x2: 0x0000000000000002
  x3: 0x000000000000000a
  fp: 0x0000000000000010
  lr: 0x0000000000000020
  sp: 0x0000000000000030
  pc: 0x0000000000000040
  far: 0x000000000000000a

Binary Images (each image on the crashing thread's stack):
  demo_tool                    1.0 (7)              <{fx.FAKE_BINARY_UUID}>
  dyld                         -                    <{fx.FAKE_DYLD_UUID}>

VM summary (excerpt):
  Writable regions: Total=1M
  Malloc                 1M   2
  Stack                  1M   1
  TOTAL                  3M   4
"""


def _body(report: Report) -> dict[str, Any]:
    """The report's body, typed for the nested edits a test makes to it."""
    return report.body


def _report() -> Report:
    return ips_redact.scrub(Report(fx.raw_head(), fx.raw_body())).report


class RenderExcerptTest(unittest.TestCase):
    """The excerpt keeps the settled layout, adds the date and the binary-images block."""

    def test_renders_the_fixed_layout(self) -> None:
        self.assertEqual(ips_excerpt.render_excerpt(_report()), _EXPECTED)

    def test_optional_lines_are_left_out_when_absent(self) -> None:
        report = _report()
        del _body(report)["exception"]["subtype"]
        del _body(report)["threads"][0]["threadState"]["esr"]
        del _body(report)["threads"][0]["queue"]
        text = ips_excerpt.render_excerpt(report)
        self.assertNotIn("Exception Subtype", text)
        self.assertNotIn("ESR:", text)
        self.assertIn("Thread 0 Crashed:: Dispatch queue: \n", text)

    def test_an_image_with_only_a_build_or_no_name(self) -> None:
        report = _report()
        images = _body(report)["usedImages"]
        del images[0]["CFBundleShortVersionString"]
        del images[1]["name"]
        del images[1]["uuid"]
        text = ips_excerpt.render_excerpt(report)
        self.assertIn("  demo_tool                    - (7)", text)
        self.assertIn(
            "  ???                          -                    <unknown>", text
        )
        self.assertIn("2   ???                          start + 4", text)


class RefusalTest(unittest.TestCase):
    """A report missing what the excerpt needs is refused, naming the field."""

    def _refused(self, report: Report) -> str:
        with self.assertRaises(IpsError) as caught:
            ips_excerpt.render_excerpt(report)
        return str(caught.exception)

    def test_missing_top_level_field(self) -> None:
        report = _report()
        del _body(report)["procName"]
        self.assertIn("procName", self._refused(report))

    def test_wrong_type_field(self) -> None:
        report = _report()
        _body(report)["faultingThread"] = "0"
        self.assertIn("faultingThread", self._refused(report))

    def test_faulting_thread_out_of_range(self) -> None:
        report = _report()
        _body(report)["faultingThread"] = 5
        self.assertIn("threads[5]", self._refused(report))

    def test_frame_naming_an_unlisted_image(self) -> None:
        report = _report()
        _body(report)["threads"][0]["frames"][0]["imageIndex"] = 9
        self.assertIn("usedImages[9]", self._refused(report))

    def test_register_without_a_value(self) -> None:
        report = _report()
        _body(report)["threads"][0]["threadState"]["pc"] = {}
        self.assertIn("pc", self._refused(report))

    def test_no_images(self) -> None:
        report = _report()
        _body(report)["usedImages"] = []
        self.assertIn("usedImages[0]", self._refused(report))

    def test_text_field_holding_a_number(self) -> None:
        report = _report()
        _body(report)["procName"] = 7
        self.assertIn("procName is not text", self._refused(report))

    def test_list_field_holding_an_object(self) -> None:
        report = _report()
        _body(report)["usedImages"] = {}
        self.assertIn("usedImages is not a list", self._refused(report))

    def test_boolean_is_not_an_integer(self) -> None:
        report = _report()
        _body(report)["faultingThread"] = True
        self.assertIn("faultingThread", self._refused(report))

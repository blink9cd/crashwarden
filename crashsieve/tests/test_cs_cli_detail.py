"""Tests for `--mode sweep --signature` and `--mode sweep --burst`: one group in full."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from typing import cast

import cs_libs

# The CLI's modules import the shared libraries, so a suite imported alone installs them
# first, through the same bounded lookup the tool runs.
cs_libs.install(Path(cs_libs.__file__))

import cs_group  # noqa: E402 - import follows the library install above
from _cs_cli_harness import CliCase, crashsieve  # noqa: E402 - as above
from _cs_fixtures import BUILD_A, report_bytes, write_report  # noqa: E402 - as above

#: An invented hang header: a process, a path and a parent, and nothing else.
HANG = (
    b"Date/Time:        2021-03-04 05:06:07.123 -0500\n"
    b"Command:          SampleApp\n"
    b"Path:             /Applications/SampleApp.app/Contents/MacOS/SampleApp\n"
    b"Parent:           launchd [1]\n"
)


def field(label: str, value: str) -> str:
    """One labeled line of a report block, as the detail view prints it."""
    return f"    {label:<13}{value}"


class SweepDetailCase(CliCase):
    """A sweep of this test's reports, narrowed to one signature or one burst."""

    def sweep(self, *extra: str) -> int:
        """Sweep this test's reports with `extra` options."""
        return self.main("--mode", "sweep", "--path", str(self.reports), *extra)

    def burst_id(self) -> str:
        """The one burst this test's reports form."""
        (burst,) = crashsieve.cs_sweep.sweep([self.reports], since=None).bursts
        return burst.id

    def lines(self) -> list[str]:
        """What the run printed, line by line."""
        return self.out.getvalue().splitlines()


class SignatureDetailTest(SweepDetailCase):
    """--signature: a header naming the signature, then every report's every field."""

    def test_the_header_names_the_signature_its_process_count_and_newness(self) -> None:
        self.assertEqual(self.sweep("--signature", self.first), 0)
        self.assertEqual(
            self.lines()[0], f"SIGNATURE  {self.first}  samplecrash  2 report(s)  NEW"
        )

    def test_a_known_signature_names_its_slug_and_verdict(self) -> None:
        self.write_store((self.first,))
        self.sweep("--signature", self.first, "--store", str(self.store))
        self.assertTrue(
            self.lines()[0].endswith(
                "2 report(s)  KNOWN sample-overflow (fixed-upstream)"
            )
        )

    def test_only_the_signatures_reports_are_shown_with_every_field(self) -> None:
        self.sweep("--signature", self.first)
        lines = self.lines()
        a, b = self.reports / "a.ips", self.reports / "b.ips"
        self.assertIn(field("file", str(a)), lines)
        self.assertIn(field("file", str(b)), lines)
        self.assertNotIn(str(self.reports / "c.ips"), self.out.getvalue())
        for label, value in (
            ("time", "2021-03-04 05:06:07.0000 +0000"),
            ("process", "samplecrash"),
            ("path", "/opt/sample/bin/samplecrash"),
            ("parent", "sampleshell"),
            ("responsible", "sampleterm"),
            ("exception", "EXC_BAD_ACCESS"),
            ("signal", "SIGSEGV"),
            ("subtype", "KERN_INVALID_ADDRESS"),
            ("termination", "Segmentation fault: 11"),
            ("thread", "worker"),
            ("build", BUILD_A),
            ("frame 0", "libsample.dylib:sample_free"),
            ("frame 1", "libsample.dylib:sample_unref"),
            ("frame 2", "samplecrash:main"),
        ):
            with self.subTest(label=label):
                self.assertIn(field(label, value), lines)

    def test_the_fields_come_in_the_rows_order(self) -> None:
        self.sweep("--signature", self.first)
        labels = [line.split()[0] for line in self.lines()[1:] if line]
        self.assertEqual(
            labels[:16],
            [
                "file",
                "time",
                "process",
                "path",
                "parent",
                "responsible",
                "exception",
                "signal",
                "subtype",
                "access",
                "termination",
                "thread",
                "build",
                "frame",
                "frame",
                "frame",
            ],
        )

    def test_each_abort_line_has_its_own_label(self) -> None:
        aborts = {"libsystem_malloc.dylib": ["corruption", "second message"]}
        write_report(self.reports, "d.ips", report_bytes(time="x", asi=aborts))
        self.sweep("--signature", self.first)
        lines = self.lines()
        self.assertIn(field("abort", "libsystem_malloc.dylib: corruption"), lines)
        self.assertIn(field("abort", "libsystem_malloc.dylib: second message"), lines)
        self.assertIn("3 report(s)", lines[0])

    def test_the_exception_reason_has_its_own_line_before_the_abort_lines(self) -> None:
        body = json.loads(report_bytes(time="x").split(b"\n", 1)[1])
        body["asi"] = {"libsystem_c.dylib": ["abort() called"]}
        body["exceptionReason"] = {
            "name": "SampleException",
            "composed_message": "boom",
        }
        header = report_bytes(time="x").split(b"\n", 1)[0]
        write_report(self.reports, "d.ips", header + b"\n" + json.dumps(body).encode())
        self.sweep("--signature", self.first)
        lines = self.lines()
        reason = field("reason", "SampleException: boom")
        abort = field("abort", "libsystem_c.dylib: abort() called")
        self.assertIn(reason, lines)
        self.assertLess(lines.index(reason), lines.index(abort))
        self.assertEqual(sum(line.startswith("    reason") for line in lines), 1)

    def test_an_empty_field_is_left_out(self) -> None:
        write_report(self.reports, "SampleApp_2021-03-04-050607_samplehost.hang", HANG)
        rows = crashsieve.cs_sweep.sweep([self.reports], since=None).rows
        hang_row = next(row for row in rows if row.process == "SampleApp")
        hang = cs_group.signature_id(hang_row)
        self.assertEqual(self.sweep("--signature", hang), 0)
        labels = [line.split()[0] for line in self.lines()[1:] if line]
        self.assertEqual(
            labels,
            ["file", "time", "process", "path", "parent", "exception", "access"],
        )
        self.assertIn(field("parent", "launchd"), self.lines())

    def test_untrusted_text_is_spelled_out(self) -> None:
        odd = self.root / "odd"
        write_report(
            odd, "a.ips", report_bytes("evil\x1b[2Jname\nNEW", asi={"l": ["\ud800"]})
        )
        (row,) = crashsieve.cs_sweep.sweep([odd], since=None).rows
        code = self.main(
            "--mode",
            "sweep",
            "--path",
            str(odd),
            "--signature",
            cs_group.signature_id(row),
        )
        self.assertEqual(code, 0)
        text = self.out.getvalue()
        self.assertIn("evil\\x1b[2Jname\\x0aNEW", text)
        self.assertIn("\\ud800", text)
        self.assertNotIn("\x1b", text)
        self.assertNotIn("\nNEW", text)


class BurstDetailTest(SweepDetailCase):
    """--burst: the burst's own line, then every report of the burst in full."""

    def test_the_header_is_the_burst_line_and_every_report_follows(self) -> None:
        burst = self.burst_id()
        self.assertEqual(self.sweep("--burst", burst), 0)
        lines = self.lines()
        self.assertTrue(lines[0].startswith(f"BURST  {burst}  samplecrash  "))
        self.assertTrue(lines[0].endswith("possible memory corruption"))
        files = [line for line in lines if line.startswith(field("file", ""))]
        self.assertEqual(
            files,
            [field("file", str(self.reports / n)) for n in ("a.ips", "b.ips", "c.ips")],
        )
        self.assertIn(field("signal", "SIGTRAP"), lines)


class SelectionRefusalTest(SweepDetailCase):
    """Both IDs, or an ID with no reports, are refused as capture refuses them."""

    def test_both_ids_are_refused(self) -> None:
        code = self.sweep("--signature", self.first, "--burst", self.burst_id())
        self.assertEqual(code, 2)
        self.assertIn("at most one of --signature and --burst", self.err.getvalue())
        self.assertEqual(self.out.getvalue(), "")

    def test_an_id_with_no_reports_is_refused(self) -> None:
        for option in ("--signature", "--burst"):
            with self.subTest(option=option):
                self.err.seek(0)
                self.err.truncate()
                self.assertEqual(self.sweep(option, "0123456789ab"), 2)
                self.assertIn("no reports for 0123456789ab", self.err.getvalue())

    def test_the_help_names_sweep_for_both_options(self) -> None:
        text = crashsieve.build_parser().format_help()
        self.assertIn("record, capture, sweep: a 12-character signature ID", text)
        self.assertIn("capture, sweep: a burst ID", text)


class DetailJsonTest(SweepDetailCase):
    """--format json with an ID: the usual document, restricted to the chosen rows."""

    def load(self, *extra: str) -> dict[str, list[dict[str, object]]]:
        """Sweep as JSON with `extra` options and parse the output."""
        self.assertEqual(self.sweep("--format", "json", *extra), 0)
        return cast(dict[str, list[dict[str, object]]], json.loads(self.out.getvalue()))

    def test_a_signature_keeps_its_rows_and_the_bursts_holding_them(self) -> None:
        write_report(self.reports, "broken.ips", b"not a report")
        data = self.load("--signature", self.first)
        names = [Path(cast(str, r["file"])).name for r in data["rows"]]
        # Rows are ordered newest-first so detail views showing rows[0] match the newest report.
        self.assertEqual(names, ["b.ips", "a.ips"])
        self.assertEqual([s["id"] for s in data["signatures"]], [self.first])
        self.assertEqual([b["id"] for b in data["bursts"]], [self.burst_id()])
        self.assertEqual(data["unreadable"], [])

    def test_a_burst_keeps_its_rows_and_recomputes_their_signatures(self) -> None:
        write_report(
            self.reports, "z.ips", report_bytes(time="2021-03-09 09:00:00.0000 +0000")
        )
        data = self.load("--burst", self.burst_id())
        self.assertEqual(len(data["rows"]), 3)
        self.assertEqual(
            [(s["id"], s["count"]) for s in data["signatures"]],
            [(self.first, 2), (self.second, 1)],
        )
        self.assertEqual(len(data["bursts"]), 1)

    def test_rows_are_sorted_newest_first_with_untimed_last(self) -> None:
        write_report(self.reports, "0_untimed.ips", report_bytes(time="sometime"))
        write_report(
            self.reports,
            "z_newest.ips",
            report_bytes(time="2021-03-09 09:00:00.0000 +0000"),
        )
        data = self.load()
        names = [Path(cast(str, r["file"])).name for r in data["rows"]]
        self.assertEqual(names[0], "z_newest.ips")
        self.assertEqual(names[-1], "0_untimed.ips")


if __name__ == "__main__":
    unittest.main()

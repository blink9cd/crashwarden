"""crashsieve.py with a sourcewarden leads file: the alert names a lead, the detail its command.

Every report, lead and config is invented in a temporary folder (`_cs_cli_harness`). The
harness's first signature has `sample_unref` among its top frames.
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest import mock

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import launchd_agent  # noqa: E402 - after the install

# The alert runs write the sweep page; this case stubs its status and launchd seams.
from test_cs_alert_modes import PageStubbedCase  # noqa: E402 - after the install

LEAD_ID = "0123456789abcdef"
#: One report's lines in the first signature's detail, as crashsieve printed them before
#: sourcewarden leads existed; `{file}` is the report's path.
REPORT_BEFORE_LEADS = (
    "    file         {file}",
    "    time         {time}",
    "    process      samplecrash",
    "    path         /opt/sample/bin/samplecrash",
    "    parent       sampleshell",
    "    responsible  sampleterm",
    "    exception    EXC_BAD_ACCESS",
    "    signal       SIGSEGV",
    "    subtype      KERN_INVALID_ADDRESS",
    "    access       unknown",
    "    termination  Segmentation fault: 11",
    "    thread       worker",
    "    build        00000000-0000-0000-0000-00000000000a",
    "    frame 0      libsample.dylib:sample_free",
    "    frame 1      libsample.dylib:sample_unref",
    "    frame 2      samplecrash:main",
)


class LeadsCliTest(PageStubbedCase):
    """A config naming a leads file beside it, over the harness's three reports."""

    def setUp(self) -> None:
        super().setUp()
        self.write_store()
        self.config = self.write_config(
            f'store = "{self.store.as_posix()}"\nleads = "leads.json"\n'
        )
        self.leads = self.config.parent / "leads.json"

    def write_leads(self, function: str = "sample_unref") -> None:
        """Write a leads file with one believed lead in `function`."""
        lead = {"id": LEAD_ID, "function": function, "state": "believed"}
        document = {"format": 2, "kind": "sourcewarden.leads", "leads": [lead]}
        self.leads.write_text(json.dumps(document), encoding="utf-8", newline="\n")

    def detail(self) -> int:
        """Run `--mode sweep --signature` on the first signature."""
        return self.main(
            "--mode", "sweep", "--path", str(self.reports), "--signature", self.first
        )

    def test_the_detail_prints_the_confirm_command_under_its_header(self) -> None:
        self.write_leads()
        self.assertEqual(self.detail(), 0)
        lines = self.out.getvalue().splitlines()
        self.assertTrue(lines[0].startswith(f"SIGNATURE  {self.first}"))
        self.assertEqual(
            lines[1],
            f"MAY MATCH  sourcewarden lead {LEAD_ID} in sample_unref; if it is the "
            f"same bug, run: sourcewarden.py --mode confirm --lead {LEAD_ID} "
            f"--crash-id {self.first}",
        )
        self.assertEqual(lines[2], "")
        self.assertEqual(self.err.getvalue(), "")

    def test_a_signature_no_lead_matches_prints_no_line(self) -> None:
        self.write_leads("other_function")
        self.detail()
        self.assertNotIn("MAY MATCH", self.out.getvalue())

    def test_a_refused_leads_file_still_shows_the_detail(self) -> None:
        self.assertEqual(self.detail(), 0)
        self.assertTrue(self.out.getvalue().startswith(f"SIGNATURE  {self.first}"))
        self.assertNotIn("MAY MATCH", self.out.getvalue())
        self.assertIn("the sourcewarden leads file", self.err.getvalue())
        self.assertIn("is missing", self.err.getvalue())

    def test_the_json_detail_and_the_full_table_are_unchanged(self) -> None:
        self.write_leads()
        self.main(
            "--mode",
            "sweep",
            "--path",
            str(self.reports),
            "--signature",
            self.first,
            "--format",
            "json",
        )
        self.main("--mode", "sweep", "--path", str(self.reports))
        self.assertNotIn("sourcewarden", self.out.getvalue())

    def test_the_alert_names_the_lead_but_never_the_command(self) -> None:
        self.write_leads()
        self.assertEqual(self.main("--mode", "alert", "--path", str(self.reports)), 0)
        ((_, message),) = self.notifier.shown
        self.assertIn('may match sourcewarden lead "sample_unref"', message)
        self.assertNotIn("confirm", message)

    def test_the_alert_with_a_missing_leads_file_exits_1_after_announcing(self) -> None:
        self.assertEqual(self.main("--mode", "alert", "--path", str(self.reports)), 1)
        self.assertEqual(len(self.notifier.shown), 1)
        self.assertIn("the sourcewarden leads file", self.err.getvalue())

    def test_a_page_problem_and_a_leads_problem_both_reach_stderr(self) -> None:
        def refuse(ctl: object, label: str) -> launchd_agent.ServicePrint:
            raise launchd_agent.LaunchdError("an invented launchd refusal")

        with mock.patch.object(launchd_agent, "print_service", refuse):
            self.assertEqual(
                self.main("--mode", "alert", "--path", str(self.reports)), 1
            )
        self.assertEqual(
            self.err.getvalue(),
            "crashsieve: alerting needs attention: page not written: an invented "
            "launchd refusal\n"
            "crashsieve: alerting needs attention: the sourcewarden leads file "
            f"{self.leads} is missing\n",
        )

    def test_without_the_key_the_detail_is_as_before(self) -> None:
        self.write_leads()
        self.write_config(f'store = "{self.store.as_posix()}"\n')
        self.assertEqual(self.detail(), 0)
        reports = (
            ("a.ips", "2021-03-04 05:06:07.0000 +0000"),
            ("b.ips", "2021-03-04 05:07:00.0000 +0000"),
        )
        blocks = [
            "\n".join(REPORT_BEFORE_LEADS).format(file=self.reports / name, time=time)
            for name, time in reports
        ]
        expected = (
            f"SIGNATURE  {self.first}  samplecrash  2 report(s)  NEW\n\n"
            + "\n\n".join(blocks)
            + "\n"
        )
        self.assertEqual(self.out.getvalue(), expected)
        self.assertEqual(self.err.getvalue(), "")


if __name__ == "__main__":
    unittest.main()

"""crashsieve.py with a rules file: `sweep --bucket`, and a refused rules file in each mode.

Every report, rule, and config is invented in a temporary folder (`_cs_cli_harness`).
"""

from __future__ import annotations

import json
import unittest
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_alert_record  # noqa: E402 - needs the library path installed above
import cs_alert_run  # noqa: E402 - as above
import cs_alert_status  # noqa: E402 - as above
import cs_notify  # noqa: E402 - as above
from _cs_bucket_fixtures import RULES_TEXT, write_archive  # noqa: E402 - as above
from _cs_cli_harness import NOW, CliCase  # noqa: E402 - as above
from launchd_agent import AgentState  # noqa: E402 - as above


class SweepBucketTest(CliCase):
    """A config naming the fixture rules, and the fixture archive under `--path`."""

    def setUp(self) -> None:
        super().setUp()
        self.archive = self.root / "archive"
        write_archive(self.archive)
        self.config = self.write_config('buckets = "buckets.toml"\n')
        self.rules = self.config.parent / "buckets.toml"
        self.rules.write_text(RULES_TEXT, encoding="utf-8", newline="\n")

    def sweep(self, *extra: str) -> int:
        """Run `--mode sweep` over the fixture archive with `extra` options."""
        return self.main("--mode", "sweep", "--path", str(self.archive), *extra)

    def test_bucket_lab_lists_only_lab_signatures(self) -> None:
        self.assertEqual(self.sweep("--bucket", "lab"), 0)
        new = [line for line in self.out.getvalue().splitlines() if "NEW" in line]
        self.assertEqual(len(new), 1)
        self.assertIn("lab_reader", new[0])

    def test_bucket_json_carries_only_that_bucket(self) -> None:
        self.assertEqual(self.sweep("--bucket", "fuzz", "--format", "json"), 0)
        data = json.loads(self.out.getvalue())
        self.assertEqual([s["bucket"]["name"] for s in data["signatures"]], ["fuzz"])

    def test_an_unknown_bucket_exits_2(self) -> None:
        self.assertEqual(self.sweep("--bucket", "nope"), 2)
        self.assertIn("unknown bucket", self.err.getvalue())
        self.assertEqual(self.out.getvalue(), "")

    def test_a_refused_rules_file_exits_2(self) -> None:
        self.rules.write_text("[[rule]]\nbucket = 1\n", encoding="utf-8", newline="\n")
        self.assertEqual(self.sweep(), 2)
        self.assertIn("`bucket` must be", self.err.getvalue())

    def test_session_check_names_a_refused_rules_file_in_its_line(self) -> None:
        self.write_store()
        self.rules.write_text("[[rule]]\nbucket = 1\n", encoding="utf-8", newline="\n")
        code = self.main(
            "--mode",
            "session-check",
            "--path",
            str(self.archive),
            "--store",
            str(self.store),
            "--state",
            str(self.state),
        )
        self.assertEqual(code, 0)
        self.assertIn("session check could not run", self.out.getvalue())
        self.assertIn("`bucket` must be", self.out.getvalue())

    def alert(self) -> int:
        """Run `--mode alert` over the fixture archive into this case's state folder."""
        return self.main(
            "--mode",
            "alert",
            "--path",
            str(self.archive),
            "--store",
            str(self.store),
            "--state",
            str(self.state),
        )

    def test_alert_records_a_broken_rules_file_and_notifies_once(self) -> None:
        self.write_store()
        self.rules.write_text("[[rule]]\nbucket = 1\n", encoding="utf-8", newline="\n")
        self.assertEqual(self.alert(), 1)
        self.assertIn("alerting needs attention", self.err.getvalue())
        self.assertIn("`bucket` must be", self.err.getvalue())
        problem = cs_alert_record.read_alert_record(self.state).record.problem
        self.assertIn(f"the bucket rules {self.rules} cannot be used", problem)
        self.assertEqual(
            self.notifier.shown,
            [
                (
                    cs_notify.TITLE,
                    cs_notify.failure_message(cs_alert_run.REASON_RULES_INVALID),
                )
            ],
        )
        self.assertEqual(self.alert(), 1)
        self.assertEqual(len(self.notifier.shown), 1)

    def test_status_shows_a_broken_rules_file_as_its_problem_row(self) -> None:
        self.write_store()
        self.rules.write_text("[[rule]]\nbucket = 1\n", encoding="utf-8", newline="\n")
        self.alert()
        verdict = cs_alert_status.judge(
            cs_alert_status.StatusFacts(
                agent=AgentState.LOADED,
                read=cs_alert_record.read_alert_record(self.state),
                now=NOW,
            )
        )
        self.assertEqual(verdict.code, 1)
        (line,) = verdict.lines
        self.assertIn(f"the bucket rules {self.rules} cannot be used", line)

    def test_page_refuses_a_broken_rules_file_and_writes_nothing(self) -> None:
        self.rules.write_text("[[rule]]\nbucket = 1\n", encoding="utf-8", newline="\n")
        code = self.main(
            "--mode", "page", "--path", str(self.archive), "--state", str(self.state)
        )
        self.assertEqual(code, 2)
        self.assertIn("`bucket` must be", self.err.getvalue())
        self.assertFalse((self.state / "sweep.html").exists())
        self.assertFalse((self.state / "waiting.json").exists())


if __name__ == "__main__":
    unittest.main()

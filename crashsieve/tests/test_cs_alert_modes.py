"""Tests for the alert and session-check modes, through crashsieve.main and a fake Host.

Reports, the store, the configs and the state are invented under a temporary folder, and
the notifier is a fake, so no test reads real reports or shows a notification.
"""

from __future__ import annotations

import io
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_alert_record  # noqa: E402 - needs the library path installed above
import run_lock  # noqa: E402 - as above
from _cs_alert_fixtures import entry, write_store  # noqa: E402 - as above
from _cs_cli_harness import LATER, CliCase, crashsieve  # noqa: E402 - as above
from _cs_fixtures import report_bytes, write_report  # noqa: E402 - as above


class AlertModeTest(CliCase):
    """--mode alert."""

    def alert(self, *extra: str) -> int:
        """Run alert over the invented reports and the store file."""
        return self.main(
            "--mode",
            "alert",
            "--path",
            str(self.reports),
            "--store",
            str(self.store),
            *extra,
        )

    def test_alert_without_a_store_is_a_usage_error(self) -> None:
        self.assertEqual(self.main("--mode", "alert", "--path", str(self.reports)), 2)
        self.assertIn("alert needs --store", self.err.getvalue())

    def test_alert_announces_then_is_quiet(self) -> None:
        write_store(self.store)
        self.assertEqual(self.alert(), 0)
        self.assertIn("crashsieve: announced 3 finding(s): ", self.out.getvalue())
        self.assertEqual(self.alert(), 0)
        self.assertIn("crashsieve: nothing new to announce", self.out.getvalue())
        self.assertEqual(len(self.notifier.shown), 1)
        self.assertTrue((self.state / cs_alert_record.RECORD_NAME).is_file())

    def test_alert_reads_crashkeeps_archive_without_a_path(self) -> None:
        write_store(self.store)
        config = self.xdg / "crashkeep" / "config.toml"
        config.parent.mkdir(parents=True)
        config.write_text(
            f'archive = "{self.reports}"\n', encoding="utf-8", newline="\n"
        )
        self.assertEqual(self.main("--mode", "alert", "--store", str(self.store)), 0)
        self.assertEqual(len(self.notifier.shown), 1)

    def test_alert_without_any_archive_exits_1(self) -> None:
        write_store(self.store)
        self.assertEqual(self.main("--mode", "alert", "--store", str(self.store)), 1)
        self.assertIn("names no archive", self.err.getvalue())

    def test_alert_that_cannot_notify_exits_1(self) -> None:
        write_store(self.store)
        self.notifier.ok = False
        self.assertEqual(self.alert(), 1)
        self.assertIn("alerting needs attention", self.err.getvalue())

    def test_alert_with_a_missing_store_exits_1_naming_it(self) -> None:
        self.assertEqual(self.alert(), 1)
        self.assertIn(str(self.store), self.err.getvalue())

    def test_alert_with_its_lock_held_steps_aside(self) -> None:
        write_store(self.store)
        lock = run_lock.acquire(self.state / cs_alert_record.LOCK_NAME, private=True)
        assert lock is not None
        with lock:
            self.assertEqual(self.alert(), 0)
        self.assertIn(
            "another alert run is in progress; the next trigger runs again",
            self.out.getvalue(),
        )

    def test_an_explicit_state_folder_is_used(self) -> None:
        write_store(self.store)
        other = self.root / "elsewhere"
        self.assertEqual(self.alert("--state", str(other)), 0)
        self.assertTrue((other / cs_alert_record.RECORD_NAME).is_file())


class SessionCheckTest(CliCase):
    """--mode session-check: one line or none, exit 0 always."""

    def check(self, *extra: str) -> int:
        """Run session-check with `extra` options."""
        return self.main("--mode", "session-check", *extra)

    def clear_output(self) -> None:
        """Forget what earlier runs printed."""
        self.out.truncate(0)
        self.out.seek(0)

    def test_without_crashkeep_or_a_path_it_is_silent(self) -> None:
        self.assertEqual(self.check(), 0)
        self.assertEqual((self.out.getvalue(), self.err.getvalue()), ("", ""))

    def test_it_names_every_unrecorded_signature(self) -> None:
        write_store(self.store)
        self.assertEqual(
            self.check("--path", str(self.reports), "--store", str(self.store)), 0
        )
        self.assertEqual(
            self.out.getvalue(),
            f"crashsieve: 2 unrecorded signatures: samplecrash ({self.first}), "
            f"samplecrash ({self.second})\n",
        )

    def test_it_is_silent_when_the_store_knows_every_signature(self) -> None:
        write_store(self.store, entry("known", "ours", [self.first, self.second]))
        self.assertEqual(
            self.check("--path", str(self.reports), "--store", str(self.store)), 0
        )
        self.assertEqual(self.out.getvalue(), "")

    def test_it_finds_the_store_the_last_alert_run_used(self) -> None:
        write_store(self.store, entry("known", "ours", [self.first]))
        self.main(
            "--mode", "alert", "--path", str(self.reports), "--store", str(self.store)
        )
        self.clear_output()
        self.assertEqual(self.check("--path", str(self.reports)), 0)
        self.assertEqual(
            self.out.getvalue(),
            f"crashsieve: 1 unrecorded signature: samplecrash ({self.second})\n",
        )

    def test_it_names_an_open_lead_grown_since_the_alert_run_marked_it(self) -> None:
        write_store(self.store, entry("lead", "open-lead", [self.first]))
        self.main(
            "--mode", "alert", "--path", str(self.reports), "--store", str(self.store)
        )
        write_report(self.reports, "d.ips", report_bytes(time=LATER))
        self.clear_output()
        self.assertEqual(self.check("--path", str(self.reports)), 0)
        self.assertEqual(
            self.out.getvalue(),
            f"crashsieve: 1 unrecorded signature: samplecrash ({self.second}); "
            f"1 open lead grown: samplecrash ({self.first}) 3 reports, "
            "2 at its last update\n",
        )

    def test_without_a_record_no_lead_is_listed(self) -> None:
        write_store(self.store, entry("lead", "open-lead", [self.first]))
        write_report(self.reports, "d.ips", report_bytes(time=LATER))
        self.assertEqual(
            self.check("--path", str(self.reports), "--store", str(self.store)), 0
        )
        self.assertEqual(
            self.out.getvalue(),
            f"crashsieve: 1 unrecorded signature: samplecrash ({self.second})\n",
        )

    def test_with_no_store_anywhere_it_is_silent(self) -> None:
        self.assertEqual(self.check("--path", str(self.reports)), 0)
        self.assertEqual(self.out.getvalue(), "")

    def test_each_failure_is_one_could_not_run_line_and_exit_0(self) -> None:
        not_a_folder = self.root / "not-a-folder"
        not_a_folder.write_bytes(b"")
        nested = "[" * 5000 + "]" * 5000
        deep_store = self.root / "deep-store.toml"
        deep_store.write_text("entry = " + nested, encoding="utf-8", newline="\n")
        deep_config = self.root / "deep.toml"
        deep_config.write_text("store = " + nested, encoding="utf-8", newline="\n")
        nul_config = self.root / "nul.toml"
        nul_config.write_text('store = "/a\\u0000"\n', encoding="utf-8", newline="\n")
        cases = (
            ("--path", str(self.reports), "--store", str(deep_store)),
            ("--path", str(self.reports), "--config", str(deep_config)),
            ("--path", str(self.reports), "--config", str(nul_config)),
            ("--path", str(self.reports), "--store", str(self.store)),
            ("--path", str(self.root / "gone"), "--store", str(self.store)),
            ("--path", str(self.reports), "--config", str(self.root / "no.toml")),
            ("--path", str(self.reports), "--state", str(not_a_folder)),
        )
        for argv in cases:
            with self.subTest(argv=argv[2:]):
                self.clear_output()
                self.assertEqual(self.check(*argv), 0)
                lines = self.out.getvalue().splitlines()
                self.assertEqual(len(lines), 1)
                self.assertIn("could not run", lines[0])


class HelpTest(CliCase):
    """--help lists the new modes and the state option."""

    def test_help_names_the_alert_modes(self) -> None:
        stdout = io.StringIO()
        with redirect_stdout(stdout), self.assertRaises(SystemExit):
            crashsieve.main(["--help"], self.host)
        for word in ("alert", "session-check", "--state"):
            self.assertIn(word, stdout.getvalue())


if __name__ == "__main__":
    unittest.main()

"""Tests for crashkeep.py with an inbox: run's counts line, install, and status.

Every case runs in temporary folders with launchd replaced at `launchd_agent`'s own calls,
so none reads the real report folders, the real config or the real agent. The reports are
invented, as in test_ck_inbox.
"""

from __future__ import annotations

import os
import plistlib
import stat
import unittest
from pathlib import Path
from unittest import mock

import ck_agent  # noqa: F401 - puts the shared libraries on sys.path, so it comes first
import ck_installed
import launchd_agent
from _ck_cli_case import LOADED, CliCase
from _ck_fixtures import write_file

REPORT = (
    b"==1==ERROR: AddressSanitizer: stack-overflow on address 0x0\n"
    b"    #0 0x1000 in walk /<build>/src/tree.c:40:3\n"
    b"SUMMARY: AddressSanitizer: stack-overflow /<build>/src/tree.c:40\n"
)
UNFINISHED = REPORT.rsplit(b"SUMMARY", 1)[0]
_DRIFT = (
    "crashkeep: the installed agent's inbox is not the config's inbox; reinstall it"
)


class InboxCliTest(CliCase):
    """The inbox through main(): the run's line, install's folder and record, status."""

    def setUp(self) -> None:
        """This case's inbox path and its one configured source, made."""
        super().setUp()
        self.inbox = self.root / "inbox"
        self.src.mkdir()

    def write_inbox_config(self) -> None:
        """A config naming this case's archive, source and inbox."""
        self.write_config(f'inbox = "{self.inbox}"\n')

    def install(self) -> dict[str, object]:
        """Install with launchd replaced, the plist written; return the plist."""
        written: dict[str, object] = {}

        def write_plist(
            *_: object, plist_path: Path, plist: bytes, **__: object
        ) -> None:
            write_file(plist_path.parent, plist_path.name, plist)
            written.update(plistlib.loads(plist))

        with mock.patch.object(launchd_agent, "install_agent", side_effect=write_plist):
            code = self.main("--mode", "install")
        self.assertEqual(code, 0, self.err.getvalue())
        return written

    def status(self) -> int:
        """Run status afresh with launchd answering that the agent is loaded."""
        self.out.seek(0), self.out.truncate()
        with mock.patch.object(launchd_agent, "agent_state", return_value=LOADED):
            return self.main("--mode", "status")

    # --- run ---------------------------------------------------------------------------

    def test_a_run_names_waiting_reports_and_exits_0(self) -> None:
        self.write_inbox_config()
        write_file(self.inbox, "tree.1", UNFINISHED)
        write_file(self.inbox, "tree.2", REPORT)
        self.assertEqual(self.main("--mode", "run"), 0, self.err.getvalue())
        self.assertIn(
            "1 new, 0 already kept, 0 skipped, 0 pruned, 0 failed, 1 waiting\n",
            self.out.getvalue(),
        )

    def test_a_run_with_no_inbox_prints_the_line_it_always_has(self) -> None:
        self.write_config()
        self.assertEqual(self.main("--mode", "run"), 0)
        self.assertEqual(
            self.out.getvalue(),
            "crashkeep: 0 new, 0 already kept, 0 skipped, 0 pruned, 0 failed\n",
        )

    def test_an_over_cap_report_fails_the_run(self) -> None:
        self.write_inbox_config()
        write_file(self.inbox, "big.sanitizer", REPORT + b" " * (4 * 1024 * 1024))
        self.assertEqual(self.main("--mode", "run"), 1)
        self.assertIn("big.sanitizer", self.err.getvalue())

    # --- install -----------------------------------------------------------------------

    def test_install_creates_the_inbox_privately_watches_and_records_it(self) -> None:
        self.write_inbox_config()
        plist = self.install()
        self.assertEqual(stat.S_IMODE(self.inbox.stat().st_mode), 0o700)
        self.assertEqual(plist["WatchPaths"], [str(self.src), str(self.inbox)])
        record = ck_installed.read_install_record(self.state)
        assert record is not None
        self.assertEqual(record.inbox, str(self.inbox))

    def test_install_keeps_an_existing_inbox_s_mode(self) -> None:
        self.inbox.mkdir(mode=0o750)
        os.chmod(self.inbox, 0o750)
        self.write_inbox_config()
        self.install()
        self.assertEqual(stat.S_IMODE(self.inbox.stat().st_mode), 0o750)

    def test_an_inbox_alone_is_something_to_watch(self) -> None:
        self.src.rmdir()
        self.write_inbox_config()
        self.assertEqual(self.install()["WatchPaths"], [str(self.inbox)])

    def test_install_without_an_inbox_records_null_and_makes_none(self) -> None:
        self.write_config()
        self.assertEqual(self.install()["WatchPaths"], [str(self.src)])
        record = ck_installed.read_install_record(self.state)
        assert record is not None
        self.assertIsNone(record.inbox)
        self.assertFalse(self.inbox.exists())

    # --- status ------------------------------------------------------------------------

    def test_an_inbox_added_since_install_is_drift_until_a_reinstall(self) -> None:
        self.write_config()
        self.install()
        self.write_record()
        self.write_inbox_config()
        self.assertEqual(self.status(), 1)
        self.assertIn(_DRIFT, self.out.getvalue())
        self.install()
        self.assertEqual(self.status(), 0, self.out.getvalue())

    def test_status_names_waiting_reports_on_the_healthy_line(self) -> None:
        self.write_inbox_config()
        self.install()
        write_file(self.inbox, "tree.1", UNFINISHED)
        self.assertEqual(self.main("--mode", "run"), 0)
        self.assertEqual(self.status(), 0, self.out.getvalue())
        self.assertIn("1 waiting in the inbox", self.out.getvalue())


if __name__ == "__main__":
    unittest.main()

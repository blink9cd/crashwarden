"""Tests for `--mode alert` on Windows: the toast's words, and the page's alert row.

They run on any system, as `_cs_windows_case` does, and nothing here shows a notification.
"""

from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path, PureWindowsPath
from typing import Any
from unittest import mock

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_alert  # noqa: E402 - needs the library path installed above
import cs_group  # noqa: E402 - as above
import cs_notify  # noqa: E402 - as above
import cs_page_build  # noqa: E402 - as above
import cs_sweep  # noqa: E402 - as above
import launchd_agent  # noqa: E402 - as above
from _cs_alert_fixtures import entry, write_store  # noqa: E402 - as above
from _cs_dump_fixtures import (  # noqa: E402 - as above
    MAC_PLATFORM,
    SAMPLE_TIME,
    WINDOWS_PC,
    windows_dump,
)
from _cs_windows_case import WindowsCase  # noqa: E402 - as above


class AlertTest(WindowsCase):
    """--mode alert on Windows: the page's health row, and what the toast may hold."""

    #: An invented account, planted in the paths a dump and its file carry.
    ACCOUNT = "planted-account"

    def plant(self, **options: Any) -> Path:
        """A folder of its own holding one dump whose every path names the account."""
        folder = PureWindowsPath("C:/", "Users", self.ACCOUNT, "lab")
        modules = ((str(folder / "lab_sample.exe"), WINDOWS_PC & ~0xFFFF, 0x10_0000),)
        dumps = Path(tempfile.mkdtemp(dir=self.root)) / self.ACCOUNT
        dumps.mkdir()
        (dumps / "lab_sample.exe.4242.dmp").write_bytes(
            windows_dump(modules=modules, **options)
        )
        return dumps

    def run_on(self, mode: str, dumps: Path, state: Path) -> int:
        """Run `mode` over `dumps`; no sibling's status may run."""
        with mock.patch.object(cs_page_build, "real_run", side_effect=AssertionError):
            return self.main(
                *("--mode", mode, "--path", str(dumps), "--store", str(self.store)),
                *("--state", str(state)),
            )

    def assert_clean(self, text: str) -> None:
        """`text` names the program, and holds no path and no account."""
        self.assertIn("lab_sample.exe", text)
        for forbidden in (self.ACCOUNT, "\\", "/", ".dmp"):
            self.assertNotIn(forbidden, text)

    def test_neither_the_toast_nor_the_session_line_names_a_path_or_account(
        self,
    ) -> None:
        write_store(self.store)
        self.use(alert="Ready")
        cases: tuple[tuple[str, dict[str, Any]], ...] = (
            ("Windows", {}),
            ("platform 0", {"platform": 0}),
            ("macOS", {"platform": MAC_PLATFORM}),
            ("no system info", {"omit": frozenset({7})}),
        )
        for index, (name, options) in enumerate(cases):
            with self.subTest(dump=name):
                self.printed()
                self.notifier.shown.clear()
                dumps, state = self.plant(**options), self.root / f"state-{index}"
                self.assertEqual(
                    self.run_on("alert", dumps, state), 0, self.err.getvalue()
                )
                ((title, message),) = self.notifier.shown
                self.assertEqual(title, cs_notify.TITLE)
                self.assert_clean(message)
                self.printed()
                self.assertEqual(self.run_on("session-check", dumps, state), 0)
                self.assert_clean(self.printed())
                # The page was written, so its alert row was judged without launchd.
                self.assertTrue((state / "sweep.html").is_file())

    def test_a_lead_seen_again_names_no_path_in_either_text(self) -> None:
        self.use(alert="Ready")
        dumps = self.plant(platform=0)
        (row,) = cs_sweep.sweep([dumps], since=None).rows
        lead = entry("lab-lead", cs_alert.OPEN_LEAD, [cs_group.signature_id(row)])
        write_store(self.store, lead)
        self.assertEqual(self.run_on("alert", dumps, self.state), 0)
        self.assertEqual(self.notifier.shown, [])
        first = next(dumps.iterdir())
        first.with_name("later.dmp").write_bytes(
            first.read_bytes().replace(
                struct.pack("<Q", SAMPLE_TIME), struct.pack("<Q", SAMPLE_TIME + 90)
            )
        )
        self.printed()
        self.assertEqual(self.run_on("session-check", dumps, self.state), 0)
        line = self.printed()
        self.assertIn("1 open lead grown", line)
        self.assert_clean(line)
        self.assertEqual(self.run_on("alert", dumps, self.state), 0)
        self.assertIn("open lead seen again", self.notifier.shown[0][1])
        self.assert_clean(self.notifier.shown[0][1])

    def test_the_pages_task_scheduler_read_is_bounded(self) -> None:
        write_store(self.store)
        self.use(alert="Ready")
        self.assertEqual(self.run_on("alert", self.plant(), self.state), 0)
        self.assertEqual(self.tasks.timeouts, [launchd_agent.SESSION_CALL_TIMEOUT_S])


if __name__ == "__main__":
    unittest.main()

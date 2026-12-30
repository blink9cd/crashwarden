"""Tests for `--mode page`'s run lock: the default page is written under the alert's lock.

The alert run writes the default `sweep.html` and `waiting.json` while it holds
`alert.lock`, so `page` on the default target holds it too, and the two never interleave
their writes. A test holds the lock itself, through `run_lock`, the alert run's own
library; the wait is shortened so a held lock is a quick refusal. `--to` names a page the
alert never writes, so it takes no lock. Every path is under the harness's temporary folder.
"""

from __future__ import annotations

import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_page_build  # noqa: E402 - needs the library path installed above
import cs_page_modes  # noqa: E402 - as above
import launchd_agent  # noqa: E402 - as above
import run_lock  # noqa: E402 - as above
from _cs_cli_harness import CliCase  # noqa: E402 - as above
from cs_alert_record import LOCK_NAME, PRIVATE_LOCK  # noqa: E402 - as above
from cs_page_render import PAGE_OPENING  # noqa: E402 - as above

#: A wait short enough that a held lock fails the test run quickly.
_SHORT_WAIT_S = 0.2


def _no_run(argv: object, timeout: float) -> None:
    """Answer no sibling's status, as if it timed out."""
    del argv, timeout


class PageLockTest(CliCase):
    """`--mode page` on the default target holds `alert.lock` while it writes."""

    def setUp(self) -> None:
        """Point the Host's script into the temporary folder and stub the seams."""
        super().setUp()
        self.host = replace(
            self.host, script=self.root / "crashsieve" / "crashsieve.py"
        )
        for target, name, value in (
            (cs_page_build, "real_run", _no_run),
            (
                launchd_agent,
                "print_service",
                lambda ctl, label: launchd_agent.ServicePrint(
                    launchd_agent.AgentState.ABSENT, "", ""
                ),
            ),
            (cs_page_modes, "LOCK_WAIT_S", _SHORT_WAIT_S),
        ):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def page(self, *extra: str) -> int:
        """Run page over the invented reports into this case's state folder."""
        return self.main(
            "--mode",
            "page",
            "--path",
            str(self.reports),
            "--state",
            str(self.state),
            *extra,
        )

    def hold(self) -> None:
        """Hold the alert's lock, as a running alert run does, until the test ends."""
        lock = run_lock.acquire(self.state / LOCK_NAME, private=PRIVATE_LOCK)
        assert lock is not None
        self.addCleanup(lock.release)

    def test_the_default_page_is_written_holding_the_lock(self) -> None:
        held: list[bool] = []
        real_write = cs_page_modes.write_page

        def write_noting_the_lock(path: Path, text: str, *, recheck: bool) -> None:
            held.append(run_lock.is_held(self.state / LOCK_NAME, private=PRIVATE_LOCK))
            real_write(path, text, recheck=recheck)

        with mock.patch.object(cs_page_modes, "write_page", write_noting_the_lock):
            self.assertEqual(self.page(), 0, self.err.getvalue())
        self.assertEqual(held, [True])
        # Let go once written: an alert run can take it again.
        self.assertFalse(run_lock.is_held(self.state / LOCK_NAME, private=PRIVATE_LOCK))

    def test_a_held_lock_waits_then_exits_2_writing_nothing(self) -> None:
        self.hold()
        self.assertEqual(self.page(), 2)
        self.assertIn("an alert run is writing the page", self.err.getvalue())
        self.assertFalse((self.state / "sweep.html").exists())
        self.assertFalse((self.state / "waiting.json").exists())

    def test_to_takes_no_lock(self) -> None:
        self.hold()
        target = self.root / "out" / "page.html"
        target.parent.mkdir()
        self.assertEqual(self.page("--to", str(target)), 0, self.err.getvalue())
        self.assertTrue(target.read_text("utf-8").startswith(PAGE_OPENING))


class LockWaitTest(unittest.TestCase):
    """The wait outlasts an alert run, whose two sibling statuses take up to 10 s each."""

    def test_the_wait_is_a_minute(self) -> None:
        self.assertEqual(cs_page_modes.LOCK_WAIT_S, 60.0)


if __name__ == "__main__":  # pragma: no cover - the suite is run by unittest discovery
    unittest.main()

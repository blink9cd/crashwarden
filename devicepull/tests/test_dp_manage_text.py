"""Tests for `--mode add-device` as text: it waits for the new device's first result."""

from __future__ import annotations

import unittest
from collections.abc import Callable

import dp_agent  # puts the shared libraries on sys.path, so it comes first
import dp_problem
import dp_state
from _dp_cli_case import NOW
from _dp_launchctl import ScriptedLaunchctl
from _dp_manage_case import LISTED, PHONE, TABLET, ManageCase

STAMP = NOW.isoformat(timespec="seconds")
BEFORE = "2021-03-04T05:06:06+00:00"


class Timeline(ScriptedLaunchctl):
    """launchd whose facts change as the command sleeps: one step for each sleep."""

    def __init__(self, *steps: Callable[[Timeline], None], running: bool) -> None:
        super().__init__(dp_agent.LABEL, running=running)
        self.steps = list(steps)

    def sleep(self, seconds: float) -> None:
        super().sleep(seconds)
        if self.steps:
            self.steps.pop(0)(self)


def ends(launchd: Timeline) -> None:
    """The pull ends."""
    launchd.running = False


def goes_on(_launchd: Timeline) -> None:
    """Nothing changes."""


def unknown(launchd: Timeline) -> None:
    """launchd's state word is one the tool does not know."""
    launchd.state = "invented state"


class FollowTest(ManageCase):
    """The text form, over a scripted launchd and its own clock."""

    def setUp(self) -> None:
        super().setUp()
        self.found(devices=[LISTED])

    def record(
        self, attempt: str = STAMP, error: str | None = None
    ) -> Callable[[Timeline], None]:
        """A step recording the phone's attempt at `attempt`."""

        def step(_launchd: Timeline) -> None:
            success = attempt if error is None else None
            failure = None if error is None else dp_state.FAILURE_DEVICE
            entry = dp_state.DeviceRecord(attempt, attempt, success, 3, error, failure)
            dp_state.write_last_run(
                self.state, dp_state.RunRecord(attempt, {PHONE: entry})
            )

        return step

    def add(
        self, *steps: Callable[[Timeline], None], running: bool = False
    ) -> tuple[Timeline, str]:
        """Add the phone with launchd stepping so: launchd, and the last line said."""
        launchd = Timeline(*steps, running=running)
        self.use(launchd)
        code, text = self.said("--mode", "add-device")
        self.assertEqual(code, 0, text)
        self.assertTrue(text.startswith("devicepull: iPhone 12 mini was added."), text)
        return launchd, text.splitlines()[-1]

    def test_the_result_is_waited_for_and_said(self) -> None:
        launchd, line = self.add(goes_on, self.record())
        self.assertEqual(line, "devicepull: Copied 3 crash report(s).")
        self.assertEqual(launchd.verbs.count("kickstart"), 1)

    def test_a_first_copy_that_failed_says_what_to_do(self) -> None:
        error = "ERROR: Could not connect to lockdownd, error code -19"
        _launchd, line = self.add(self.record(error=error))
        self.assertEqual(
            line, f"devicepull: Its first copy did not work. {dp_problem.TRUST}"
        )

    def test_an_unknown_first_failure_says_it_did_not_work_only_once(self) -> None:
        line = self.add(self.record(error="strange"))[1]
        self.assertEqual(
            line,
            "devicepull: Its first copy did not work. The tool said: strange",
        )

    def test_a_pull_already_running_is_started_again_once_when_it_ends(self) -> None:
        launchd, line = self.add(goes_on, ends, self.record(), running=True)
        self.assertEqual(line, "devicepull: Copied 3 crash report(s).")
        self.assertEqual(launchd.verbs.count("kickstart"), 1)

    def test_it_is_never_started_a_second_time(self) -> None:
        launchd, line = self.add(ends, ends, running=True)
        self.assertIn("ended without trying it", line)
        self.assertEqual(launchd.verbs.count("kickstart"), 1)

    def test_a_started_pull_that_ends_untried_is_not_started_again(self) -> None:
        launchd, line = self.add(ends)
        self.assertIn("ended without trying it", line)
        self.assertEqual(launchd.verbs.count("kickstart"), 1)

    def test_a_state_not_known_is_waited_through_and_starts_nothing(self) -> None:
        launchd, line = self.add(unknown, running=True)
        self.assertIn("still going", line)
        self.assertEqual(launchd.verbs.count("kickstart"), 0)
        self.assertGreaterEqual(launchd.now, 300)

    def test_after_five_minutes_it_says_the_pull_is_still_going(self) -> None:
        launchd, line = self.add()
        self.assertIn("No result after 5 minutes; the pull may be still going", line)
        self.assertEqual(launchd.now, 300)

    def test_an_earlier_result_or_one_with_no_time_is_not_the_new_one(self) -> None:
        for stamp in (BEFORE, "not a time", "2021-03-04T05:06:07"):
            with self.subTest(stamp):
                self.assertIn("still going", self.add(self.record(stamp))[1])
                self.said("--mode", "remove-device", "--id", PHONE)

    def test_a_start_again_that_is_refused_or_off_is_said(self) -> None:
        def refuses(launchd: Timeline) -> None:
            launchd.running = False
            launchd.refuse = frozenset({"kickstart"})

        def switches_off(launchd: Timeline) -> None:
            launchd.running = False
            self.disabled.return_value = True

        for step, words in ((refuses, "could not be started"), (switches_off, "off")):
            with self.subTest(words):
                self.assertIn(words, self.add(step, running=True)[1])
                self.said("--mode", "remove-device", "--id", PHONE)

    def test_a_record_that_cannot_be_read_leaves_the_device_added(self) -> None:
        def blocks(_launchd: Timeline) -> None:
            (self.state / dp_state.LAST_RUN_NAME).mkdir()

        self.assertIn("result could not be read", self.add(blocks)[1])
        self.assertIn(PHONE, self.text())

    def test_a_pull_that_is_off_is_not_waited_for(self) -> None:
        self.loaded(disabled=True)
        code, text = self.said("--mode", "add-device")
        self.assertEqual((code, text.count("\n"), self.launchd.now), (0, 1, 0.0))
        self.assertIn("switched off", text)

    def test_several_are_listed_with_the_option_that_picks_each(self) -> None:
        self.found(devices=[LISTED], udids=[TABLET])
        code, text = self.said("--mode", "add-device")
        self.assertEqual(code, 3)
        self.assertIn(f"devicepull:   iPhone 12 mini: --id {PHONE}\n", text)
        self.assertIn(f"devicepull:   unknown model: --id {TABLET}\n", text)

    def test_an_id_not_found_is_refused_on_both_streams(self) -> None:
        code, text = self.said("--mode", "add-device", "--id", "nobody")
        self.assertEqual(code, 2)
        self.assertTrue(text.startswith("add-device: "), text)
        self.assertTrue(self.err.getvalue().startswith("devicepull: "))


if __name__ == "__main__":
    unittest.main()

"""Tests for dp_pull: starting devicepull's agent, and saying what state it is in."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path

import dp_agent  # puts the shared libraries on sys.path, so it comes first
import dp_pull
from _dp_launchctl import UID, ScriptedLaunchctl

import launchd_agent


#: launchd's words while a job is being started, before it reads `running`.
SPAWNING = ("xpcproxy", "spawn scheduled")
#: A state word this tool does not know, and a print with no state line at all.
UNRECOGNIZED = ("invented state", "")


class PullCase(unittest.TestCase):
    """A temporary home, with the agent's plist when a test wants one."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)

    def write_plist(self) -> None:
        path = dp_agent.plist_path(self.home)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"invented")


class StartTest(PullCase):
    """`start` for each state the agent can be in."""

    def setUp(self) -> None:
        super().setUp()
        self.installs = 0

    def start(self, scripted: ScriptedLaunchctl, *, plist: bool = True) -> str:
        if plist:
            self.write_plist()
        return dp_pull.start(scripted.ctl(), self.home, self.install)

    def install(self) -> None:
        self.installs += 1

    def test_an_idle_agent_is_started(self) -> None:
        scripted = ScriptedLaunchctl(dp_agent.LABEL)
        self.assertEqual(self.start(scripted), "started")
        self.assertIn("kickstart", scripted.verbs)
        self.assertEqual(self.installs, 0)

    def test_a_running_agent_is_left_alone(self) -> None:
        scripted = ScriptedLaunchctl(dp_agent.LABEL, running=True)
        self.assertEqual(self.start(scripted), "running")
        self.assertNotIn("kickstart", scripted.verbs)

    def test_a_running_agent_whose_plist_is_gone_is_not_reinstalled(self) -> None:
        # An install unloads the loaded copy first, which would kill the pull under way.
        scripted = ScriptedLaunchctl(dp_agent.LABEL, running=True)
        self.assertEqual(self.start(scripted, plist=False), "running")
        self.assertEqual(self.installs, 0)

    def test_a_spawning_agent_is_left_alone_with_a_plist_or_without(self) -> None:
        # launchd prints `xpcproxy`, with a live pid, between the spawn and the exec.
        for state in SPAWNING:
            for plist in (False, True):
                scripted = ScriptedLaunchctl(dp_agent.LABEL, state=state)
                with self.subTest(state=state, plist=plist):
                    self.assertEqual(self.start(scripted, plist=plist), "running")
                    self.assertEqual(self.installs, 0)
                    self.assertNotIn("kickstart", scripted.verbs)

    def test_an_unrecognized_state_is_never_installed_over(self) -> None:
        for state in UNRECOGNIZED:
            scripted = ScriptedLaunchctl(dp_agent.LABEL, state=state)
            dp_agent.plist_path(self.home).unlink(missing_ok=True)
            with self.subTest(state), self.assertRaises(launchd_agent.LaunchdError):
                self.start(scripted, plist=False)
            self.assertEqual(self.installs, 0)
            self.assertNotIn("kickstart", scripted.verbs)

    def test_an_unrecognized_state_with_a_plist_is_only_kickstarted(self) -> None:
        # A plain kickstart never stops a process, so it is safe whatever the state means.
        for state in UNRECOGNIZED:
            scripted = ScriptedLaunchctl(dp_agent.LABEL, state=state)
            with self.subTest(state):
                self.assertEqual(self.start(scripted), "started")
                self.assertIn("kickstart", scripted.verbs)
                self.assertEqual(self.installs, 0)

    def test_an_idle_agent_whose_plist_is_gone_is_installed(self) -> None:
        scripted = ScriptedLaunchctl(dp_agent.LABEL)
        self.assertEqual(self.start(scripted, plist=False), "started")
        self.assertEqual(self.installs, 1)
        self.assertNotIn("kickstart", scripted.verbs)

    def test_a_switched_off_agent_stays_off(self) -> None:
        scripted = ScriptedLaunchctl(dp_agent.LABEL, loaded=False, disabled=True)
        self.assertEqual(self.start(scripted), "off")
        self.assertEqual(self.installs, 0)

    def test_a_missing_agent_is_installed_which_runs_it(self) -> None:
        scripted = ScriptedLaunchctl(dp_agent.LABEL, loaded=False)
        self.assertEqual(self.start(scripted, plist=False), "started")
        self.assertEqual(self.start(scripted), "started")
        self.assertEqual(self.installs, 2)
        self.assertNotIn("kickstart", scripted.verbs)

    def test_an_unread_switch_starts_and_installs_nothing(self) -> None:
        scripted = ScriptedLaunchctl(
            dp_agent.LABEL, loaded=False, refuse=("print-disabled",)
        )
        with self.assertRaises(launchd_agent.LaunchdError):
            self.start(scripted)
        self.assertEqual(self.installs, 0)

    def test_a_refused_start_and_an_unknown_answer_raise(self) -> None:
        for verb in ("kickstart", "print"):
            scripted = ScriptedLaunchctl(dp_agent.LABEL, refuse=(verb,))
            with self.subTest(verb), self.assertRaises(launchd_agent.LaunchdError):
                self.start(scripted)

    def test_a_kickstart_that_cannot_run_or_hangs_raises_in_plain_words(self) -> None:
        failures = {
            "did not finish within 10 s": subprocess.TimeoutExpired(["invented"], 10),
            "could not run: no launchctl": OSError("no launchctl"),
        }
        for words, failure in failures.items():
            scripted = ScriptedLaunchctl(dp_agent.LABEL)
            ctl = scripted.ctl()

            def run(
                argv: Sequence[str],
                timeout: float,
                failure: Exception = failure,
                scripted: ScriptedLaunchctl = scripted,
            ) -> subprocess.CompletedProcess[str]:
                if argv[1] == "kickstart":
                    raise failure
                return scripted.run(argv, timeout)

            broken = launchd_agent.Launchctl(
                run=run, uid=UID, clock=ctl.clock, sleep=ctl.sleep
            )
            self.write_plist()
            with (
                self.subTest(words),
                self.assertRaises(launchd_agent.LaunchdError) as caught,
            ):
                dp_pull.start(broken, self.home, self.install)
            self.assertIn(words, str(caught.exception))
            self.assertNotIn("invented", str(caught.exception))


class RunningTest(unittest.TestCase):
    """`running` as launchd answers it."""

    def test_running_idle_absent_and_unknown(self) -> None:
        cases = (
            (ScriptedLaunchctl(dp_agent.LABEL, running=True), True),
            (ScriptedLaunchctl(dp_agent.LABEL), False),
            (ScriptedLaunchctl(dp_agent.LABEL, loaded=False), False),
            (ScriptedLaunchctl(dp_agent.LABEL, refuse=("print",)), None),
        )
        for scripted, wanted in cases:
            with self.subTest(wanted):
                self.assertIs(dp_pull.running(scripted.ctl()), wanted)

    def test_a_spawning_job_is_running_and_an_unrecognized_state_is_not_known(
        self,
    ) -> None:
        wanted = dict.fromkeys(SPAWNING, True) | dict.fromkeys(UNRECOGNIZED)
        for state, answer in wanted.items():
            scripted = ScriptedLaunchctl(dp_agent.LABEL, state=state)
            with self.subTest(state):
                self.assertIs(dp_pull.running(scripted.ctl()), answer)


class AgentWordTest(PullCase):
    """The agent's word in the listing."""

    def word(self, scripted: ScriptedLaunchctl) -> str:
        return dp_pull.agent_word(scripted.ctl(), self.home)

    def test_a_loaded_agent_is_on(self) -> None:
        self.write_plist()
        self.assertEqual(self.word(ScriptedLaunchctl(dp_agent.LABEL)), "on")

    def test_a_switched_off_agent_is_off(self) -> None:
        self.write_plist()
        scripted = ScriptedLaunchctl(dp_agent.LABEL, loaded=False, disabled=True)
        self.assertEqual(self.word(scripted), "off")

    def test_an_uninstalled_agent_is_absent_whatever_the_old_switch_says(self) -> None:
        scripted = ScriptedLaunchctl(dp_agent.LABEL, loaded=False, disabled=True)
        self.assertEqual(self.word(scripted), "absent")

    def test_an_answer_that_cannot_be_read_is_unknown(self) -> None:
        self.write_plist()
        for verb in ("print", "print-disabled"):
            with self.subTest(verb):
                scripted = ScriptedLaunchctl(dp_agent.LABEL, refuse=(verb,))
                self.assertEqual(self.word(scripted), "unknown")


if __name__ == "__main__":
    unittest.main()

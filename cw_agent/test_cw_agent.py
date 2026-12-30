#!/usr/bin/env python3
"""Tests for cw_agent: launchd's two answers about an agent, and what a late one means.

launchctl is scripted here and its clock advances by each hung call's own bound, so no case
reaches the real launchd or waits.

Entry point assumptions: standalone, or discovered by the folder's gate.
"""

from __future__ import annotations

import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path

_HERE = Path(__file__).resolve().parent
# The library sits under `utilities/` in the source tree and flat at the root in the
# published layout, so each folder above this one is looked in both ways.
sys.path[:0] = [
    str(folder)
    for base in _HERE.parents[:3]
    for folder in (base / "launchd_agent",)
    if folder.is_dir()
]
sys.path.insert(0, str(_HERE))

import cw_agent  # noqa: E402 - import follows the sys.path bootstrap above
import launchd_agent  # noqa: E402 - as above
from launchd_agent import AgentState  # noqa: E402 - as above

LABEL = "local.sampletool"


class Scripted:
    """A launchctl that answers by verb, hangs on the verbs named, and keeps time."""

    def __init__(
        self,
        *,
        hang: Sequence[str] = (),
        refuse: Sequence[str] = (),
        loaded: bool = True,
        disabled: bool = False,
    ) -> None:
        self.hang, self.refuse = hang, refuse
        self.loaded, self.disabled = loaded, disabled
        self.now = 0.0

    def run(
        self, argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """Answer one call; a hung one uses its whole bound first."""
        verb = argv[1]
        if verb in self.hang:
            self.now += timeout
            raise subprocess.TimeoutExpired(list(argv), timeout)
        if verb in self.refuse:
            return subprocess.CompletedProcess(list(argv), 1, "", "refused")
        if verb == "print-disabled":
            word = "disabled" if self.disabled else "enabled"
            out = f'disabled services = {{\n\t"{LABEL}" => {word}\n}}\n'
            return subprocess.CompletedProcess(list(argv), 0, out, "")
        code = 0 if self.loaded else launchd_agent.PRINT_ABSENT_RC
        return subprocess.CompletedProcess(list(argv), code, "", "")

    def ctl(self) -> launchd_agent.Launchctl:
        """The Launchctl a status command is handed."""
        return launchd_agent.Launchctl(
            run=self.run, uid=501, clock=lambda: self.now, sleep=lambda _: None
        )


class ReadSwitchTest(unittest.TestCase):
    """`read_switch`: off, on, refused, or late."""

    def read(self, script: Scripted, *, installed: bool = True) -> cw_agent.Switch:
        """The switch as `script` answers it."""
        return cw_agent.read_switch(
            script.ctl(), LABEL, name="the agent", installed=installed
        )

    def test_off_needs_an_installed_plist(self) -> None:
        self.assertTrue(self.read(Scripted(disabled=True)).off)
        self.assertFalse(self.read(Scripted(disabled=True), installed=False).off)

    def test_on_says_nothing(self) -> None:
        self.assertEqual(self.read(Scripted()), cw_agent.Switch())

    def test_a_refused_read_is_a_problem(self) -> None:
        read = self.read(Scripted(refuse=["print-disabled"]))
        self.assertEqual((read.off, read.late), (False, ()))
        self.assertEqual(
            read.problems,
            (
                "launchd's switch for the agent cannot be read: "
                f"{LABEL}: launchctl print-disabled failed",
            ),
        )

    def test_a_slow_read_is_late_and_never_a_problem(self) -> None:
        read = self.read(Scripted(hang=["print-disabled"]))
        self.assertEqual((read.off, read.problems), (False, ()))
        self.assertEqual(
            read.late, ("launchd's switch for the agent did not answer in time",)
        )

    def test_a_slow_read_with_no_plist_leaves_nothing_in_doubt(self) -> None:
        # Off counts only with a plist, so the late answer could not have mattered.
        read = self.read(Scripted(hang=["print-disabled"]), installed=False)
        self.assertEqual(read, cw_agent.Switch())


class ReadStateTest(unittest.TestCase):
    """`read_state`: launchd's state, None and a late line when it was slow."""

    def test_each_settled_state_is_passed_on(self) -> None:
        cases = (
            (Scripted(), AgentState.LOADED),
            (Scripted(loaded=False), AgentState.ABSENT),
            (Scripted(refuse=["print"]), AgentState.UNKNOWN),
        )
        for script, state in cases:
            with self.subTest(state=state):
                read = cw_agent.read_state(script.ctl(), LABEL, name="the agent")
                self.assertEqual(read, (state, ()))

    def test_a_slow_print_is_no_state_and_one_late_line(self) -> None:
        read = cw_agent.read_state(
            Scripted(hang=["print"]).ctl(), LABEL, name="the agent"
        )
        self.assertEqual(
            read, (None, ("launchd did not answer about the agent in time",))
        )


class MayBeOffTest(unittest.TestCase):
    """`may_be_off`: only a late switch, and no word that the agent is loaded."""

    def test_a_late_switch_leaves_it_open_unless_the_agent_is_loaded(self) -> None:
        for state in (None, AgentState.ABSENT, AgentState.UNKNOWN):
            with self.subTest(state=state):
                self.assertTrue(cw_agent.may_be_off(state, switch_late=True))
        self.assertFalse(cw_agent.may_be_off(AgentState.LOADED, switch_late=True))

    def test_a_switch_that_answered_settles_it(self) -> None:
        for state in (None, *AgentState):
            with self.subTest(state=state):
                self.assertFalse(cw_agent.may_be_off(state, switch_late=False))


class BudgetTest(unittest.TestCase):
    """Both reads hung still end inside every caller's limit."""

    def test_two_hung_reads_fit_the_shortest_caller_with_room_to_report(self) -> None:
        script = Scripted(hang=["print", "print-disabled"])
        ctl = script.ctl()
        cw_agent.read_switch(ctl, LABEL, name="the agent", installed=True)
        cw_agent.read_state(ctl, LABEL, name="the agent")
        self.assertEqual(script.now, 2 * cw_agent.CALL_TIMEOUT_S)
        # An external status monitor gives each status 90 s, the shortest limit any reader of a held
        # answer gives one; 30 s of it is for starting Python and reading files.
        self.assertLessEqual(script.now, 60)

    def test_a_shorter_bound_the_caller_set_is_kept(self) -> None:
        script = Scripted(hang=["print"])
        ctl = launchd_agent.capped(script.ctl(), 10)
        cw_agent.read_state(ctl, LABEL, name="the agent")
        self.assertEqual(script.now, 10)


if __name__ == "__main__":
    unittest.main()

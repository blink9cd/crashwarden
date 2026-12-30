"""Tests for the causes the alert agent's status gives a tray: steady while a failure lasts.

A tray keeps an acknowledged problem quiet by its cause, so the same failure read again or
recorded by a later run keeps its cause, and a different failure never shares it.
"""

from __future__ import annotations

import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import cs_libs

# cs_alert_status imports launchd_agent, which only cs_libs puts on sys.path.
cs_libs.install(Path(cs_libs.__file__))

import cs_agent_modes  # noqa: E402 - needs the library path installed above
import cs_page_build  # noqa: E402 - as above
from cs_alert_record import (  # noqa: E402 - as above
    READ_MALFORMED,
    READ_MISSING,
    READ_OK,
    AlertRecord,
    RecordRead,
)
from cs_alert_status import OFF, StatusFacts, Verdict, judge  # noqa: E402 - as above
from launchd_agent import AgentState  # noqa: E402 - as above

NOW = datetime(2021, 3, 6, 7, 8, 9, tzinfo=timezone.utc)
#: How an OSError quotes the staging file a page's write could not replace.
_DENIED = "[Errno 13] Permission denied: '/state/.sweep.html.{}.partial'"
_TOKENS = ("0123456789abcdef", "fedcba9876543210")


def _judge(
    problem: str = "", ago: timedelta = timedelta(hours=1), *, state: str = READ_OK
) -> Verdict:
    """The verdict on a run that finished `ago` with `problem`, read as `state`."""
    finished = (NOW - ago).isoformat(timespec="seconds")
    read = RecordRead(AlertRecord(finished=finished, problem=problem), state)
    return judge(StatusFacts(agent=AgentState.LOADED, read=read, now=NOW))


def _made(verdict: Verdict) -> dict[str, object]:
    """The JSON object `verdict` prints, parsed back."""
    parsed: dict[str, object] = json.loads(cs_agent_modes.status_json(verdict))
    return parsed


def _causes(verdict: Verdict) -> list[str]:
    """Each reason's cause, as the JSON gives it."""
    reasons = _made(verdict)["reasons"]
    assert isinstance(reasons, list)
    return [reason["cause"] for reason in reasons]


class CauseTest(unittest.TestCase):
    """Each kind of problem: the same one is not new, and another one is."""

    def test_a_page_that_fails_again_keeps_its_cause(self) -> None:
        one, two = (
            _causes(_judge(f"the page was not written: {_DENIED.format(token)}"))
            for token in _TOKENS
        )
        self.assertEqual(one, two)
        self.assertNotEqual(one, _causes(_judge("the page was not written: no space")))

    def test_a_page_problem_is_steady_before_it_is_cut_short(self) -> None:
        # Cut inside a staging name, the random part could no longer be told from the rest.
        for lead in range(0, 400, 7):
            one, two = (
                cs_page_build.page_problem(
                    OSError("x" * lead + _DENIED.format(token)), (OSError,)
                )
                for token in _TOKENS
            )
            self.assertEqual(one, two)

    def test_an_overdue_run_keeps_its_cause_and_a_second_stretch_is_new(self) -> None:
        overdue = _judge(ago=timedelta(days=5))
        self.assertIn("over 3 days ago", overdue.lines[0])
        (cause,) = _causes(overdue)
        self.assertNotIn("ago", cause)
        self.assertNotEqual([cause], _causes(_judge(ago=timedelta(days=4))))

    def test_the_run_is_named_in_a_note_and_never_in_the_line(self) -> None:
        # The agent runs after each crashkeep run, so a stamped line would be a new failure
        # each time to a reader that has only the text.
        one = _judge("the store is missing")
        two = _judge("the store is missing", timedelta(hours=2))
        note = f"the last alert run was at {(NOW - timedelta(hours=1)).isoformat()}"
        self.assertEqual(one.notes, (note,))
        rows = _made(one)["rows"]
        assert isinstance(rows, list)
        self.assertIn(["note", note], rows)
        self.assertEqual(one.lines, two.lines)
        self.assertEqual(_causes(one), ["the store is missing"])
        self.assertEqual(_causes(one), _causes(two))

    def test_a_staging_name_in_an_old_record_is_in_neither(self) -> None:
        one, two = (_judge(_DENIED.format(token)) for token in _TOKENS)
        self.assertEqual((one.lines, _causes(one)), (two.lines, _causes(two)))


class PartialTest(unittest.TestCase):
    """An answer that judged only part says so."""

    def test_a_judged_run_is_whole(self) -> None:
        for verdict in (_judge(), _judge("the store is missing"), OFF):
            with self.subTest(verdict=verdict):
                self.assertNotIn("partial", _made(verdict))

    def test_a_failed_launchd_read_is_partial(self) -> None:
        facts = StatusFacts(
            agent=AgentState.UNKNOWN,
            read=RecordRead(AlertRecord(finished=NOW.isoformat()), READ_OK),
            now=NOW,
            unread=("the switch cannot be read",),
        )
        made = _made(judge(facts))
        self.assertIs(made["partial"], True)
        self.assertEqual(made["exit_code"], 1)
        self.assertEqual(
            _causes(judge(facts)),
            [
                "the switch cannot be read",
                "launchd's answer about the alert agent was unknown",
            ],
        )

    def test_an_unread_or_missing_record_is_partial(self) -> None:
        for state in (READ_MALFORMED, READ_MISSING):
            with self.subTest(state=state):
                self.assertIs(_made(_judge(state=state))["partial"], True)


if __name__ == "__main__":
    unittest.main()

"""Tests for cs_alert_status: the alert agent's health, from invented facts only."""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import cs_libs

# cs_alert_status imports launchd_agent, which only cs_libs puts on sys.path.
cs_libs.install(Path(cs_libs.__file__))

import cs_alert_status  # noqa: E402 - needs the library path installed above
from cs_alert_record import (  # noqa: E402 - as above
    READ_MALFORMED,
    READ_MISSING,
    READ_OK,
    AlertRecord,
    RecordRead,
)
from launchd_agent import AgentState  # noqa: E402 - as above

NOW = datetime(2021, 3, 6, 7, 8, 9, tzinfo=timezone.utc)
GOOD = AlertRecord(
    signatures=frozenset({"0123456789ab"}), finished=NOW.isoformat(timespec="seconds")
)


def _judge(
    record: AlertRecord = GOOD,
    *,
    state: str = READ_OK,
    agent: AgentState = AgentState.LOADED,
) -> cs_alert_status.Verdict:
    """The verdict for `record` read as `state`, with launchd answering `agent`."""
    return cs_alert_status.judge(
        cs_alert_status.StatusFacts(
            agent=agent, read=RecordRead(record, state), now=NOW
        )
    )


class JudgeTest(unittest.TestCase):
    """judge, one case per reason."""

    def test_a_good_recent_run_is_healthy(self) -> None:
        self.assertEqual(
            _judge(),
            cs_alert_status.Verdict(
                0,
                (
                    "healthy: last run 2021-03-06T07:08:09+00:00, "
                    "1 unrecorded signature(s) announced",
                ),
            ),
        )

    def test_an_absent_agent_cannot_be_judged(self) -> None:
        verdict = _judge(agent=AgentState.ABSENT)
        self.assertEqual(verdict.code, 2)
        self.assertIn("not installed", verdict.lines[0])

    def test_no_record_yet_cannot_be_judged(self) -> None:
        verdict = _judge(AlertRecord(), state=READ_MISSING)
        self.assertEqual(
            (verdict.code, verdict.lines), (2, ("no recorded alert run yet",))
        )

    def test_a_malformed_record_needs_attention(self) -> None:
        verdict = _judge(AlertRecord(), state=READ_MALFORMED)
        self.assertEqual(verdict.code, 1)
        self.assertIn("cannot be read", verdict.lines[0])

    def test_an_unknown_launchd_answer_needs_attention(self) -> None:
        verdict = _judge(agent=AgentState.UNKNOWN)
        self.assertEqual(verdict.code, 1)
        self.assertIn("unknown", verdict.lines[0])

    def test_a_recorded_problem_is_its_own_line(self) -> None:
        verdict = _judge(
            AlertRecord(
                finished=GOOD.finished, problem="the store /opt/s.toml is missing"
            )
        )
        self.assertEqual(
            (verdict.code, verdict.lines), (1, ("the store /opt/s.toml is missing",))
        )

    def test_a_stale_run_needs_attention(self) -> None:
        old = (NOW - cs_alert_status.STALE_AFTER - timedelta(seconds=1)).isoformat()
        verdict = _judge(AlertRecord(finished=old))
        self.assertEqual(verdict.code, 1)
        self.assertIn("no alert run has recorded since", verdict.lines[0])

    def test_a_finish_time_that_is_not_an_aware_time_needs_attention(self) -> None:
        for finished in ("", "yesterday", "2021-03-06T07:08:09"):
            with self.subTest(finished=finished):
                verdict = _judge(AlertRecord(finished=finished))
                self.assertEqual(verdict.code, 1)
                self.assertIn("cannot be read as a time", verdict.lines[0])


if __name__ == "__main__":
    unittest.main()

"""Tests for dp_status.judge with snoozes: a snoozed stale device is said, not attention."""

from __future__ import annotations

import dataclasses
import unittest
from datetime import datetime, timedelta, timezone
from typing import Any

import dp_snooze
import dp_snooze_view
import dp_state
import dp_status
from launchd_agent import AgentState

NOW = datetime(2021, 3, 10, 12, 0, 0, tzinfo=timezone.utc)


def _at(days: float) -> str:
    """The ISO time `days` after NOW (before it when negative)."""
    return (NOW + timedelta(days=days)).isoformat(timespec="seconds")


def _device(
    success: float | None = -10, failure: str | None = None
) -> dp_state.DeviceRecord:
    """A device record, last copied `success` days from NOW (None: never)."""
    return dp_state.DeviceRecord(
        first_attempt=_at(-30),
        last_attempt=_at(0),
        last_success=None if success is None else _at(success),
        files_added=0,
        error="ERROR: no route" if success != -1 else None,
        failure=failure if failure else dp_state.FAILURE_DEVICE,
    )


_BASE = dp_status.StatusFacts(
    agent=AgentState.LOADED,
    device_ids=("device-one",),
    record=dp_state.RunRecord(_at(0), {"device-one": _device()}),
    stale_days=7,
    now=NOW,
    installed=_at(-60),
    labels={"device-one": "AppleTV"},
)


def _judge(snooze: dp_snooze.Snooze | None, **changes: Any) -> dp_status.Verdict:
    """Judge the base facts with `snooze` for device-one and `changes` applied."""
    snoozes = {} if snooze is None else {"device-one": snooze}
    return dp_status.judge(dataclasses.replace(_BASE, snoozes=snoozes, **changes))


class SnoozedStatusTest(unittest.TestCase):
    """Each standing of a snooze, and the rows a client reads it from."""

    def test_a_stale_device_without_a_snooze_needs_attention_and_offers_one(
        self,
    ) -> None:
        verdict = _judge(None)
        self.assertEqual(verdict.code, dp_status.EXIT_ATTENTION)
        self.assertEqual(verdict.rows, (("snooze device-one", dp_status.SNOOZE_STALE),))
        self.assertNotIn("snoozed", "".join(verdict.notes))

    def test_a_snoozed_stale_device_is_healthy_and_says_so(self) -> None:
        verdict = _judge(dp_snooze.Snooze(since=_at(-1), until=_at(6)))
        self.assertEqual(verdict.code, dp_status.EXIT_HEALTHY)
        self.assertEqual(verdict.lines, ())
        (note,) = verdict.notes
        self.assertIn("device-one (AppleTV)", note)
        self.assertIn(f"snoozed until {_at(6)}", note)
        self.assertIn(f"last success {_at(-10)}", note)
        self.assertEqual(verdict.rows, (("snooze device-one", f"until {_at(6)}"),))
        self.assertEqual(
            dp_status.text_lines(verdict), (dp_status.HEALTHY_SUMMARY, "Notes:", note)
        )

    def test_a_snoozed_device_never_copied_says_never(self) -> None:
        record = dp_state.RunRecord(_at(0), {"device-one": _device(success=None)})
        verdict = _judge(
            dp_snooze.Snooze(since=_at(-1), until=_at(6)), record=record, labels={}
        )
        self.assertEqual(verdict.code, dp_status.EXIT_HEALTHY)
        self.assertIn("device-one: snoozed until", verdict.notes[0])
        self.assertIn("never copied", verdict.notes[0])

    def test_a_lapsed_snooze_needs_attention_again_with_its_start(self) -> None:
        verdict = _judge(dp_snooze.Snooze(since=_at(-8), until=_at(-1)))
        self.assertEqual(verdict.code, dp_status.EXIT_ATTENTION)
        (line,) = verdict.lines
        self.assertIn(f"snoozed since {_at(-8)}", line)
        self.assertIn("still not copied", line)
        self.assertEqual(verdict.rows, (("snooze device-one", f"lapsed {_at(-8)}"),))

    def test_a_snooze_on_a_fresh_device_is_said_not_judged(self) -> None:
        record = dp_state.RunRecord(_at(0), {"device-one": _device(success=-1)})
        snooze = dp_snooze.Snooze(since=_at(-0.5), until=_at(6))
        verdict = _judge(snooze, record=record)
        self.assertEqual(verdict.code, dp_status.EXIT_HEALTHY)
        self.assertIn("snoozed until", verdict.notes[0])

    def test_a_lapsed_snooze_on_a_fresh_device_is_just_healthy(self) -> None:
        record = dp_state.RunRecord(_at(0), {"device-one": _device(success=-3)})
        snooze = dp_snooze.Snooze(since=_at(-2), until=_at(-1))
        verdict = _judge(snooze, record=record)
        self.assertEqual(verdict.code, dp_status.EXIT_HEALTHY)
        self.assertEqual(verdict.notes, ())
        self.assertEqual(verdict.rows, ())

    def test_a_snooze_never_hides_a_failure_on_this_mac(self) -> None:
        record = dp_state.RunRecord(
            _at(0), {"device-one": _device(failure=dp_state.FAILURE_LOCAL)}
        )
        verdict = _judge(dp_snooze.Snooze(since=_at(-1), until=_at(6)), record=record)
        self.assertEqual(verdict.code, dp_status.EXIT_ATTENTION)
        self.assertIn("failed on this Mac", verdict.lines[0])

    def test_a_snooze_never_hides_a_device_never_attempted(self) -> None:
        verdict = _judge(
            dp_snooze.Snooze(since=_at(-1), until=_at(6)),
            record=dp_state.RunRecord(_at(0), {}),
        )
        self.assertEqual(verdict.code, dp_status.EXIT_ATTENTION)
        self.assertIn("no copy attempted since install", verdict.lines[0])

    def test_with_another_problem_the_snooze_is_still_said(self) -> None:
        verdict = _judge(
            dp_snooze.Snooze(since=_at(-1), until=_at(6)),
            bad_destinations=("a destination is gone",),
        )
        self.assertEqual(verdict.code, dp_status.EXIT_ATTENTION)
        self.assertEqual(len(verdict.notes), 1)
        self.assertEqual(dp_status.text_lines(verdict)[-1], verdict.notes[0])

    def test_a_malformed_snooze_file_needs_attention(self) -> None:
        verdict = _judge(None, snooze_problem=dp_snooze_view.SNOOZE_MALFORMED)
        self.assertIn(dp_snooze_view.SNOOZE_MALFORMED, verdict.lines)
        self.assertIn("reset the snoozes", dp_snooze_view.SNOOZE_MALFORMED)

    def test_a_snooze_problem_honors_no_snooze(self) -> None:
        verdict = _judge(
            dp_snooze.Snooze(since=_at(-1), until=_at(6)), snooze_problem="unreadable"
        )
        self.assertEqual(verdict.code, dp_status.EXIT_ATTENTION)
        self.assertNotIn("snoozed", "".join(verdict.notes))


if __name__ == "__main__":
    unittest.main()

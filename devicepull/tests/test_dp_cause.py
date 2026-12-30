"""Tests for the causes status gives a tray: the same while one failure lasts, else new.

A tray keeps an acknowledged problem quiet by its cause, so each kind of problem owes two
checks on the lines devicepull really writes: the same failure read again keeps its cause,
and a different failure never shares it.
"""

from __future__ import annotations

import dataclasses
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import dp_snooze
import dp_state
import dp_status
from launchd_agent import AgentState

NOW = datetime(2021, 3, 10, 12, 0, 0, tzinfo=timezone.utc)
ONE = "device-one"


def _at(days: float) -> str:
    """The ISO time `days` after NOW (before it when negative)."""
    return (NOW + timedelta(days=days)).isoformat(timespec="seconds")


def _device(**changes: Any) -> dp_state.DeviceRecord:
    """A record last copied ten days ago and unreachable since, with `changes`."""
    made = dp_state.DeviceRecord(
        first_attempt=_at(-30),
        last_attempt=_at(0),
        last_success=_at(-10),
        files_added=0,
        error="ERROR: no route",
        failure=dp_state.FAILURE_DEVICE,
    )
    return dataclasses.replace(made, **changes)


def _json(verdict: dp_status.Verdict) -> dict[str, Any]:
    """The object a tray reads for `verdict`, with no device configured and no record."""
    with tempfile.TemporaryDirectory() as state:
        text = dp_status.status_json("devicepull", verdict, (), Path(state))
    made: dict[str, Any] = json.loads(text)
    return made


def _facts(device: dp_state.DeviceRecord | None, **changes: Any) -> dict[str, Any]:
    """What a tray reads when `device` is the record's one device, with `changes`."""
    devices = {} if device is None else {ONE: device}
    facts = dp_status.StatusFacts(
        agent=AgentState.LOADED,
        device_ids=(ONE,),
        record=dp_state.RunRecord(_at(0), devices),
        stale_days=7,
        now=NOW,
        installed=_at(-60),
    )
    return _json(dp_status.judge(dataclasses.replace(facts, **changes)))


def _reason(device: dp_state.DeviceRecord | None, **changes: Any) -> dict[str, Any]:
    """The one reason `_facts` gives."""
    (reason,) = _facts(device, **changes)["reasons"]
    assert isinstance(reason, dict)
    return reason


class StaleTest(unittest.TestCase):
    """A device out of reach: one failure until it copies, whatever each attempt says."""

    def test_another_attempt_with_another_error_keeps_the_cause(self) -> None:
        one = _reason(_device())
        two = _reason(_device(last_attempt=_at(1), error="ERROR: timed out"))
        # Not in the line either, which is a text reader's only cause: a note says it.
        self.assertEqual(one, two)
        self.assertNotIn("no route", one["text"])

    def test_the_last_attempts_error_is_in_a_note(self) -> None:
        said = f"{ONE}: the last attempt could not be reached: "
        self.assertIn(["note", f"{said}ERROR: no route"], _facts(_device())["rows"])
        silent = _facts(_device(error=None, failure=None))
        self.assertEqual(silent["rows"], [[f"snooze {ONE}", "stale"]])

    def test_a_reason_a_snooze_can_clear_names_the_device(self) -> None:
        self.assertEqual(_reason(_device())["snooze"], ONE)

    def test_a_stretch_after_a_new_copy_is_new(self) -> None:
        one = _reason(_device(), now=NOW + timedelta(days=30))
        two = _reason(_device(last_success=_at(2)), now=NOW + timedelta(days=30))
        self.assertNotEqual(one["cause"], two["cause"])

    def test_a_lapsed_snooze_is_new_and_each_lapse_is(self) -> None:
        def lapsed(until: float) -> dict[str, Any]:
            snooze = dp_snooze.Snooze(since=_at(-9), until=_at(until))
            return _reason(_device(), snoozes={ONE: snooze})

        causes = {_reason(_device())["cause"], lapsed(-3)["cause"], lapsed(-1)["cause"]}
        self.assertEqual(len(causes), 3)
        self.assertEqual(lapsed(-1)["snooze"], ONE)
        again = dp_snooze.Snooze(since=_at(-9), until=_at(-1))
        later = _reason(_device(error="other"), snoozes={ONE: again})
        self.assertEqual(lapsed(-1)["cause"], later["cause"])


class LocalFailureTest(unittest.TestCase):
    """A pull that failed on this Mac, or was never tried: no snooze reaches either."""

    LOCAL = "OSError: [Errno 28] No space left on device: '/state/work-{}/copy.json'"
    STAGING = "/logs/a.ips: [Errno 13] Permission denied: '/logs/.a.ips.{}.partial'"

    def failed(self, error: str = "no space", **changes: Any) -> dict[str, Any]:
        """The reason of a local failure for `error`, with `changes`."""
        made = _device(failure=dp_state.FAILURE_LOCAL, error=error)
        return _reason(dataclasses.replace(made, **changes))

    def test_the_next_run_failing_the_same_way_keeps_the_cause_and_the_line(
        self,
    ) -> None:
        # The agent runs every day, so a stamped line would be a new failure every day.
        one, two = self.failed(), self.failed(last_attempt=_at(1))
        self.assertEqual(one, two)
        self.assertNotIn("snooze", one)

    def test_the_failed_run_is_named_in_a_note(self) -> None:
        made = _facts(_device(failure=dp_state.FAILURE_LOCAL, error="no space"))
        self.assertIn(["note", f"{ONE}: the last run was at {_at(0)}"], made["rows"])

    def test_the_random_part_of_a_temporary_name_is_not_in_the_cause(self) -> None:
        tokens = {
            self.LOCAL: ("ab12cd_3", "zz_98xy1"),
            self.STAGING: ("0123456789abcdef", "fedcba9876543210"),
        }
        for words, (first, second) in tokens.items():
            with self.subTest(words=words):
                one = self.failed(words.format(first))
                two = self.failed(words.format(second))
                self.assertEqual(one["cause"], two["cause"])
        # A run names its temporary folders alike, so only a staging file's name is left to
        # move in a line newly written, and it is not in the line either.
        lines = {
            self.failed(self.STAGING.format(t))["text"] for t in ("0" * 16, "f" * 16)
        }
        self.assertEqual(len(lines), 1)
        kept = "/work-projects/a.ips: denied"
        self.assertIn(kept, self.failed(kept)["text"])

    def test_another_error_or_another_device_is_new(self) -> None:
        one = self.failed()["cause"]
        self.assertNotEqual(one, self.failed("denied")["cause"])
        self.assertIn(ONE, one)

    def test_a_failure_after_a_copy_that_worked_is_new(self) -> None:
        # No status may have been read in between, so the cause itself must tell.
        self.assertNotEqual(
            self.failed()["cause"], self.failed(last_success=_at(1))["cause"]
        )
        self.assertNotEqual(
            self.failed()["cause"], self.failed(last_success=None)["cause"]
        )

    def test_an_unreadable_time_beside_it_is_known_by_its_own_line(self) -> None:
        made = self.failed(last_success="not a time")
        self.assertEqual(made["cause"], made["text"])

    def test_a_device_never_tried_keeps_its_cause_and_offers_no_snooze(self) -> None:
        one, two = (_reason(None, now=NOW + timedelta(days=days)) for days in (0, 9))
        self.assertEqual(one["cause"], two["cause"])
        self.assertNotIn("snooze", one)


class PartialTest(unittest.TestCase):
    """An answer that judged only part says so."""

    def test_a_judged_record_is_whole(self) -> None:
        self.assertNotIn("partial", _facts(_device()))

    def test_an_absent_agent_ends_the_judging(self) -> None:
        self.assertIs(_facts(_device(), agent=AgentState.ABSENT)["partial"], True)

    def test_a_record_or_install_time_not_read_is_partial(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder)
            (state / dp_state.LAST_RUN_NAME).write_bytes(b"not json")
            (state / dp_state.INSTALLED_NAME).mkdir()
            malformed = dp_status.status_record(state)
            (state / dp_state.LAST_RUN_NAME).unlink()
            (state / dp_state.LAST_RUN_NAME).mkdir()
            unread = dp_status.status_record(state)
            install = dp_status.status_install_time(state)
        for verdict in (malformed, unread, install):
            assert isinstance(verdict, dp_status.Verdict)
            with self.subTest(verdict=verdict):
                self.assertIs(_json(verdict)["partial"], True)


class SnoozeFileTest(unittest.TestCase):
    """A snooze file no one can read is a reason, and a row a client offers a reset from."""

    def test_the_row_stands_while_the_file_is_bad(self) -> None:
        made = _facts(_device(), snooze_problem="the snooze file is malformed")
        self.assertIn(["snoozes", "unusable"], made["rows"])
        self.assertNotIn(["snoozes", "unusable"], _facts(_device())["rows"])


if __name__ == "__main__":
    unittest.main()

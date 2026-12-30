"""Tests for dp_status.judge: the verdict on the agent and each device's last copy."""

from __future__ import annotations

import dataclasses
import importlib.util
import io
import os
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType
from typing import Any
from unittest import mock

import dp_config
import dp_state
import dp_status  # puts the shared libraries on sys.path
import dp_status_rows
from _dp_cli_case import answers

import cw_status  # this and the one below are findable only once dp_status is imported
import launchd_agent
from launchd_agent import AgentState

NOW = datetime(2021, 3, 10, 12, 0, 0, tzinfo=timezone.utc)


def _ago(days: float) -> str:
    """The ISO time `days` before NOW."""
    return (NOW - timedelta(days=days)).isoformat(timespec="seconds")


def _device(
    *,
    first: float = 30,
    success: float | None = 1,
    error: str | None = None,
    failure: str | None = None,
) -> dp_state.DeviceRecord:
    """A device record whose times are given in days before NOW."""
    return dp_state.DeviceRecord(
        first_attempt=_ago(first),
        last_attempt=_ago(0),
        last_success=None if success is None else _ago(success),
        files_added=1,
        error=error,
        failure=failure,
    )


_BASE = dp_status.StatusFacts(
    agent=AgentState.LOADED,
    device_ids=("device-one",),
    record=dp_state.RunRecord(_ago(0), {"device-one": _device()}),
    stale_days=7,
    now=NOW,
    installed=_ago(60),
)


def _judge(**changes: Any) -> dp_status.Verdict:
    """Judge the base facts with `changes` applied.

    `Any` because the cases mix field types through one helper; mypy's dataclass plugin
    checks each keyword against every field.
    """
    return dp_status.judge(dataclasses.replace(_BASE, **changes))


def _with(device: dp_state.DeviceRecord) -> dp_state.RunRecord:
    """A record holding `device` as the one configured device."""
    return dp_state.RunRecord(_ago(0), {"device-one": device})


class JudgeTest(unittest.TestCase):
    """Each reason, alone, and the healthy and pending cases."""

    def test_a_recent_copy_is_healthy(self) -> None:
        verdict = _judge()
        self.assertEqual(verdict.code, dp_status.EXIT_HEALTHY)
        self.assertIn("device-one", verdict.lines[0])
        self.assertIn("last copied", verdict.lines[0])

    def test_an_absent_agent_cannot_be_judged(self) -> None:
        verdict = _judge(agent=AgentState.ABSENT)
        self.assertEqual(verdict.code, dp_status.EXIT_UNJUDGED)
        self.assertIn("not installed", verdict.lines[0])

    def test_an_absent_agent_keeps_its_agent_problems_ahead(self) -> None:
        verdict = _judge(agent=AgentState.ABSENT, agent_problems=("drifted: \x1b",))
        self.assertEqual(verdict.code, dp_status.EXIT_UNJUDGED)
        self.assertEqual(
            verdict.lines, ("drifted: \\x1b", "the launchd agent is not installed")
        )

    def test_a_failed_launchd_read_needs_attention_under_its_own_heading(self) -> None:
        refused = "the switch cannot be read: \x1b"
        for changes, said in (
            ({"unread": (refused,)}, "the switch cannot be read: \\x1b"),
            (
                {"agent": AgentState.UNKNOWN},
                "launchd's answer about the agent was unknown",
            ),
        ):
            with self.subTest(said=said):
                verdict = _judge(**changes)
                self.assertEqual(verdict.code, dp_status.EXIT_ATTENTION)
                self.assertEqual((verdict.lines, verdict.unread), ((), (said,)))
                self.assertEqual(
                    dp_status.text_lines(verdict),
                    (cw_status.UNREAD_ONLY, cw_status.UNREAD_HEADING, said),
                )

    def test_a_failed_launchd_read_beside_an_absent_agent_is_kept(self) -> None:
        verdict = _judge(agent=AgentState.ABSENT, unread=("refused",))
        self.assertEqual(verdict.code, dp_status.EXIT_UNJUDGED)
        self.assertEqual(verdict.unread, ("refused",))

    def test_a_switched_on_agent_is_not_off(self) -> None:
        self.assertFalse(_judge().off)

    def test_each_agent_problem_needs_attention(self) -> None:
        drift = ("the calendar moved; reinstall it", "another; reinstall it")
        verdict = _judge(agent_problems=drift)
        self.assertEqual(verdict.code, dp_status.EXIT_ATTENTION)
        self.assertEqual(verdict.lines[:2], drift)

    def test_device_rows_name_each_device_s_switch_and_route_in_order(self) -> None:
        devices = (
            dp_config.Device("BBBB", Path("/in/b"), dp_config.ROUTE_IDEVICECRASHREPORT),
            dp_config.Device("AAAA", Path("/in/a"), enabled=False),
        )
        self.assertEqual(
            dp_status_rows.device_rows(devices),
            (
                ("device BBBB", "on idevicecrashreport"),
                ("device AAAA", "off devicectl"),
            ),
        )

    def test_a_device_row_ends_with_its_name_else_its_recorded_type(self) -> None:
        devices = (
            dp_config.Device("AAAA", Path("/in/a"), name="Den TV"),
            dp_config.Device("BBBB", Path("/in/b"), enabled=False),
            dp_config.Device("CCCC", Path("/in/c")),
            dp_config.Device("DDDD", Path("/in/d")),
        )
        types = {"AAAA": "AppleTV", "BBBB": "iPad\x1b[0m" + "x" * 60, "DDDD": "\x07"}
        self.assertEqual(
            dp_status_rows.device_rows(devices, types),
            (
                ("device AAAA", "on devicectl Den TV"),
                ("device BBBB", "off devicectl iPad[0m" + "x" * 33),
                ("device CCCC", "on devicectl"),
                ("device DDDD", "on devicectl"),
            ),
        )

    def test_an_unknown_agent_needs_attention(self) -> None:
        verdict = _judge(agent=AgentState.UNKNOWN)
        self.assertEqual(verdict.code, dp_status.EXIT_ATTENTION)
        self.assertIn("unknown", verdict.unread[0])

    def test_no_record_soon_after_install_is_healthy_pending(self) -> None:
        verdict = _judge(record=None, installed=_ago(1))
        self.assertEqual(verdict.code, dp_status.EXIT_HEALTHY)
        self.assertIn("pending", verdict.lines[0])
        self.assertIn(_ago(1), verdict.lines[0])

    def test_a_device_never_attempted_soon_after_install_is_pending(self) -> None:
        verdict = _judge(record=dp_state.RunRecord(_ago(0), {}), installed=_ago(7))
        self.assertEqual(verdict.code, dp_status.EXIT_HEALTHY)
        self.assertIn("pending", verdict.lines[0])

    def test_no_attempt_long_after_install_needs_attention(self) -> None:
        # The agent never ran, or every run died before it wrote the record.
        for record in (None, dp_state.RunRecord(_ago(0), {})):
            with self.subTest(record=record):
                verdict = _judge(record=record, installed=_ago(8))
                self.assertEqual(verdict.code, dp_status.EXIT_ATTENTION)
                self.assertIn("no copy attempted since install", verdict.lines[0])

    def test_no_attempt_and_no_install_time_needs_attention(self) -> None:
        verdict = _judge(record=None, installed=None)
        self.assertEqual(verdict.code, dp_status.EXIT_ATTENTION)
        self.assertIn("no readable install time", verdict.lines[0])

    def test_an_unreadable_install_time_is_not_called_missing(self) -> None:
        # An install time that exists but does not parse is unreadable, not absent.
        verdict = _judge(record=None, installed="soon")
        joined = "\n".join(verdict.lines)
        self.assertEqual(verdict.code, dp_status.EXIT_ATTENTION)
        self.assertNotIn("no install time is recorded", joined)
        self.assertIn("no readable install time", joined)

    def test_no_install_time_and_no_agent_cannot_be_judged(self) -> None:
        verdict = _judge(record=None, installed=None, agent=AgentState.ABSENT)
        self.assertEqual(verdict.code, dp_status.EXIT_UNJUDGED)

    def test_a_never_copied_device_counts_from_a_later_install(self) -> None:
        device = _device(first=30, success=None, failure="device")
        fresh = _judge(record=_with(device), installed=_ago(2))
        self.assertEqual(fresh.code, dp_status.EXIT_HEALTHY)
        self.assertIn("since install", fresh.lines[0])
        stale = _judge(record=_with(device), installed=_ago(9))
        self.assertEqual(stale.code, dp_status.EXIT_ATTENTION)
        self.assertIn(f"never copied since install, {_ago(9)}", stale.lines[0])

    def test_a_never_copied_device_without_an_install_time_counts_from_its_first(
        self,
    ) -> None:
        device = _device(first=9, success=None, failure="device")
        verdict = _judge(record=_with(device), installed=None)
        self.assertEqual(verdict.code, dp_status.EXIT_ATTENTION)
        self.assertIn("since its first attempt", verdict.lines[0])

    def test_an_unreadable_install_time_needs_attention(self) -> None:
        verdict = _judge(installed="soon\x1b")
        self.assertEqual(verdict.code, dp_status.EXIT_ATTENTION)
        self.assertIn("install time", verdict.lines[0])
        self.assertNotIn("\x1b", "".join(verdict.lines))

    def test_a_copy_older_than_stale_days_needs_attention(self) -> None:
        device = _device(success=8, error="ERROR: no route", failure="device")
        verdict = _judge(record=_with(device))
        self.assertEqual(verdict.code, dp_status.EXIT_ATTENTION)
        self.assertIn("no successful copy since", verdict.lines[0])
        self.assertIn("ERROR: no route", verdict.notes[0])

    def test_exactly_stale_days_is_still_healthy(self) -> None:
        verdict = _judge(record=_with(_device(success=7)))
        self.assertEqual(verdict.code, dp_status.EXIT_HEALTHY)

    def test_a_never_copied_device_counts_from_its_first_attempt(self) -> None:
        fresh = _judge(record=_with(_device(first=2, success=None, failure="device")))
        self.assertEqual(fresh.code, dp_status.EXIT_HEALTHY)
        self.assertIn("not copied yet", fresh.lines[0])
        old = _judge(record=_with(_device(first=9, success=None, failure="device")))
        self.assertEqual(old.code, dp_status.EXIT_ATTENTION)
        self.assertIn("first attempt", old.lines[0])

    def test_an_unreached_device_within_the_window_is_a_healthy_note(self) -> None:
        verdict = _judge(record=_with(_device(error="ERROR: away", failure="device")))
        self.assertEqual(verdict.code, dp_status.EXIT_HEALTHY)
        self.assertIn("could not be reached", verdict.lines[0])

    def test_a_local_failure_needs_attention(self) -> None:
        device = _device(error="/x: boom", failure=dp_state.FAILURE_LOCAL)
        verdict = _judge(record=_with(device))
        self.assertEqual(verdict.code, dp_status.EXIT_ATTENTION)
        self.assertIn("failed on this Mac", verdict.lines[0])

    def test_an_unreadable_time_needs_attention(self) -> None:
        for bad in ("yesterday", "2021-03-09T00:00:00"):
            with self.subTest(bad):
                device = dataclasses.replace(_device(), last_success=bad)
                verdict = _judge(record=_with(device))
                self.assertEqual(verdict.code, dp_status.EXIT_ATTENTION)
                self.assertIn("cannot be read as a time", verdict.lines[0])

    def test_a_bad_destination_needs_attention(self) -> None:
        verdict = _judge(bad_destinations=("/gone is not a folder",))
        self.assertEqual(verdict.code, dp_status.EXIT_ATTENTION)
        self.assertIn("/gone", verdict.lines[0])

    def test_lines_spell_out_control_characters(self) -> None:
        device = _device(error="/x\x1b: boom", failure=dp_state.FAILURE_LOCAL)
        verdict = _judge(record=_with(device))
        self.assertNotIn("\x1b", "".join(verdict.lines))


#: devicepull's entry point, loaded under its own name so `--mode status` runs in process.
_SCRIPT = Path(__file__).resolve().parents[1] / "devicepull.py"
#: An invented interpreter path; status never runs it.
_PYTHON = "/opt/py/bin/python3"
#: An old, fixed mtime for every file, so a rewrite in the same second still shows.
_OLD_MTIME = 1_000_000_000.0
#: A file's bytes and its mtime in nanoseconds: what a write would change.
_Seen = tuple[bytes, int]


def _load_cli() -> ModuleType:
    """devicepull.py as a module, registered first: dataclasses resolve through sys.modules."""
    spec = importlib.util.spec_from_file_location("devicepull_status_cli", _SCRIPT)
    if (
        spec is None or spec.loader is None
    ):  # pragma: no cover - the script ships beside
        raise ImportError(f"cannot load {_SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _snapshot(root: Path) -> dict[str, _Seen | None]:
    """Every entry under *root*: a file's bytes and mtime, None for a folder."""
    seen: dict[str, _Seen | None] = {}
    for path in sorted(root.rglob("*")):
        key = str(path.relative_to(root))
        if path.is_file():
            seen[key] = (path.read_bytes(), path.stat().st_mtime_ns)
        else:
            seen[key] = None
    return seen


def _write(path: Path, data: bytes) -> None:
    """Write *data* to *path*, making its folder, and give it the old mtime."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    os.utime(path, (_OLD_MTIME, _OLD_MTIME))


def _no_device(*args: object, **kwargs: object) -> object:
    """A device runner status must never reach."""
    raise AssertionError(f"status reached a device: {args!r} {kwargs!r}")


class StatusIsReadOnlyTest(unittest.TestCase):
    """`--mode status` never writes: crashsieve's sweep page runs it on every alert run.

    The alert agent's page shows this status each run, so a status that wrote state would
    change what the next run reads, and every alert run would be a write. So every file
    status can see (the config, the record, the install time, the lock and a pulled file)
    must come out byte-identical with the same mtime, and nothing may be added.
    """

    def setUp(self) -> None:
        """A config, an install time, a lock and a pulled file, all with an old mtime."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = self.root / "state"
        self.config = self.root / "conf" / "devicepull.toml"
        dest = self.root / "dest"
        text = f'[[devices]]\nid = "device-one"\ndestination = "{dest}"\n'
        _write(self.config, text.encode())
        _write(dest / "a.ips", b"an invented report")
        _write(self.state / dp_state.INSTALLED_NAME, _ago(60).encode() + b"\n")
        _write(self.state / dp_state.LOCK_NAME, b"")
        self.cli = _load_cli()
        self.out = io.StringIO()

    def status(self, *extra: str) -> int:
        """Run `--mode status` in process, with `extra` and launchd's answer stubbed."""
        host = self.cli.Host(
            env={},
            home=self.root / "home",
            launchctl=lambda: mock.sentinel.ctl,
            runner=_no_device,
            locate=lambda _configured: None,
            now=lambda: NOW,
            python=_PYTHON,
            script=_SCRIPT,
            out=self.out,
            err=io.StringIO(),
            fstab=self.root / "fstab",
            prefix="/opt/py",
            base_prefix="/opt/py",
        )
        argv = ["--config", str(self.config), "--state", str(self.state)]
        loaded = answers(AgentState.LOADED)
        switched_on = mock.patch.object(
            launchd_agent, "is_disabled", return_value=False
        )
        uncapped = mock.patch.object(launchd_agent, "capped", lambda ctl, _limit: ctl)
        with loaded, switched_on, uncapped:
            code: int = self.cli.main([*argv, "--mode", "status", *extra], host)
        return code

    def assert_unchanged_by_status(self, expected: int) -> None:
        """Status, as text and as JSON, exits *expected* and leaves the root as it was."""
        for extra in ((), ("--format", "json")):
            with self.subTest(extra=extra):
                before = _snapshot(self.root)
                self.assertEqual(self.status(*extra), expected, self.out.getvalue())
                self.assertEqual(_snapshot(self.root), before)

    def test_a_healthy_status_writes_nothing(self) -> None:
        record = dp_state.record_bytes(_with(_device()))
        _write(self.state / dp_state.LAST_RUN_NAME, record)
        self.assert_unchanged_by_status(dp_status.EXIT_HEALTHY)

    def test_a_status_needing_attention_writes_nothing(self) -> None:
        record = dp_state.record_bytes(_with(_device(success=30)))
        _write(self.state / dp_state.LAST_RUN_NAME, record)
        self.assert_unchanged_by_status(dp_status.EXIT_ATTENTION)

    def test_a_malformed_record_is_not_repaired_by_status(self) -> None:
        _write(self.state / dp_state.LAST_RUN_NAME, b"not json")
        self.assert_unchanged_by_status(dp_status.EXIT_ATTENTION)


if __name__ == "__main__":
    unittest.main()

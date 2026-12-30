"""Tests for ck_status: facts judged into exit 0, 1 or 2, and the archive's size."""

from __future__ import annotations

import importlib.util
import io
import os
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import ModuleType
from unittest import mock

import ck_presence
import ck_state
import ck_status
import launchd_agent
from _ck_cli_case import answers
from _ck_fixtures import NEEDS_SYMLINKS, NO_SYMLINKS, deny, toml_path, write_file
from ck_state import RunRecord
from ck_status import EXIT_ATTENTION, EXIT_HEALTHY, EXIT_UNJUDGED, StatusFacts, judge
from launchd_agent import AgentState

FINISHED = datetime(2021, 3, 4, 5, 6, 7, tzinfo=timezone.utc)
GOOD = RunRecord(FINISHED.isoformat(), 1, 2, 3, 0, (), ())
#: An hour after GOOD finished: a fresh record.
NOW = FINISHED + timedelta(hours=1)
MB = 1024 * 1024
WARN_MB = 500
#: Checked off Windows only, where `os.geteuid` exists; mypy narrows on the platform test.
_IS_ROOT = sys.platform != "win32" and os.geteuid() == 0


def facts(
    agent: AgentState = AgentState.LOADED,
    record: RunRecord | None = GOOD,
    size: int = MB,
    now: datetime = NOW,
    *,
    malformed: bool = False,
) -> StatusFacts:
    """Healthy facts, with any one of them changed."""
    return StatusFacts(
        agent=agent,
        record=record,
        archive_bytes=size,
        warn_size_mb=WARN_MB,
        now=now,
        record_malformed=malformed,
    )


def finished_at(finished: str) -> RunRecord:
    """A good record that finished at `finished`."""
    return RunRecord(finished, 1, 2, 3, 0, (), ())


class JudgeTest(unittest.TestCase):
    """judge over each status fact it decides.

    The agent's state, a missing record, failed copies, unreadable sources, and the
    archive's size. The record's age is StaleRecordTest's; a missing or invalid config and
    an unreadable record are decided before judge runs, in test_ck_cli.
    """

    def test_healthy_names_the_last_run_and_the_archive_size(self) -> None:
        """A healthy verdict is one line naming the last run and the archive's size."""
        verdict = judge(facts())
        self.assertEqual(verdict.code, EXIT_HEALTHY)
        self.assertEqual(len(verdict.lines), 1)
        self.assertIn("2021-03-04T05:06:07", verdict.lines[0])
        self.assertIn("1.0 MB", verdict.lines[0])

    def test_not_installed_and_never_run_are_unjudged(self) -> None:
        """An absent agent, or no record, exits 2 with one line saying which."""
        absent = judge(facts(agent=AgentState.ABSENT))
        never = judge(facts(record=None))
        self.assertEqual(absent.code, EXIT_UNJUDGED)
        self.assertEqual(never.code, EXIT_UNJUDGED)
        self.assertIn("not installed", absent.lines[0])
        self.assertIn("no recorded run", never.lines[0])

    def test_a_malformed_record_needs_attention_not_never_run(self) -> None:
        """A record that is there but cannot be parsed is exit 1 with a reason line."""
        verdict = judge(facts(record=None, malformed=True))
        self.assertEqual(verdict.code, EXIT_ATTENTION)
        self.assertEqual(len(verdict.lines), 1)
        self.assertIn("malformed", verdict.lines[0])

    def test_each_problem_needs_attention_with_one_line_each(self) -> None:
        """Failed copies, each unreadable source and the size are one line apiece."""
        bad = RunRecord(
            GOOD.finished,
            0,
            0,
            0,
            2,
            ("/x: Permission denied", "/z: gone"),
            ("/y: boom",),
        )
        verdict = judge(facts(record=bad, size=600 * MB))
        self.assertEqual(verdict.code, EXIT_ATTENTION)
        self.assertEqual(len(verdict.lines), 4)
        self.assertIn("/y: boom", verdict.lines[0])
        self.assertIn("/x: Permission denied", verdict.lines[1])
        self.assertIn("/z: gone", verdict.lines[2])
        self.assertIn("600.0 MB", verdict.lines[3])

    def test_lines_from_an_earlier_record_cannot_print_raw_escapes(self) -> None:
        """A record written before failure lines were spelled out is spelled out here."""
        bad = RunRecord(
            "2021\x1b[2J", 0, 0, 0, 1, ("/x\x1b]0;t\x07: gone",), ("/y\nforged",)
        )
        verdict = judge(facts(record=bad))
        self.assertEqual(verdict.code, EXIT_ATTENTION)
        for line in verdict.lines:
            self.assertNotIn("\x1b", line)
            self.assertNotIn("\n", line)
            self.assertNotIn("\x07", line)
        self.assertTrue(any("/y\\x0aforged" in line for line in verdict.lines))

    def test_a_finish_time_is_spelled_out(self) -> None:
        verdict = judge(facts(record=replace(GOOD, finished=GOOD.finished + "\x1b")))
        self.assertNotIn("\x1b", "".join(verdict.lines))

    def test_a_failure_count_without_detail_still_needs_attention(self) -> None:
        """A record whose failure lines were not kept still reports the failed count."""
        verdict = judge(facts(record=RunRecord(GOOD.finished, 0, 0, 0, 3, (), ())))
        self.assertEqual(verdict.code, EXIT_ATTENTION)
        self.assertIn("3 report(s)", verdict.lines[0])
        self.assertIn("no detail kept", verdict.lines[0])

    def test_pruned_files_stay_healthy_and_are_named(self) -> None:
        """Files gone between listing and reading are not a failure of the run.

        macOS prunes a source, and a producer may remove an inbox file, so the line says
        gone rather than naming who removed them.
        """
        verdict = judge(facts(record=replace(GOOD, pruned=2)))
        self.assertEqual(verdict.code, EXIT_HEALTHY)
        self.assertEqual(len(verdict.lines), 1)
        self.assertIn(", 2 gone before read,", verdict.lines[0])

    def test_a_healthy_run_with_none_pruned_does_not_mention_pruning(self) -> None:
        self.assertNotIn("gone", judge(facts()).lines[0])

    def test_an_unknown_agent_state_needs_attention(self) -> None:
        """launchd's answer being unknown is a reason of its own."""
        verdict = judge(facts(agent=AgentState.UNKNOWN))
        self.assertEqual(verdict.code, EXIT_ATTENTION)
        self.assertEqual(verdict.lines, ())
        self.assertEqual(
            verdict.unread, ("launchd's answer about the agent was unknown",)
        )

    def test_an_archive_exactly_at_the_warning_is_still_healthy(self) -> None:
        """The warning fires over warn_size_mb, compared in whole bytes, not at it."""
        self.assertEqual(judge(facts(size=WARN_MB * MB)).code, EXIT_HEALTHY)
        self.assertEqual(judge(facts(size=WARN_MB * MB + 1)).code, EXIT_ATTENTION)

    def test_one_byte_over_does_not_read_as_at_the_warning(self) -> None:
        """The size is rounded up, so an archive just over the warning reads as over it."""
        verdict = judge(facts(size=WARN_MB * MB + 1))
        self.assertIn("500.1 MB, over the 500 MB warning", verdict.lines[0])


class StaleRecordTest(unittest.TestCase):
    """A record that stops being renewed means the runs are failing before they record."""

    def test_a_record_older_than_the_bound_needs_attention(self) -> None:
        """Past STALE_AFTER the record is one line of attention, naming when it finished."""
        late = FINISHED + ck_status.STALE_AFTER + timedelta(seconds=1)
        verdict = judge(facts(now=late))
        self.assertEqual(verdict.code, EXIT_ATTENTION)
        self.assertEqual(len(verdict.lines), 1)
        self.assertIn("no run has recorded since", verdict.lines[0])
        self.assertIn(GOOD.finished, verdict.lines[0])

    def test_a_fresh_record_is_healthy(self) -> None:
        """An hour-old record is healthy."""
        self.assertEqual(judge(facts()).code, EXIT_HEALTHY)

    def test_a_record_just_under_the_bound_is_healthy(self) -> None:
        """One second short of STALE_AFTER is still fresh."""
        late = FINISHED + ck_status.STALE_AFTER - timedelta(seconds=1)
        self.assertEqual(judge(facts(now=late)).code, EXIT_HEALTHY)

    def test_the_bound_is_three_days(self) -> None:
        """Daily and at-login runs, with room for a Mac asleep over a weekend."""
        self.assertEqual(ck_status.STALE_AFTER, timedelta(days=3))

    def test_an_unparsable_finished_needs_attention(self) -> None:
        """A finished time that is not ISO 8601 cannot show the record is fresh."""
        verdict = judge(facts(record=finished_at("garbage")))
        self.assertEqual(verdict.code, EXIT_ATTENTION)
        self.assertEqual(len(verdict.lines), 1)
        self.assertIn("garbage", verdict.lines[0])

    def test_a_finished_without_an_offset_needs_attention(self) -> None:
        """A run always records its UTC offset; a time without one is not ours."""
        naive = FINISHED.replace(tzinfo=None).isoformat()
        verdict = judge(facts(record=finished_at(naive)))
        self.assertEqual(verdict.code, EXIT_ATTENTION)
        self.assertIn("cannot be read as a time", verdict.lines[0])

    def test_another_offset_is_compared_as_the_same_instant(self) -> None:
        """The age is an instant's difference, whatever offset each side carries."""
        east = FINISHED.astimezone(timezone(timedelta(hours=9))).isoformat()
        self.assertEqual(judge(facts(record=finished_at(east))).code, EXIT_HEALTHY)


class ArchiveBytesTest(unittest.TestCase):
    """archive_bytes over a temporary archive."""

    def setUp(self) -> None:
        """A temporary folder holding the archive."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.archive = self.root / "archive"
        (self.archive / "m").mkdir(parents=True)
        (self.archive / "m" / "a").write_bytes(b"12345")
        (self.archive / "b").write_bytes(b"12")

    def test_sums_every_file_and_a_missing_archive_is_zero(self) -> None:
        """Every regular file counts, nested or not; no archive yet is 0 bytes."""
        self.assertEqual(ck_status.archive_bytes(self.archive), 7)
        self.assertEqual(ck_status.archive_bytes(self.root / "missing"), 0)

    @unittest.skipIf(NO_SYMLINKS, NEEDS_SYMLINKS)
    def test_symlinks_are_not_followed_out_of_the_archive(self) -> None:
        """A link to a file or a folder outside the archive adds nothing."""
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "big").write_bytes(b"x" * 1000)
        (self.archive / "to-dir").symlink_to(outside, target_is_directory=True)
        (self.archive / "to-file").symlink_to(outside / "big")
        self.assertEqual(ck_status.archive_bytes(self.archive), 7)

    @unittest.skipIf(_IS_ROOT, "root lists any folder, so a mode of 0 denies nothing")
    def test_an_unreadable_subfolder_is_skipped_not_raised(self) -> None:
        """A subfolder that cannot be listed counts as nothing; the rest is summed."""
        sealed = self.archive / "m"
        deny(self, sealed)
        self.assertEqual(ck_status.archive_bytes(self.archive), 2)

    def test_a_file_vanishing_mid_walk_counts_as_nothing(self) -> None:
        """A file listed by the walk but gone before its stat is 0 bytes, not an error."""
        self.assertEqual(ck_status.file_bytes(self.root / "vanished"), 0)
        self.assertEqual(ck_status.file_bytes(self.archive / "b"), 2)


#: crashkeep's entry point, loaded under its own name so `--mode status` runs in process.
_SCRIPT = Path(__file__).resolve().parents[1] / "crashkeep.py"
#: An invented interpreter path; status never runs it.
_PYTHON = "/opt/py/bin/python3"
#: An old, fixed mtime for every file, so a rewrite in the same second still shows.
_OLD_MTIME = 1_000_000_000.0
#: A file's bytes and its mtime in nanoseconds: what a write would change.
_Seen = tuple[bytes, int]


def _load_cli() -> ModuleType:
    """crashkeep.py as a module, registered first: dataclasses resolve through sys.modules."""
    spec = importlib.util.spec_from_file_location("crashkeep_status_cli", _SCRIPT)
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


class StatusIsReadOnlyTest(unittest.TestCase):
    """`--mode status` never writes: crashsieve's sweep page runs it on every alert run.

    The alert agent wakes whenever crashkeep's `last.json` changes, so a status that
    rewrote it would wake the agent, which runs status again: a loop. So every file status
    can see (the config, the record, the lock and the archive) must come out
    byte-identical with the same mtime, and nothing may be added.
    """

    def setUp(self) -> None:
        """A config, a lock and an archive file, all with an old mtime."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = self.root / "state"
        self.config = self.root / "conf" / "config.toml"
        archive = self.root / "archive"
        text = (
            f"archive = {toml_path(archive)}\n"
            f"sources = [{toml_path(self.root / 'src')}]\n"
        )
        old = _OLD_MTIME
        write_file(self.config.parent, self.config.name, text.encode(), mtime=old)
        write_file(archive / "2021-03", "a.ips", b"an invented report", mtime=old)
        write_file(self.state, ck_state.LOCK_NAME, b"", mtime=old)
        write_file(self.state, ck_presence.PRESENCE_NAME, b"{}", mtime=old)
        self.cli = _load_cli()
        self.out = io.StringIO()

    def status(self, *extra: str) -> int:
        """Run `--mode status` in process, with launchd's answer stubbed, and `extra`."""
        host = self.cli.Host(
            env={},
            home=self.root / "home",
            launchctl=lambda: mock.sentinel.ctl,
            now=lambda: NOW,
            python=_PYTHON,
            script=_SCRIPT,
            out=self.out,
            err=io.StringIO(),
            fstab=self.root / "fstab",
            prefix="/opt/py",
            base_prefix="/opt/py",
            platform="darwin",
            dump_keys=lambda: (),
            account_sid=lambda: "",
            windows_folder=Path,
            # Only Windows has a scheduler and an awake clock to ask.
            scheduler=mock.Mock(side_effect=AssertionError("Task Scheduler")),
            awake_s=lambda: None,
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
        """Status, as text and as JSON, exits *expected* and changes nothing under the root."""
        before = _snapshot(self.root)
        for extra in ((), ("--format", "json")):
            with self.subTest(extra=extra):
                self.assertEqual(self.status(*extra), expected, self.out.getvalue())
                self.assertEqual(_snapshot(self.root), before)

    def test_a_healthy_status_writes_nothing(self) -> None:
        record = ck_state.record_bytes(GOOD)
        write_file(self.state, ck_state.LAST_RUN_NAME, record, mtime=_OLD_MTIME)
        self.assert_unchanged_by_status(EXIT_HEALTHY)

    def test_a_status_needing_attention_writes_nothing(self) -> None:
        # A malformed record is the case a careless status might "repair".
        write_file(self.state, ck_state.LAST_RUN_NAME, b"not json", mtime=_OLD_MTIME)
        self.assert_unchanged_by_status(EXIT_ATTENTION)


class DiscoveryNoteTest(unittest.TestCase):
    """discovery_note, and the note judge carries beside its lines."""

    FOUND = replace(
        GOOD,
        discovered=("A/Crashpad/completed", "B/Crashpad/pending"),
        unlisted=("Locked App",),
    )

    def test_the_note_names_the_count_and_each_unlisted_folder(self) -> None:
        self.assertEqual(
            "discovered 2 crash folders; could not list 1: Locked App",
            ck_status.discovery_note(self.FOUND),
        )

    def test_with_nothing_unlisted_it_says_every_folder_was_listed(self) -> None:
        self.assertEqual(
            "discovered 2 crash folders; listed every folder",
            ck_status.discovery_note(replace(self.FOUND, unlisted=())),
        )

    def test_folders_the_record_does_not_name_are_counted(self) -> None:
        record = replace(self.FOUND, discovered_more=3, unlisted_more=2)
        self.assertEqual(
            "discovered 5 crash folders (3 not named); "
            "could not list 3: Locked App, 2 not named",
            ck_status.discovery_note(record),
        )

    def test_application_support_itself_is_named_as_such(self) -> None:
        record = replace(GOOD, unlisted=(".", "Locked App"))
        self.assertEqual(
            "discovered 0 crash folders; could not list 2: "
            "Application Support, Locked App",
            ck_status.discovery_note(record),
        )

    def test_no_note_for_an_older_record_or_none(self) -> None:
        self.assertIsNone(ck_status.discovery_note(GOOD))
        self.assertIsNone(ck_status.discovery_note(None))

    def test_the_note_never_changes_the_exit_code(self) -> None:
        healthy = judge(facts(record=self.FOUND))
        self.assertEqual(EXIT_HEALTHY, healthy.code)
        self.assertEqual(1, len(healthy.lines))
        self.assertEqual((ck_status.discovery_note(self.FOUND),), healthy.notes)
        stale = judge(facts(record=self.FOUND, now=NOW + timedelta(days=9)))
        self.assertEqual(EXIT_ATTENTION, stale.code)
        self.assertEqual(1, len(stale.notes))
        absent = judge(facts(agent=AgentState.ABSENT, record=self.FOUND))
        self.assertEqual((EXIT_UNJUDGED, 1), (absent.code, len(absent.notes)))

    def test_no_note_means_no_notes(self) -> None:
        self.assertEqual((), judge(facts()).notes)
        self.assertEqual((), judge(facts(record=None)).notes)

    def test_a_control_character_in_a_name_is_spelled_out(self) -> None:
        record = replace(GOOD, unlisted=("Bad\x1bName",))
        (note,) = judge(facts(record=record)).notes
        self.assertNotIn("\x1b", note)
        self.assertEqual(ck_state.shown(note), note)


class SavedSummaryTest(unittest.TestCase):
    """saved_summary and the healthy line suffix for archived report pruning counts."""

    def test_saved_summary_formats_complete_incomplete_and_absent_counts(self) -> None:
        self.assertIsNone(ck_status.saved_summary(None))
        self.assertIsNone(ck_status.saved_summary(GOOD))
        zero = replace(GOOD, archive_total=0, archive_retired=0, archive_deleted=0)
        self.assertIsNone(ck_status.saved_summary(zero))
        complete = replace(
            GOOD, archive_total=142, archive_retired=14, archive_deleted=89
        )
        self.assertEqual(
            ck_status.saved_summary(complete), "89 deleted, 14 retired of 142"
        )
        incomplete = replace(
            GOOD, archive_total=142, archive_retired=14, archive_deleted=None
        )
        self.assertEqual(ck_status.saved_summary(incomplete), "14 retired of 142")

    def test_healthy_line_appends_saved_summary_only_when_present(self) -> None:
        base = judge(facts(record=GOOD)).lines[0]
        self.assertNotIn("retired of", base)
        complete = replace(
            GOOD, archive_total=142, archive_retired=14, archive_deleted=89
        )
        line = judge(facts(record=complete)).lines[0]
        self.assertTrue(line.endswith("1.0 MB (89 deleted, 14 retired of 142)"))
        incomplete = replace(
            GOOD, archive_total=142, archive_retired=14, archive_deleted=None
        )
        inc_line = judge(facts(record=incomplete)).lines[0]
        self.assertTrue(inc_line.endswith("1.0 MB (14 retired of 142)"))

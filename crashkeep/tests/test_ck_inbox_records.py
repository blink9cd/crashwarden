"""Tests for the inbox's config key, the run record's `waiting`, and the install record's `inbox`.

Also how drift and the healthy status line use them. Pure: nothing here reads a real
folder, launchd or the real state folder.
"""

from __future__ import annotations

import dataclasses
import json
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import ck_agent
import ck_config
import ck_installed
import ck_state
from ck_config import DEFAULT_DAILY_AT, Config, ConfigError
from ck_installed import InstallRecord, RecordError
from ck_state import RunRecord
from ck_status import EXIT_HEALTHY, StatusFacts, judge
from launchd_agent import AgentState

HOME = Path("/nonexistent-home")
BASE = Path("/nonexistent-config-dir")
FINISHED = datetime(2021, 3, 4, 5, 6, 7, tzinfo=timezone.utc)
RECORD = RunRecord(FINISHED.isoformat(), 1, 2, 3, 0, (), ())
_INBOX_DRIFT = "the installed agent's inbox is not the config's inbox; reinstall it"


def parse(text: str) -> Config:
    """Parse `text` against the invented home and config folder."""
    return ck_config.parse_config(text, home=HOME, base=BASE)


class InboxConfigTest(unittest.TestCase):
    """The `inbox` key: optional, resolved like the other paths, and its refusals."""

    def test_absent_means_no_inbox(self) -> None:
        self.assertIsNone(parse('archive = "/a"\n').inbox)

    def test_it_resolves_like_every_other_path(self) -> None:
        self.assertEqual(parse('archive = "/a"\ninbox = "~/in"\n').inbox, HOME / "in")
        self.assertEqual(parse('archive = "/a"\ninbox = "in"\n').inbox, BASE / "in")
        self.assertEqual(parse('archive = "/a"\ninbox = "/in"\n').inbox, Path("/in"))

    def test_each_refused_inbox_raises_config_error(self) -> None:
        for text, words in (
            ('inbox = "/a"', "archive"),
            ('inbox = "/a/2021-03"', "archive"),
            ('inbox = "/s"', "source"),
            ("inbox = 7", "non-empty string"),
            ('inbox = ""', "non-empty string"),
            ('inbox = "/in\\u001b"', "control character"),
            ('inbox = "/in\\u0000"', "control character"),
        ):
            with self.subTest(text=text), self.assertRaises(ConfigError) as caught:
                parse(f'archive = "/a"\nsources = ["/s"]\n{text}\n')
            self.assertIn(words, str(caught.exception))

    def test_an_inbox_holding_the_archive_or_beside_a_source_is_allowed(self) -> None:
        config = parse('archive = "/in/archive"\nsources = ["/s"]\ninbox = "/in"\n')
        self.assertEqual(config.inbox, Path("/in"))
        config = parse('archive = "/a"\nsources = ["/s"]\ninbox = "/s/in"\n')
        self.assertEqual(config.inbox, Path("/s/in"))


class WaitingRecordTest(unittest.TestCase):
    """`waiting` in last.json: round trip, an older record, and byte identity at 0."""

    def test_waiting_round_trips(self) -> None:
        record = dataclasses.replace(RECORD, waiting=3)
        self.assertEqual(
            ck_state.parse_run_record(ck_state.record_bytes(record)), record
        )

    def test_a_record_without_waiting_reads_it_as_zero(self) -> None:
        obj = json.loads(ck_state.record_bytes(dataclasses.replace(RECORD, waiting=2)))
        del obj["waiting"]
        parsed = ck_state.parse_run_record(json.dumps(obj).encode())
        assert parsed is not None
        self.assertEqual(parsed.waiting, 0)

    def test_none_waiting_writes_the_record_an_earlier_version_wrote(self) -> None:
        # With no inbox the record's bytes are those a version without the key wrote.
        self.assertNotIn(b"waiting", ck_state.record_bytes(RECORD))

    def test_a_mistyped_waiting_makes_the_record_malformed(self) -> None:
        obj = json.loads(ck_state.record_bytes(RECORD))
        for value in (True, -1, "2"):
            with self.subTest(value=value):
                obj["waiting"] = value
                self.assertIsNone(ck_state.parse_run_record(json.dumps(obj).encode()))


class InstallRecordInboxTest(unittest.TestCase):
    """`inbox` in installed.json: a path or null, and a record from before it."""

    TIME = {"Hour": 6, "Minute": 30}

    def test_a_path_and_null_round_trip(self) -> None:
        for inbox in ("/in", None):
            with self.subTest(inbox=inbox):
                record = InstallRecord(("/a",), dict(self.TIME), (), inbox)
                data = ck_installed.record_bytes(record)
                self.assertIn(b'"inbox"', data)
                self.assertEqual(ck_installed.parse_install_record(data), record)

    def test_a_record_from_before_the_inbox_reads_none(self) -> None:
        data = json.dumps({"sources": ["/a"], "daily_at": self.TIME}).encode()
        self.assertIsNone(ck_installed.parse_install_record(data).inbox)

    def test_a_mistyped_inbox_raises_record_error(self) -> None:
        values: tuple[object, ...] = (7, ["/in"], {})
        for value in values:
            data = json.dumps(
                {"sources": ["/a"], "daily_at": self.TIME, "inbox": value}
            ).encode()
            with self.subTest(value=value), self.assertRaises(RecordError):
                ck_installed.parse_install_record(data)

    def test_record_for_names_what_install_baked_in(self) -> None:
        config = Config(Path("/a"), (Path("/s"),), 500, inbox=Path("/in"))
        record = ck_installed.record_for(config, ("A/Crashpad/completed",), ("x",))
        self.assertEqual(record.sources, (str(Path("/s")),))
        self.assertEqual(record.daily_at, dict(DEFAULT_DAILY_AT))
        self.assertEqual(record.discovered, ("A/Crashpad/completed", "x"))
        self.assertEqual(record.inbox, str(Path("/in")))
        bare = ck_installed.record_for(Config(Path("/a"), (Path("/s"),), 500), (), ())
        self.assertIsNone(bare.inbox)


class InboxDriftTest(unittest.TestCase):
    """An edited `inbox` since install is one drift line, as `sources` is."""

    PLIST = {"StartCalendarInterval": dict(DEFAULT_DAILY_AT)}

    def drift(self, inbox: Path | None, recorded: str | None) -> tuple[str, ...]:
        """Drift for a config with `inbox` against a record naming `recorded`."""
        config = Config(Path("/a"), (Path("/s"),), 500, inbox=inbox)
        record = InstallRecord(
            (str(Path("/s")),),
            dict(DEFAULT_DAILY_AT),
            (),
            None if recorded is None else str(Path(recorded)),
        )
        return ck_agent.drift(config, self.PLIST, record=record)

    def test_an_added_removed_or_moved_inbox_is_drift(self) -> None:
        for inbox, recorded in (
            (Path("/in"), None),
            (None, "/in"),
            (Path("/b"), "/in"),
        ):
            with self.subTest(inbox=inbox, recorded=recorded):
                self.assertEqual(self.drift(inbox, recorded), (_INBOX_DRIFT,))

    def test_the_same_inbox_or_none_is_no_drift(self) -> None:
        self.assertEqual(self.drift(Path("/in"), "/in"), ())
        self.assertEqual(self.drift(None, None), ())

    def test_no_install_record_compares_no_inbox(self) -> None:
        config = Config(Path("/a"), (Path("/s"),), 500, inbox=Path("/in"))
        self.assertEqual(ck_agent.drift(config, self.PLIST), ())


class WaitingStatusTest(unittest.TestCase):
    """The healthy line names reports waiting in the inbox, and only when there are any."""

    def judge(self, record: RunRecord) -> tuple[int, str]:
        """The verdict's code and its one line for `record`."""
        verdict = judge(
            StatusFacts(
                agent=AgentState.LOADED,
                record=record,
                archive_bytes=0,
                warn_size_mb=500,
                now=FINISHED + timedelta(hours=1),
            )
        )
        return verdict.code, verdict.lines[0]

    def test_waiting_reports_stay_healthy_and_are_named(self) -> None:
        code, line = self.judge(dataclasses.replace(RECORD, waiting=2))
        self.assertEqual(code, EXIT_HEALTHY)
        self.assertIn("kept 1 new, 2 waiting in the inbox, archive", line)

    def test_none_waiting_is_not_mentioned(self) -> None:
        self.assertNotIn("waiting", self.judge(RECORD)[1])


if __name__ == "__main__":
    unittest.main()

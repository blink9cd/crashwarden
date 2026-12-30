"""Tests for ck_agent.drift: config edits the installed plist has not taken.

The time is read from a plist, a plain dict as `launchd_agent.installed_plist` returns one;
the folders from an install record built in memory. Nothing here reads the real
LaunchAgents folder or the real state folder.
"""

from __future__ import annotations

import dataclasses
import unittest
from pathlib import Path
from typing import Any

import ck_agent
from ck_config import DEFAULT_DAILY_AT, Config
from ck_installed import InstallRecord

_TIME = "the installed agent runs daily at 12:00, the config says 06:30; reinstall it"
_WATCH = (
    "the installed agent watches other folders than the config's sources; reinstall it"
)
#: A plist at the default time; its WatchPaths are never read for drift.
_PLIST = {"StartCalendarInterval": dict(DEFAULT_DAILY_AT), "WatchPaths": ["/x"]}


def make_config(**changes: Any) -> Config:
    """A config at the default time with one source, with `changes` applied.

    `Any` because the cases set fields of different types through one keyword table.
    """
    base = Config(
        archive=Path("/nonexistent-archive"),
        sources=(Path("/nonexistent-source"),),
        warn_size_mb=500,
        daily_at=dict(DEFAULT_DAILY_AT),
    )
    return dataclasses.replace(base, **changes)


def record_of(*sources: str) -> InstallRecord:
    """An install record naming `sources` at the default time."""
    return InstallRecord(tuple(str(Path(s)) for s in sources), dict(DEFAULT_DAILY_AT))


class DriftTest(unittest.TestCase):
    """One line per config edit: the time against the plist, the folders the record."""

    def test_drift_names_a_changed_time_and_changed_sources(self) -> None:
        installed = {
            "StartCalendarInterval": {"Hour": 12, "Minute": 0},
            "WatchPaths": ["/a"],
        }
        config = make_config(daily_at={"Hour": 6, "Minute": 30}, sources=(Path("/b"),))
        self.assertEqual(
            (_TIME, _WATCH), ck_agent.drift(config, installed, record=record_of("/a"))
        )

    def test_no_drift_when_they_agree_or_nothing_is_installed(self) -> None:
        config = make_config()
        self.assertEqual((), ck_agent.drift(config, None))
        record = record_of("/nonexistent-source")
        self.assertEqual((), ck_agent.drift(config, _PLIST, record=record))

    def test_a_source_added_is_drift_whenever_its_folder_was_made(self) -> None:
        # The record, not the disk, says what was configured: a folder created after
        # install and then added to sources is an edit like any other.
        config = make_config(sources=(Path("/a"), Path("/new")))
        self.assertEqual(
            (_WATCH,), ck_agent.drift(config, _PLIST, record=record_of("/a"))
        )

    def test_a_source_removed_is_drift(self) -> None:
        config = make_config(sources=(Path("/a"),))
        record = record_of("/a", "/gone")
        self.assertEqual((_WATCH,), ck_agent.drift(config, _PLIST, record=record))

    def test_discovered_and_created_folders_are_no_drift(self) -> None:
        # The plist watches whatever existed and was discovered; the record holds the
        # configured list alone, so the plist's WatchPaths never matter.
        config = make_config(sources=(Path("/a"),))
        crashpad = str(Path("/nonexistent-home", "Library", "x", "Crashpad"))
        installed = {**_PLIST, "WatchPaths": ["/b", crashpad]}
        self.assertEqual((), ck_agent.drift(config, installed, record=record_of("/a")))

    def test_no_record_compares_the_time_only(self) -> None:
        config = make_config(sources=(Path("/b"),))
        self.assertEqual((), ck_agent.drift(config, _PLIST))
        later = make_config(daily_at={"Hour": 6, "Minute": 30})
        self.assertEqual((_TIME,), ck_agent.drift(later, _PLIST))

    def test_an_unreadable_plist_time_is_drift(self) -> None:
        unreadable = (
            "the installed agent's daily time is unreadable, the config says 12:00; "
            "reinstall it"
        )
        for calendar in (None, {"Hour": "12", "Minute": 0}, {"Hour": 12}, [12, 0]):
            with self.subTest(calendar=calendar):
                installed = {"StartCalendarInterval": calendar}
                self.assertEqual(
                    (unreadable,), ck_agent.drift(make_config(), installed)
                )


#: Two folders a run discovered, as the run record names them.
_FOUND = ("App/Crashpad/completed", "discord/Crashpad/completed")


class DiscoveredDriftTest(unittest.TestCase):
    """A folder a run discovered that the installed agent does not watch is one line."""

    def record(self, discovered: tuple[str, ...] | None) -> InstallRecord:
        """An install record agreeing with the config, with `discovered` as given."""
        return InstallRecord(
            (str(Path("/nonexistent-source")),), dict(DEFAULT_DAILY_AT), discovered
        )

    def test_a_run_s_folder_the_install_did_not_watch_is_one_line(self) -> None:
        record = self.record(("App/Crashpad/completed",))
        self.assertEqual(
            (
                "a run discovered 1 crash folder(s) the installed agent does not "
                "watch: discord/Crashpad/completed; reinstall it",
            ),
            ck_agent.drift(make_config(), _PLIST, record=record, discovered=_FOUND),
        )

    def test_every_missing_folder_is_counted_and_named(self) -> None:
        (line,) = ck_agent.drift(
            make_config(), _PLIST, record=self.record(()), discovered=_FOUND
        )
        self.assertIn("discovered 2 crash folder(s)", line)
        self.assertIn(", ".join(_FOUND), line)

    def test_a_watched_or_vanished_folder_is_no_drift(self) -> None:
        # Every folder the run found is watched; one the install watched is gone now.
        record = self.record((*_FOUND, "Gone/Crashpad/pending"))
        self.assertEqual(
            (), ck_agent.drift(make_config(), _PLIST, record=record, discovered=_FOUND)
        )

    def test_no_record_or_one_from_before_discovery_names_nothing(self) -> None:
        config = make_config()
        self.assertEqual((), ck_agent.drift(config, _PLIST, discovered=_FOUND))
        older = self.record(None)
        self.assertEqual(
            (), ck_agent.drift(config, _PLIST, record=older, discovered=_FOUND)
        )

    def test_the_line_follows_a_sources_edit(self) -> None:
        record = InstallRecord(("/a",), dict(DEFAULT_DAILY_AT), ())
        lines = ck_agent.drift(make_config(), _PLIST, record=record, discovered=_FOUND)
        self.assertEqual(_WATCH, lines[0])
        self.assertEqual(2, len(lines))


if __name__ == "__main__":
    unittest.main()

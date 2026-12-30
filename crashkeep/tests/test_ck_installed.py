"""Tests for the install record: its parser and file, and how install and status use it.

The record names the configured sources exactly, so status can tell a config edit from a
folder appearing; these cases run in temporary folders, with launchd's calls replaced.
"""

from __future__ import annotations

import json
import plistlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

import _ck_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import ck_agent
import ck_installed
import ck_state
import launchd_agent
from _ck_cli_case import LOADED, CliCase, answers
from _ck_fixtures import assert_mode, toml_path, write_file
from ck_installed import InstallRecord, RecordError

_WATCH = (
    "crashkeep: the installed agent watches other folders than the config's sources; "
    "reinstall it"
)
_TIMES = st.fixed_dictionaries(
    {"Hour": st.integers(0, 23), "Minute": st.integers(0, 59)}
)


class ParseTest(unittest.TestCase):
    """parse_install_record: a record's shape, and every refusal."""

    def test_a_written_record_parses_back(self) -> None:
        record = InstallRecord(("/a", "~/b"), {"Hour": 6, "Minute": 30})
        parsed = ck_installed.parse_install_record(ck_installed.record_bytes(record))
        self.assertEqual(parsed, record)

    def test_each_malformed_record_raises_record_error(self) -> None:
        good = {"sources": ["/a"], "daily_at": {"Hour": 1, "Minute": 2}}
        for data in (
            b"not json",
            b"[" * 100_000,  # nests past the parser's recursion limit
            b"[]",
            json.dumps({**good, "sources": "/a"}).encode(),
            json.dumps({**good, "sources": [1]}).encode(),
            json.dumps({**good, "daily_at": {"Hour": 1}}).encode(),
            json.dumps({**good, "daily_at": {"Hour": True, "Minute": 0}}).encode(),
            json.dumps({**good, "daily_at": "06:30"}).encode(),
            b" " * (ck_installed.MAX_RECORD_BYTES + 1),
        ):
            with self.subTest(data=data[:40]), self.assertRaises(RecordError):
                ck_installed.parse_install_record(data)

    def test_the_discovered_folders_round_trip(self) -> None:
        record = InstallRecord(
            ("/a",), {"Hour": 6, "Minute": 30}, ("App/Crashpad/completed",)
        )
        parsed = ck_installed.parse_install_record(ck_installed.record_bytes(record))
        self.assertEqual(parsed, record)

    def test_a_record_from_before_discovery_reads_its_folders_as_none(self) -> None:
        data = json.dumps({"sources": ["/a"], "daily_at": {"Hour": 1, "Minute": 2}})
        parsed = ck_installed.parse_install_record(data.encode())
        self.assertIsNone(parsed.discovered)
        record = InstallRecord(("/a",), {"Hour": 1, "Minute": 2})
        self.assertNotIn(b"discovered", ck_installed.record_bytes(record))

    def test_each_malformed_discovered_list_raises_record_error(self) -> None:
        good = {"sources": ["/a"], "daily_at": {"Hour": 1, "Minute": 2}}
        over = ["A/Crashpad/completed"] * (ck_state.MAX_DISCOVERY_KEPT + 1)
        for value in (
            None,
            "A/Crashpad/completed",
            ["/A/Crashpad/completed"],
            ["A/../Crashpad/completed"],
            ["A//Crashpad/completed"],
            ["A/Crashpad/new"],
            ["A\x1b/Crashpad/completed"],
            ["A\x00/Crashpad/completed"],
            ["."],
            [3],
            over,
        ):
            data = json.dumps({**good, "discovered": value}).encode()
            with self.subTest(value=str(value)[:40]), self.assertRaises(RecordError):
                ck_installed.parse_install_record(data)

    # Property: whatever the bytes, parsing returns a record or raises RecordError.
    @given(st.binary(max_size=300) | st.text(max_size=300).map(str.encode))
    def test_fuzz_parse_install_record(self, data: bytes) -> None:
        try:
            ck_installed.parse_install_record(data)
        except RecordError:
            pass

    # Property: every record install can write reads back unchanged.
    @given(st.lists(st.text(max_size=20), max_size=5), _TIMES, st.booleans())
    def test_every_written_record_round_trips(
        self, sources: list[str], daily_at: dict[str, int], devices: bool
    ) -> None:
        record = InstallRecord(tuple(sources), daily_at, devices=devices)
        parsed = ck_installed.parse_install_record(ck_installed.record_bytes(record))
        self.assertEqual(parsed, record)


class FileTest(unittest.TestCase):
    """write_install_record and read_install_record, in a temporary state folder."""

    def setUp(self) -> None:
        """A state folder that does not exist yet."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name) / "state"

    def test_no_record_reads_as_none(self) -> None:
        self.assertIsNone(ck_installed.read_install_record(self.state))

    def test_a_record_is_written_privately_and_read_back(self) -> None:
        record = InstallRecord(("/a",), {"Hour": 12, "Minute": 0})
        ck_installed.write_install_record(self.state, record)
        self.assertEqual(ck_installed.read_install_record(self.state), record)
        where = ck_installed.record_path(self.state)
        assert_mode(self, where, ck_installed.RECORD_FILE_MODE)


class InstallStatusTest(CliCase):
    """Install writes the record after the plist; status compares the config with it."""

    def install(self) -> None:
        """Install against this test's source, launchd replaced, the plist written."""
        self.src.mkdir(exist_ok=True)

        def write_plist(
            *_: object, plist_path: Path, plist: bytes, **__: object
        ) -> None:
            # The record must not exist yet: install writes it only once this succeeded.
            self.assertFalse(ck_installed.record_path(self.state).exists())
            write_file(plist_path.parent, plist_path.name, plist)

        with mock.patch.object(launchd_agent, "install_agent", side_effect=write_plist):
            code = self.main("--mode", "install", "--archive", str(self.archive))
        self.assertEqual(code, 0, self.err.getvalue())
        self.write_record()

    def status(self) -> int:
        """Run status afresh with launchd answering that the agent is loaded."""
        self.out.seek(0), self.out.truncate()
        with answers(LOADED):
            return self.main("--mode", "status")

    def test_install_records_the_configured_sources_before_discovery(self) -> None:
        crashpad = self.home / "Library" / "Application Support" / "App" / "Crashpad"
        (crashpad / "completed").mkdir(parents=True)
        self.install()
        record = ck_installed.read_install_record(self.state)
        assert record is not None
        # The default list as configured: the missing source too, the discovered none.
        self.assertEqual(record.sources, (str(self.src), str(self.root / "missing")))
        self.assertEqual(record.daily_at, {"Hour": 12, "Minute": 0})

    def test_a_failed_install_writes_no_record(self) -> None:
        self.src.mkdir()
        refused = launchd_agent.LaunchdError("the agent did not load")
        with mock.patch.object(launchd_agent, "install_agent", side_effect=refused):
            code = self.main("--mode", "install", "--archive", str(self.archive))
        self.assertEqual(code, 2)
        self.assertFalse(ck_installed.record_path(self.state).exists())

    def test_folders_appearing_without_an_edit_are_no_drift(self) -> None:
        self.install()
        (self.root / "missing").mkdir()  # a configured folder made after install
        crashpad = self.home / "Library" / "Application Support" / "App" / "Crashpad"
        write_file(crashpad / "completed", "a.dmp", b"invented minidump")
        self.assertEqual(self.status(), 0, self.out.getvalue())

    def test_a_folder_made_after_install_then_added_is_drift(self) -> None:
        self.install()
        later = self.root / "later"
        later.mkdir()
        text = (
            f"archive = {toml_path(self.archive)}\n"
            f"sources = [{toml_path(self.src)}, {toml_path(later)}]\n"
        )
        write_file(self.config.parent, self.config.name, text.encode())
        self.assertEqual(self.status(), 1)
        self.assertEqual(self.out.getvalue(), _WATCH + "\n")

    def test_a_source_removed_is_drift(self) -> None:
        self.install()
        self.write_config()  # names only the one source, where install had two
        self.assertEqual(self.status(), 1)
        self.assertEqual(self.out.getvalue(), _WATCH + "\n")

    def test_no_record_leaves_the_folders_uncompared(self) -> None:
        self.install()
        ck_installed.record_path(self.state).unlink()
        self.write_config()
        self.assertEqual(self.status(), 0, self.out.getvalue())

    def test_a_corrupt_record_is_one_attention_line(self) -> None:
        self.install()
        ck_installed.record_path(self.state).write_bytes(b"not json")
        self.assertEqual(self.status(), 1)
        where = ck_installed.record_path(self.state)
        self.assertEqual(
            self.out.getvalue(),
            f"crashkeep: the install record {where} cannot be read: "
            "it is not JSON: JSONDecodeError\n",
        )

    def test_a_corrupt_record_still_compares_the_time(self) -> None:
        self.install()
        ck_installed.record_path(self.state).write_bytes(b"[]")
        plist = ck_agent.plist_path(self.home)
        made = plistlib.loads(plist.read_bytes())
        made["StartCalendarInterval"] = {"Hour": 3, "Minute": 0}
        plist.write_bytes(plistlib.dumps(made))
        self.assertEqual(self.status(), 1)
        self.assertEqual(len(self.out.getvalue().splitlines()), 2)


if __name__ == "__main__":
    unittest.main()

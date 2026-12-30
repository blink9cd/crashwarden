"""Tests for crashkeep.py's use of the folders a run discovered and could not list.

Install watches the last run's recorded folders without checking they exist, and records
which discovered folders it watched; status names a run's folder the installed agent does
not watch, and ends with the discovery note. Every case runs in a temporary home, with
launchd replaced at `launchd_agent`'s own calls, so none reads a real Application Support.
"""

from __future__ import annotations

import json
import plistlib
import unittest
from pathlib import Path
from unittest import mock

import ck_agent  # noqa: F401 - puts the shared libraries on sys.path, so it comes first
import ck_installed
import ck_state
import cw_status
import launchd_agent
from _ck_cli_case import LOADED, CliCase, answers
from _ck_fixtures import write_file

#: A folder a run recorded; it never exists in the fake home.
DISCORD = "discord/Crashpad/completed"
_MALFORMED = (
    "crashkeep: the last run record is malformed; watching configured and discovered "
    "folders only\n"
)
_DRIFT = (
    "crashkeep: a run discovered 1 crash folder(s) the installed agent does not watch: "
    f"{DISCORD}; reinstall it"
)
_NOTE = "crashkeep: discovered 1 crash folders; listed every folder"


class DiscoveryCliTest(CliCase):
    """Install's watch list and status's drift line and note, from the run record."""

    def setUp(self) -> None:
        """This case's Application Support, and the one configured source made."""
        super().setUp()
        self.support = self.home / "Library" / "Application Support"
        self.src.mkdir()
        self.write_config()

    def install(self) -> dict[str, object]:
        """Install with launchd replaced, the plist written; return the plist."""
        written: dict[str, object] = {}

        def write_plist(
            *_: object, plist_path: Path, plist: bytes, **__: object
        ) -> None:
            write_file(plist_path.parent, plist_path.name, plist)
            written.update(plistlib.loads(plist))

        with mock.patch.object(launchd_agent, "install_agent", side_effect=write_plist):
            code = self.main("--mode", "install")
        self.assertEqual(code, 0, self.err.getvalue())
        return written

    def status(self, *argv: str) -> int:
        """Run status afresh with launchd answering that the agent is loaded."""
        self.out.seek(0), self.out.truncate()
        with answers(LOADED):
            return self.main("--mode", "status", *argv)

    def installed_discovered(self) -> tuple[str, ...] | None:
        """The discovered folders the install record names."""
        record = ck_installed.read_install_record(self.state)
        assert record is not None
        return record.discovered

    # --- install -----------------------------------------------------------------------

    def test_install_watches_a_recorded_folder_that_does_not_exist(self) -> None:
        self.write_record(discovered=(DISCORD,))
        plist = self.install()
        self.assertEqual(
            [str(self.src), str(self.support / DISCORD), self.devices],
            plist["WatchPaths"],
        )
        self.assertFalse((self.support / DISCORD).exists())
        self.assertEqual((DISCORD,), self.installed_discovered())

    def test_install_without_a_record_watches_as_before(self) -> None:
        plist = self.install()
        self.assertEqual([str(self.src), self.devices], plist["WatchPaths"])
        self.assertEqual((), self.installed_discovered())
        self.assertEqual("", self.err.getvalue())

    def test_install_records_its_own_discovery_and_the_run_s(self) -> None:
        found = self.support / "App" / "Crashpad" / "completed"
        found.mkdir(parents=True)
        self.write_record(discovered=(DISCORD, "App/Crashpad/completed"))
        plist = self.install()
        self.assertEqual(
            [str(self.src), str(found), str(self.support / DISCORD), self.devices],
            plist["WatchPaths"],
        )
        self.assertEqual(
            ("App/Crashpad/completed", DISCORD), self.installed_discovered()
        )

    def test_a_malformed_record_installs_from_config_and_discovery_with_a_warning(
        self,
    ) -> None:
        self.state.mkdir(parents=True)
        (self.state / ck_state.LAST_RUN_NAME).write_bytes(b"not json")
        plist = self.install()
        self.assertEqual([str(self.src), self.devices], plist["WatchPaths"])
        self.assertEqual(_MALFORMED, self.err.getvalue())

    def test_a_recorded_name_with_a_control_character_installs_with_a_warning(
        self,
    ) -> None:
        # Such a name would make render_plist refuse; the record reads as malformed.
        for bad in ("A\x1b/Crashpad/completed", "A\x00/Crashpad/completed"):
            with self.subTest(name=repr(bad)):
                self.err.seek(0), self.err.truncate()
                self.write_record(discovered=(bad,))
                plist = self.install()
                self.assertEqual([str(self.src), self.devices], plist["WatchPaths"])
                self.assertEqual(_MALFORMED, self.err.getvalue())

    def test_the_install_record_keeps_at_most_the_cap(self) -> None:
        # This install's own discovery plus a full run record exceed the cap by one.
        cap = ck_state.MAX_DISCOVERY_KEPT
        (self.support / "Own" / "Crashpad" / "completed").mkdir(parents=True)
        recorded = tuple(f"R{n:03d}/Crashpad/completed" for n in range(cap))
        self.write_record(discovered=recorded)
        self.install()
        got = self.installed_discovered()
        assert got is not None
        self.assertEqual(cap, len(got))
        self.assertEqual("Own/Crashpad/completed", got[0])

    def test_an_unreadable_record_installs_with_a_warning(self) -> None:
        (self.state / ck_state.LAST_RUN_NAME).mkdir(parents=True)
        plist = self.install()
        self.assertEqual([str(self.src), self.devices], plist["WatchPaths"])
        (line,) = self.err.getvalue().splitlines()
        self.assertIn("the last run record cannot be read", line)
        self.assertTrue(
            line.endswith("watching configured and discovered folders only")
        )

    def test_discovery_off_watches_no_recorded_folder(self) -> None:
        self.write_config(extra="discover_crashpad = false\n")
        self.write_record(discovered=(DISCORD,))
        plist = self.install()
        self.assertEqual([str(self.src), self.devices], plist["WatchPaths"])
        self.assertEqual((), self.installed_discovered())

    # --- status ------------------------------------------------------------------------

    def test_status_names_a_run_s_folder_the_agent_does_not_watch(self) -> None:
        self.install()
        self.write_record(discovered=(DISCORD,))
        self.assertEqual(1, self.status())
        self.assertEqual(f"{_DRIFT}\ncrashkeep: Notes:\n{_NOTE}\n", self.out.getvalue())

    def test_status_after_a_reinstall_is_healthy_and_ends_with_the_note(self) -> None:
        self.write_record(discovered=(DISCORD,), unlisted=("Locked App",))
        self.install()
        self.assertEqual(0, self.status(), self.out.getvalue())
        lines = self.out.getvalue().splitlines()
        self.assertEqual(3, len(lines))
        self.assertEqual(
            [
                "crashkeep: Notes:",
                "crashkeep: discovered 1 crash folders; could not list 1: Locked App",
            ],
            lines[1:],
        )

    def test_status_json_carries_the_note_as_a_row(self) -> None:
        self.install()
        self.write_record(discovered=(DISCORD,))
        self.assertEqual(1, self.status("--format", "json"))
        made = json.loads(self.out.getvalue())
        self.assertEqual(
            [["discovery", _NOTE.removeprefix("crashkeep: ")]], made["rows"]
        )
        # The JSON is a tray's, so it names who can reinstall the agent, not a command.
        line = _DRIFT.removeprefix("crashkeep: ")
        said = line.replace("reinstall it", cw_status.TRAY_REINSTALL)
        self.assertEqual(said, made["summary"])


if __name__ == "__main__":
    unittest.main()

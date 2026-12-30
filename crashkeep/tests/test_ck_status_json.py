"""Tests for crashkeep.py's `--format`: status as one JSON object, and only status.

The JSON is cw_status's shape, built from the same code and lines the text form prints;
these tests read it back and check its exit code against the command's.
"""

from __future__ import annotations

import json
import unittest
from unittest import mock

import ck_agent  # noqa: F401 - puts the shared libraries on sys.path, so it comes first
import ck_state
import launchd_agent
from _ck_cli_case import LOADED, NOW, CliCase, answers


class StatusJsonTest(CliCase):
    """`--format json` prints one object for status, and is refused with any other mode."""

    def status_json(self) -> tuple[str, object, object]:
        """Run status as JSON afresh: its verdict, summary and rows; exit_code is its own."""
        self.out.seek(0), self.out.truncate()
        with answers(LOADED):
            code = self.main("--mode", "status", "--format", "json")
        (line,) = self.out.getvalue().splitlines()
        made = json.loads(line)
        self.assertEqual((made["tool"], made["exit_code"]), ("crashkeep", code))
        return made["verdict"], made["summary"], made["rows"]

    def test_status_json_gives_each_path_s_verdict(self) -> None:
        unset = f"not set up: no config at {self.config}"
        self.assertEqual(self.status_json(), ("cannot judge", unset, []))
        self.write_config(extra="surprise = 1\n")
        self.assertIn("unknown key", str(self.status_json()[1]))
        self.write_config()
        (self.state / ck_state.LAST_RUN_NAME).mkdir(parents=True)
        self.assertIn("cannot be read", str(self.status_json()[1]))
        (self.state / ck_state.LAST_RUN_NAME).rmdir()
        self.write_record()
        self.assertEqual(self.status_json()[:2], ("healthy", "healthy"))

    def test_an_answer_that_judged_no_run_says_it_is_partial(self) -> None:
        def partial() -> bool:
            self.status_json()
            return json.loads(self.out.getvalue()).get("partial", False) is True

        self.assertTrue(partial())
        self.write_config(extra="surprise = 1\n")
        self.assertTrue(partial())
        self.write_config()
        (self.state / ck_state.LAST_RUN_NAME).mkdir(parents=True)
        self.assertTrue(partial())
        (self.state / ck_state.LAST_RUN_NAME).rmdir()
        self.write_record()
        self.assertFalse(partial())

    def test_format_json_with_any_other_mode_is_a_usage_error(self) -> None:
        self.assertEqual(self.main("--mode", "run", "--format", "json"), 2)
        self.assertIn("only for --mode status", self.err.getvalue())

    def _write_archive_record(
        self,
        *,
        failed: int = 0,
        archive_total: int | None = 142,
        archive_retired: int | None = 14,
        archive_deleted: int | None = 89,
    ) -> None:
        failures = ("/x: boom",) if failed else ()
        record = ck_state.RunRecord(
            NOW.isoformat(timespec="seconds"),
            1,
            0,
            0,
            failed,
            (),
            failures,
            archive_total=archive_total,
            archive_retired=archive_retired,
            archive_deleted=archive_deleted,
        )
        ck_state.write_last_run(self.state, record)

    def test_status_json_includes_saved_row_when_healthy_or_attention(self) -> None:
        self.write_config()
        self._write_archive_record()
        verdict, _summary, rows = self.status_json()
        self.assertEqual(verdict, "healthy")
        assert isinstance(rows, list)
        self.assertIn(["saved", "89 deleted, 14 retired of 142"], rows)
        self._write_archive_record(failed=1, archive_deleted=None)
        verdict, _summary, rows = self.status_json()
        self.assertEqual(verdict, "needs attention")
        assert isinstance(rows, list)
        self.assertIn(["saved", "14 retired of 142"], rows)

    def test_status_json_omits_saved_row_when_absent_or_zero(self) -> None:
        self.write_config()
        self._write_archive_record(
            archive_total=0, archive_retired=0, archive_deleted=0
        )
        _verdict, _summary, rows = self.status_json()
        assert isinstance(rows, list)
        self.assertFalse(any(row[0] == "saved" for row in rows))

    def test_switched_off_json_includes_saved_row_best_effort(self) -> None:
        self.install_plist()
        self._write_archive_record()
        with mock.patch.object(launchd_agent, "is_disabled", return_value=True):
            verdict, summary, rows = self.status_json()
        self.assertEqual((verdict, summary), ("off", "off (switched off)"))
        self.assertEqual(rows, [["saved", "89 deleted, 14 retired of 142"]])
        # Unreadable or malformed last.json falls back to empty rows without failing.
        (self.state / ck_state.LAST_RUN_NAME).write_bytes(b"not json")
        with mock.patch.object(launchd_agent, "is_disabled", return_value=True):
            _v, _s, rows = self.status_json()
        self.assertEqual(rows, [])
        # Also verify OSError when reading last.json falls back cleanly.
        (self.state / ck_state.LAST_RUN_NAME).unlink()
        (self.state / ck_state.LAST_RUN_NAME).mkdir()
        with mock.patch.object(launchd_agent, "is_disabled", return_value=True):
            _v, _s, rows = self.status_json()
        self.assertEqual(rows, [])


if __name__ == "__main__":
    unittest.main()

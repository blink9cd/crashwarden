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
from _ck_cli_case import LOADED, CliCase


class StatusJsonTest(CliCase):
    """`--format json` prints one object for status, and is refused with any other mode."""

    def status_json(self) -> tuple[str, object, object]:
        """Run status as JSON afresh: its verdict, summary and rows; exit_code is its own."""
        self.out.seek(0), self.out.truncate()
        with mock.patch.object(launchd_agent, "agent_state", return_value=LOADED):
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

    def test_format_json_with_any_other_mode_is_a_usage_error(self) -> None:
        self.assertEqual(self.main("--mode", "run", "--format", "json"), 2)
        self.assertIn("only for --mode status", self.err.getvalue())


if __name__ == "__main__":
    unittest.main()

"""The menu-bar tool on a slow Mac: exit 75 for a timeout alone, and limits that nest.

launchd and codesign are the kit's fakes, hung for their whole bound; nothing here waits.
"""

from __future__ import annotations

import dataclasses
import json
import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mb_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import launchd_agent  # noqa: E402 - on sys.path once _mb_fixtures is imported
import mb_bundle  # noqa: E402 - as above
import mb_status  # noqa: E402 - as above
import mb_triage  # noqa: E402 - as above
from test_mb_triage import TriageCase  # noqa: E402 - as above

SIG = "0123456789ab"
RECORD = {
    "entry": "invented-entry",
    "verdict": "ours",
    "label": "Invented",
    "summary": "An invented crash.",
}


class SlowStatusTest(unittest.TestCase):
    """`gather_status` when launchd does not answer in time."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.kit.install_app()

    def exit_code(self) -> int:
        """The status command's exit code for the kit."""
        return mb_status.gather_status(self.kit.host, self.kit.layout).exit_code

    def test_a_timeout_alone_is_75_and_a_fault_beside_it_1(self) -> None:
        self.kit.hanging.update({"print", "print-disabled"})
        self.assertEqual(self.exit_code(), 75)
        self.kit.paths.settings_file.unlink()
        self.assertEqual(self.exit_code(), 1)

    def test_an_absent_agent_with_an_unread_switch_is_a_timeout(self) -> None:
        self.kit.launchd.loaded.clear()
        self.assertEqual(self.exit_code(), 1)
        self.kit.hanging.add("print-disabled")
        self.assertEqual(self.exit_code(), 75)


class NestedLimitTest(TriageCase):
    """The app's limit on each window action holds every bounded call the action makes."""

    def setUp(self) -> None:
        super().setUp()
        self.kit.write_settings()
        plist = self.kit.host.home / "Library/LaunchAgents/local.crashkeep.plist"
        plist.parent.mkdir(parents=True, exist_ok=True)
        plist.write_bytes(b"x")
        self.report = self.req_dir / "a.ips"
        self.report.write_bytes(b"invented")
        self.given: list[float] = []
        launchctl = self.kit.host.launchctl

        def run(
            argv: Sequence[str], *, cwd: Path, timeout: float
        ) -> subprocess.CompletedProcess[str]:
            del cwd
            self.given.append(timeout)
            if "excerpt" in argv:
                Path(argv[-1]).write_bytes(b"invented")
            return subprocess.CompletedProcess(list(argv), 0, '{"ok": true}', "")

        def ask(
            argv: Sequence[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            self.given.append(timeout)
            return launchctl.run(argv, timeout)

        self.kit.host = dataclasses.replace(
            self.kit.host, run=run, launchctl=dataclasses.replace(launchctl, run=ask)
        )

    def test_every_action_fits_inside_the_apps_limit(self) -> None:
        requests: dict[str, dict[str, object]] = {
            "detail": {"signature": SIG},
            "record": {"signature": SIG, **RECORD},
            "scrub-excerpt": {"path": str(self.report)},
            "record-bucket": {"bucket": "invented", **RECORD},
            "device-rename": {"id": "A1", "name": "a"},
            "device-remove": {"id": "A1"},
            "device-switch": {"id": "A1", "enabled": True},
        }
        baked = mb_bundle.page_app_settings(self.kit.host)["actions"]
        assert isinstance(baked, dict)
        ran = set()
        for action in mb_triage.ALLOWED_ACTIONS:
            with self.subTest(action):
                self.given.clear()
                self.run_action({"action": action, **requests.get(action, {})})
                self.assertLess(sum(self.given), baked[action]["timeout_seconds"])
                if self.given:
                    ran.add(action)
        # The rest need more than settings to run a command; these are the long ones.
        self.assertLessEqual(
            {
                "load",
                "record",
                "scrub-excerpt",
                "reinstall-crashkeep",
                "doctor",
                "devices",
                "device-add",
                "device-pull",
            },
            ran,
        )

    def test_a_status_read_outlasts_the_status_commands_own_bounds(self) -> None:
        self.run_action({"action": "load"})
        # crashkeep's status makes two launchctl calls of 30 s each at most, then walks its archive.
        self.assertGreaterEqual(self.given[0], 60 + 30)

    def test_a_reinstall_outlasts_everything_install_waits_for(self) -> None:
        self.run_action({"action": "reinstall-crashkeep"})
        call, settle = (
            launchd_agent.LAUNCHCTL_TIMEOUT_S,
            launchd_agent.DEFAULT_DEADLINE_S,
        )
        # The launcher's answer, bootout, enable and bootstrap, then a wait each side of
        # them with a last look.
        self.assertGreater(self.given[0], 10 + 3 * call + 2 * (settle + call))

    def test_starting_a_pull_outlasts_an_install(self) -> None:
        self.run_action({"action": "device-pull"})
        call, settle = (
            launchd_agent.LAUNCHCTL_TIMEOUT_S,
            launchd_agent.DEFAULT_DEADLINE_S,
        )
        # The switch and the agent's state first, then the same install.
        self.assertGreater(self.given[0], 10 + 5 * call + 2 * (settle + call))

    def test_listing_devices_outlasts_its_three_launchctl_calls(self) -> None:
        self.run_action({"action": "devices"})
        self.assertGreater(self.given[0], 3 * launchd_agent.LAUNCHCTL_TIMEOUT_S)


class NoteTest(TriageCase):
    """What `load` says about crashkeep when its status was slow."""

    def test_a_slow_status_asks_for_no_reinstall(self) -> None:
        self.setup_configured(
            crashkeep_status={
                "exit_code": 75,
                "reasons": [{"kind": "cannot judge", "text": "launchd was slow"}],
            }
        )
        reply = self.run_action({"action": "load"})[1]
        self.assertIs(reply["crashkeep_needs_reinstall"], False)
        self.assertTrue(json.dumps(reply))


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()

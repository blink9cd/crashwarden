"""Live smoke test: a real LaunchAgent archives a report written into a watched folder.

Opt-in only (CRASHKEEP_LIVE=1 on macOS): it installs a real agent under a throwaway label,
watching a temporary folder, with its plist in a temporary folder, and always removes it.
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path

import ck_agent
import ck_config
import launchd_agent
from _ck_fixtures import crash_ips, toml_path, write_file

#: The explicit opt-in for the one test that mutates the real launchd.
_LIVE = os.environ.get("CRASHKEEP_LIVE") == "1"
_LABEL = "local.crashkeep.selftest"
_SCRIPT = Path(__file__).resolve().parents[1] / "crashkeep.py"
#: How long launchd may take to start the run after the folder changes, plus the throttle.
_DEADLINE_S = ck_agent.THROTTLE_S + 60
_POLL_S = 1.0


def _live_config_text(archive: Path, src: Path) -> str:
    """The throwaway agent's config text: its archive and its one temporary source.

    Discovery is off: the real agent would otherwise scan the real Application Support
    and copy real dumps into the test's temporary archive.
    """
    return (
        f"archive = {toml_path(archive)}\nsources = [{toml_path(src)}]\n"
        "discover_crashpad = false\n"
    )


class LiveConfigTest(unittest.TestCase):
    """The live agent's config, checked without installing anything."""

    def test_the_live_config_turns_crashpad_discovery_off(self) -> None:
        # Regression: discovery is on by default, so the real agent would scan the real
        # Application Support and copy real dumps into the test's archive.
        text = _live_config_text(Path("/a"), Path("/s"))
        config = ck_config.parse_config(text, home=Path("/h"), base=Path("/b"))
        self.assertFalse(config.discover_crashpad)


def _agent_log(state: Path) -> str:
    """The agent's log, for a failure message, or a note that it never wrote one."""
    log = state / ck_agent.LOG_NAME
    return log.read_text(errors="replace") if log.exists() else "no agent log"


@unittest.skipUnless(
    _LIVE and sys.platform == "darwin",
    "set CRASHKEEP_LIVE=1 on macOS: it installs a real LaunchAgent",
)
class LiveAgentTest(unittest.TestCase):  # pragma: no cover - an explicit opt-in only
    """Install a real agent, write a report into its watched folder, and remove it."""

    def setUp(self) -> None:
        # Resolved, so launchd watches the real folder rather than the /var symlink to it.
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    def _spec(self, src: Path, archive: Path, state: Path) -> ck_agent.AgentSpec:
        """A spec for a throwaway agent watching `src`, with its config written to disk."""
        config = self.root / "config.toml"
        config.write_text(
            _live_config_text(archive, src),
            encoding="utf-8",
            newline="\n",
        )
        return ck_agent.AgentSpec(
            home=Path.home(),
            python=sys.executable,
            script=_SCRIPT,
            config_path=config,
            state_dir=state,
            watch=(src,),
            label=_LABEL,
            # The run reads the shared devices folder under its home, so it gets an empty
            # one: real devices' reports must not be copied into the test's archive.
            scratch={"HOME": str(self.root / "home")},
        )

    def test_a_report_written_to_a_watched_folder_is_archived(self) -> None:
        src = self.root / "src"
        archive = self.root / "archive"
        state = self.root / "state"
        src.mkdir()
        state.mkdir()
        spec = self._spec(src, archive, state)
        ctl = launchd_agent.real_launchctl()
        plist = self.root / f"{_LABEL}.plist"
        try:
            ck_agent.install(spec, ctl, plist_at=plist)
            write_file(src, "livecrash-2021-03-04-050607.ips", crash_ips("livecrash"))
            deadline = time.monotonic() + _DEADLINE_S
            while (
                not list(archive.rglob("livecrash-*.ips"))
                and time.monotonic() < deadline
            ):
                # The poll interval: launchd starts the run asynchronously.
                time.sleep(_POLL_S)
            self.assertTrue(list(archive.rglob("livecrash-*.ips")), _agent_log(state))
        finally:
            ck_agent.uninstall(Path.home(), ctl, label=_LABEL, plist_at=plist)
        self.assertIs(
            launchd_agent.agent_state(ctl, _LABEL), launchd_agent.AgentState.ABSENT
        )
        self.assertFalse(plist.exists())


if __name__ == "__main__":
    unittest.main()

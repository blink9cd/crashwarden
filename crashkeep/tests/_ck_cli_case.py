"""The fixture the crashkeep.py suites share: the script as a module, and a fake Host.

`CliCase` holds no tests of its own, so a suite importing it runs only its own. Every test
names temporary sources only, in its config or by replacing the default list, so no test
reads the real report folders; each suite replaces launchd at `launchd_agent`'s own calls.
"""

from __future__ import annotations

import importlib.util
import io
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import ck_agent  # puts the shared libraries on sys.path, so it comes first
import ck_config
import ck_state
import cw_devices
import cw_launcher
import launchd_agent
from _ck_fixtures import allow_macos_lock, at, toml_path, write_file

SCRIPT = Path(__file__).resolve().parents[1] / "crashkeep.py"
_SPEC = importlib.util.spec_from_file_location("crashkeep_cli", SCRIPT)
assert _SPEC is not None and _SPEC.loader is not None
crashkeep = importlib.util.module_from_spec(_SPEC)
# Registered before it runs: dataclasses resolve a class's annotations through sys.modules.
sys.modules[_SPEC.name] = crashkeep
_SPEC.loader.exec_module(crashkeep)

NOW = datetime(2021, 3, 4, 5, 6, 7, tzinfo=timezone.utc)
PYTHON = at("/opt/py/bin/python3")
LOADED = launchd_agent.AgentState.LOADED
#: The library's own reader, kept before any case replaces it, for the cases that script
#: launchctl itself rather than replacing the library's calls.
REAL_IS_DISABLED = launchd_agent.is_disabled
REAL_CAPPED = launchd_agent.capped


def answers(state: launchd_agent.AgentState) -> mock._patch[mock.MagicMock]:
    """A patch that has launchd answer `state` about the agent."""
    reading = launchd_agent.ServicePrint(state, "", "")
    return mock.patch.object(launchd_agent, "print_service", return_value=reading)


class CliCase(unittest.TestCase):
    """main() against temporary folders, a fake Host and a replaced launchd; no tests."""

    def setUp(self) -> None:
        """A temporary home, source, archive, state and config path, and a fake Host."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "home"
        self.src = self.root / "src"
        self.archive = self.root / "archive"
        self.state = self.root / "state"
        self.config = self.root / "conf" / "config.toml"
        #: The shared devices folder, which every install watches last.
        self.devices = str(cw_devices.devices_root(self.home))
        self.out, self.err = io.StringIO(), io.StringIO()
        self.host = crashkeep.Host(
            env={},
            home=self.home,
            launchctl=lambda: mock.sentinel.ctl,
            now=lambda: NOW,
            python=PYTHON,
            script=SCRIPT,
            out=self.out,
            err=self.err,
            # Absent until a test writes it, so no test reads the system's fstab.
            fstab=self.root / "fstab",
            # Not a virtual environment, so the launcher form keeps PYTHON as given.
            prefix=at("/opt/py"),
            base_prefix=at("/opt/py"),
            # The suite is about the macOS agent; a Windows case replaces this.
            platform="darwin",
            # Never the real registry: a Windows case hands in its own keys.
            dump_keys=lambda: (),
            account_sid=lambda: "",
            windows_folder=Path,
            # Only Windows has a scheduler and an awake clock to ask.
            scheduler=mock.Mock(side_effect=AssertionError("Task Scheduler")),
            awake_s=lambda: None,
        )
        allow_macos_lock(self)
        if sys.platform == "win32":
            # Install makes the shared devices folder private, which cw_devices refuses on
            # Windows for want of POSIX modes; its own suite covers that refusal.
            no_modes = mock.patch.object(cw_devices, "_make_private")
            no_modes.start()
            self.addCleanup(no_modes.stop)
        # No launcher in this tree unless a test gives one, so no case loads a client.
        no_launcher = mock.patch.object(
            cw_launcher, "launcher_client", return_value=None
        )
        no_launcher.start()
        self.addCleanup(no_launcher.stop)
        # The agent reads as switched on unless a case scripts launchd's override record.
        switched_on = mock.patch.object(
            launchd_agent, "is_disabled", return_value=False
        )
        switched_on.start()
        self.addCleanup(switched_on.stop)
        # The fake Host's launchctl is a sentinel, which has no calls to put a cap on.
        uncapped = mock.patch.object(launchd_agent, "capped", lambda ctl, _limit: ctl)
        uncapped.start()
        self.addCleanup(uncapped.stop)
        # The default sources include absolute system folders that exist on a Mac; every
        # test replaces them with temporary ones, a present and a missing one.
        defaults = mock.patch.object(
            ck_config, "DEFAULT_SOURCES", (str(self.src), str(self.root / "missing"))
        )
        defaults.start()
        self.addCleanup(defaults.stop)

    def main(self, *argv: str) -> int:
        """Run main with this test's config and state, and the given arguments."""
        return crashkeep.main(
            ["--config", str(self.config), "--state", str(self.state), *argv],
            self.host,
        )

    def write_config(self, extra: str = "") -> None:
        """Write a config naming this test's archive and its one temporary source."""
        text = (
            f"archive = {toml_path(self.archive)}\n"
            f"sources = [{toml_path(self.src)}]\n{extra}"
        )
        write_file(self.config.parent, self.config.name, text.encode())

    def install_plist(self, data: bytes = b"an installed plist") -> None:
        """Write `data` where the agent's plist is installed under the test's home."""
        at = ck_agent.plist_path(self.home)
        write_file(at.parent, at.name, data)

    def write_record(
        self,
        *,
        failed: int = 0,
        finished: datetime = NOW,
        discovered: tuple[str, ...] = (),
        unlisted: tuple[str, ...] = (),
    ) -> None:
        """Record a last run, failed or not, finished at `finished`, naming the folders."""
        failures = ("/x: boom",) if failed else ()
        record = ck_state.RunRecord(
            finished.isoformat(timespec="seconds"),
            1,
            0,
            0,
            failed,
            (),
            failures,
            discovered=discovered,
            unlisted=unlisted,
        )
        ck_state.write_last_run(self.state, record)

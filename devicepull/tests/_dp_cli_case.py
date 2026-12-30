"""The fixture the devicepull.py suites share: the script as a module, and a fake Host.

`CliCase` holds no tests of its own, so a suite importing it runs only its own. devicectl
is a fake runner on the Host and every path is under a temporary folder, so no test
reaches a device or the real home folder; each suite replaces launchd at
`launchd_agent`'s own calls.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import io
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import dp_agent  # puts the shared libraries on sys.path, so it comes first
import dp_state
from _dp_launchctl import ScriptedLaunchctl

import cw_launcher  # findable only once dp_agent is imported
import launchd_agent

SCRIPT = Path(__file__).resolve().parents[1] / "devicepull.py"
_SPEC = importlib.util.spec_from_file_location("devicepull_cli", SCRIPT)
assert _SPEC is not None and _SPEC.loader is not None
devicepull = importlib.util.module_from_spec(_SPEC)
# Registered before it runs: dataclasses resolve a class's annotations through sys.modules.
sys.modules[_SPEC.name] = devicepull
_SPEC.loader.exec_module(devicepull)

NOW = datetime(2021, 3, 4, 5, 6, 7, tzinfo=timezone.utc)
PYTHON = "/opt/py/bin/python3"
LOADED = launchd_agent.AgentState.LOADED
#: The library's own cap, kept before any case replaces it.
REAL_CAPPED = launchd_agent.capped


def answers(state: launchd_agent.AgentState) -> mock._patch[mock.MagicMock]:
    """A patch that has launchd answer `state` about the agent."""
    reading = launchd_agent.ServicePrint(state, "", "")
    return mock.patch.object(launchd_agent, "print_service", return_value=reading)


class FakeDevicectl:
    """Writes one invented nested file into the named destination, or fails."""

    def __init__(self, *, reachable: bool = True) -> None:
        self.reachable = reachable

    def __call__(
        self, argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """Answer one devicectl call; the list call fails, so every device is tried."""
        if argv[2] == "list":
            return subprocess.CompletedProcess(argv, 1, "", "")
        if not self.reachable:
            return subprocess.CompletedProcess(argv, 1, "", "ERROR: no route\n")
        destination = Path(argv[list(argv).index("--destination") + 1])
        (destination / "Retired").mkdir(parents=True)
        (destination / "Retired" / "a.ips").write_bytes(b"invented")
        return subprocess.CompletedProcess(argv, 0, "", "")


class CliCase(unittest.TestCase):
    """main() against temporary folders and a fake Host, with no launcher present."""

    def setUp(self) -> None:
        """A temporary home, destination, state and config path, and a fake Host."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "home"
        self.dest = self.root / "dest"
        self.state = self.root / "state"
        self.config = self.root / "conf" / "devicepull.toml"
        self.out, self.err = io.StringIO(), io.StringIO()
        self.host = devicepull.Host(
            env={},
            home=self.home,
            launchctl=lambda: mock.sentinel.ctl,
            runner=FakeDevicectl(),
            locate=lambda _configured: None,
            now=lambda: NOW,
            python=PYTHON,
            script=SCRIPT,
            out=self.out,
            err=self.err,
            fstab=self.root / "fstab",
            prefix="/opt/py",
            base_prefix="/opt/py",
        )
        no_launcher = mock.patch.object(
            cw_launcher, "launcher_client", return_value=None
        )
        no_launcher.start()
        self.addCleanup(no_launcher.stop)
        # Switched on unless a test says otherwise; the fake ctl must never reach launchctl.
        # A suite driving a ScriptedLaunchctl stops this patch, through `switched_on`.
        self.switched_on = mock.patch.object(
            launchd_agent, "is_disabled", return_value=False
        )
        self.disabled = self.switched_on.start()
        self.addCleanup(self.switched_on.stop)
        # The fake Host's launchctl is a sentinel, which has no calls to put a cap on.
        uncapped = mock.patch.object(launchd_agent, "capped", lambda ctl, _limit: ctl)
        uncapped.start()
        self.addCleanup(uncapped.stop)

    def install_agent_plist(self, data: bytes = b"an installed plist") -> None:
        """Write `data` where the agent's plist is installed under the test's home."""
        target = dp_agent.plist_path(self.home)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)

    def switch_off(self) -> None:
        """Read launchd's switch as off, with a plist installed, so the agent is off."""
        self.disabled.return_value = True
        self.install_agent_plist()

    def script_launchd(self, scripted: ScriptedLaunchctl) -> None:
        """Answer every launchctl call from `scripted`, through the real launchd_agent."""
        self.switched_on.stop()
        self.host = dataclasses.replace(self.host, launchctl=scripted.ctl)

    def main(self, *argv: str) -> int:
        """Run main with this test's config and state, and the given arguments."""
        code: int = devicepull.main(
            ["--config", str(self.config), "--state", str(self.state), *argv],
            self.host,
        )
        return code

    def write_config(self, extra: str = "", *, make_dest: bool = True) -> None:
        """Write a config naming one invented device and this test's destination."""
        if make_dest:
            self.dest.mkdir(exist_ok=True)
        self.config.parent.mkdir(parents=True, exist_ok=True)
        self.config.write_text(
            f'{extra}[[devices]]\nid = "device-one"\ndestination = "{self.dest}"\n',
            encoding="utf-8",
            newline="\n",
        )

    def write_record(self, device: dp_state.DeviceRecord) -> None:
        """Record `device` as the one configured device's last attempt."""
        stamp = NOW.isoformat(timespec="seconds")
        dp_state.write_last_run(
            self.state, dp_state.RunRecord(stamp, {"device-one": device})
        )

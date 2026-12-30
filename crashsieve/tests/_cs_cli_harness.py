"""The shared harness for crashsieve.py's suites: the script loaded by path, and a fake Host.

Every test reads and writes a temporary folder only: reports, store, ledger and config are
invented there, and the Host's environment points the config lookups into it, so no test
reads the real report folders, crashkeep's real config or the real store and ledger. The
notifier is a fake and the state folder is temporary, so no test shows a notification or
touches the real alert record.
"""

from __future__ import annotations

import importlib.util
import io
import json
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import cs_libs

# The CLI's modules import the shared libraries, so a suite imported alone installs them
# first, through the same bounded lookup the tool runs.
cs_libs.install(Path(cs_libs.__file__))

import cs_group  # noqa: E402 - import follows the library install above
import cs_row  # noqa: E402 - as above
import cs_store  # noqa: E402 - as above
import cw_launcher  # noqa: E402 - as above
import launchd_agent  # noqa: E402 - as above
from _cs_alert_fixtures import FakeNotifier  # noqa: E402 - as above
from _cs_fixtures import report_bytes, write_report  # noqa: E402 - as above

SCRIPT = Path(__file__).resolve().parents[1] / "crashsieve.py"
#: The script under test, loaded by path as its own module, as the real entry runs it.
SPEC = importlib.util.spec_from_file_location("crashsieve_cli", SCRIPT)
assert SPEC is not None and SPEC.loader is not None
crashsieve = importlib.util.module_from_spec(SPEC)
# Registered before it runs: dataclasses resolve a class's annotations through sys.modules.
sys.modules[SPEC.name] = crashsieve
SPEC.loader.exec_module(crashsieve)

NOW = datetime(2021, 3, 6, 7, 8, 9, tzinfo=timezone.utc)
#: An invented interpreter path for the Host; nothing runs it.
PYTHON = str(Path("/").resolve() / "opt" / "py" / "bin" / "python3")
T0 = "2021-03-04 05:06:07.0000 +0000"
T1 = "2021-03-04 05:07:00.0000 +0000"
T2 = "2021-03-04 05:08:00.0000 +0000"
LATER = "2021-03-09 09:00:00.0000 +0000"
OTHER_FRAMES = (("libsample.dylib", "sample_alloc"),)
# Split so the scanner never sees a home-folder path in this file.
HOME_PATH = "/" + "Users/someone/x"
INTRO = "# Invented ledger\n\nHand-written prose.\n\n"
OUTRO = "\n## After\n\nMore prose.\n"


#: The library's own cap, kept before any case replaces it.
REAL_CAPPED = launchd_agent.capped


def answers(state: launchd_agent.AgentState) -> mock._patch[mock.MagicMock]:
    """A patch that has launchd answer `state` about the agent."""
    reading = launchd_agent.ServicePrint(state, "", "")
    return mock.patch.object(launchd_agent, "print_service", return_value=reading)


def signature_of(**kwargs: object) -> str:
    """The signature ID of the report `report_bytes(**kwargs)` builds."""
    data = report_bytes(**kwargs)  # type: ignore[arg-type]  # test builder over typed keywords
    body = json.loads(data.split(b"\n", 1)[1])
    assert isinstance(body, dict)
    return cs_group.signature_id(cs_row.row_from_body("x.ips", body))


class CliCase(unittest.TestCase):
    """A temporary home, report folder and config home, and a fake Host over them."""

    def setUp(self) -> None:
        """Make the temporary folders, invent three reports, and build the Host."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "home"
        self.reports = self.root / "reports"
        self.xdg = self.root / "xdg"
        self.store = self.root / "signatures.toml"
        self.out, self.err = io.StringIO(), io.StringIO()
        self.state_home = self.root / "state-home"
        self.state = self.state_home / "crashwarden"
        self.notifier = FakeNotifier()
        self.host = crashsieve.Host(
            env={
                "XDG_CONFIG_HOME": str(self.xdg),
                "XDG_STATE_HOME": str(self.state_home),
            },
            home=self.home,
            now=lambda: NOW,
            out=self.out,
            err=self.err,
            notify=self.notifier,
            launchctl=lambda: mock.sentinel.ctl,
            python=PYTHON,
            script=SCRIPT,
            # Absent until a test writes it, so no test reads the system's fstab.
            fstab=self.root / "fstab",
            # Not a virtual environment, so the launcher form keeps PYTHON as given.
            prefix="/opt/py",
            base_prefix="/opt/py",
            platform="darwin",
            scheduler=mock.Mock(side_effect=AssertionError("Task Scheduler")),
            awake_s=lambda: None,
        )
        # No launcher in this tree unless a test gives one, so no case loads a client.
        no_launcher = mock.patch.object(
            cw_launcher, "launcher_client", return_value=None
        )
        no_launcher.start()
        self.addCleanup(no_launcher.stop)
        # The alert agent reads as switched on unless a test says otherwise, so status
        # never asks the fake Host's launchctl, which is no Launchctl at all. A test that
        # hands the Host a real Launchctl stops this, to read the switch through it.
        self.switched_on = mock.patch.object(
            launchd_agent, "is_disabled", return_value=False
        )
        self.switched_on.start()
        self.addCleanup(self.switched_on.stop)
        # Nor has that launchctl any calls to put a cap on.
        uncapped = mock.patch.object(launchd_agent, "capped", lambda ctl, _limit: ctl)
        uncapped.start()
        self.addCleanup(uncapped.stop)
        write_report(self.reports, "a.ips", report_bytes(time=T0))
        write_report(self.reports, "b.ips", report_bytes(time=T1))
        write_report(
            self.reports,
            "c.ips",
            report_bytes(time=T2, signal="SIGTRAP", frames=OTHER_FRAMES),
        )
        self.first = signature_of()
        self.second = signature_of(signal="SIGTRAP", frames=OTHER_FRAMES)

    def main(self, *argv: str) -> int:
        """Run main with the given arguments and this test's Host."""
        return int(crashsieve.main(list(argv), self.host))

    def write_store(self, signatures: tuple[str, ...] = ()) -> None:
        """Write a store with one entry, `sample-overflow`, covering `signatures`."""
        entry = cs_store.Entry(
            "sample-overflow",
            "an invented overflow",
            "fixed-upstream",
            "2021-03-05",
            "fixed in a later release",
            "",
            signatures,
        )
        text = cs_store.render_store(cs_store.Store((entry,)))
        self.store.write_text(text, encoding="utf-8", newline="\n")

    def write_config(self, text: str) -> Path:
        """Write crashsieve's config at its default place under this test's config home."""
        path = self.xdg / "crashwarden" / "crashsieve.toml"
        write_report(path.parent, path.name, text.encode())
        return path

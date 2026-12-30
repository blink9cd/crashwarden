"""The fixture crashsieve's Windows suites share: a CliCase on Windows, with a scripted schtasks.

The platform is a Host field and `pythonw.exe` an invented path, so the suites run on any
system, and none registers a real task or reads one.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path
from unittest import mock

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_agent  # noqa: E402 - needs the library path installed above
import cs_alert_record  # noqa: E402 - as above
import schtasks_agent  # noqa: E402 - as above
from _cs_cli_harness import NOW, CliCase  # noqa: E402 - as above
from _cs_schtasks_fixture import ScriptedSchtasks  # noqa: E402 - as above
from cs_alert_record import AlertRecord  # noqa: E402 - as above

PYTHONW = "C:\\Py\\pythonw.exe"


class WindowsCase(CliCase):
    """A CliCase on Windows: crashkeep configured, and a scripted schtasks."""

    def setUp(self) -> None:
        """Make the Host a Windows one whose Task Scheduler holds no task."""
        super().setUp()
        self.tasks = ScriptedSchtasks(self.home)
        self.host = dataclasses.replace(
            self.host,
            platform="win32",
            scheduler=lambda limit_s=None: self.tasks.scheduler(limit_s),
            launchctl=mock.Mock(side_effect=AssertionError("launchd on Windows")),
            script=self.root / "crashsieve" / "crashsieve.py",
        )
        beside = mock.patch.object(
            schtasks_agent, "pythonw_beside", return_value=PYTHONW
        )
        beside.start()
        self.addCleanup(beside.stop)

    def use(self, **tasks: str) -> None:
        """Hold `tasks`, a Status by name, in Task Scheduler."""
        self.tasks = ScriptedSchtasks(self.home, **tasks)

    def configure_crashkeep(self, config_home: Path | None = None) -> None:
        """Write crashkeep's config, the invented reports its archive."""
        path = (config_home or self.xdg) / "crashkeep" / "config.toml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            f'archive = "{self.reports.as_posix()}"\n', encoding="utf-8", newline="\n"
        )

    def install(self, *extra: str) -> int:
        """Run install on the invented store."""
        return self.main("--mode", "install", "--store", str(self.store), *extra)

    def installed_xml(self) -> str:
        """The task file install registered the task from."""
        folder = self.home / "AppData" / "Local" / "LocalAgents"
        return (folder / f"{cs_agent.LABEL}.xml").read_text("utf-16")

    def printed(self) -> str:
        """What the last call printed on stdout, forgotten afterward."""
        text = self.out.getvalue()
        self.out.seek(0)
        self.out.truncate()
        return text

    def write_record(self, problem: str = "") -> None:
        """Write the alert record of a run that finished now with `problem`."""
        cs_alert_record.write_alert_record(
            self.state,
            AlertRecord(finished=NOW.isoformat(timespec="seconds"), problem=problem),
        )

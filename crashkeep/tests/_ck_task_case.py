"""The fixture the hourly task's suites share: crashkeep on Windows with a fake scheduler.

The profile, the Windows folder, and the registry are invented and under the test's own
temporary folder, and `FakeTasks` stands in for Task Scheduler, so no test creates, changes,
or starts a real task. The platform is handed in, so the suites run on any host.
"""

from __future__ import annotations

import dataclasses
from datetime import timedelta
from pathlib import Path
from unittest import mock

import ck_agent  # noqa: F401 - puts the shared libraries on sys.path, so it comes first
import ck_windows
import schtasks_agent
from _ck_cli_case import NOW, CliCase
from _ck_fixtures import plenty_free, write_file
from _ck_winsetup_case import parent_key
from agent_scheduler import JobReading, JobSpec, JobState, SchedulerError
from ck_windows import DumpKey

PYTHONW = r"C:\Py\pythonw.exe"
CRASHKEEP = "local.crashkeep"
ALERT = "local.crashsieve.alert"
DUMP = b"MDMP an invented dump"


class FakeTasks:
    """Task Scheduler as a state by task name, and a record of what was asked."""

    label = "Task Scheduler task"

    def __init__(self) -> None:
        """Hold no task."""
        self.states: dict[str, JobState] = {}
        self.specs: list[JobSpec] = []
        self.started: list[str] = []
        #: The bound each handle was asked for with.
        self.limits: list[float | None] = []
        #: Raised by every change; None lets each one succeed.
        self.error: Exception | None = None
        #: Why an unknown state is unknown.
        self.why = "exit 1: ERROR: Access is denied."

    def __call__(self, limit_s: float | None = None) -> FakeTasks:
        """The Host's `scheduler`: this same fake, its bound noted."""
        self.limits.append(limit_s)
        return self

    def _change(self) -> None:
        """Refuse when the test says so."""
        if self.error is not None:
            raise self.error

    def install(self, spec: JobSpec) -> None:
        """Hold the task."""
        self._change()
        self.specs.append(spec)
        self.states[spec.name] = JobState.INSTALLED

    def uninstall(self, name: str) -> None:
        """Forget the task."""
        self._change()
        self.states.pop(name, None)

    def read(self, name: str) -> JobReading:
        """The task's state, absent when there is none."""
        state = self.states.get(name, JobState.ABSENT)
        return JobReading(state, None, self.why if state is JobState.UNKNOWN else "")

    def set_enabled(self, name: str, enabled: bool) -> None:
        """Switch the task."""
        self._change()
        self.states[name] = JobState.INSTALLED if enabled else JobState.DISABLED

    def start(self, name: str) -> None:
        """Note the start, then answer as the test says."""
        self.started.append(name)
        self._change()


class TaskCase(CliCase):
    """A Windows host set up as the setup script leaves it, with no config and no task."""

    def setUp(self) -> None:
        """The fake profile and Windows folder, a good registry, and the fake scheduler."""
        super().setUp()
        plenty_free(self)
        self.local = self.home / "AppData" / "Local"
        self.dumps = self.local / "CrashDumps"
        self.archive = self.local / "crashwarden" / "archive"
        self.windows = self.root / "Windows"
        self.folders = ck_windows.WindowsFolders(
            self.local, self.home / "AppData" / "Roaming", self.windows
        )
        self.services = ck_windows.service_folders(self.folders)
        self.kernels = ck_windows.kernel_folders(self.windows)
        for folder in (self.local, self.folders.roaming, *self.services, *self.kernels):
            folder.mkdir(parents=True)
        self.tasks = FakeTasks()
        self.awake: int | None = 1000
        self.host = dataclasses.replace(
            self.host,
            platform="win32",
            env={
                "LOCALAPPDATA": str(self.local),
                "APPDATA": str(self.folders.roaming),
                "SystemRoot": str(self.windows),
                "USERPROFILE": str(self.home),
            },
            launchctl=mock.Mock(side_effect=AssertionError("launchd on Windows")),
            scheduler=self.tasks,
            awake_s=lambda: self.awake,
        )
        self.set_keys(parent_key())
        self.enterContext(
            mock.patch.object(schtasks_agent, "pythonw_beside", return_value=PYTHONW)
        )

    def set_keys(self, *keys: DumpKey) -> None:
        """Make `keys` what the registry answers from now on."""
        self.host = dataclasses.replace(self.host, dump_keys=lambda: keys)

    def set_config(self, text: str = "") -> None:
        """Write a config holding only `text`."""
        write_file(self.config.parent, self.config.name, text.encode())

    def plant(self, name: str = "a.dmp", folder: Path | None = None) -> Path:
        """A settled dump, in the account's own dump folder unless told."""
        settled = (NOW - timedelta(hours=1)).timestamp()
        return write_file(folder or self.dumps, name, DUMP, mtime=settled)

    def printed(self) -> str:
        """What was printed on stdout since the last call."""
        text = self.out.getvalue()
        self.out.seek(0)
        self.out.truncate()
        return text


def not_confirmed() -> SchedulerError:
    """What `Scheduler.start` raises when a short run ends before it is seen running."""
    return SchedulerError("never read as running in 60 attempts over 30 s")

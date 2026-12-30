"""A scripted schtasks.exe for crashsieve's Windows tests: Task Scheduler as a few flags.

The real `agent_scheduler` and `schtasks_agent` code runs against it, so a test proves the
whole sequence (register, switch, read back) and the task file it leaves, all under a
temporary home. It never runs a program, and time moves only when the library sleeps.
"""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from datetime import date
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import agent_scheduler  # noqa: E402 - needs the library path installed above
import cs_agent  # noqa: E402 - as above
import cw_windows  # noqa: E402 - as above

#: schtasks' own words for a task it does not hold.
_ABSENT = "ERROR: The system cannot find the file specified.\n"


class ScriptedSchtasks:
    """Which tasks are registered, and their Status, changed by the verbs."""

    def __init__(self, home: Path, **tasks: str) -> None:
        """Start with `tasks`, a Status by name (`alert`, `crashkeep`), under `home`."""
        names = {"alert": cs_agent.LABEL, "crashkeep": "local.crashkeep"}
        self.home = home
        self.status = {
            agent_scheduler.task_path(names[key]): status
            for key, status in tasks.items()
        }
        self.fail: tuple[str, ...] = ()
        #: An answer every /Query gives instead of the task's own.
        self.query_error = ""
        #: Whether a started run is over before Task Scheduler is next asked.
        self.short_runs = False
        self.verbs: list[str] = []
        #: The timeout each call reached the runner with.
        self.timeouts: list[float] = []
        self.now = 0.0

    def run(
        self, argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """Answer one schtasks call by its verb; a verb in `fail` exits 1, changing nothing."""
        self.timeouts.append(timeout)
        verb, task = argv[1], argv[3]
        self.verbs.append(verb)
        if verb in self.fail:
            return subprocess.CompletedProcess(list(argv), 1, "", "ERROR: refused\n")
        if verb == "/Query":
            return self._query(argv, task)
        if verb == "/Create":
            self.status[task] = "Ready"
        elif verb == "/Delete":
            self.status.pop(task, None)
        elif verb == "/Run":
            # A run that ends at once is never seen running, as `short_runs` has it.
            self.status[task] = "Ready" if self.short_runs else "Running"
        else:
            self.status[task] = "Ready" if argv[4] == "/ENABLE" else "Disabled"
        return subprocess.CompletedProcess(list(argv), 0, "SUCCESS\n", "")

    def _query(
        self, argv: Sequence[str], task: str
    ) -> subprocess.CompletedProcess[str]:
        """The task's CSV row, or why there is none."""
        error = self.query_error or ("" if task in self.status else _ABSENT)
        if error:
            return subprocess.CompletedProcess(list(argv), 1, "", error)
        row = f'"{task}","N/A","{self.status[task]}"\n'
        return subprocess.CompletedProcess(list(argv), 0, row, "")

    def sleep(self, seconds: float) -> None:
        """Move the fake clock on by `seconds`."""
        self.now += seconds

    def scheduler(self, limit_s: float | None = None) -> agent_scheduler.Scheduler:
        """The Windows backend, over this schtasks and the temporary home."""
        return agent_scheduler.select_scheduler(
            "win32",
            home=self.home,
            environ={},
            run=cw_windows.capped_run(self.run, limit_s),
            clock=lambda: self.now,
            sleep=self.sleep,
            today=lambda: date(2021, 3, 6),
        )

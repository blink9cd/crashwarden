"""A scripted launchctl for devicepull's suites: launchd's answers, kept in memory.

It answers by verb (`print`, `print-disabled`, `disable`, `enable`, `bootout`,
`bootstrap`, `kickstart`) from three facts, loaded, disabled and running, so the real
`launchd_agent` functions run against it end to end and no test reaches the real launchd. A
verb named in `refuse` exits 1 and changes nothing, as a launchctl refusing it would. A
`state` word stands in for the one `running` gives, such as launchd's `xpcproxy`. Kept
here rather than imported from `launchd_agent`'s own tests, so the suite needs no path into
another tool's tests folder.
"""

from __future__ import annotations

import subprocess
from collections.abc import Sequence

import dp_agent  # noqa: F401 - puts the shared libraries on sys.path, so it comes first

import launchd_agent  # findable only once dp_agent is imported

#: The uid every scripted domain is in: any fixed value, since nothing asks the host.
UID = 501
#: launchctl print's exit for a service the domain does not hold.
_ABSENT = launchd_agent.PRINT_ABSENT_RC


class ScriptedLaunchctl:
    """launchd for one label: whether it is loaded, disabled and running."""

    def __init__(
        self,
        label: str,
        *,
        loaded: bool = True,
        disabled: bool = False,
        running: bool = False,
        refuse: Sequence[str] = (),
        state: str | None = None,
    ) -> None:
        self.label = label
        self.loaded = loaded
        self.disabled = disabled
        self.running = running
        self.refuse = frozenset(refuse)
        #: The state word printed whatever `running` says; empty prints no state line.
        self.state = state
        #: Every verb asked, in order.
        self.verbs: list[str] = []
        self.now = 0.0

    def run(
        self, argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """Answer one launchctl call by its verb."""
        verb = argv[1]
        self.verbs.append(verb)
        if verb in self.refuse:
            return subprocess.CompletedProcess(argv, 1, "", "refused\n")
        if verb == "print":
            code = 0 if self.loaded else _ABSENT
            return subprocess.CompletedProcess(argv, code, self._printed(), "")
        if verb == "print-disabled":
            word = "disabled" if self.disabled else "enabled"
            listing = f'disabled services = {{\n\t"{self.label}" => {word}\n}}\n'
            return subprocess.CompletedProcess(argv, 0, listing, "")
        self._switch(verb)
        return subprocess.CompletedProcess(argv, 0, "", "")

    def _printed(self) -> str:
        """The print's state line."""
        word = self.state
        if word is None:
            word = "running" if self.running else "not running"
        return f"\tstate = {word}\n" if word else "\tactive count = 0\n"

    def _switch(self, verb: str) -> None:
        """Apply a verb that changes launchd's state."""
        if verb in ("disable", "enable"):
            self.disabled = verb == "disable"
        elif verb == "kickstart":
            self.running = True
        else:
            self.loaded = verb == "bootstrap"

    def sleep(self, seconds: float) -> None:
        """Advance the scripted time, which only sleeping does."""
        self.now += seconds

    def ctl(self) -> launchd_agent.Launchctl:
        """The Launchctl the tool is handed."""
        return launchd_agent.Launchctl(
            run=self.run, uid=UID, clock=lambda: self.now, sleep=self.sleep
        )

"""A scripted launchctl for crashsieve's switch tests: launchd as two flags, answered by verb.

The real `launchd_agent` functions run against it, so a test proves the whole switch
sequence (switch, unload or load, read back) rather than one mocked call. It never reaches
the real launchctl: `Launchctl.run` is this object's `run`, and time moves only when the
library sleeps.
"""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_agent  # noqa: E402 - needs the library path installed above
import launchd_agent  # noqa: E402 - as above
from launchd_agent import Launchctl  # noqa: E402 - as above

#: Any fixed uid: the double never asks the host.
UID = 501
#: launchctl print's exit for a service the domain does not hold.
_ABSENT_RC = launchd_agent.PRINT_ABSENT_RC


class ScriptedLaunchctl:
    """launchd's loaded and disabled facts for the alert agent, changed by the verbs."""

    def __init__(
        self, *, loaded: bool = True, disabled: bool = False, fail: Sequence[str] = ()
    ) -> None:
        """Start with the agent `loaded` and `disabled` as given; each verb in `fail` fails."""
        self.loaded = loaded
        self.disabled = disabled
        self.fail = tuple(fail)
        self.verbs: list[str] = []
        self.now = 0.0

    def _listing(self) -> str:
        """The print-disabled answer naming the alert agent's switch."""
        word = "disabled" if self.disabled else "enabled"
        return f'disabled services = {{\n\t"{cs_agent.LABEL}" => {word}\n}}\n'

    def _answer(self, verb: str) -> tuple[int, str]:
        """The exit and stdout for `verb`, after applying what it changes."""
        if verb == "print-disabled":
            return 0, self._listing()
        if verb == "print":
            return (0, "state = running\n") if self.loaded else (_ABSENT_RC, "")
        changes = {
            "disable": ("disabled", True),
            "enable": ("disabled", False),
            "bootout": ("loaded", False),
            "bootstrap": ("loaded", True),
        }
        name, value = changes[verb]
        setattr(self, name, value)
        return 0, ""

    def run(
        self, argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """Answer one launchctl call by its verb; a verb in `fail` exits 1, changing nothing."""
        del timeout  # every answer is immediate
        verb = argv[1]
        self.verbs.append(verb)
        if verb in self.fail:
            return subprocess.CompletedProcess(list(argv), 1, "", "refused\n")
        code, out = self._answer(verb)
        return subprocess.CompletedProcess(list(argv), code, out, "")

    def sleep(self, seconds: float) -> None:
        """Move the fake clock on by `seconds`."""
        self.now += seconds

    def ctl(self) -> Launchctl:
        """The Launchctl the library is handed."""
        return Launchctl(
            run=self.run, uid=UID, clock=lambda: self.now, sleep=self.sleep
        )

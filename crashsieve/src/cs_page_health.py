"""Each crashwarden agent's health as one row of the sweep page's sidebar.

crashkeep and devicepull are asked through their own ``--mode status``, run as an argument
list with no shell, through crashsieve's interpreter, with empty standard input, standard
error discarded, and a timeout. A status runs only when its script, the folder holding it, and
that folder's ``src`` (when present) are owned by the current user and writable by no one
else, so a planted or tampered script is never run on every alert. Their first line is
untrusted text: the renderer caps it and shows it through its one escaping step. Anything but exit 0, 1 or 2 cannot be judged. A
sibling switched off exits 0 with the first line ``<name>: off (switched off)``, the
summary ``cw_status`` gives every off agent, so that exact line marks its row off rather
than healthy. The alert agent's own row comes from ``cs_alert_gather.agent_verdict`` in
process, the same gathering its ``--mode status`` runs, never from a subprocess of itself.

Each sibling's ``--mode status`` is required to be read-only: this module runs it on every
alert run, and the alert agent wakes on crashkeep's ``last.json``, so a status that rewrote
it would loop. Each sibling's own suite holds that requirement, in a test that runs its
status and finds every state file it can see byte-identical with the same mtime
(crashkeep's ``test_ck_status.py``, devicepull's ``test_dp_status.py``).

Importing this module needs the shared libraries on ``sys.path`` (``cs_libs.install``), for
``cs_alert_status`` and ``bounded_run``.
"""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from bounded_run import stream_bounded
from cs_alert_status import EXIT_ATTENTION, EXIT_HEALTHY, EXIT_UNJUDGED, Verdict
from cw_status import OFF_SUMMARY

#: The three verdict codes, owned by the alert agent's status, which every agent shares.
HEALTHY: Final = EXIT_HEALTHY
ATTENTION: Final = EXIT_ATTENTION
UNJUDGED: Final = EXIT_UNJUDGED
_JUDGED: Final = frozenset({HEALTHY, ATTENTION, UNJUDGED})

#: Seconds each sibling's status may take. Two siblings run per page, and the alert agent has
#: no run bound of its own, so this pair is the page's whole added wait.
STATUS_TIMEOUT: Final = 10.0
#: Bytes of standard output a status may write. A status report is a few lines, so this is
#: generous; past it the read stops and the tree is killed, so a runaway sibling cannot make
#: the page hold its output for the whole timeout.
STATUS_OUTPUT_LIMIT: Final = 64 * 1024
_KIB: Final = 1024
ALERT_NAME: Final = "crashsieve alerts"
#: crashsieve's own script, which answers for the alert agent's status and records a
#: signature; the page's commands name it, run from its folder.
SCRIPT_NAME: Final = "crashsieve.py"
#: Each sibling's name, which is also its folder beside crashsieve's and its script's stem.
_SIBLINGS: Final = ("crashkeep", "devicepull")
#: The mode bits that let a group or anyone else change a sibling's script or folder.
_WRITABLE_BY_OTHERS: Final = stat.S_IWGRP | stat.S_IWOTH
_FOLDER_LABEL: Final = "status script's folder"
#: The sibling's module folder beside its script, which it puts on ``sys.path``.
_SRC_NAME: Final = "src"
_SRC_LABEL: Final = "status script's src folder"


@dataclass(frozen=True)
class Health:
    """One agent's row: its constant name, exit-code verdict, and first status line."""

    name: str
    code: int
    #: Untrusted when it came from a subprocess; the renderer escapes it.
    line: str
    #: The script whose ``--mode status`` reports this agent, by file name; empty when
    #: there is none to suggest.
    script: str = ""
    #: Whether the user switched the agent off; its code is then 0, as its status exits.
    off: bool = False


#: Runs an argument list under a timeout: (exit code, standard output), or None when there
#: is no answer to judge (a timeout, an ``OSError``, or output past the limit).
Runner = Callable[[Sequence[str], float], "tuple[int, bytes] | None"]


def sibling_scripts(here: Path) -> tuple[tuple[str, Path], ...]:
    """Each sibling's name and script, resolved beside crashsieve's folder *here*."""
    return tuple((name, here.parent / name / f"{name}.py") for name in _SIBLINGS)


def real_run(argv: Sequence[str], timeout: float) -> tuple[int, bytes] | None:
    """Run *argv*: its exit code and standard output, or None when there is no answer.

    None means a timeout, an ``OSError``, or standard output past ``STATUS_OUTPUT_LIMIT``.
    ``bounded_run``'s ``memory_limit`` cannot cap this: it bounds the child's resident
    memory, and nothing in ``run_bounded`` bounds captured output, so the output is read
    through ``stream_bounded``, at most one byte past the limit. Leaving the stream early
    kills the whole tree, and so does the timeout, so a grandchild holding the pipes (a
    status runs ``launchctl``) cannot outlive the bound. No shell reads *argv*, standard
    input is empty, and standard error is drained with only a short tail kept, never shown.
    """
    try:
        with stream_bounded(list(argv), timeout=timeout) as stream:
            data = stream.read(STATUS_OUTPUT_LIMIT + 1)
    except (OSError, subprocess.TimeoutExpired):
        return None
    # A None returncode comes only with the TimeoutExpired above; it is checked here too
    # so the type narrows without an assertion.
    if len(data) > STATUS_OUTPUT_LIMIT or stream.returncode is None:
        return None
    return stream.returncode, data


def _uid() -> int | None:
    """The current user's id, or None on Windows, which has no POSIX owners or modes."""
    if sys.platform == "win32":
        return None
    return os.getuid()  # pragma: only-on posix


def _untrusted(script: Path) -> str | None:
    """Why *script* must not run, or None when it and its folders are plausibly ours.

    The script, its folder, and its ``src`` folder when there is one (the sibling puts it
    on ``sys.path``, so its code runs as the status does) must each be owned by the
    current user and writable by neither group nor others; the reason is a constant line,
    never the path.
    """
    uid = _uid()
    if uid is None:
        return None
    places = [(script, "status script"), (script.parent, _FOLDER_LABEL)]
    src = script.parent / _SRC_NAME
    if src.is_dir():
        places.append((src, _SRC_LABEL))
    for place, label in places:
        info = place.stat()
        if info.st_uid != uid:
            return f"{label} is not owned by you"
        if info.st_mode & _WRITABLE_BY_OTHERS:
            return f"{label} is writable by others"
    return None


def _first_line(output: bytes) -> str:
    """The first line of *output*, decoded with replacement so no byte can raise."""
    lines = output.decode("utf-8", errors="replace").splitlines()
    return lines[0] if lines else ""


def sibling_health(name: str, script: Path, *, python: str, run: Runner) -> Health:
    """*name*'s health from ``<python> <script> --mode status``.

    A script that is not a file is "not installed" and nothing runs, nor does one that is
    not plausibly ours (``_untrusted``), which cannot be judged. No answer from *run*
    (a timeout, an ``OSError``, or output past ``STATUS_OUTPUT_LIMIT``) cannot be judged,
    nor can an exit code other than 0, 1 or 2.
    """
    if not script.is_file():
        # No command to offer: checking a script that is not there cannot work.
        return Health(name, UNJUDGED, "not installed", "")
    refusal = _untrusted(script)
    if refusal is not None:
        return Health(name, UNJUDGED, refusal, script.name)
    result = run([python, str(script), "--mode", "status"], STATUS_TIMEOUT)
    if result is None:
        limit_kib = STATUS_OUTPUT_LIMIT // _KIB
        return Health(
            name,
            UNJUDGED,
            f"status did not answer within {STATUS_TIMEOUT:g} s and {limit_kib} KiB",
            script.name,
        )
    code, output = result
    if code not in _JUDGED:
        return Health(name, UNJUDGED, f"status exited {code}", script.name)
    line = _first_line(output)
    off = code == HEALTHY and line == f"{name}: {OFF_SUMMARY}"
    return Health(name, code, line, script.name, off=off)


def alert_health(verdict: Verdict) -> Health:
    """The alert agent's row, from its in-process status verdict."""
    line = verdict.lines[0] if verdict.lines else ""
    return Health(ALERT_NAME, verdict.code, line, SCRIPT_NAME, off=verdict.off)

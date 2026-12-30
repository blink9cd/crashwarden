"""Each crashwarden agent's health as one row of the sweep page's sidebar.

crashkeep and devicepull are asked through their own ``--mode status``, run as an argument
list with no shell, through crashsieve's interpreter, with empty standard input, standard
error discarded, and a timeout. On Windows devicepull is not asked, since it cannot run
there, and has no row. A status runs only when its script, the folder holding it, and that
folder's ``src`` (when present) are owned by the current user and writable by no one else, so
a planted or tampered script is never run on every alert; Windows has no such owners or modes
to check. Their first line is untrusted text: the renderer caps it and shows it through its
one escaping step. Anything but exit 0, 1, 2, or 75 cannot be judged. A sibling switched off
exits 0 with the first line ``<name>: off (switched off)``, the summary ``cw_status`` gives
every off agent, so that exact line marks its row off rather than healthy. A status that ran
out of time, or exited 75 because its own launchd reads did, is waiting: it was slow, and
nothing is known to be wrong. The alert agent's own row comes from
``cs_alert_gather.host_verdict`` in process, the same gathering its ``--mode status`` runs,
never from a subprocess of itself.

Each sibling's ``--mode status`` is required to be read-only: this module runs it on every
alert run, and on macOS the alert agent wakes on crashkeep's ``last.json``, so a status that
rewrote it would loop. Each sibling's own suite holds that requirement, in a test that runs its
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
from cs_host import WINDOWS
from cw_status import EXIT_TIMED_OUT, OFF_SUMMARY, headline

#: The verdict codes, owned by the alert agent's status, which every agent shares.
HEALTHY: Final = EXIT_HEALTHY
ATTENTION: Final = EXIT_ATTENTION
UNJUDGED: Final = EXIT_UNJUDGED
#: The code of an agent that was only slow to answer.
WAITING: Final = EXIT_TIMED_OUT
_JUDGED: Final = frozenset({HEALTHY, ATTENTION, UNJUDGED, WAITING})

#: Seconds each sibling's status may take. Two siblings run per page, and the alert agent has
#: no run bound of its own, so this pair is most of the page's added wait. It is shorter than
#: a status's own launchd bounds on purpose: a slow status ends here and reads as waiting,
#: and the page is written all the same.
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
#: Those that run on Windows.
_WINDOWS_SIBLINGS: Final = ("crashkeep",)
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
#: is no answer to judge (an ``OSError``, or output past the limit). Raises
#: ``subprocess.TimeoutExpired`` when the bound ran out.
Runner = Callable[[Sequence[str], float], "tuple[int, bytes] | None"]


def sibling_scripts(here: Path, platform: str) -> tuple[tuple[str, Path], ...]:
    """Each sibling's name and script, resolved beside crashsieve's folder *here*.

    crashkeep is always the first; the others are those that run on *platform*.
    """
    names = _WINDOWS_SIBLINGS if platform == WINDOWS else _SIBLINGS
    return tuple((name, here.parent / name / f"{name}.py") for name in names)


def real_run(argv: Sequence[str], timeout: float) -> tuple[int, bytes] | None:
    """Run *argv*: its exit code and standard output, or None when there is no answer.

    None means an ``OSError``, or standard output past ``STATUS_OUTPUT_LIMIT``.
    ``bounded_run``'s ``memory_limit`` cannot cap this: it bounds the child's resident
    memory, and nothing in ``run_bounded`` bounds captured output, so the output is read
    through ``stream_bounded``, at most one byte past the limit. Leaving the stream early
    kills the whole tree, and so does the timeout, so a grandchild holding the pipes (a
    status runs ``launchctl``) cannot outlive the bound. No shell reads *argv*, standard
    input is empty, and standard error is drained with only a short tail kept, never shown.

    :raises subprocess.TimeoutExpired: the status was still running at *timeout*.
    """
    try:
        with stream_bounded(list(argv), timeout=timeout) as stream:
            data = stream.read(STATUS_OUTPUT_LIMIT + 1)
    except OSError:
        return None
    # A None returncode comes only with a TimeoutExpired; it is checked here too
    # so the type narrows without an assertion.
    if len(data) > STATUS_OUTPUT_LIMIT or stream.returncode is None:
        return None
    return stream.returncode, data


def _uid() -> int | None:
    """The current user's id, or None on Windows, which has no POSIX owners or modes."""
    if sys.platform == "win32":
        return None
    return os.getuid()  # pragma: only-on posix


def _check_stat(info: os.stat_result, uid: int, label: str) -> str | None:
    """Why a single stat result is untrusted, or None when it is plausibly ours."""
    if info.st_uid != uid:
        return f"{label} is not owned by you"
    if info.st_mode & _WRITABLE_BY_OTHERS:
        return f"{label} is writable by others"
    return None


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
    for place, label in ((script, "status script"), (script.parent, _FOLDER_LABEL)):
        try:
            info = place.stat()
        except OSError:
            return f"{label} cannot be checked"
        refusal = _check_stat(info, uid, label)
        if refusal is not None:
            return refusal
    src = script.parent / _SRC_NAME
    try:
        src_info = src.stat()
    except FileNotFoundError:
        return None
    except OSError:
        return f"{_SRC_LABEL} cannot be checked"
    if not stat.S_ISDIR(src_info.st_mode):
        return None
    return _check_stat(src_info, uid, _SRC_LABEL)


def _first_line(output: bytes) -> str:
    """The first line of *output* but a heading, decoded so that no byte can raise."""
    return headline(output.decode("utf-8", errors="replace"))


def sibling_health(name: str, script: Path, *, python: str, run: Runner) -> Health:
    """*name*'s health from ``<python> <script> --mode status``.

    A script that is not a file is "not installed" and nothing runs, nor does one that is
    not plausibly ours (``_untrusted``), which cannot be judged. No answer from *run*
    (an ``OSError``, or output past ``STATUS_OUTPUT_LIMIT``) cannot be judged, nor can an
    exit code no status gives. One that ran out of time is waiting.
    """
    if not script.is_file():
        # No command to offer: checking a script that is not there cannot work.
        return Health(name, UNJUDGED, "not installed", "")
    refusal = _untrusted(script)
    if refusal is not None:
        return Health(name, UNJUDGED, refusal, script.name)
    try:
        result = run([python, str(script), "--mode", "status"], STATUS_TIMEOUT)
    except subprocess.TimeoutExpired:
        return Health(name, WAITING, "status did not answer in time", script.name)
    if result is None:
        limit_kib = STATUS_OUTPUT_LIMIT // _KIB
        return Health(
            name,
            UNJUDGED,
            f"status could not run, or wrote over {limit_kib} KiB",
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
    line = next(iter((*verdict.lines, *verdict.unread, *verdict.late)), "")
    return Health(ALERT_NAME, verdict.code, line, SCRIPT_NAME, off=verdict.off)

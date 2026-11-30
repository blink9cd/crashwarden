"""`status`: the menu-bar app's health as rows and reasons, as text or as JSON.

`gather_status` checks, in order: the agent's switch in launchd's override record (an
agent the user switched off is the shared `cw_status.off_report`, verdict "off", exit 0,
ahead of every other check, so a switched-off app is never "not loaded" or "not
installed"; a switch that cannot be read needs attention and the other checks still
run), the agent's plist (absent is "not installed", which cannot be judged, exit 2, and
nothing else is asked), the agent's state in launchd, the installed app and its strict
signature, and `settings.json`. Each check adds rows and,
when something is wrong, a reason: "needs attention" (exit 1) for something a person
should act on, or "cannot judge" (exit 2, which outranks it) when a check got no answer.

A loaded agent's process is read from the same `launchctl print`, through
`launchd_agent.print_fields`. A running app is healthy, and so is one not running whose
last exit was 0 or that has not exited yet: Quit exits 0 and keeps the app closed until
the next login. One whose last exit code was not 0, or that a signal ended (a crash),
needs attention. The print's text is an undocumented format, so a print these fields
cannot be read from shows "unknown" and adds no reason: the agent's loaded state, read
from launchctl's exit code, is the documented signal. The same print's launch
constraint (`launchd_agent.lwcr_key`) is shown as a row and never a reason: install
already warned about a cdhash one, and the app runs until the next rebuild.

The settings are read without following a link and at most `SETTINGS_MAX_BYTES`, then
checked as the app checks them: refused when another user owns them or the group or
others can write them, then parsed (`mb_layout.parse_settings`, which refuses a relative
path); an interpreter or script they name that is gone (after a checkout moved) needs
attention, since that agent's row would then fail. crashsieve's waiting list and page are not required
to exist: crashsieve writes them on its next sweep. Each of those files, and the folder
holding it, must also be one no other user can change, since the app runs it every
minute as the user: owned by the user or root, and not writable by the group or others
unless the folder is sticky. A file that fails needs attention; the app itself still runs
it, so this is a warning, not a guard.

The settings are read before the app is checked, because they hold the signer install
recorded (`requirement`, the bundle's designated requirement): the app's signature is
verified against it with `codesign -R`, so an app re-signed by another identity is "signer
does not match" and needs attention. Settings with no requirement (an install older than
the key), or none that can be read, leave the signer unpinned: the signature is still
checked, and the row says a reinstall pins it, without counting against the verdict.

The report is crashwarden's shared `cw_status.StatusReport`, whose `tool` is "menubar",
so `--format json` prints the same object crashkeep, crashsieve and devicepull print.

Entry point assumptions: imported by the tool's modules, with `src/`, signed_app's
``src/`` and the shared libraries on `sys.path`.
"""

from __future__ import annotations

import dataclasses
import os
import stat
import subprocess
import sys
from pathlib import Path
from typing import Final

import app_bundle
import atomic_write
import cw_status
import launchd_agent
import mb_bundle
import mb_layout
from mb_host import Host
from mb_layout import Layout, MbPaths

#: The tool's name in the status JSON object.
TOOL: Final = "menubar"
#: What the text form's verdict line starts with.
STEM: Final = "crashwarden menubar"
#: The bound on one codesign --verify of the installed app.
VERIFY_TIMEOUT_S: Final = 10.0
#: The largest settings file read (`MenubarSettings.maxBytes`).
SETTINGS_MAX_BYTES: Final = 64 * 1024
#: The mode bits that let the group or others write a file (`OwnedFile.groupOrOtherWrite`).
GROUP_OR_OTHER_WRITE: Final = stat.S_IWGRP | stat.S_IWOTH
#: Why settings another user owns are refused, in the app's words (`MenuText`).
NOT_OWNED: Final = "not owned by you"
#: Why settings the group or others can write are refused, in the app's words.
WRITABLE_BY_OTHERS: Final = "writable by group or others"
#: The app row when its signature is good but no signer was recorded to demand.
UNPINNED: Final = "signed; reinstall to pin the signer"
#: The one owner besides the user whose named files are trusted: root can change any
#: file anyway, and a system interpreter is root's.
_ROOT_UID: Final = 0
#: launchctl print's state for a running process; any other is shown as printed.
RUNNING: Final = "running"
#: The process row when the print has no state field.
PROCESS_UNKNOWN: Final = "unknown"
#: The settings keys naming a script or interpreter that must exist when named.
_REQUIRED_FILES: Final = ("python", "crashkeep", "crashsieve", "devicepull", "menubar")
#: The rows of an agent switched off, and of a switch that cannot be read.
OFF_ROW: Final = ("agent", "switched off")
SWITCH_UNREADABLE_ROW: Final = ("switch", "unreadable")
#: The verdict each exit code prints as in the text form.
_VERDICTS: Final = {
    0: "healthy",
    1: cw_status.NEEDS_ATTENTION,
    2: cw_status.CANNOT_JUDGE,
}


@dataclasses.dataclass
class _Found:
    """The rows and reasons gathered so far."""

    rows: list[cw_status.Row] = dataclasses.field(default_factory=list)
    reasons: list[cw_status.Reason] = dataclasses.field(default_factory=list)

    def row(self, label: str, value: str, problem: str | None = None) -> None:
        """Add a row, and a needs-attention reason when `problem` is given."""
        self.rows.append((label, value))
        if problem is not None:
            self.reasons.append(cw_status.Reason(cw_status.NEEDS_ATTENTION, problem))

    def cannot(self, label: str, value: str, why: str) -> None:
        """Add a row and a cannot-judge reason."""
        self.rows.append((label, value))
        self.reasons.append(cw_status.Reason(cw_status.CANNOT_JUDGE, why))

    def report(self) -> cw_status.StatusReport:
        """The report gathered."""
        return cw_status.StatusReport(TOOL, tuple(self.rows), tuple(self.reasons))


def process_judgment(fields: launchd_agent.PrintFields) -> tuple[str, str | None]:
    """The process row's value, and the problem with it or None, from a loaded print.

    A failed exit or a signal is a problem; exit 0, no exit yet, and a print with no
    state field are not.
    """
    if fields.state is None:
        return PROCESS_UNKNOWN, None
    if fields.state == RUNNING:
        return RUNNING, None
    # Any other state is shown as launchd says it ("not running", "spawn scheduled").
    if fields.last_signal is not None:
        return fields.state, f"the app was last ended by a signal: {fields.last_signal}"
    if fields.last_exit_code:
        return fields.state, f"the app last exited {fields.last_exit_code}"
    return fields.state, None


def check_agent(found: _Found, host: Host, layout: Layout) -> None:
    """The agent's, its process's and its launch constraint's rows.

    Absent or a failed app needs attention; an unexpected answer cannot judge.
    """
    reading = launchd_agent.print_service(host.launchctl, layout.launchd_label)
    state = reading.state
    if state is launchd_agent.AgentState.UNKNOWN:
        found.cannot("agent", state.value, "launchctl gave an unexpected answer")
        return
    if state is not launchd_agent.AgentState.LOADED:
        found.row("agent", state.value, f"the agent is {state.value}, not loaded")
        return
    found.row("agent", state.value)
    found.row("process", *process_judgment(launchd_agent.print_fields(reading.stdout)))
    found.row("launch constraint", launchd_agent.lwcr_key(reading.stdout).value)


@dataclasses.dataclass(frozen=True)
class _Unusable:
    """Settings that cannot be used: the settings row's value and the problem."""

    value: str
    problem: str


def signature_judgment(code: int, requirement: str | None) -> tuple[str, str | None]:
    """The app row's value, and the problem or None, from codesign's exit `code`.

    With a `requirement`, codesign's `REQUIREMENT_UNMET_EXIT` means a valid signature by
    another signer than install recorded.
    """
    if requirement is not None and code == app_bundle.REQUIREMENT_UNMET_EXIT:
        return (
            "signer does not match",
            "the app is not signed by the signer install recorded; reinstall it",
        )
    if code != 0:
        return (
            "signature fails",
            f"the app fails codesign --verify --strict (exit {code})",
        )
    return ("signed" if requirement is not None else UNPINNED), None


def check_app(
    found: _Found,
    host: Host,
    layout: Layout,
    paths: MbPaths,
    requirement: str | None,
) -> None:
    """The app's row: missing, failing its strict signature check, or another signer's.

    The signature is verified against `requirement`, the signer install recorded, when
    there is one.
    """
    bundle = paths.app_bundle
    if not mb_bundle.bundle_executable(bundle, layout).is_file():
        found.row("app", "missing", f"the app is missing: {bundle}")
        return
    try:
        done = host.run(
            mb_bundle.verify_argv(bundle, requirement),
            cwd=paths.data_dir,
            timeout=VERIFY_TIMEOUT_S,
        )
    except subprocess.TimeoutExpired:
        found.cannot(
            "app",
            "unchecked",
            f"codesign did not finish within {VERIFY_TIMEOUT_S:g} s",
        )
        return
    except OSError as error:
        found.cannot("app", "unchecked", f"codesign could not run: {error}")
        return
    # codesign's own output is not shown: it names the signing certificate.
    found.row("app", *signature_judgment(done.returncode, requirement))


def _read_settings(paths: MbPaths) -> bytes:
    """The settings file's bytes, read without following a link, at most the cap.

    Refused with `mb_layout.SettingsError`, before any parse, as the app refuses it
    (`OwnedFile.refusal`): owned by another user, or writable by the group or others,
    since the file names what the app runs. Ownership is judged first.
    """
    read = atomic_write.read_bytes_nofollow(
        paths.settings_file, max_bytes=SETTINGS_MAX_BYTES
    )
    user = _user_id()
    if user is None:
        return read.data
    if read.status.st_uid != user:
        raise mb_layout.SettingsError(NOT_OWNED)
    if read.status.st_mode & GROUP_OR_OTHER_WRITE:
        raise mb_layout.SettingsError(WRITABLE_BY_OTHERS)
    return read.data


def _user_id() -> int | None:
    """This process's user id, or None on Windows, which has no POSIX owners or modes.

    The app runs on macOS only, so there the ownership and mode checks above are skipped
    rather than refusing every file; a check mypy reads, so `os.getuid` type-checks for
    every platform the gate checks.
    """
    if sys.platform == "win32":
        return None
    return os.getuid()


def read_named(paths: MbPaths) -> mb_layout.NamedFiles | _Unusable:
    """The settings, parsed, or why they cannot be used: missing, unreadable, refused."""
    try:
        return mb_layout.parse_settings(_read_settings(paths))
    except FileNotFoundError:
        return _Unusable(
            "missing", f"no settings at {paths.settings_file}; run --mode install"
        )
    except OSError as error:
        # A link in its place, or a file over the cap, lands here.
        return _Unusable("unreadable", f"the settings cannot be read: {error}")
    except mb_layout.SettingsError as error:
        return _Unusable("refused", f"the settings are refused: {error}")


def _owner_problem(info: os.stat_result, user: int) -> str | None:
    """Why another user could change the file or folder `info` describes, or None.

    Owned by someone but the user or root, or writable by the group or others, unless it
    is a sticky folder, in which only an entry's owner can rename or replace it.
    """
    if info.st_uid not in (user, _ROOT_UID):
        return NOT_OWNED
    sticky = stat.S_ISDIR(info.st_mode) and info.st_mode & stat.S_ISVTX
    if info.st_mode & GROUP_OR_OTHER_WRITE and not sticky:
        return WRITABLE_BY_OTHERS
    return None


def changeable_by_others(path: Path, user: int) -> str | None:
    """Why another user could change what runs as `path`, or None when no one can.

    The file is judged through any link (a virtual environment's interpreter is one), and
    so is the folder holding the name, where the file could be replaced.
    """
    for target, what in ((path, "file"), (path.parent, "folder")):
        try:
            info = target.stat()
        except OSError:
            return f"its {what} cannot be checked"
        problem = _owner_problem(info, user)
        if problem is not None:
            return f"its {what} is {problem}"
    return None


def _unsafe_files(named: list[tuple[str, Path]]) -> list[str]:
    """Each named file another user could change, as `key (path: why)`.

    None on Windows, which has no POSIX owners or modes to judge.
    """
    user = _user_id()
    if user is None:
        return []
    judged = [(key, path, changeable_by_others(path, user)) for key, path in named]
    return [f"{key} ({path}: {why})" for key, path, why in judged if why is not None]


def check_settings(found: _Found, settings: mb_layout.NamedFiles | _Unusable) -> None:
    """The settings' row: unusable, naming a gone file, or naming one others can change."""
    if isinstance(settings, _Unusable):
        found.row("settings", settings.value, settings.problem)
        return
    named = [
        (key, path)
        for key in _REQUIRED_FILES
        if (path := getattr(settings, key)) is not None
    ]
    gone = [f"{key} ({path})" for key, path in named if not path.is_file()]
    if gone:
        found.row(
            "settings",
            "names a missing file",
            f"the settings name a missing file: {', '.join(gone)}; run --mode install",
        )
        return
    unsafe = _unsafe_files(named)
    if unsafe:
        found.row(
            "settings",
            "names a file others can change",
            f"the settings name a file others can change: {'; '.join(unsafe)}",
        )
        return
    found.row("settings", "ok")


def check_switch(found: _Found, host: Host, layout: Layout) -> bool:
    """Whether the agent is switched off; a switch that cannot be read needs attention.

    An unread switch is taken as on, so the checks after it still run and say what
    they find, rather than the whole report becoming "cannot judge".
    """
    try:
        return launchd_agent.is_disabled(host.launchctl, layout.launchd_label)
    except launchd_agent.LaunchdError:
        found.row(
            *SWITCH_UNREADABLE_ROW,
            problem="whether the agent is switched off cannot be read",
        )
        return False


def gather_status(host: Host, layout: Layout) -> cw_status.StatusReport:
    """Every check, each adding rows and, when wrong, a reason; off ahead of them all."""
    found = _Found()
    if check_switch(found, host, layout):
        return cw_status.off_report(TOOL, (OFF_ROW,))
    paths = layout.paths(host.home)
    if not paths.launch_agent_plist.exists():
        found.cannot("agent", "not installed", "not installed; run --mode install")
        return found.report()
    check_agent(found, host, layout)
    # Read first, for the signer the app is verified against; their row comes last.
    settings = read_named(paths)
    pinned = None if isinstance(settings, _Unusable) else settings.requirement
    check_app(found, host, layout, paths, pinned)
    check_settings(found, settings)
    return found.report()


def format_lines(report: cw_status.StatusReport) -> list[str]:
    """What `--format table` prints: the verdict, each reason, then the rows."""
    code = report.exit_code
    verdict = cw_status.OFF_SUMMARY if report.off else _VERDICTS[code]
    lines = [f"{STEM}: {verdict} (exit {code})"]
    lines += [f"- {reason.kind}: {reason.text}" for reason in report.reasons]
    lines += ["", "| Item | State |", "| --- | --- |"]
    lines += [f"| {label} | {value} |" for label, value in report.rows]
    return lines

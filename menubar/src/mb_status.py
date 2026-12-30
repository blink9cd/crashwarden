"""`status`: the menu-bar app's health as rows and reasons, as text or as JSON.

`gather_status` checks, in order: the agent's switch in launchd's override record (an
agent the user switched off is the kit's `mk_status.off_report`, verdict "off", exit 0,
ahead of every other check, so a switched-off app is never "not loaded" or "not
installed"; a switch that cannot be read needs attention and the other checks still
run, and one that was only slow to answer makes an absent agent's absence slow too), the agent's plist (absent is "not installed", which cannot be judged, exit 2, and
nothing else is asked), the agent's state in launchd, the installed app and its strict
signature, and `settings.json`. Each check adds rows and,
when something is wrong, a reason: "needs attention" (exit 1) for something a person
should act on, or "cannot judge" (exit 2, which outranks it) when a check got no answer. A check that only ran
out of time is a cannot-judge reason marked so: exit 75 when nothing else is wrong.

The switch, the agent (its state, its process and its launch constraint), and the app
are menubar_kit's checks (`mk_status.check_switch`, `check_agent` and `check_app`), so
every tray judges them alike: a running app is healthy, and so is one not running whose
last exit was 0 or that has not exited yet (Quit exits 0 and keeps the app closed until
the next login), while a failed exit or a crash needs attention. This module holds what
is the tray's own: the settings checks, and the app's named executable and the signer
it is verified against.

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

The report is the kit's `mk_status.StatusReport`, whose `tool` is "menubar", so
`--format json` prints the same object crashkeep, crashsieve and devicepull print; the
text form leads with the tray's own stem, "crashwarden menubar".

Entry point assumptions: imported by the tool's modules, with `src/`, the kit's `src/`,
signed_app's ``src/`` and the shared libraries on `sys.path`, as `menubar.py` arranges.
"""

from __future__ import annotations

import dataclasses
import os
import stat
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Final

import atomic_write
import app_location
import mb_layout
import mk_status

if TYPE_CHECKING:
    from app_host import Host
    from mk_layout import Layout, Paths

#: The tool's name in the status JSON object.
TOOL: Final = "menubar"
#: What the text form's verdict line starts with.
STEM: Final = "crashwarden menubar"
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
#: The settings keys naming a script or interpreter that must exist when named.
_REQUIRED_FILES: Final = ("python", "crashkeep", "crashsieve", "devicepull", "menubar")
#: The row of an agent switched off.
OFF_ROW: Final = ("agent", "switched off")


@dataclasses.dataclass
class _Found:
    """The rows and reasons gathered so far."""

    rows: list[mk_status.Row] = dataclasses.field(default_factory=list)
    reasons: list[mk_status.Reason] = dataclasses.field(default_factory=list)

    def row(self, label: str, value: str, problem: str | None = None) -> None:
        """Add a row, and a needs-attention reason when `problem` is given."""
        self.rows.append((label, value))
        if problem is not None:
            self.reasons.append(mk_status.Reason(mk_status.NEEDS_ATTENTION, problem))

    def cannot(self, label: str, value: str, why: str) -> None:
        """Add a row and a cannot-judge reason."""
        self.rows.append((label, value))
        self.reasons.append(mk_status.Reason(mk_status.CANNOT_JUDGE, why))

    def extend(
        self, rows: list[mk_status.Row], reasons: list[mk_status.Reason]
    ) -> None:
        """Add the rows and reasons one of the kit's checks returned."""
        self.rows.extend(rows)
        self.reasons.extend(reasons)

    def report(self) -> mk_status.StatusReport:
        """The report gathered."""
        return mk_status.StatusReport(TOOL, tuple(self.rows), tuple(self.reasons))


@dataclasses.dataclass(frozen=True)
class _Unusable:
    """Settings that cannot be used: the settings row's value and the problem."""

    value: str
    problem: str


def read_owned_settings(settings_file: Path) -> bytes:
    """Read `settings_file` without following links, enforcing owner and mode on POSIX.

    Refused with `mb_layout.SettingsError`, before any parse, as the app refuses it
    (`OwnedFile.refusal`): owned by another user, or writable by the group or others,
    since the file names what the app runs. Ownership is judged first.
    """
    read = atomic_write.read_bytes_nofollow(settings_file, max_bytes=SETTINGS_MAX_BYTES)
    user = _user_id()
    if user is not None:  # pragma: only-on posix
        if read.status.st_uid != user:
            raise mb_layout.SettingsError(NOT_OWNED)
        if read.status.st_mode & GROUP_OR_OTHER_WRITE:
            raise mb_layout.SettingsError(WRITABLE_BY_OTHERS)
    return read.data


def _read_settings(paths: Paths) -> bytes:
    """The settings file's bytes for `paths`, via `read_owned_settings`."""
    return read_owned_settings(paths.settings_file)


def _user_id() -> int | None:
    """This process's user id, or None on Windows, which has no POSIX owners or modes.

    The app runs on macOS only, so there the ownership and mode checks above are skipped
    rather than refusing every file; a check mypy reads, so `os.getuid` type-checks for
    every platform the gate checks.
    """
    if sys.platform == "win32":
        return None
    return os.getuid()  # pragma: only-on posix


def read_named(paths: Paths) -> mb_layout.NamedFiles | _Unusable:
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


def _owner_problem(
    info: os.stat_result, user: int
) -> str | None:  # pragma: only-on posix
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


def changeable_by_others(path: Path, user: int) -> str | None:  # pragma: only-on posix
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
    if user is not None:  # pragma: only-on posix
        judged = [(key, path, changeable_by_others(path, user)) for key, path in named]
        return [
            f"{key} ({path}: {why})" for key, path, why in judged if why is not None
        ]
    return []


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


def gather_status(host: Host, layout: Layout) -> mk_status.StatusReport:
    """Every check, each adding rows and, when wrong, a reason; off ahead of them all."""
    off, rows, reasons = mk_status.check_switch(host, layout.launchd_label)
    if off:
        return mk_status.off_report(TOOL, (OFF_ROW,))
    found = _Found(rows, reasons)
    paths = layout.paths(host.home)
    if not paths.launch_agent_plist.exists():
        found.cannot("agent", "not installed", "not installed; run --mode install")
        return found.report()
    found.extend(*mk_status.check_agent(host, layout.launchd_label, switch=reasons))
    # Read first, for the signer the app is verified against; their row comes last.
    settings = read_named(paths)
    pinned = None if isinstance(settings, _Unusable) else settings.requirement
    legacy = (
        (
            paths.legacy_bundle,
            layout.bundle_id,
            app_location.agent_plists(paths.launch_agents_dir),
        )
        if paths.legacy_bundle != paths.app_bundle
        else None
    )
    found.extend(
        *mk_status.check_app(
            host,
            paths.app_bundle,
            executable=layout.executable,
            requirement=pinned,
            unpinned=UNPINNED,
            legacy=legacy,
        )
    )
    check_settings(found, settings)
    return found.report()


def format_lines(report: mk_status.StatusReport) -> list[str]:
    """What `--format table` prints, led by the tray's ``crashwarden menubar:`` stem."""
    return mk_status.format_lines(report, stem=STEM)

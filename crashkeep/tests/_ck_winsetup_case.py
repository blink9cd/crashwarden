"""What the setup script's suites share: invented settings, and both scripts rendered.

Every value is invented, and the Windows folder is only text: no suite looks at a real one,
and no suite ever runs a script.
"""

from __future__ import annotations

from pathlib import Path

import ck_winsetup
from ck_windows import DumpKey, WindowsFolders
from ck_winsetup import Before

SID = "S-1-5-21-1111111111-2222222222-3333333333-1001"
FOLDERS = WindowsFolders(
    Path(r"C:\invented\Local"), Path(r"C:\invented\Roaming"), Path(r"C:\Windows")
)
#: A PC whose LocalDumps key was on with Windows' defaults, and one vendor's key below it.
BEFORE = Before(True, None, 10, ("vendor.exe",))
ADMINISTRATORS = "S-1-5-32-544"
SYSTEM_AND_ADMINISTRATORS = ("S-1-5-18", ADMINISTRATORS)
#: Each service folder, and who must be able to write in it.
SERVICES = {
    r"C:\Windows\System32\config\systemprofile\AppData\Local\CrashDumps": (
        SYSTEM_AND_ADMINISTRATORS
    ),
    r"C:\Windows\SysWOW64\config\systemprofile\AppData\Local\CrashDumps": (
        SYSTEM_AND_ADMINISTRATORS
    ),
    r"C:\Windows\ServiceProfiles\LocalService\AppData\Local\CrashDumps": (
        *SYSTEM_AND_ADMINISTRATORS,
        "S-1-5-19",
    ),
    r"C:\Windows\ServiceProfiles\NetworkService\AppData\Local\CrashDumps": (
        *SYSTEM_AND_ADMINISTRATORS,
        "S-1-5-20",
    ),
}


def parent_key(kind: int | None = 1, count: int | None = 100) -> DumpKey:
    """The LocalDumps key itself, as the setup script leaves it unless told otherwise."""
    return DumpKey(None, None, count, kind)


def unread_key(program: str | None) -> DumpKey:
    """A key that is there and could not be read, so its values are unknown."""
    line = f"the LocalDumps key for {program} cannot be read: invented"
    return DumpKey(program, None, None, None, problem=line)


def lab_key(program: str) -> DumpKey:
    """A lab program's key, as the setup script leaves it."""
    return DumpKey(program, ck_winsetup.LAB_FOLDER, 10, 2)


def scripts(
    before: Before = BEFORE,
    *,
    sid: str = SID,
    lab_programs: tuple[str, ...] = ("lab_one.exe", "lab_two.exe"),
    folders: WindowsFolders = FOLDERS,
    dropped: tuple[str, ...] = ("lab_old.exe",),
) -> tuple[str, str]:
    """The setup script and its undo, for these settings."""
    apply, undo = (
        render(
            before, sid=sid, lab_programs=lab_programs, folders=folders, dropped=dropped
        )
        for render in (ck_winsetup.render_apply, ck_winsetup.render_undo)
    )
    return apply, undo

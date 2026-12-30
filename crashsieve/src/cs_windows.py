"""What a Windows minidump's fields mean: exception names, the access, and coarse crashes.

Every function here is for a dump whose system-info stream says Windows (`is_windows`); a
macOS dump keeps `cs_minidump`'s own reading, so its recorded signature never moves.

Windows reports many failures by calling a system library that raises the exception, so the
crash's location names the library, not the program at fault. A fail-fast is no better placed
in a program's own module, whose stack-cookie and abort routines raise every one at one fixed
offset. Merging two bugs is the dangerous direction: a new one would arrive under an old one's
verdict, unannounced. For such a *coarse* crash the signature also takes the few facts
`discriminator` gives.

They do not separate everything. When a program only hosts other people's code, as Windows'
shared service host does, an update to the hosted library alone keeps the signature.
"""

from __future__ import annotations

import re
from typing import Final

from cs_access import EXEC, READ, UNKNOWN, WRITE
from cs_minidump import SIMULATED, WINDOWS_PLATFORM, Minidump, Module
from cs_minidump import UNKNOWN as NO_NAME

_ACCESS_VIOLATION: Final = 0xC000_0005
_IN_PAGE_ERROR: Final = 0xC000_0006
_FAIL_FAST: Final = 0xC000_0409
_FAIL_FAST_EXCEPTION: Final = 0xC000_0602
_CLR_EXCEPTION: Final = 0xE043_4352
#: Crashpad's two codes on Windows: a crash it was asked to trigger, and a dump taken with no
#: crash at all, which macOS's Crashpad marks with `cs_minidump.SIMULATED_CODE`.
_CRASHPAD_TRIGGERED: Final = 0x0CCA_11ED
_CRASHPAD_SIMULATED: Final = 0x0517_A7ED
#: Exception codes by name, from the SDK's ntstatus.h, the two runtimes, and Crashpad.
EXCEPTION_NAMES: Final = {
    _ACCESS_VIOLATION: "ACCESS_VIOLATION",
    _IN_PAGE_ERROR: "IN_PAGE_ERROR",
    0xC000_001D: "ILLEGAL_INSTRUCTION",
    0xC000_0094: "INTEGER_DIVIDE_BY_ZERO",
    0xC000_00FD: "STACK_OVERFLOW",
    0xC000_0374: "HEAP_CORRUPTION",
    _FAIL_FAST: "FAIL_FAST",
    _FAIL_FAST_EXCEPTION: "FAIL_FAST_EXCEPTION",
    0x8000_0003: "BREAKPOINT",
    _CLR_EXCEPTION: "CLR_EXCEPTION",
    0xE06D_7363: "CPP_EXCEPTION",
    _CRASHPAD_TRIGGERED: "CRASHPAD_TRIGGERED",
    _CRASHPAD_SIMULATED: SIMULATED,
}
#: The codes whose first parameter is the access that faulted, and what it says.
_ACCESS_CODES: Final = frozenset({_ACCESS_VIOLATION, _IN_PAGE_ERROR})
_ACCESSES: Final = {0: READ, 1: WRITE, 8: EXEC}
#: The codes that are coarse in any module.
_FAIL_FAST_CODES: Final = frozenset({_FAIL_FAST, _FAIL_FAST_EXCEPTION})
#: The codes whose first parameter tells one failure from another: the fail-fast reason,
#: and the .NET error.
_REASON_CODES: Final = frozenset({_FAIL_FAST, _CLR_EXCEPTION})
#: The libraries many bugs crash inside, case-folded: the ones a failure is raised through,
#: and the shared C, C++, and .NET runtimes.
_SHARED: Final = frozenset(
    {
        "ntdll.dll",
        "kernelbase.dll",
        "kernel32.dll",
        "combase.dll",
        "ucrtbase.dll",
        "ucrtbased.dll",
        "msvcrt.dll",
        "clr.dll",
        "coreclr.dll",
    }
)
#: The runtimes whose file names carry a version, as `vcruntime140.dll` does.
_SHARED_PREFIXES: Final = ("vcruntime", "msvcp")
_SEPARATORS: Final = re.compile(r"[\\/]")


def is_windows(dump: Minidump) -> bool:
    """Whether the dump's system-info stream says it was written on Windows."""
    return dump.platform == WINDOWS_PLATFORM


def exception_name(code: int) -> str:
    """The Windows exception's name, `simulated` for no crash, or the code in hex."""
    return EXCEPTION_NAMES.get(code, f"0x{code:x}")


def basename(path: str) -> str:
    """The file name in a module path, which may use either separator; "?" when none."""
    return _SEPARATORS.split(path)[-1] or NO_NAME


class _UpperCase(dict[int, str]):
    """A `str.translate` table that works each character's upper case out once."""

    def __missing__(self, code: int) -> str:
        """The character in upper case when it and that name each other, else itself."""
        character = chr(code)
        upper = character.upper()
        folded = upper if upper.lower() == character.lower() else character
        self[code] = folded
        return folded


_UPPER_CASE: Final = _UpperCase()


def fold_name(name: str) -> str:
    """`name` with its case ignored, as Windows does in comparing file names.

    `str.casefold` also spells some letters out, so two names Windows keeps apart (a sharp s
    and `ss`) would sign alike; merging two programs is the dangerous direction. For ASCII
    this is Windows' own answer; for a few rare letters elsewhere it is not.
    """
    # A dump picks its names, thousands of characters long, and every session start folds
    # them all, so neither way may cost a Python call a character.
    return name.upper() if name.isascii() else name.translate(_UPPER_CASE)


def access(dump: Minidump) -> str:
    """The access that faulted (`cs_access`), which only two exceptions' records state."""
    if dump.code not in _ACCESS_CODES or not dump.parameters:
        return UNKNOWN
    return _ACCESSES.get(dump.parameters[0], UNKNOWN)


def is_coarse(frame: str) -> bool:
    """Whether many bugs can share `frame` (`module:+0xoffset`), whatever the exception.

    So it is when it is unknown, or its module has no name or is a shared library.
    """
    module = frame.rpartition(":+")[0].casefold()
    return (
        NO_NAME in (frame, module)
        or module in _SHARED
        or module.startswith(_SHARED_PREFIXES)
    )


def _build(module: Module) -> str:
    """The build stamp and size that tell one build of a module from another."""
    return f"{module.stamp:x}-{module.size:x}"


def _folder_and_name(path: str) -> tuple[str, str]:
    """A module path's folder and file name, case-folded, since Windows ignores case."""
    folder, _, name = path.replace("/", "\\").casefold().rpartition("\\")
    return folder, name


def _own_library(modules: tuple[Module, ...]) -> Module | None:
    """The loaded `<main module's stem>.dll` beside the main module, or None.

    A .NET app's own code is there, and its `.exe` is a launcher that can stay the same from
    build to build. A library of that name in another folder is somebody else's, and a main
    module whose path names no folder has nothing beside it that the dump can show.
    """
    folder, name = _folder_and_name(modules[0].name)
    if not folder:
        return None
    stem = name.rpartition(".")[0] or name
    wanted = (folder, stem + ".dll")
    return next((m for m in modules[1:] if _folder_and_name(m.name) == wanted), None)


def discriminator(dump: Minidump, frame: str) -> tuple[str, ...]:
    """What the signature of a coarse crash at `frame` also takes; nothing for any other.

    A crash is coarse when it is a fail-fast, in whatever module, or its frame is
    (`is_coarse`). It takes the first parameter where its meaning is fixed, then the build of
    the main module, then that of the program's own library (`_own_library`), so a new build
    of either is a new signature. Each is empty when the dump lacks it, but the three are
    always there, which is what marks the row coarse.
    """
    if dump.code not in _FAIL_FAST_CODES and not is_coarse(frame):
        return ()
    has_reason = dump.code in _REASON_CODES and dump.parameters
    reason = f"0x{dump.parameters[0]:x}" if has_reason else ""
    if not dump.modules:
        return reason, "", ""
    library = _own_library(dump.modules)
    return reason, _build(dump.modules[0]), _build(library) if library else ""

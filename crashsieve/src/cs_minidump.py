"""Read the few fields of a minidump (.dmp) that crashsieve signs a crash by.

A minidump is the binary crash file an app's own reporter writes (Crashpad, Breakpad), and
the one Windows writes for any program. This reads the header, the stream directory, the
system-info, exception, module-list and misc-info streams, and the crashing thread's
program counter. It walks no stack and reads no memory. What a Windows dump's fields mean
is in `cs_windows`; the names here are macOS's.

The file is untrusted input written by another program, sometimes half-written (some
reporters leave header-only dumps on disk), so every offset is checked against the file's length
before it is read, and every count is capped before it is looped over.

Layouts: Breakpad's minidump_format.h, minidump_cpu_arm64.h and minidump_cpu_amd64.h.
"""

from __future__ import annotations

import struct
from collections.abc import Callable
from dataclasses import dataclass
from typing import Final, NamedTuple

MAGIC: Final = b"MDMP"
#: Only the low 16 bits of the header's version field are the format version.
VERSION: Final = 0xA793
_VERSION_MASK: Final = 0xFFFF
_HEADER: Final = struct.Struct("<4sIIIIIQ")
_ENTRY: Final = struct.Struct("<III")
_U16: Final = struct.Struct("<H")
_U32: Final = struct.Struct("<I")
_U64: Final = struct.Struct("<Q")
_PAIR: Final = struct.Struct("<II")
_MODULE_HEAD: Final = struct.Struct("<QIIII")
#: A module record's size. Records follow the list's 4-byte count, packed at 4 bytes.
MODULE_SIZE: Final = 108
_LIST_COUNT: Final = 4
#: Caps on counts read from the file, so a forged header cannot make the reader spin.
MAX_STREAMS: Final = 1024
MAX_MODULES: Final = 16384
MAX_NAME_BYTES: Final = 8192
MODULE_LIST: Final = 4
EXCEPTION: Final = 6
SYSTEM_INFO: Final = 7
MISC_INFO: Final = 15
#: The system-info stream's platform ID, and the one Windows writes (VER_PLATFORM_WIN32_NT).
_PLATFORM_AT: Final = 20
WINDOWS_PLATFORM: Final = 2
#: The misc-info stream's flags, process ID, and process create time, and the flag saying
#: each of the last two is set.
_MISC_FLAGS_AT: Final = 4
_MISC_PID_AT: Final = 8
_MISC_CREATED_AT: Final = 12
_MISC_HAS_PID: Final = 1
_MISC_HAS_TIMES: Final = 2
#: Inside the exception stream: thread id and padding, then the exception record, whose
#: code and flags come first; the thread context's location follows the 152-byte record.
_CODE_AT: Final = 8
_ADDRESS_AT: Final = 24
_PARAMETER_COUNT_AT: Final = 32
_PARAMETERS_AT: Final = 40
#: The exception record's room for parameters (EXCEPTION_MAXIMUM_PARAMETERS).
MAX_PARAMETERS: Final = 15
_CONTEXT_AT: Final = 160
#: The exception stream's own size: up to and including the thread context's location.
EXCEPTION_STREAM_BYTES: Final = 168
ARCH_AMD64: Final = 9
ARCH_ARM64: Final = 12
ARCH_ARM64_OLD: Final = 0x8003
#: Where the program counter sits in each context: rip, or iregs[32] on ARM64.
_PC_AT: Final = {ARCH_AMD64: 248, ARCH_ARM64: 264, ARCH_ARM64_OLD: 264}
SIMULATED_CODE: Final = (
    0x43507378  # Crashpad's SimulateCrash ("CPsx"): no crash happened
)
NS_EXCEPTION_CODE: Final = 0x43506E78  # Crashpad's uncaught NSException ("CPnx")
SIMULATED: Final = "simulated"
UNKNOWN: Final = "?"
#: Mach exception types, from the SDK's mach/exception_types.h.
MACH_NAMES: Final = {
    1: "EXC_BAD_ACCESS",
    2: "EXC_BAD_INSTRUCTION",
    3: "EXC_ARITHMETIC",
    4: "EXC_EMULATION",
    5: "EXC_SOFTWARE",
    6: "EXC_BREAKPOINT",
    7: "EXC_SYSCALL",
    8: "EXC_MACH_SYSCALL",
    9: "EXC_RPC_ALERT",
    10: "EXC_CRASH",
    11: "EXC_RESOURCE",
    12: "EXC_GUARD",
    13: "EXC_CORPSE_NOTIFY",
    NS_EXCEPTION_CODE: "NSException",
    SIMULATED_CODE: SIMULATED,
}


class _Stream(NamedTuple):
    """Where a stream (or the thread context) starts in the file, and its stated size."""

    at: int
    size: int


class MinidumpError(ValueError):
    """The bytes are not a minidump this reader can use; the message is the reason."""


@dataclass(frozen=True)
class Module:
    """One loaded image: where it was mapped, how large, and its path as the dump names it."""

    base: int
    size: int
    name: str
    #: The image's build stamp, 0 when the dump gives none.
    stamp: int = 0


@dataclass(frozen=True)
class Minidump:
    """The fields of one dump that crashsieve uses."""

    #: The header's time stamp, in seconds since the epoch.
    time: int
    #: The system-info stream's processor architecture; None when the stream is absent.
    arch: int | None
    code: int
    flags: int
    #: The crashing thread's program counter; None when the architecture is unknown.
    pc: int | None
    modules: tuple[Module, ...]
    #: The system-info stream's platform ID; None when the stream does not hold it.
    platform: int | None = None
    #: The exception record's own address.
    address: int = 0
    #: The exception record's parameters, at most `MAX_PARAMETERS`.
    parameters: tuple[int, ...] = ()
    #: The crashed process's ID; None when no misc-info stream gives it.
    pid: int | None = None
    #: When that process started, in seconds since the epoch; None when no stream says.
    created: int | None = None


def _read(
    layout: struct.Struct, data: bytes, offset: int, what: str
) -> tuple[int, ...]:
    """Unpack `layout` at `offset`, or refuse when it would run past the file.

    Every offset is a sum of unsigned fields, so it is never negative; only the end is checked.
    """
    if offset + layout.size > len(data):
        raise MinidumpError(f"truncated {what}")
    return layout.unpack_from(data, offset)


def _optional(data: bytes, stream: _Stream | None, offset: int) -> int | None:
    """The 32-bit field at `offset` in `stream`, or None when there is no such field.

    Absent, stated too short, or past the end of the file all read as None and never as a
    refusal: a dump that signs without the field must go on signing.
    """
    if stream is None or stream.size < offset + _U32.size:
        return None
    if stream.at + offset + _U32.size > len(data):
        return None
    (value,) = _U32.unpack_from(data, stream.at + offset)
    return value


def _directory(data: bytes) -> tuple[int, dict[int, _Stream]]:
    """The header's time stamp, and each stream type's location (the first entry wins)."""
    magic, version, count, rva, _checksum, stamp, _flags = _read(
        _HEADER, data, 0, "header"
    )
    if magic != MAGIC:
        raise MinidumpError("not a minidump")
    if version & _VERSION_MASK != VERSION:
        raise MinidumpError(
            f"unsupported minidump version 0x{version & _VERSION_MASK:x}"
        )
    if count > MAX_STREAMS:
        raise MinidumpError(f"{count} streams, over {MAX_STREAMS}")
    streams: dict[int, _Stream] = {}
    for index in range(count):
        kind, size, at = _read(
            _ENTRY, data, rva + index * _ENTRY.size, "stream directory"
        )
        streams.setdefault(kind, _Stream(at, size))
    return stamp, streams


def _name_span(data: bytes, rva: int) -> tuple[int, int]:
    """A MINIDUMP_STRING's text: where its UTF-16LE bytes start, and how many there are."""
    (length,) = _read(_U32, data, rva, "module name")
    if length > MAX_NAME_BYTES or length % 2:
        raise MinidumpError("bad module name length")
    start = rva + _U32.size
    if start + length > len(data):
        raise MinidumpError("truncated module name")
    return start, length


def _module_count(data: bytes, stream: _Stream) -> int:
    """The module list's count, refused past the cap or past what the stream has room for."""
    (count,) = _read(_U32, data, stream.at, "module list")
    if count > MAX_MODULES:
        raise MinidumpError(f"{count} modules, over {MAX_MODULES}")
    room = max(stream.size - _LIST_COUNT, 0) // MODULE_SIZE
    if count > room:
        raise MinidumpError(f"{count} modules, over the {room} the stream holds")
    return count


def _modules(data: bytes, stream: _Stream | None) -> tuple[Module, ...]:
    """Every module in the module-list stream; none when there is no such stream.

    The names' running total is capped at the file's own length. An honest dump stores each
    name once, so its names fit in the file; records sharing one name location could
    otherwise make a small file decode many times its size.
    """
    if stream is None:
        return ()
    modules = []
    total = 0
    for index in range(_module_count(data, stream)):
        record = stream.at + _LIST_COUNT + index * MODULE_SIZE
        base, size, _checksum, stamp, name_rva = _read(
            _MODULE_HEAD, data, record, "module list"
        )
        start, length = _name_span(data, name_rva)
        total += length
        if total > len(data):
            raise MinidumpError(f"module names total over the file's {len(data)} bytes")
        name = data[start : start + length].decode("utf-16-le", errors="replace")
        modules.append(Module(base, size, name, stamp))
    return tuple(modules)


def _pc(data: bytes, arch: int | None, context: _Stream) -> int | None:
    """The program counter in the thread context, if the layout is known and holds it.

    A context too short to reach the PC gives none rather than reading the bytes after it,
    which belong to another stream and would sign the crash at a wrong frame.
    """
    offset = _PC_AT.get(arch) if arch is not None else None
    if offset is None or context.size < offset + _U64.size:
        return None
    (pc,) = _read(_U64, data, context.at + offset, "thread context")
    return pc


def _parameters(
    data: bytes, exception_at: int, platform: int | None
) -> tuple[int, ...]:
    """The exception record's parameters; the caller has checked that the record fits.

    A count past the record's room is refused for a Windows dump, which signs by them. No
    other platform's signature takes them, so there it only means none are kept.
    """
    (count,) = _read(_U32, data, exception_at + _PARAMETER_COUNT_AT, "exception record")
    if count > MAX_PARAMETERS:
        if platform == WINDOWS_PLATFORM:
            raise MinidumpError(f"{count} exception parameters, over {MAX_PARAMETERS}")
        return ()
    layout = struct.Struct(f"<{count}Q")
    return _read(layout, data, exception_at + _PARAMETERS_AT, "exception record")


def _misc(data: bytes, misc: _Stream | None, flag: int, offset: int) -> int | None:
    """The misc-info field at `offset`, when the stream's flags say `flag`'s is set."""
    flags = _optional(data, misc, _MISC_FLAGS_AT)
    if flags is None or not flags & flag:
        return None
    return _optional(data, misc, offset)


# fuzz-target
def parse_minidump(data: bytes) -> Minidump:
    """The fields crashsieve uses, or MinidumpError naming why the bytes cannot give them."""
    stamp, streams = _directory(data)
    if EXCEPTION not in streams:
        raise MinidumpError("no exception stream")
    at, size = streams[EXCEPTION]
    # A stream stating fewer bytes than the record spans would have the record read from
    # the stream after it, and sign the crash by another stream's bytes.
    if size < EXCEPTION_STREAM_BYTES:
        raise MinidumpError(
            f"exception stream of {size} bytes, under {EXCEPTION_STREAM_BYTES}"
        )
    code, flags = _read(_PAIR, data, at + _CODE_AT, "exception record")
    context_size, context_at = _read(_PAIR, data, at + _CONTEXT_AT, "exception record")
    arch = None
    # A stream stating fewer bytes than the architecture field would have it read from the
    # bytes after the stream, so such a stream counts as absent.
    if SYSTEM_INFO in streams and streams[SYSTEM_INFO].size >= _U16.size:
        (arch,) = _read(_U16, data, streams[SYSTEM_INFO].at, "system info")
    platform = _optional(data, streams.get(SYSTEM_INFO), _PLATFORM_AT)
    (address,) = _read(_U64, data, at + _ADDRESS_AT, "exception record")
    parameters = _parameters(data, at, platform)
    modules = _modules(data, streams.get(MODULE_LIST))
    misc = streams.get(MISC_INFO)
    return Minidump(
        stamp,
        arch,
        code,
        flags,
        _pc(data, arch, _Stream(context_at, context_size)),
        modules,
        platform,
        address,
        parameters,
        _misc(data, misc, _MISC_HAS_PID, _MISC_PID_AT),
        _misc(data, misc, _MISC_HAS_TIMES, _MISC_CREATED_AT),
    )


def exception_name(code: int) -> str:
    """The Mach exception's name, Crashpad's two markers by name, anything else in hex."""
    return MACH_NAMES.get(code, f"0x{code:x}")


def _basename(path: str) -> str:
    """The last component of a module path as the dump wrote it."""
    return path.rsplit("/", 1)[-1] or UNKNOWN


def process_name(dump: Minidump) -> str:
    """The main executable's name: the module list's first entry, as Crashpad writes it."""
    return _basename(dump.modules[0].name) if dump.modules else UNKNOWN


def frame_at(
    dump: Minidump, address: int | None, basename: Callable[[str], str]
) -> str:
    """`module:+0xoffset` for `address`, or "?" when it is None or in no module.

    An offset, not an address: ASLR moves every image on each launch, but an offset into one
    build of an image is stable, so two crashes at one place in one build sign alike.
    """
    if address is None:
        return UNKNOWN
    for module in dump.modules:
        if module.base <= address < module.base + module.size:
            return f"{basename(module.name)}:+0x{address - module.base:x}"
    return UNKNOWN


def crash_frame(dump: Minidump) -> str:
    """The frame of a macOS dump's crashing PC (`frame_at`)."""
    return frame_at(dump, dump.pc, _basename)

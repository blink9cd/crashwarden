"""Read the few fields of a minidump (.dmp) that crashsieve signs a crash by.

A minidump is the binary crash file an app's own reporter writes (Crashpad, Breakpad). This
reads the header, the stream directory, the system-info, exception and module-list streams,
and the crashing thread's program counter. It walks no stack and reads no memory.

The file is untrusted input written by another program, sometimes half-written (some
reporters leave header-only dumps on disk), so every offset is checked against the file's length
before it is read, and every count is capped before it is looped over.

Layouts: Breakpad's minidump_format.h, minidump_cpu_arm64.h and minidump_cpu_amd64.h.
"""

from __future__ import annotations

import struct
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
#: Inside the exception stream: thread id and padding, then the exception record, whose
#: code and flags come first; the thread context's location follows the 152-byte record.
_CODE_AT: Final = 8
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
_MACH_NAMES: Final = {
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


def _read(
    layout: struct.Struct, data: bytes, offset: int, what: str
) -> tuple[int, ...]:
    """Unpack `layout` at `offset`, or refuse when it would run past the file.

    Every offset is a sum of unsigned fields, so it is never negative; only the end is checked.
    """
    if offset + layout.size > len(data):
        raise MinidumpError(f"truncated {what}")
    return layout.unpack_from(data, offset)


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
        base, size, _checksum, _stamp, name_rva = _read(
            _MODULE_HEAD, data, record, "module list"
        )
        start, length = _name_span(data, name_rva)
        total += length
        if total > len(data):
            raise MinidumpError(f"module names total over the file's {len(data)} bytes")
        name = data[start : start + length].decode("utf-16-le", errors="replace")
        modules.append(Module(base, size, name))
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
    modules = _modules(data, streams.get(MODULE_LIST))
    return Minidump(
        stamp,
        arch,
        code,
        flags,
        _pc(data, arch, _Stream(context_at, context_size)),
        modules,
    )


def exception_name(code: int) -> str:
    """The Mach exception's name, Crashpad's two markers by name, anything else in hex."""
    return _MACH_NAMES.get(code, f"0x{code:x}")


def _basename(path: str) -> str:
    """The last component of a module path as the dump wrote it."""
    return path.rsplit("/", 1)[-1] or UNKNOWN


def process_name(dump: Minidump) -> str:
    """The main executable's name: the module list's first entry, as Crashpad writes it."""
    return _basename(dump.modules[0].name) if dump.modules else UNKNOWN


def crash_frame(dump: Minidump) -> str:
    """`module:+0xoffset` for the crashing PC, or "?" when no module holds it.

    An offset, not an address: ASLR moves every image on each launch, but an offset into one
    build of an image is stable, so two crashes at one place in one build sign alike.
    """
    if dump.pc is None:
        return UNKNOWN
    for module in dump.modules:
        if module.base <= dump.pc < module.base + module.size:
            return f"{_basename(module.name)}:+0x{dump.pc - module.base:x}"
    return UNKNOWN

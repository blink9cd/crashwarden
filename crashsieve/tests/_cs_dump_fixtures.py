"""Build synthetic minidumps for tests: every value invented, the layout real.

The layout follows Breakpad's minidump_format.h: a 32-byte header, a stream directory of
12-byte entries, then the streams. Lists hold a 4-byte count and then their records, packed
at 4-byte alignment (measured on a real Crashpad dump), which is why a module record starts
4 bytes into the module list and not 8.
"""

from __future__ import annotations

import struct
from collections.abc import Sequence
from typing import Any

#: An invented main executable, its load address and size.
SAMPLE_MODULES: tuple[tuple[str, int, int], ...] = (
    ("/Applications/Sample.app/Contents/MacOS/Sample", 0x1_0000_0000, 0x10_0000),
    ("/usr/lib/libsample.dylib", 0x1_8000_0000, 0x2_0000),
)
SAMPLE_PC = 0x1_0000_4010
SAMPLE_TIME = 1_763_900_000
#: The system-info stream's platform IDs: macOS, and Windows NT.
MAC_PLATFORM = 0x8101
WINDOWS_PLATFORM = 2
#: An invented Windows program and two of the system's libraries, by load address and size.
WINDOWS_MODULES: tuple[tuple[str, int, int], ...] = (
    ("C:\\Apps\\Sample 1.0\\sample.exe", 0x1_4000_0000, 0x10_0000),
    ("C:\\Windows\\System32\\KERNELBASE.dll", 0x7FF_0000_0000, 0x20_0000),
    ("C:\\Windows\\System32\\ntdll.dll", 0x7FF_1000_0000, 0x20_0000),
)
#: Program counters inside the program, and inside the library exceptions are raised by.
WINDOWS_PC = 0x1_4000_2040
RAISED_PC = 0x7FF_0000_1234
#: The invented program's build stamp.
WINDOWS_STAMP = 0x5F00_0001
#: Where each architecture's context holds the program counter (rip, or iregs[32]).
PC_AT = {9: 248, 12: 264, 0x8003: 264}
_CONTEXT_FLAGS = {9: 0x0010_0007, 12: 0x0040_0007, 0x8003: 0x8000_0002}
_CONTEXT_SIZE = {9: 1232, 12: 912, 0x8003: 792}


def _context(arch: int, pc: int) -> bytes:
    """A thread context holding only its flags and the program counter."""
    body = bytearray(_CONTEXT_SIZE.get(arch, 512))
    if arch in PC_AT:
        flags_format = "<Q" if arch == 0x8003 else "<I"
        struct.pack_into(
            flags_format, body, 0 if arch != 9 else 48, _CONTEXT_FLAGS[arch]
        )
        struct.pack_into("<Q", body, PC_AT[arch], pc)
    return bytes(body)


def _name(name: str) -> bytes:
    """A MINIDUMP_STRING: its byte length, UTF-16LE text, and a two-byte terminator."""
    text = name.encode("utf-16-le")
    return struct.pack("<I", len(text)) + text + b"\x00\x00"


def dump_bytes(
    *,
    code: int = 1,
    flags: int = 1,
    arch: int = 12,
    pc: int = SAMPLE_PC,
    modules: Sequence[tuple[str, int, int]] = SAMPLE_MODULES,
    time: int = SAMPLE_TIME,
    omit: frozenset[int] = frozenset(),
    magic: bytes = b"MDMP",
    version: int = 0xA793,
    platform: int = MAC_PLATFORM,
    address: int | None = None,
    parameters: Sequence[int] = (),
    pid: int | None = None,
    created: int | None = None,
    stamps: Sequence[int] = (),
) -> bytes:
    """A minidump with a system-info, exception and module-list stream.

    `address` is the exception record's own, the program counter when None; `stamps` are the
    modules' build stamps, 0 for each one past its end; a `pid` adds a misc-info stream,
    which also states the process's create time when `created` is given.

    `omit` leaves stream types out of the directory, so a test can build a dump without,
    say, its exception stream (6), as some reporters' header-only dumps are.
    """
    blobs: list[tuple[int, bytes]] = []
    system_info = bytearray(56)
    struct.pack_into("<H", system_info, 0, arch)
    struct.pack_into("<I", system_info, 20, platform)
    blobs.append((7, bytes(system_info)))
    blobs.append((6, b""))  # placed below, once the context's offset is known
    blobs.append((4, b""))
    if pid is not None:
        blobs.append((15, b""))
    wanted = [kind for kind, _ in blobs if kind not in omit]
    header_size = 32 + 12 * len(wanted)
    out = bytearray(header_size)
    directory: list[tuple[int, int, int]] = []
    if 7 in wanted:
        directory.append((7, len(system_info), len(out)))
        out += system_info
    if 6 in wanted:
        context_at = len(out) + 168
        stream = bytearray(168)
        struct.pack_into("<II", stream, 8, code, flags)
        struct.pack_into("<Q", stream, 24, pc if address is None else address)
        struct.pack_into("<I", stream, 32, len(parameters))
        # The record has room for 15; a longer list still states its own count.
        for index, value in enumerate(parameters[:15]):
            struct.pack_into("<Q", stream, 40 + 8 * index, value)
        context = _context(arch, pc)
        struct.pack_into("<II", stream, 160, len(context), context_at)
        directory.append((6, len(stream), len(out)))
        out += stream + context
    if 4 in wanted:
        names_at = len(out) + 4 + 108 * len(modules)
        records = bytearray(struct.pack("<I", len(modules)))
        names = bytearray()
        for index, (name, base, size) in enumerate(modules):
            stamp = stamps[index] if index < len(stamps) else 0
            record = bytearray(108)
            struct.pack_into(
                "<QIIII", record, 0, base, size, 0, stamp, names_at + len(names)
            )
            records += record
            names += _name(name)
        directory.append((4, len(records), len(out)))
        out += records + names
    if pid is not None and 15 in wanted:
        directory.append((15, 24, len(out)))
        misc_flags = 1 if created is None else 3
        out += struct.pack("<IIIIII", 24, misc_flags, pid, created or 0, 0, 0)
    struct.pack_into(
        "<4sIIIIIQ", out, 0, magic, version, len(directory), 32, 0, time, 0
    )
    for index, (kind, size, rva) in enumerate(directory):
        struct.pack_into("<III", out, 32 + 12 * index, kind, size, rva)
    return bytes(out)


def windows_dump(**options: Any) -> bytes:
    """`dump_bytes` for an invented Windows program: an access violation of its own, reading.

    Any of `dump_bytes`'s options overrides its Windows default.
    """
    defaults: dict[str, Any] = {
        "platform": WINDOWS_PLATFORM,
        "arch": 9,
        "code": 0xC000_0005,
        "flags": 0,
        "pc": WINDOWS_PC,
        "modules": WINDOWS_MODULES,
        "parameters": (0, 0x10),
        "pid": 4242,
        "stamps": (WINDOWS_STAMP,),
    }
    return dump_bytes(**{**defaults, **options})


def header_only_dump(streams: int = 3) -> bytes:
    """A dump whose directory entries are all zero, as some reporters' on-disk dumps are."""
    return struct.pack(
        "<4sIIIIIQ", b"MDMP", 0xA793, streams, 32, 0, SAMPLE_TIME, 0
    ) + bytes(12 * streams)

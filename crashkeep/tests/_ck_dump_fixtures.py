"""Build invented full-memory minidumps for the excerpt suites: every value made up.

The layout is the one Windows writes for a full dump: a thread's stack has an address and a
size but no offset, and its bytes are in the full-memory list, whose own bytes come last.
"""

from __future__ import annotations

import importlib.util
import struct
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType

THREADS = (4100, 4104, 4108)
CRASHED = 4104
STACK_START = 0x20_0000_0000
STACK_BYTES = 0x3000
#: The stack pointer at the crash, and the later, deeper one the thread's own context holds.
CRASH_SP = STACK_START + 0x1230
LATER_SP = STACK_START + 0x230
PC = 0x1_4000_2040
STAMP = 1_763_900_000
MODULES = ("C:\\Apps\\Sample\\sample.exe", "C:\\Windows\\System32\\ntdll.dll")
UNLOADED = "sample-plugin.dll"
#: Text put where an excerpt must not take it from: other memory, the other streams, and the
#: modules' debug records.
PRIVATE = b"PRIVATE-TO-THE-PROCESS"
#: What the full-memory list holds beside the stack: a range before it, and one after.
HEAP_START = 0x10_0000_0000
_CONTEXT_BYTES = 1232


def stack_bytes(size: int = STACK_BYTES) -> bytes:
    """An invented stack in which every eight bytes differ."""
    return b"".join(struct.pack("<Q", number) for number in range(size // 8))


def context(pointer: int, pc: int = PC) -> bytes:
    """An x86-64 context holding a stack pointer and a program counter."""
    body = bytearray(_CONTEXT_BYTES)
    struct.pack_into("<Q", body, 152, pointer)
    struct.pack_into("<Q", body, 248, pc)
    return bytes(body)


def dump_string(text: str) -> bytes:
    """`text` as a dump writes a string."""
    data = text.encode("utf-16-le")
    return struct.pack("<I", len(data)) + data + bytes(2)


@dataclass
class FullDump:
    """What goes into a full dump; a test changes what it is about, then calls `build`."""

    arch: int = 9
    code: int = 0xC000_0005
    parameter_count: int = 2
    crash_context: bytes = field(default_factory=lambda: context(CRASH_SP))
    thread_context: bytes = field(default_factory=lambda: context(LATER_SP))
    threads: tuple[int, ...] = THREADS
    modules: tuple[str, ...] = MODULES
    stack: bytes = field(default_factory=stack_bytes)
    #: The address the crashed thread states for its stack.
    stack_at: int = STACK_START
    #: The size the thread states for its stack; the stack's own when None.
    stated_stack: int | None = None
    #: Whether the thread says where its stack is in the file, as in a small dump.
    stack_in_thread: bool = False
    unloaded: int = 1
    #: Streams left out of the directory, by type.
    omit: frozenset[int] = frozenset()
    #: Streams whose stated size is replaced, by type.
    sizes: Mapping[int, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Start with no bytes, and room for the header and nine directory entries."""
        self._out = bytearray(32 + 12 * 9)
        self._entries: list[tuple[int, int, int]] = []

    def _add(self, data: bytes) -> int:
        """Append `data`, aligned as every part of a dump is; its offset."""
        self._out += bytes(-len(self._out) % 4)
        self._out += data
        return len(self._out) - len(data)

    def _stream(self, kind: int, data: bytes) -> None:
        """Append `data` as a stream, unless its type is left out."""
        at = self._add(data)
        if kind not in self.omit:
            self._entries.append((kind, self.sizes.get(kind, len(data)), at))

    def _system(self) -> None:
        """The system info of an invented Windows, its service pack named."""
        data = bytearray(56)
        struct.pack_into("<H", data, 0, self.arch)
        struct.pack_into("<I", data, 20, 2)
        struct.pack_into("<I", data, 24, self._add(dump_string("Service Pack 7")))
        self._stream(7, bytes(data))

    def _exception(self) -> None:
        """An access violation in the crashed thread."""
        data = bytearray(168)
        struct.pack_into("<II", data, 0, CRASHED, 0)
        struct.pack_into("<IIQQI", data, 8, self.code, 0, 0, PC, self.parameter_count)
        struct.pack_into("<QQ", data, 40, 0, 0x10)
        at = self._add(self.crash_context)
        struct.pack_into("<II", data, 160, len(self.crash_context), at)
        self._stream(6, bytes(data))

    def _threads(self) -> None:
        """Every thread, each with a stack of its own; only the crashed one's is kept."""
        rows = b""
        stated = len(self.stack) if self.stated_stack is None else self.stated_stack
        for index, thread in enumerate(self.threads):
            start = self.stack_at if thread == CRASHED else HEAP_START + index
            at = self._add(self.stack) if self.stack_in_thread else 0
            place = self._add(self.thread_context)
            rows += struct.pack("<IIIIQ", thread, 0, 32, 0, 0x7000 + index)
            rows += struct.pack("<QII", start, stated, at)
            rows += struct.pack("<II", len(self.thread_context), place)
        self._stream(3, struct.pack("<I", len(self.threads)) + rows)

    def _modules(self) -> None:
        """Every module, each with a debug record."""
        rows = b""
        for index, name in enumerate(self.modules):
            base = 0x1_4000_0000 + index * 0x100_0000
            row = bytearray(108)
            at = self._add(dump_string(name))
            struct.pack_into("<QIIII", row, 0, base, 0x10_0000, 0, 77 + index, at)
            struct.pack_into("<II", row, 76, len(PRIVATE), self._add(PRIVATE))
            rows += row
        self._stream(4, struct.pack("<I", len(self.modules)) + rows)

    def _unloaded(self) -> None:
        """The unloaded modules, all of one name."""
        at = self._add(dump_string(UNLOADED))
        row = struct.pack("<QIIII", 0x5000_0000, 0x1000, 0, 0, at)
        head = struct.pack("<III", 12, 24, self.unloaded)
        self._stream(14, head + row * self.unloaded)

    def _memory(self) -> None:
        """The full-memory list, and the ranges' bytes after it."""
        ranges = (
            (HEAP_START, PRIVATE * 9),
            (STACK_START, self.stack),
            (STACK_START + 0x100_0000, PRIVATE),
        )
        base = len(self._out) + 3 + 16 + 16 * len(ranges)
        base -= base % 4
        rows = b"".join(struct.pack("<QQ", at, len(data)) for at, data in ranges)
        self._stream(9, struct.pack("<QQ", len(ranges), base) + rows)
        self._out += b"".join(data for _, data in ranges)

    def build(self) -> bytes:
        """The dump's bytes."""
        self._system()
        self._exception()
        misc = struct.pack("<IIIIII", 24, 3, 4242, STAMP - 9, 0, 0)
        self._stream(15, misc)
        self._threads()
        self._modules()
        self._unloaded()
        self._stream(10, PRIVATE)  # a comment
        self._stream(12, PRIVATE)  # the open handles
        self._memory()
        count = len(self._entries)
        flags = 0x826  # full memory, handles, unloaded modules, and thread info
        header = (b"MDMP", 0x61B1_A793, count, 32, 0, STAMP, flags)
        struct.pack_into("<4sIIIIIQ", self._out, 0, *header)
        for index, entry in enumerate(self._entries):
            struct.pack_into("<III", self._out, 32 + 12 * index, *entry)
        return bytes(self._out)


def crashsieve_reader() -> ModuleType:
    """Load crashsieve's own minidump parser, a module of its own that imports nothing of its suite.

    Loaded from its file, so none of crashsieve's folders joins `sys.path` here.
    """
    name = "cs_minidump"
    root = Path(__file__).resolve().parents[2]
    path = root / "crashsieve" / "src" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"crashsieve_{name}", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # where a dataclass looks its own module up
    spec.loader.exec_module(module)
    return module

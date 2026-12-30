"""Build a small minidump from one too big to keep, holding what tells its crash from others.

An excerpt holds the header, what system and process it was, the exception with the crashing
thread's context, the modules by name, that one thread, and its stack from the stack pointer
up. A short list of unloaded modules is kept too. Nothing else is: no other memory, thread,
handle, comment, or environment, whatever a dump holds of them.

The dump is untrusted input that another program wrote, and may be gigabytes. So every offset
is checked against its size before it is read, every count is capped before it is looped over,
no read is larger than a stream kept here may be, and the excerpt has a cap of its own. A field
that does not hold up ends the excerpt with `ExcerptError`, but for two that only add to it:
the stack, which a dump cut short by a full disk lacks, and the unloaded modules.

Layouts: Breakpad's minidump_format.h, and Windows' minidumpapiset.h and winnt.h.
"""

from __future__ import annotations

import os
import struct
from dataclasses import dataclass
from typing import Final, Protocol

#: The most of a stack kept.
MAX_STACK_BYTES: Final = 1024 * 1024
#: The most an excerpt may be, a little over what the caps below add up to.
MAX_EXCERPT_BYTES: Final = 8 * 1024 * 1024
#: The most the names in one excerpt may take in all.
MAX_NAMES_BYTES: Final = 4 * 1024 * 1024
MAX_NAME_BYTES: Final = 8192
#: Caps on counts read from the dump.
MAX_STREAMS: Final = 1024
MAX_MODULES: Final = 16384
MAX_THREADS: Final = 16384
#: As many as Windows itself remembers of one process.
MAX_UNLOADED: Final = 64
MAX_RANGES: Final = 256 * 1024
#: Far above any processor's registers.
MAX_CONTEXT_BYTES: Final = 64 * 1024
#: The misc-info stream's largest known form.
MAX_MISC_BYTES: Final = 1364

_MAGIC: Final = b"MDMP"
#: Only the low 16 bits of the header's version field are the format version.
_VERSION: Final = 0xA793
_VERSION_MASK: Final = 0xFFFF
_HEADER: Final = struct.Struct("<4sIIIIIQ")
_ENTRY: Final = struct.Struct("<III")
_U16: Final = struct.Struct("<H")
_U32: Final = struct.Struct("<I")
_U64: Final = struct.Struct("<Q")
#: Where something is in the file: its size, then its offset.
_LOCATION: Final = struct.Struct("<II")
#: A stretch of memory: its address, its size, and its offset.
_MEMORY: Final = struct.Struct("<QII")
#: A stretch in the full-memory list: its address and size. Their bytes follow one another.
_RANGE: Final = struct.Struct("<QQ")

THREAD_LIST: Final = 3
MODULE_LIST: Final = 4
MEMORY_LIST: Final = 5
EXCEPTION: Final = 6
SYSTEM_INFO: Final = 7
MEMORY64_LIST: Final = 9
UNLOADED_MODULE_LIST: Final = 14
MISC_INFO: Final = 15
#: How many of them an excerpt can hold: all but the full-memory list.
_MAX_KEPT_STREAMS: Final = 7
#: The header's flag for a dump with unloaded modules, the only one an excerpt can earn.
_WITH_UNLOADED: Final = 0x20

_SYSTEM_BYTES: Final = 56
#: Where the system info says its service pack's name is.
_SERVICE_PACK_AT: Final = 24
_EXCEPTION_BYTES: Final = 168
_PARAMETER_COUNT_AT: Final = 32
_MAX_PARAMETERS: Final = 15
_EXCEPTION_CONTEXT_AT: Final = 160
_THREAD_BYTES: Final = 48
_THREAD_STACK_AT: Final = 24
_THREAD_CONTEXT_AT: Final = 40
_MODULE_BYTES: Final = 108
_MODULE_NAME_AT: Final = 20
#: Where a module says its debug records are: two locations, neither kept.
_MODULE_RECORDS: Final = slice(76, 92)
_UNLOADED_BYTES: Final = 24
_UNLOADED_NAME_AT: Final = 20
#: The unloaded list's own header: its size, each entry's size, and how many there are.
_UNLOADED_HEADER: Final = struct.Struct("<III")
#: Where the stack pointer is in a context, and its layout: x86, x86-64, and ARM64.
_STACK_POINTERS: Final = {0: (196, _U32), 9: (152, _U64), 12: (256, _U64)}
#: Every part starts at a multiple of this, as an x86-64 context must.
_ALIGNMENT: Final = 16
#: How many ranges of the full-memory list are read at once.
_RANGES_AT_ONCE: Final = 4096


class ExcerptError(ValueError):
    """No excerpt can be made of this dump; the message is the reason."""


class Dump(Protocol):
    """What is needed of an open dump: a binary file that can seek."""

    def seek(self, offset: int, whence: int = 0, /) -> int:
        """Move to `offset`."""

    def read(self, size: int = -1, /) -> bytes:
        """Read at most `size` bytes."""


@dataclass(frozen=True)
class _Place:
    """A part of the dump: where it starts, and its stated size."""

    at: int
    size: int


class _Reader:
    """Reads an open dump, never past its end."""

    def __init__(self, dump: Dump) -> None:
        """Measure `dump`."""
        self._dump = dump
        self.size = dump.seek(0, os.SEEK_END)

    def read(self, at: int, size: int, what: str) -> bytes:
        """Exactly `size` bytes from `at`; every caller has capped `size`.

        :raises ExcerptError: the file ends before them.
        """
        if at + size <= self.size:
            self._dump.seek(at)
            data = self._dump.read(size)
            if len(data) == size:
                return data
        raise ExcerptError(f"truncated {what}")

    def number(self, at: int, what: str) -> int:
        """The 32-bit number at `at`."""
        return _number(self.read(at, _U32.size, what), 0)

    def name(self, at: int) -> bytes:
        """The string at `at` as the dump writes one: its length in bytes, then UTF-16."""
        length = self.number(at, "name")
        if length > MAX_NAME_BYTES or length % 2:
            raise ExcerptError("bad name length")
        return self.read(at + _U32.size, length, "name")

    def records(self, stream: _Place, size: int, most: int, what: str) -> list[bytes]:
        """The `size`-byte records of a list that starts with their count, at most `most`."""
        count = self.number(stream.at, what)
        if count > min(most, max(stream.size - _U32.size, 0) // size):
            raise ExcerptError(f"{count} is too many for the {what}")
        data = self.read(stream.at + _U32.size, count * size, what)
        return [data[at : at + size] for at in range(0, len(data), size)]


class _Writer:
    """The excerpt so far: its parts one after another, behind room for what leads there."""

    def __init__(self) -> None:
        """Leave room for the header and the stream directory."""
        self._out = bytearray(_HEADER.size + _MAX_KEPT_STREAMS * _ENTRY.size)
        self._streams: list[tuple[int, int, int]] = []

    def add(self, data: bytes | bytearray) -> int:
        """Append `data`; the offset it is at.

        :raises ExcerptError: the excerpt would be over its cap.
        """
        self._out += bytes(-len(self._out) % _ALIGNMENT)
        at = len(self._out)
        if at + len(data) > MAX_EXCERPT_BYTES:
            raise ExcerptError(f"the excerpt would be over {MAX_EXCERPT_BYTES} bytes")
        self._out += data
        return at

    def add_name(self, name: bytes) -> int:
        """Append `name` as a dump writes one, with its end mark; the offset it is at."""
        return self.add(_U32.pack(len(name)) + name + bytes(2))

    def add_stream(self, kind: int, data: bytes | bytearray) -> None:
        """Append `data` as the stream of type `kind`."""
        self._streams.append((kind, len(data), self.add(data)))

    def save(self) -> tuple[int, int]:
        """Return a rollback checkpoint `(byte_len, stream_count)`."""
        return len(self._out), len(self._streams)

    def restore(self, mark: tuple[int, int]) -> None:
        """Roll back to a checkpoint from `save`, discarding partial writes."""
        out_len, stream_count = mark
        del self._out[out_len:]
        del self._streams[stream_count:]

    def finish(self, version: int, stamp: int) -> bytes:
        """The whole excerpt, its header holding the dump's own `version` and time `stamp`."""
        unloaded = any(kind == UNLOADED_MODULE_LIST for kind, _, _ in self._streams)
        flags = _WITH_UNLOADED if unloaded else 0
        count = len(self._streams)
        _HEADER.pack_into(
            self._out, 0, _MAGIC, version, count, _HEADER.size, 0, stamp, flags
        )
        for index, entry in enumerate(self._streams):
            _ENTRY.pack_into(self._out, _HEADER.size + index * _ENTRY.size, *entry)
        return bytes(self._out)


def _number(data: bytes | bytearray, at: int) -> int:
    """The 32-bit number at `at` in `data`, which the caller knows to hold it."""
    (value,) = _U32.unpack_from(data, at)
    return int(value)


def _directory(dump: _Reader) -> tuple[int, int, dict[int, _Place]]:
    """The header's version and time, and each stream's place (a type's first entry counts)."""
    magic, version, count, at, _checksum, stamp, _flags = _HEADER.unpack(
        dump.read(0, _HEADER.size, "header")
    )
    if magic != _MAGIC or version & _VERSION_MASK != _VERSION:
        raise ExcerptError("not a minidump")
    if count > MAX_STREAMS:
        raise ExcerptError(f"{count} streams, over {MAX_STREAMS}")
    streams: dict[int, _Place] = {}
    entries = dump.read(at, count * _ENTRY.size, "stream directory")
    for kind, size, place in _ENTRY.iter_unpack(entries):
        streams.setdefault(kind, _Place(place, size))
    return version, stamp, streams


def _add_system(dump: _Reader, stream: _Place, out: _Writer) -> int:
    """Keep the system info, its service pack's name included; the processor architecture."""
    if stream.size < _SYSTEM_BYTES:
        raise ExcerptError("system info too short")
    data = bytearray(dump.read(stream.at, _SYSTEM_BYTES, "system info"))
    try:
        name = dump.name(_number(data, _SERVICE_PACK_AT))
    except ExcerptError:
        name = b""  # No program needs it, and it says nothing of the crash.
    _U32.pack_into(data, _SERVICE_PACK_AT, out.add_name(name))
    out.add_stream(SYSTEM_INFO, data)
    (arch,) = _U16.unpack_from(data)
    return int(arch)


def _add_context(dump: _Reader, record: bytearray, at: int, out: _Writer) -> bytes:
    """Keep the context whose location is at `at` in `record`, and point `record` to it."""
    size, place = _LOCATION.unpack_from(record, at)
    if size > MAX_CONTEXT_BYTES:
        raise ExcerptError("thread context too long")
    context = dump.read(place, size, "thread context") if size else b""
    _LOCATION.pack_into(record, at, size, out.add(context) if size else 0)
    return context


def _add_exception(dump: _Reader, stream: _Place, out: _Writer) -> tuple[int, bytes]:
    """Keep the exception; the crashing thread's ID, and its context at the crash."""
    if stream.size < _EXCEPTION_BYTES:
        raise ExcerptError("exception stream too short")
    data = bytearray(dump.read(stream.at, _EXCEPTION_BYTES, "exception"))
    if _number(data, _PARAMETER_COUNT_AT) > _MAX_PARAMETERS:
        raise ExcerptError("too many exception parameters")
    context = _add_context(dump, data, _EXCEPTION_CONTEXT_AT, out)
    out.add_stream(EXCEPTION, data)
    return _number(data, 0), context


def _add_misc(dump: _Reader, stream: _Place, out: _Writer) -> None:
    """Keep the misc info: the process's ID and times among it."""
    size = min(stream.size, MAX_MISC_BYTES)
    data = bytearray(dump.read(stream.at, size, "misc info"))
    if size >= _U32.size:
        # Its own first field states its size too.
        _U32.pack_into(data, 0, min(_number(data, 0), size))
    out.add_stream(MISC_INFO, data)


def _stack_pointer(arch: int | None, context: bytes) -> int | None:
    """The stack pointer in `context`; None when the layout is unknown or too short."""
    if arch not in _STACK_POINTERS:
        return None
    at, layout = _STACK_POINTERS[arch]
    if len(context) < at + layout.size:
        return None
    (pointer,) = layout.unpack_from(context, at)
    return int(pointer)


def _find_memory(dump: _Reader, stream: _Place, address: int) -> _Place | None:
    """Where the full-memory list keeps `address`: its offset, and how much follows it there."""
    head = _RANGE.size
    if stream.size < head:
        return None
    count, offset = _RANGE.unpack(dump.read(stream.at, head, "memory list"))
    left = min(count, (stream.size - head) // head, MAX_RANGES)
    at = stream.at + head
    while left:
        chunk = min(left, _RANGES_AT_ONCE) * head
        for start, size in _RANGE.iter_unpack(dump.read(at, chunk, "memory list")):
            if start <= address < start + size:
                into = address - start
                return _Place(offset + into, size - into)
            offset += size
        at += chunk
        left -= chunk // head
    return None


def _stack(
    dump: _Reader, thread: bytes, pointer: int | None, memory: _Place | None
) -> tuple[int, bytes]:
    """The crashing thread's stack from `pointer` up: its address, and what is kept of it.

    From the start of what the dump has when `pointer` is not in it, and nothing, at address
    0, when the dump does not hold it, does not say how big it is, or was cut short before it.
    """
    start, size, at = _MEMORY.unpack_from(thread, _THREAD_STACK_AT)
    if not size:
        # Where it ends is not known, and what follows it is other memory.
        return 0, b""
    if pointer is not None and start <= pointer < start + size:
        size = start + size - pointer
        at = at and at + pointer - start
        start = pointer
    place: _Place | None = _Place(at, size)
    if not at:
        # A full dump gives the thread's stack an address only; the bytes are in its list.
        place = memory and _find_memory(dump, memory, start)
    if place is None or place.at >= dump.size:
        return 0, b""
    kept = min(size, place.size, MAX_STACK_BYTES, dump.size - place.at)
    return start, dump.read(place.at, kept, "stack")


def _add_thread(
    dump: _Reader,
    streams: dict[int, _Place],
    thread_id: int,
    pointer: tuple[int | None, bytes],
    out: _Writer,
) -> None:
    """Keep the thread `thread_id` and its stack, if the dump lists it.

    `pointer` is the architecture and the context at the crash, which give the stack pointer.
    The thread's own context can be of a later moment, deeper in the code that wrote the dump.
    """
    if THREAD_LIST not in streams:
        return
    stream = streams[THREAD_LIST]
    records = dump.records(stream, _THREAD_BYTES, MAX_THREADS, "thread list")
    found = next((r for r in records if _number(r, 0) == thread_id), None)
    if found is None:
        return
    record = bytearray(found)
    arch, crash_context = pointer
    context = _add_context(dump, record, _THREAD_CONTEXT_AT, out)
    top = _stack_pointer(arch, crash_context or context)
    start, stack = _stack(dump, found, top, streams.get(MEMORY64_LIST))
    memory = _MEMORY.pack(start, len(stack), out.add(stack) if stack else 0)
    record[_THREAD_STACK_AT : _THREAD_STACK_AT + _MEMORY.size] = memory
    out.add_stream(THREAD_LIST, _U32.pack(1) + record)
    if stack:
        out.add_stream(MEMORY_LIST, _U32.pack(1) + memory)


def _named(
    dump: _Reader, records: list[bytes], name_at: int
) -> list[tuple[bytearray, bytes]]:
    """Each of `records`, and the name whose offset it has at `name_at`.

    :raises ExcerptError: a name is malformed, or they are too long in all: records that share
        one name could otherwise make a small dump many times its size.
    """
    named = []
    total = 0
    for record in records:
        name = dump.name(_number(record, name_at))
        total += len(name)
        if total > MAX_NAMES_BYTES:
            raise ExcerptError(f"names over {MAX_NAMES_BYTES} bytes in all")
        named.append((bytearray(record), name))
    return named


def _add_names(
    named: list[tuple[bytearray, bytes]], name_at: int, out: _Writer
) -> bytes:
    """Keep each name, point its record to it, and return the records in a row."""
    for record, name in named:
        _U32.pack_into(record, name_at, out.add_name(name))
    return b"".join(record for record, _ in named)


def _add_modules(dump: _Reader, stream: _Place, out: _Writer) -> None:
    """Keep every module and its name, without its debug records."""
    records = dump.records(stream, _MODULE_BYTES, MAX_MODULES, "module list")
    named = _named(dump, records, _MODULE_NAME_AT)
    for record, _ in named:
        record[_MODULE_RECORDS] = bytes(2 * _LOCATION.size)
    rows = _add_names(named, _MODULE_NAME_AT, out)
    out.add_stream(MODULE_LIST, _U32.pack(len(named)) + rows)


def _add_unloaded(dump: _Reader, stream: _Place, out: _Writer) -> None:
    """Keep the unloaded modules, when their list is short, sound, and fits the cap."""
    mark = out.save()
    try:
        header = dump.read(stream.at, _UNLOADED_HEADER.size, "unloaded modules")
        skip, size, count = _UNLOADED_HEADER.unpack(header)
        known = (skip, size) == (_UNLOADED_HEADER.size, _UNLOADED_BYTES)
        if not known or count > MAX_UNLOADED or skip + count * size > stream.size:
            return
        data = dump.read(stream.at + skip, count * size, "unloaded modules")
        records = [data[at : at + size] for at in range(0, len(data), size)]
        named = _named(dump, records, _UNLOADED_NAME_AT)
        rows = _add_names(named, _UNLOADED_NAME_AT, out)
        out.add_stream(UNLOADED_MODULE_LIST, header + rows)
    except ExcerptError:
        out.restore(mark)
        return


# fuzz-target
def build_excerpt(dump: Dump) -> bytes:
    """The excerpt of the open `dump`, a minidump of its own of at most `MAX_EXCERPT_BYTES`.

    :raises ExcerptError: the dump has no exception, or is malformed.
    :raises OSError: it could not be read.
    """
    reader = _Reader(dump)
    version, stamp, streams = _directory(reader)
    if EXCEPTION not in streams:
        raise ExcerptError("no exception stream")
    out = _Writer()
    arch = None
    # These two come first, so that whoever reads only an excerpt's start still finds them.
    if SYSTEM_INFO in streams:
        arch = _add_system(reader, streams[SYSTEM_INFO], out)
    thread_id, context = _add_exception(reader, streams[EXCEPTION], out)
    if MISC_INFO in streams:
        _add_misc(reader, streams[MISC_INFO], out)
    if MODULE_LIST in streams:
        _add_modules(reader, streams[MODULE_LIST], out)
    _add_thread(reader, streams, thread_id, (arch, context), out)
    if UNLOADED_MODULE_LIST in streams:
        _add_unloaded(reader, streams[UNLOADED_MODULE_LIST], out)
    return out.finish(version, stamp)

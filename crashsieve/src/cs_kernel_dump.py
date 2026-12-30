"""Parse Windows x64 PAGEDU64 kernel crash dumps, with optional dbgeng.dll enrichment.

Reads the 4096-byte `DUMP_HEADER64` directly in pure Python so bugcheck codes, stop
parameters, exception records, OS build numbers, and timestamps work on any platform
without external tools. On Windows, `enrich_with_dbgeng` optionally queries `dbgeng.dll`
for the faulting module and stack frames, falling back cleanly on any failure.
"""

from __future__ import annotations

import ctypes
import struct
import sys
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final

from cs_access import UNKNOWN
from cs_party import MICROSOFT
from cs_row import CAPTURE_FORMAT, TOP_FRAMES, WindowsDumpRow

#: Magic header of a 64-bit Windows kernel dump (`Signature` + `ValidDump`).
KERNEL_DUMP_MAGIC: Final[bytes] = b"PAGEDU64"
#: Minimum size of an x64 `DUMP_HEADER64` block in bytes.
HEADER_SIZE: Final[int] = 0x1000
#: Default process name when `dbgeng.dll` cannot identify a faulting driver.
DEFAULT_KERNEL_PROCESS: Final[str] = "ntoskrnl.exe"

#: Verified x64 `DUMP_HEADER64` field offsets.
_OFF_MAJOR_VERSION: Final[int] = 0x008
_OFF_MINOR_VERSION: Final[int] = 0x00C
_OFF_MACHINE_IMAGE_TYPE: Final[int] = 0x030
_OFF_NUMBER_PROCESSORS: Final[int] = 0x034
_OFF_BUGCHECK_CODE: Final[int] = 0x038
_OFF_BUGCHECK_PARAMS: Final[int] = 0x040
_OFF_EXCEPTION_RECORD: Final[int] = 0x800
_OFF_DUMP_TYPE: Final[int] = 0xF98
_OFF_SYSTEM_TIME: Final[int] = 0xFA8

#: Windows FILETIME epoch (1601-01-01 00:00:00 UTC) and max representable tick count.
_FILETIME_EPOCH: Final[datetime] = datetime(1601, 1, 1, tzinfo=UTC)
_MAX_FILETIME_DELTA: Final[timedelta] = (
    datetime(9999, 12, 31, 23, 59, 59, 999999, tzinfo=UTC) - _FILETIME_EPOCH
)
_MAX_FILETIME_TICKS: Final[int] = (
    (_MAX_FILETIME_DELTA.days * 86400 + _MAX_FILETIME_DELTA.seconds) * 1_000_000
    + _MAX_FILETIME_DELTA.microseconds
) * 10 + 9

#: Common Windows kernel bugcheck (stop) codes mapped to their symbolic names.
BUGCHECK_NAMES: Final[dict[int, str]] = {
    0xA: "IRQL_NOT_LESS_OR_EQUAL",
    0x19: "BAD_POOL_HEADER",
    0x1A: "MEMORY_MANAGEMENT",
    0x1E: "KMODE_EXCEPTION_NOT_HANDLED",
    0x3B: "SYSTEM_SERVICE_EXCEPTION",
    0x3D: "INTERRUPT_EXCEPTION_NOT_HANDLED",
    0x50: "PAGE_FAULT_IN_NONPAGED_AREA",
    0x7E: "SYSTEM_THREAD_EXCEPTION_NOT_HANDLED",
    0x9F: "DRIVER_POWER_STATE_FAILURE",
    0xC2: "BAD_POOL_CALLER",
    0xC5: "DRIVER_CORRUPTED_EXPOOL",
    0xD1: "DRIVER_IRQL_NOT_LESS_OR_EQUAL",
    0x116: "VIDEO_TDR_FAILURE",
    0x117: "VIDEO_TDR_TIMEOUT_DETECTED",
    0x124: "WHEA_UNCORRECTABLE_ERROR",
    0x133: "DPC_WATCHDOG_VIOLATION",
    0x139: "KERNEL_SECURITY_CHECK_FAILURE",
    0x141: "VIDEO_ENGINE_TIMEOUT_DETECTED",
    0x15F: "CONNECTED_STANDBY_WATCHDOG_TIMEOUT_LIVEDUMP",
}

#: Bounded timeout (ms) for `IDebugControl::WaitForEvent` when opening a dump.
_DBGENG_WAIT_TIMEOUT_MS: Final[int] = 10_000
#: Buffer size for `IDebugSymbols::GetNameByOffset`.
_DBGENG_NAME_BUF_SIZE: Final[int] = 512


class KernelDumpError(ValueError):
    """Raised when bytes are not a valid x64 `PAGEDU64` kernel dump header."""


@dataclass(frozen=True)
class KernelExceptionRecord:
    """The `EXCEPTION_RECORD64` header embedded at offset `0x800` of `DUMP_HEADER64`."""

    code: int
    flags: int
    record: int
    address: int
    number_parameters: int


@dataclass(frozen=True)
class KernelDumpHeader:
    """Parsed fields from an x64 Windows `DUMP_HEADER64`."""

    major_version: int
    minor_version: int
    machine_image_type: int
    number_processors: int
    bugcheck_code: int
    parameters: tuple[int, int, int, int]
    exception_record: KernelExceptionRecord
    dump_type: int
    system_time: int
    timestamp: datetime | None


@dataclass(frozen=True)
class WindowsKernelDumpRow(WindowsDumpRow):
    """A crashsieve row produced from a Windows `PAGEDU64` kernel dump."""

    bugcheck_code: int = 0
    dump_type: int = 0


def is_kernel_dump(prefix: bytes) -> bool:
    """Return True when `prefix` begins with the 8-byte `PAGEDU64` magic."""
    return len(prefix) >= len(KERNEL_DUMP_MAGIC) and prefix[:8] == KERNEL_DUMP_MAGIC


def bugcheck_name(code: int) -> str:
    """Return the symbolic name for a bugcheck stop code, or `BUGCHECK_0x...`."""
    return BUGCHECK_NAMES.get(code, f"BUGCHECK_0x{code:X}")


def filetime_to_datetime(filetime: int) -> datetime | None:
    """Convert a Windows FILETIME (100-ns ticks since 1601-01-01 UTC) to aware UTC datetime.

    Returns None when `filetime` is zero or exceeds the representable `datetime` range.
    """
    if filetime <= 0 or filetime > _MAX_FILETIME_TICKS:
        return None
    return _FILETIME_EPOCH + timedelta(microseconds=filetime // 10)


# fuzz-target
def parse_kernel_dump_header(data: bytes) -> KernelDumpHeader:
    """Parse an x64 Windows `DUMP_HEADER64` from untrusted bytes.

    :raises KernelDumpError: if `data` is shorter than 4096 bytes or lacks `PAGEDU64`.
    """
    if len(data) < HEADER_SIZE:
        raise KernelDumpError(
            f"kernel dump header too short: {len(data)} < {HEADER_SIZE} bytes"
        )
    if not is_kernel_dump(data):
        raise KernelDumpError("not a PAGEDU64 kernel dump")

    major_version, minor_version = struct.unpack_from("<II", data, _OFF_MAJOR_VERSION)
    machine_image_type, number_processors = struct.unpack_from(
        "<II", data, _OFF_MACHINE_IMAGE_TYPE
    )
    (bugcheck_code,) = struct.unpack_from("<I", data, _OFF_BUGCHECK_CODE)
    p1, p2, p3, p4 = struct.unpack_from("<QQQQ", data, _OFF_BUGCHECK_PARAMS)
    exc_code, exc_flags, exc_record, exc_addr, exc_nparams = struct.unpack_from(
        "<IIQQI", data, _OFF_EXCEPTION_RECORD
    )
    (dump_type,) = struct.unpack_from("<I", data, _OFF_DUMP_TYPE)
    (system_time,) = struct.unpack_from("<Q", data, _OFF_SYSTEM_TIME)

    return KernelDumpHeader(
        major_version=major_version,
        minor_version=minor_version,
        machine_image_type=machine_image_type,
        number_processors=number_processors,
        bugcheck_code=bugcheck_code,
        parameters=(p1, p2, p3, p4),
        exception_record=KernelExceptionRecord(
            code=exc_code,
            flags=exc_flags,
            record=exc_record,
            address=exc_addr,
            number_parameters=exc_nparams,
        ),
        dump_type=dump_type,
        system_time=system_time,
        timestamp=filetime_to_datetime(system_time),
    )


class _GUID(ctypes.Structure):  # pragma: no cover - live Windows dbgeng.dll COM layout
    """Windows COM GUID structure for `DebugCreate` and `QueryInterface`."""

    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_uint8 * 8),
    ]


class _DebugStackFrame(
    ctypes.Structure
):  # pragma: no cover - live Windows dbgeng.dll COM layout
    """Windows `DEBUG_STACK_FRAME` structure from `DbgEng.h`."""

    _fields_ = [
        ("InstructionOffset", ctypes.c_uint64),
        ("ReturnOffset", ctypes.c_uint64),
        ("FrameOffset", ctypes.c_uint64),
        ("StackOffset", ctypes.c_uint64),
        ("FuncTableEntry", ctypes.c_uint64),
        ("Params", ctypes.c_uint64 * 4),
        ("Reserved", ctypes.c_uint64 * 6),
        ("Virtual", ctypes.c_int32),
        ("FrameNumber", ctypes.c_uint32),
    ]


def _query_dbgeng(
    path: Path,
) -> tuple[str, tuple[str, ...]]:  # pragma: no cover - live Windows dbgeng.dll COM seam
    """Open `path` via Windows `dbgeng.dll` COM interfaces and extract module and stack."""
    windll_ctor = getattr(ctypes, "WinDLL", None)
    winfunctype = getattr(ctypes, "WINFUNCTYPE", None)
    if windll_ctor is None or winfunctype is None:
        return "", ()

    kernel32 = windll_ctor("kernel32.dll", winmode=0x800)
    win_buf = ctypes.create_unicode_buffer(260)
    win_len = int(kernel32.GetSystemWindowsDirectoryW(win_buf, len(win_buf)))
    win_dir = Path(win_buf.value) if 0 < win_len < len(win_buf) else Path(r"C:\Windows")
    dbgeng_path = win_dir / "System32" / "dbgeng.dll"
    dbgeng = windll_ctor(str(dbgeng_path), winmode=0x800)
    iid_client4 = _GUID(
        0xCA83C3DE,
        0x5089,
        0x4CF8,
        (ctypes.c_uint8 * 8)(0x93, 0xC8, 0xD8, 0x92, 0x38, 0x7F, 0x2A, 0x5E),
    )
    iid_control = _GUID(
        0x5182E668,
        0x105E,
        0x416E,
        (ctypes.c_uint8 * 8)(0xAD, 0x92, 0x24, 0xEF, 0x80, 0x04, 0x24, 0xBA),
    )
    iid_symbols3 = _GUID(
        0xF02FBECC,
        0x50AC,
        0x4F36,
        (ctypes.c_uint8 * 8)(0x9A, 0xD9, 0xC9, 0x75, 0xE8, 0xF3, 0x2F, 0xF8),
    )

    def _vtable_call(
        ptr: ctypes.c_void_p, slot: int, restype: object, *argtypes: object
    ) -> Callable[..., int]:
        vtable = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
        fn: Callable[..., int] = winfunctype(restype, ctypes.c_void_p, *argtypes)(
            vtable[slot]
        )
        return fn

    def _release(ptr: ctypes.c_void_p) -> None:
        if ptr.value:
            release = _vtable_call(ptr, 2, ctypes.c_uint32)
            release(ptr)

    client = ctypes.c_void_p()
    control = ctypes.c_void_p()
    symbols = ctypes.c_void_p()
    opened = False
    try:
        hr = int(dbgeng.DebugCreate(ctypes.byref(iid_client4), ctypes.byref(client)))
        if hr < 0 or not client.value:
            raise OSError(f"DebugCreate failed: 0x{hr & 0xFFFFFFFF:08x}")

        qi = _vtable_call(
            client,
            0,
            ctypes.c_long,
            ctypes.POINTER(_GUID),
            ctypes.POINTER(ctypes.c_void_p),
        )
        if qi(client, ctypes.byref(iid_control), ctypes.byref(control)) < 0:
            raise OSError("QueryInterface(IDebugControl) failed")
        if qi(client, ctypes.byref(iid_symbols3), ctypes.byref(symbols)) < 0:
            raise OSError("QueryInterface(IDebugSymbols3) failed")

        # IDebugClient4::OpenDumpFileWide (DbgEng.h vtable slot 60)
        open_dump_wide = _vtable_call(
            client, 60, ctypes.c_long, ctypes.c_wchar_p, ctypes.c_uint64
        )
        if open_dump_wide(client, str(path), 0) < 0:
            raise OSError("OpenDumpFileWide failed")
        opened = True

        # IDebugControl::WaitForEvent (DbgEng.h vtable slot 93)
        wait_event = _vtable_call(
            control, 93, ctypes.c_long, ctypes.c_uint32, ctypes.c_uint32
        )
        if wait_event(control, 0, _DBGENG_WAIT_TIMEOUT_MS) < 0:
            raise OSError("WaitForEvent failed")

        raw_frames = (_DebugStackFrame * TOP_FRAMES)()
        filled = ctypes.c_uint32(0)
        # IDebugControl::GetStackTrace (DbgEng.h vtable slot 31)
        get_stack = _vtable_call(
            control,
            31,
            ctypes.c_long,
            ctypes.c_uint64,
            ctypes.c_uint64,
            ctypes.c_uint64,
            ctypes.POINTER(_DebugStackFrame),
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32),
        )
        if (
            get_stack(control, 0, 0, 0, raw_frames, TOP_FRAMES, ctypes.byref(filled))
            < 0
        ):
            return "", ()

        # IDebugSymbols3::GetNameByOffsetWide (DbgEng.h vtable slot 60)
        get_name_wide = _vtable_call(
            symbols,
            60,
            ctypes.c_long,
            ctypes.c_uint64,
            ctypes.c_wchar_p,
            ctypes.c_uint32,
            ctypes.POINTER(ctypes.c_uint32),
            ctypes.POINTER(ctypes.c_uint64),
        )
        frames: list[str] = []
        faulting_module = ""
        name_buf = ctypes.create_unicode_buffer(_DBGENG_NAME_BUF_SIZE)
        name_size = ctypes.c_uint32(0)
        displacement = ctypes.c_uint64(0)
        for index in range(min(filled.value, TOP_FRAMES)):
            offset = raw_frames[index].InstructionOffset
            hr_name = get_name_wide(
                symbols,
                offset,
                name_buf,
                _DBGENG_NAME_BUF_SIZE,
                ctypes.byref(name_size),
                ctypes.byref(displacement),
            )
            if hr_name >= 0:
                resolved = name_buf.value.strip()
                if resolved:
                    if not faulting_module and "!" in resolved:
                        module = resolved.partition("!")[0]
                        if module:
                            faulting_module = module
                    frame = (
                        f"{resolved}+0x{displacement.value:x}"
                        if displacement.value
                        else resolved
                    )
                    frames.append(frame)
        return faulting_module, tuple(frames)
    finally:
        if opened and client.value:
            # IDebugClient::EndSession (DbgEng.h vtable slot 26)
            end_session = _vtable_call(client, 26, ctypes.c_long, ctypes.c_uint32)
            end_session(client, 0)
        _release(symbols)
        _release(control)
        _release(client)


def enrich_with_dbgeng(path: Path) -> tuple[str, tuple[str, ...]]:
    """Optionally resolve faulting module and stack frames via Windows `dbgeng.dll`.

    Always returns `("", ())` on non-Windows platforms or if `dbgeng.dll` cannot open or
    symbolize the dump.
    """
    if sys.platform != "win32":
        return "", ()
    try:
        return _query_dbgeng(path)
    except OSError:
        return "", ()


def kernel_dump_row(
    path: Path, data: bytes, *, allow_dbgeng: bool = False
) -> WindowsKernelDumpRow:
    """Build a `WindowsKernelDumpRow` from `path` and its `PAGEDU64` header bytes."""
    hdr = parse_kernel_dump_header(data)
    faulting_module, stack_frames = (
        enrich_with_dbgeng(path) if allow_dbgeng else ("", ())
    )
    frames = stack_frames or (f"bugcheck:0x{hdr.bugcheck_code:x}",)
    time_text = (
        hdr.timestamp.replace(microsecond=0).strftime(CAPTURE_FORMAT)
        if hdr.timestamp is not None
        else ""
    )
    signed_extra: tuple[str, ...] = (
        () if stack_frames else (f"0x{hdr.bugcheck_code:x}", f"0x{hdr.parameters[0]:x}")
    )
    return WindowsKernelDumpRow(
        file=str(path),
        time=time_text,
        process=faulting_module or DEFAULT_KERNEL_PROCESS,
        path="",
        parent="",
        responsible="",
        exception=bugcheck_name(hdr.bugcheck_code),
        signal="",
        subtype=f"bugcheck 0x{hdr.bugcheck_code:x}",
        termination="",
        abort=(),
        thread="",
        frames=frames,
        build=str(hdr.minor_version) if hdr.minor_version else "",
        os_version=f"Windows {hdr.minor_version}" if hdr.minor_version else "",
        symbols=tuple("" for _ in frames),
        reason="",
        coalition="",
        access=UNKNOWN,
        signed_extra=signed_extra,
        party=MICROSOFT,
        parameters=tuple(f"0x{param:x}" for param in hdr.parameters),
        created="",
        bugcheck_code=hdr.bugcheck_code,
        dump_type=hdr.dump_type,
    )

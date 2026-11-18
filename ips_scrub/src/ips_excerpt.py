"""Render a scrubbed crash report as the plain-text excerpt attached beside it.

The layout is the one the earlier hand-made excerpts settled on: a fixed four-line introduction, the
process and system lines, the exception, the region around the faulting address, the
crashing thread's stack and registers, then the VM summary's headline rows. It adds
two things the first excerpts lacked: the full date of launch and capture, not the time
alone, and a binary-images block naming each image on the crashing thread's stack with its
version, build and UUID, so a reader can tell which build of each framework crashed.

Every field is read through a typed accessor that raises :class:`ips_report.IpsError`
naming the missing or mistyped field, because the input is still a third party's JSON.
"""

from __future__ import annotations

from collections.abc import Sequence

from ips_report import IpsError, Report

#: The introduction's last three lines, fixed; the first names the process and system.
_INTRO = (
    "Machine, account, session, and device identifiers are removed, and the",
    "parent process is not named. Values are copied from the report; frames it",
    "gives no symbol for are shown by their offset in the image.",
)
#: The VM summary rows kept: the writable total and the heap, stack and grand totals.
_VM_ROWS = ("Writable", "Malloc ", "Stack ", "TOTAL")
#: Registers printed after the numbered ones, in the order the system's own report uses.
_NAMED_REGISTERS = ("fp", "lr", "sp", "pc", "far")
_REGISTERS_PER_LINE = 3
_UNKNOWN_IMAGE = "???"
_NO_VERSION = "-"


def _field(obj: object, key: str, where: str) -> object:
    """``obj[key]``, refusing when *obj* is not an object or lacks *key*."""
    if not isinstance(obj, dict) or key not in obj:
        raise IpsError(f"the report has no {where}{key}")
    return obj[key]


def _text(obj: object, key: str, where: str = "") -> str:
    """A string field, or a refusal naming it."""
    value = _field(obj, key, where)
    if not isinstance(value, str):
        raise IpsError(f"the report's {where}{key} is not text")
    return value


def _number(obj: object, key: str, where: str = "") -> int:
    """An integer field (a JSON boolean is not one), or a refusal naming it."""
    value = _field(obj, key, where)
    if isinstance(value, bool) or not isinstance(value, int):
        raise IpsError(f"the report's {where}{key} is not an integer")
    return value


def _item(obj: object, key: str, index: int, where: str = "") -> object:
    """``obj[key][index]`` from a list field, or a refusal naming the missing entry."""
    value = _field(obj, key, where)
    if not isinstance(value, list) or not 0 <= index < len(value):
        raise IpsError(f"the report has no {where}{key}[{index}]")
    return value[index]


def _list(obj: object, key: str, where: str = "") -> list[object]:
    """A list field, or a refusal naming it."""
    value = _field(obj, key, where)
    if not isinstance(value, list):
        raise IpsError(f"the report's {where}{key} is not a list")
    return value


def _optional_text(obj: object, key: str) -> str | None:
    """A string field when present and text, else ``None``."""
    value = obj.get(key) if isinstance(obj, dict) else None
    return value if isinstance(value, str) else None


def _header(body: object) -> list[str]:
    """The introduction and the process and system lines."""
    image = _item(body, "usedImages", 0)
    os_version = _field(body, "osVersion", "")
    train = _text(os_version, "train", "osVersion.")
    path = _text(body, "procPath")
    return [
        f"Original crash: {path} on {train}, excerpt of the macOS crash report.",
        *_INTRO,
        "",
        f"Process:          {_text(body, 'procName')}",
        f"Path:             {path}",
        f"Code Signing ID:  {_text(body, 'codeSigningID')}",
        f"Code Type:        {_text(body, 'cpuType')} (Native)",
        f"Binary UUID:      {_text(image, 'uuid', 'usedImages[0].')} "
        f"({_text(image, 'arch', 'usedImages[0].')})",
        f"Hardware Model:   {_text(body, 'modelCode')}",
        f"OS Version:       {train} ({_text(os_version, 'build', 'osVersion.')})",
        f"Launch Time:      {_text(body, 'procLaunch')}",
        f"Date/Time:        {_text(body, 'captureTime')}",
    ]


def _exception(body: object, thread_index: int, state: object) -> list[str]:
    """The faulting thread, exception, termination and ESR lines."""
    exc = _field(body, "exception", "")
    term = _field(body, "termination", "")
    lines = [
        "",
        f"Triggered by Thread:  {thread_index}",
        f"Exception Type:       {_text(exc, 'type', 'exception.')} "
        f"({_text(exc, 'signal', 'exception.')})",
    ]
    subtype = _optional_text(exc, "subtype")
    if subtype is not None:
        lines.append(f"Exception Subtype:    {subtype}")
    lines.append(
        f"Termination Reason:   Namespace {_text(term, 'namespace', 'termination.')}, "
        f"Code {_number(term, 'code', 'termination.')}, "
        f"{_text(term, 'indicator', 'termination.')}"
    )
    esr = state.get("esr") if isinstance(state, dict) else None
    description = _optional_text(esr, "description")
    if description is not None:
        lines.append(f"ESR:                  {description}")
    return lines


def _image_name(images: Sequence[object], index: int) -> str:
    """The name of image *index*, or ``???`` when the report gives none."""
    return _optional_text(images[index], "name") or _UNKNOWN_IMAGE


def _frame_line(position: int, frame: object, images: Sequence[object]) -> str:
    """One stack frame, as the system's translated report shows it."""
    index = _number(frame, "imageIndex", "frame.")
    if not 0 <= index < len(images):
        raise IpsError(
            f"a frame names usedImages[{index}], which the report does not list"
        )
    symbol = _optional_text(frame, "symbol")
    if symbol is not None:
        where = f"{symbol} + {_number(frame, 'symbolLocation', 'frame.')}"
    else:
        where = f"(image offset {_number(frame, 'imageOffset', 'frame.')})"
    return f"{position:<3} {_image_name(images, index):<28} {where}"


def _stack(thread_index: int, thread: object, images: Sequence[object]) -> list[str]:
    """The crashing thread's header line and frames."""
    queue = _optional_text(thread, "queue") or ""
    lines = ["", f"Thread {thread_index} Crashed:: Dispatch queue: {queue}"]
    frames = _list(thread, "frames", f"threads[{thread_index}].")
    lines += [_frame_line(n, frame, images) for n, frame in enumerate(frames)]
    return lines


def _register(state: object, name: str) -> str:
    """One register as sixteen hex digits."""
    return f"0x{_number(_field(state, name, 'threadState.'), 'value', f'threadState.{name}.'):016x}"


def _registers(thread_index: int, state: object) -> list[str]:
    """The crashing thread's ARM64 register block."""
    numbered = _list(state, "x", "threadState.")
    values = [
        f"x{n}: 0x{_number(reg, 'value', f'threadState.x[{n}].'):016x}"
        for n, reg in enumerate(numbered)
    ]
    lines = ["", f"Thread {thread_index} crashed with ARM Thread State (64-bit):"]
    lines += [
        "  " + "  ".join(values[i : i + _REGISTERS_PER_LINE])
        for i in range(0, len(values), _REGISTERS_PER_LINE)
    ]
    lines += [f"  {name}: {_register(state, name)}" for name in _NAMED_REGISTERS]
    return lines


def _version(image: object) -> str:
    """``version (build)`` for an image, ``-`` standing in for either one missing."""
    version = _optional_text(image, "CFBundleShortVersionString")
    build = _optional_text(image, "CFBundleVersion")
    if version is None and build is None:
        return _NO_VERSION
    return f"{version or _NO_VERSION} ({build or _NO_VERSION})"


def _binary_images(frames: Sequence[object], images: Sequence[object]) -> list[str]:
    """Each image on the stack, once, in the order the stack first reaches it."""
    order = list(
        dict.fromkeys(_number(frame, "imageIndex", "frame.") for frame in frames)
    )
    lines = ["", "Binary Images (each image on the crashing thread's stack):"]
    for index in order:
        image = images[index]
        uuid = _optional_text(image, "uuid") or "unknown"
        lines.append(
            f"  {_image_name(images, index):<28} {_version(image):<20} <{uuid}>"
        )
    return lines


def _vm(body: object) -> list[str]:
    """The region around the faulting address."""
    region = _text(body, "vmRegionInfo").split("\n")
    return ["", "VM Region Info:", *("  " + part for part in region)]


def _vm_summary(body: object) -> list[str]:
    """The VM summary's writable, heap, stack and total rows."""
    rows = _text(body, "vmSummary").split("\n")
    return [
        "",
        "VM summary (excerpt):",
        *("  " + row for row in rows if row.startswith(_VM_ROWS)),
    ]


def render_excerpt(report: Report) -> str:
    """The excerpt of a scrubbed *report*, or IpsError naming the field it lacks."""
    body = report.body
    thread_index = _number(body, "faultingThread")
    thread = _item(body, "threads", thread_index)
    state = _field(thread, "threadState", f"threads[{thread_index}].")
    images = _list(body, "usedImages")
    frames = _list(thread, "frames", f"threads[{thread_index}].")
    lines = _header(body) + _exception(body, thread_index, state) + _vm(body)
    lines += _stack(thread_index, thread, images) + _registers(thread_index, state)
    lines += _binary_images(frames, images) + _vm_summary(body)
    return "\n".join(lines) + "\n"

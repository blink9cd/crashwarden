"""The two devicectl calls devicepull makes: list the devices, and copy a crash-log domain.

The list is read once per run, as a preflight that never skips a device: its
`developerModeStatus` is a cache that can say "disabled" while Developer Mode is on (and the
reverse) until a live connection refreshes it, so skipping on it could block a working device
forever, since no copy would run to refresh it. Every configured device is copied, listed or
not. When a copy's output says the developer disk image would not mount (CoreDeviceError
12040), the reason recorded is the Developer Mode hint, which also names the route that needs
no Developer Mode. The cached status only annotates a copy that fails: when it said
"disabled", a note follows the failure's own reason and never replaces it. A listing that
fails annotates nothing.

Both calls go through a runner, `(argv, timeout in seconds) -> CompletedProcess`, so tests
replace it wholesale and never run xcrun or reach a device. The real runner reads the
call's stdout through `bounded_run.stream_bounded`, whose timeout kills the whole process
tree, and stops at `MAX_OUTPUT_BYTES`: both tools print a line per file copied, and a
hostile or faulty device can expose a tree with no end, so a call that writes past the cap
is killed, tree and all, and raises `OutputTooLarge`. That device's reason then says so.
Only the last `bounded_run.boundedrun_stream.STDERR_TAIL_BYTES` of stderr are kept, so a
reason taken from a stderr longer than that is its tail's first line.

devicectl gets its own `--timeout`; the process bound is `TIMEOUT_MARGIN_S` above it, so
devicectl normally gives up and says why first, and the process bound only catches a
devicectl that hangs past its own limit.

Importing this module puts the shared `bounded_run` and `stdio_utf8` libraries on
`sys.path` through `dp_libs`, so it imports alone as well as from the entry point.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import dp_libs

dp_libs.install(Path(__file__).resolve(), ("atomic_write", "bounded_run", "stdio_utf8"))

import atomic_write  # noqa: E402 - found only once dp_libs.install above has run
import bounded_run  # noqa: E402 - as above
import stdio_utf8  # noqa: E402 - as above

#: Absolute, so a PATH entry ahead of the system's can never stand in for it.
XCRUN = "/usr/bin/xcrun"
#: The device domain holding its crash logs, the same one a hand-run copy names.
DOMAIN = "systemCrashLogs"
#: Seconds the process bound allows beyond devicectl's own `--timeout`.
TIMEOUT_MARGIN_S = 30
#: The most stdout one call may write: far above a line per report for the largest real
#: crash-log folder, and small enough to hold. Past it the call is killed.
MAX_OUTPUT_BYTES = 16 * 1024 * 1024
#: The most of a tool's first line kept: two of them, joined with a note, still fit one
#: stored reason (`dp_state.MAX_REASON_CHARS`), so neither half is clipped away.
MAX_LINE_CHARS = 200
#: The largest device list read back; a larger file is not devicectl's answer.
MAX_LIST_BYTES = 8 * 1024 * 1024
_REMEDY = (
    "turn it on (Settings, Privacy & Security, Developer Mode), or for an iPhone or iPad "
    'set route = "idevicecrashreport" in its [[devices]] table, which needs no Developer '
    "Mode"
)
#: What only live evidence says: `dp_problem` tells the panel's reader so by these words.
DEVELOPER_MODE_LEAD = "Developer Mode is off on this device"
#: The reason when the copy itself showed the disk image would not mount: live evidence.
DEVELOPER_MODE_HINT = f"{DEVELOPER_MODE_LEAD}: {_REMEDY}"
#: How the note below starts, by which `dp_problem` leaves it out.
CACHED_OFF_LEAD = "devicectl's device list last showed Developer Mode off"
#: Appended to a failure's own reason when only devicectl's device list says Developer
#: Mode is off. That list is a cache, stale in both directions, so it never replaces
#: the real reason: a phone that is merely asleep must still read as devicectl said.
CACHED_OFF_NOTE = (
    f"{CACHED_OFF_LEAD}, and that list can be stale; if it is off, {_REMEDY}"
)
#: What a copy's output holds when the developer disk image would not mount, which is
#: what Developer Mode being off looks like from the copy alone. Compared case-blind.
_DISK_IMAGE_MARKERS = (
    "coredeviceerror 12040",
    "developer disk image could not be mounted",
)
_DEVELOPER_MODE_OFF = "disabled"
#: `hardwareProperties` keys naming what a device is, most readable first. A live listing
#: carries `marketingName`; the other two are fallbacks, read when it is absent.
#: Its serial number and the name its user gave it are never read.
_MODEL_KEYS = ("marketingName", "productType", "deviceType")

#: Runs an argv under a timeout in seconds; raises `subprocess.TimeoutExpired` on expiry,
#: and `OutputTooLarge` when the call wrote more than its output cap.
Runner = Callable[[Sequence[str], float], "subprocess.CompletedProcess[str]"]


class OutputTooLarge(OSError):
    """A call wrote more stdout than its cap, so it was killed with its whole tree.

    An `OSError`, so a caller that only asks whether a call worked (the device list, the
    type read) treats it as any other failure; a copy names it in the device's reason.
    """


class Output(Protocol):
    """What the runner reads from a started call: `bounded_run.BoundedStream`'s surface."""

    returncode: int | None

    @property
    def stderr(self) -> bytes:
        """The tail of the call's stderr."""
        ...  # pragma: no cover - a protocol's body never runs

    def read(self, size: int) -> bytes:
        """Up to `size` bytes of stdout; fewer means the end."""
        ...  # pragma: no cover - as above


#: Starts a call for a `with` statement, as `bounded_run.stream_bounded` does.
Streamer = Callable[..., AbstractContextManager[Output]]


@dataclass(frozen=True)
class ListedDevice:
    """One entry of devicectl's device list: the names it answers to, and Developer Mode."""

    #: Its UDID and its CoreDevice identifier, either of which a config `id` may be.
    identifiers: frozenset[str]
    #: `developerModeStatus` as devicectl gave it, or None when it gave none.
    developer_mode: str | None
    #: What it is, for its label: see `_MODEL_KEYS`. None when devicectl gave none.
    model: str | None = None
    #: `platform` ("iOS", "tvOS") and `reality` ("physical", "simulated") as devicectl gave
    #: them, untrusted; None when it gave none, as an older one may.
    platform: str | None = None
    reality: str | None = None


#: The parsed device list.
Listing = tuple[ListedDevice, ...]


def copy_argv(
    device_id: str, destination: Path, *, timeout_seconds: int, json_output: Path
) -> list[str]:
    """The devicectl command copying `device_id`'s crash-log domain into `destination`."""
    return [
        XCRUN,
        "devicectl",
        "device",
        "copy",
        "from",
        "--device",
        device_id,
        "--domain-type",
        DOMAIN,
        "--source",
        ".",
        "--destination",
        str(destination),
        "--timeout",
        str(timeout_seconds),
        "--json-output",
        str(json_output),
        "--quiet",
    ]


def list_argv(*, timeout_seconds: int, json_output: Path) -> list[str]:
    """The devicectl command writing its device list to `json_output` as JSON."""
    return [
        XCRUN,
        "devicectl",
        "list",
        "devices",
        "--json-output",
        str(json_output),
        "--timeout",
        str(timeout_seconds),
    ]


def process_timeout(timeout_seconds: int) -> float:
    """The process bound for a devicectl call given `timeout_seconds` of its own."""
    return float(timeout_seconds + TIMEOUT_MARGIN_S)


def _section(obj: object, key: str) -> dict[str, object]:
    """`obj[key]` when both are JSON objects, else an empty one."""
    value = obj.get(key) if isinstance(obj, dict) else None
    return value if isinstance(value, dict) else {}


def _text_field(section: dict[str, object], key: str) -> str | None:
    """`section[key]` when it is text and not empty, else None."""
    value = section.get(key)
    return value if isinstance(value, str) and value else None


def _listed(entry: object) -> ListedDevice:
    """One device entry; a missing or mistyped field is simply absent."""
    hardware = _section(entry, "hardwareProperties")
    names = [hardware.get("udid")]
    if isinstance(entry, dict):
        names.append(entry.get("identifier"))
    mode = _section(entry, "deviceProperties").get("developerModeStatus")
    models = (_text_field(hardware, key) for key in _MODEL_KEYS)
    return ListedDevice(
        frozenset(name for name in names if isinstance(name, str) and name),
        mode if isinstance(mode, str) else None,
        next((model for model in models if model), None),
        platform=_text_field(hardware, "platform"),
        reality=_text_field(hardware, "reality"),
    )


# fuzz-target
def parse_device_list(data: bytes) -> Listing | None:
    """The devices in devicectl's list JSON (`result.devices`), or None when malformed."""
    if len(data) > MAX_LIST_BYTES:
        return None
    try:
        obj = json.loads(data)
    except (ValueError, RecursionError):
        # ValueError covers bad JSON and bad UTF-8; RecursionError a pathological nesting.
        return None
    devices = _section(obj, "result").get("devices")
    if not isinstance(devices, list):
        return None
    return tuple(_listed(entry) for entry in devices)


def list_devices(
    *, json_output: Path, timeout_seconds: int, runner: Runner
) -> Listing | None:
    """Return devicectl's device list, or None when it could not be had or read."""
    argv = list_argv(timeout_seconds=timeout_seconds, json_output=json_output)
    try:
        done = runner(argv, process_timeout(timeout_seconds))
        if done.returncode != 0:
            return None
        return parse_device_list(
            atomic_write.read_bytes_nofollow(json_output, max_bytes=MAX_LIST_BYTES).data
        )
    except (subprocess.TimeoutExpired, OSError):
        # Not fatal: without a list, every device is tried as if it had passed.
        return None


def cached_developer_mode_off(listing: Listing | None, device_id: str) -> bool:
    """True when `listing` names `device_id` with Developer Mode cached as disabled.

    Only an annotation for a failed copy: the cache can be stale, so it never skips one.
    """
    if listing is None:
        return False
    return any(
        device_id in d.identifiers and d.developer_mode == _DEVELOPER_MODE_OFF
        for d in listing
    )


def output_too_large(tool: str, limit: int) -> str:
    """The reason for a call that wrote more than `limit` bytes of stdout."""
    return f"{Path(tool).name} wrote more than {limit} bytes of output and was stopped"


def first_line(text: str) -> str | None:
    """The first non-blank line of `text`, stripped and cut to `MAX_LINE_CHARS`, or None.

    The line is the tool's, so the device on the far end chooses its length.
    """
    line = next((line.strip() for line in text.splitlines() if line.strip()), None)
    return None if line is None else line[:MAX_LINE_CHARS]


def _copy_failure(done: subprocess.CompletedProcess[str], *, cached_off: bool) -> str:
    """Why a finished copy failed: the Developer Mode hint, or devicectl's first line."""
    stderr, stdout = done.stderr or "", done.stdout or ""
    output = f"{stderr}\n{stdout}".lower()
    if any(marker in output for marker in _DISK_IMAGE_MARKERS):
        return DEVELOPER_MODE_HINT
    reason = (
        first_line(stderr)
        or first_line(stdout)
        or f"devicectl exited with code {done.returncode}"
    )
    return _noted(reason, cached_off=cached_off)


def _noted(reason: str, *, cached_off: bool) -> str:
    """`reason`, with the cached-status note appended when the list cached it as off."""
    return f"{reason}; {CACHED_OFF_NOTE}" if cached_off else reason


def copy_domain(
    device_id: str,
    destination: Path,
    *,
    json_output: Path,
    timeout_seconds: int,
    runner: Runner,
    cached_off: bool = False,
) -> str | None:
    """Copy the domain into `destination`; None on success, else the reason's first line.

    Every way the call can fail is a reason, never an exception: an unreachable device is
    the normal case, not an error. `cached_off` (the device list cached Developer Mode as
    disabled) appends `CACHED_OFF_NOTE` to a failure on the device's side, an exit or a
    timeout, never replacing its reason; an xcrun that cannot start keeps its own reason.
    """
    argv = copy_argv(
        device_id, destination, timeout_seconds=timeout_seconds, json_output=json_output
    )
    bound = process_timeout(timeout_seconds)
    try:
        done = runner(argv, bound)
    except subprocess.TimeoutExpired:
        timed_out = f"devicectl did not finish within {bound:.0f} s"
        return _noted(timed_out, cached_off=cached_off)
    except OutputTooLarge as exc:
        return _noted(str(exc), cached_off=cached_off)
    except OSError as exc:
        return f"devicectl could not start: {exc.strerror or exc}"
    if done.returncode == 0:
        return None
    return _copy_failure(done, cached_off=cached_off)


def _text(data: bytes) -> str:
    """`data` decoded as `bounded_run.run_bounded` decodes captured text."""
    return data.decode(stdio_utf8.ENCODING, stdio_utf8.CAPTURE_ERRORS)


def real_runner(
    argv: Sequence[str],
    timeout: float,
    *,
    stream: Streamer = bounded_run.stream_bounded,
    limit: int = MAX_OUTPUT_BYTES,
) -> subprocess.CompletedProcess[str]:
    """Run `argv`, killing the whole tree past `timeout` seconds or `limit` bytes of stdout.

    Reads at most one byte past `limit`; raising inside the `with` kills the tree at once.

    :raises OutputTooLarge: the call wrote more than `limit` bytes of stdout.
    :raises subprocess.TimeoutExpired: the call ran past `timeout`.
    """
    with stream(list(argv), timeout=timeout) as running:
        data = running.read(limit + 1)
        if len(data) > limit:
            raise OutputTooLarge(output_too_large(argv[0], limit))
    if running.returncode is None:
        # stream_bounded raises its own TimeoutExpired first; this narrows the type and
        # keeps a stream that returns no status from reading as a clean exit.
        raise subprocess.TimeoutExpired(list(argv), timeout)
    return subprocess.CompletedProcess(
        list(argv), running.returncode, _text(data), _text(running.stderr)
    )

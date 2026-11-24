"""One devicepull run: take the lock, list the devices, copy and flatten each, record.

Under the lock, a run first removes any temporary folder a killed run left in the state
folder. When a device uses the devicectl route, it asks devicectl once for its device list,
which never skips a device: its cached Developer Mode status only annotates a copy that
fails (`dp_devicectl`). A list that cannot get its temporary folder is a warning and no
list, so the run still tries each device and records. When a device uses the idevicecrashreport route, it finds that
executable once (`dp_idevice`); not found is that device's reason, like an unreachable
device. Every device is copied by its route into a fresh temporary folder under the state
folder, flattened into its destination, and the temporary folder removed. A device
whose copy succeeded has its type recorded (`dp_device_type`): from the run's devicectl
list, or by one bounded `ideviceinfo` call through the same runner. A type that cannot be
read changes no outcome, and the device keeps the type it had.

A device that cannot be reached is the normal case for a device that is asleep or away, so
it is recorded and the run goes on: it is not a failure. A failure on this Mac (the flatten,
making the temporary folder) fails that device alone, is recorded as local, and makes the
run exit 1. Every device is tried whatever happened to the one before it, except one the
config switched off (`enabled = false`): it is skipped as `SWITCHED_OFF`, its route's tool
is not asked on its account, and its previous record is carried over unchanged, so
switching it back on resumes its history rather than starting afresh.

Removing a temporary folder never changes an outcome. A device can send a read-only folder,
so a removal that is refused makes the refused entry's folder writable and tries again; one
that still fails is a warning line, and the leftover is retried by the next run's sweep,
which goes on past it. After the devices, each destination is checked for a staging file
(`atomic_write.staging_name`) that a killed run left beside its target; one found is a
warning line and is never deleted, since the destination is the user's own folder.

Importing this module puts the shared `run_lock` library on `sys.path` through `dp_libs`,
so it imports alone as well as from the entry point.
"""

from __future__ import annotations

import dataclasses
import fnmatch
import os
import shutil
import tempfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import dp_device_type
import dp_devicectl
import dp_flatten
import dp_idevice
import dp_libs
import dp_state
from dp_config import ROUTE_DEVICECTL, ROUTE_IDEVICECRASHREPORT, Config, Device

dp_libs.install(Path(__file__).resolve(), ("atomic_write", "run_lock"))

import atomic_write  # noqa: E402 - found only once dp_libs.install above has run
import run_lock  # noqa: E402 - as above

COPIED = "copied"
UNREACHABLE = "unreachable"
FAILED = "failed"
#: A device the config switched off: skipped, neither attempted nor failed.
SWITCHED_OFF = "switched off"
#: The prefix of every temporary folder a run makes in the state folder.
WORK_PREFIX = "work-"
_COPY_NAME = "copy"
_COPY_JSON = "copy.json"
_LIST_JSON = "list.json"
WORK_DIR_MODE = 0o700
#: Every staging file `atomic_write` names, and so every one the flatten names.
STAGING_PATTERN = atomic_write.staging_name("*", "*")


@dataclass(frozen=True)
class DeviceOutcome:
    """What one device's attempt did: its kind, its counts, and the error's first line."""

    device_id: str
    kind: str
    added: int = 0
    present: int = 0
    skipped: int = 0
    error: str | None = None
    #: The type read after a successful copy; None keeps the recorded one.
    device_type: str | None = None


@dataclass(frozen=True)
class RunResult:
    """The record written and each device's outcome, in config order."""

    record: dp_state.RunRecord
    outcomes: tuple[DeviceOutcome, ...]
    #: Lines worth reading that change no outcome: a temporary folder left behind, or a
    #: staging file found in a destination.
    warnings: tuple[str, ...] = ()

    @property
    def failed(self) -> bool:
        """True when any device failed on this Mac."""
        return any(outcome.kind == FAILED for outcome in self.outcomes)


def _make_writable_and_retry(
    function: Callable[..., object], path: str, exc: BaseException
) -> None:
    """The error handler for removing a tree: make the refused entry removable, retry.

    The entry's folder is made writable, so the entry can be unlinked; a folder that
    could not be opened or emptied is itself made writable and searchable, with every
    folder under it, and removed again. An entry already gone is no error. A second
    failure propagates, and `remove_tree` turns it into a warning.
    """
    if isinstance(exc, FileNotFoundError):
        return
    if function is os.path.islink:
        # rmtree refuses a link where a work folder should be; re-raising makes that a
        # warning, where retrying `islink` would succeed and skip the link in silence.
        raise exc
    entry = Path(path)
    os.chmod(entry.parent, WORK_DIR_MODE)
    if entry.is_dir() and not entry.is_symlink():
        _open_up(entry)
        shutil.rmtree(entry)
        return
    function(path)


def _open_up(folder: Path) -> None:
    """Make `folder` and every folder under it writable and searchable, following no link."""
    os.chmod(folder, WORK_DIR_MODE)
    for parent, dirs, _files in os.walk(folder):
        for name in dirs:
            child = Path(parent, name)
            if not child.is_symlink():
                # Before the walk descends into it, so an unreadable one is listed too.
                os.chmod(child, WORK_DIR_MODE)


def remove_tree(path: Path) -> str | None:
    """Remove the temporary folder `path`; a warning line when it cannot be, else None."""
    try:
        shutil.rmtree(path, onexc=_make_writable_and_retry)
    except OSError as exc:
        return dp_state.shown(
            f"the temporary folder {path} could not be removed "
            f"({type(exc).__name__}: {exc}); the next run tries again"
        )
    return None


def _sweep_work(state: Path) -> list[str]:
    """Remove every temporary folder an earlier, killed run left in `state`.

    One that cannot be removed is a warning, and the sweep goes on past it.
    """
    lines = (remove_tree(entry) for entry in sorted(state.glob(f"{WORK_PREFIX}*")))
    return [line for line in lines if line is not None]


def staging_leftovers(destinations: Iterable[Path]) -> list[str]:
    """One warning per staging file a killed run left in a destination; none is deleted."""
    warnings: list[str] = []
    for destination in dict.fromkeys(destinations):
        try:
            # A listing, not a glob, which would pass over an unreadable folder in silence.
            with os.scandir(destination) as entries:
                found = sorted(
                    Path(entry.path)
                    for entry in entries
                    if fnmatch.fnmatchcase(entry.name, STAGING_PATTERN)
                )
        except OSError as exc:
            warnings.append(
                dp_state.shown(
                    f"{destination} could not be checked for staging leftovers: {exc}"
                )
            )
            continue
        warnings.extend(
            dp_state.shown(
                f"{path} is a staging file an interrupted run left; devicepull never "
                "deletes in a destination, so check it and remove it by hand"
            )
            for path in found
        )
    return warnings


def _warn(warnings: list[str], line: str | None) -> None:
    """Add `line` to `warnings` when there is one."""
    if line is not None:
        warnings.append(line)


def _new_work(state: Path) -> Path:
    """A fresh private temporary folder under `state`."""
    return Path(tempfile.mkdtemp(prefix=WORK_PREFIX, dir=state))


def _list_devices(
    state: Path, config: Config, runner: dp_devicectl.Runner, warnings: list[str]
) -> dp_devicectl.Listing | None:
    """Return devicectl's device list, read once per run; None when it could not be had.

    A temporary folder for it that cannot be made (the state folder full or unwritable)
    is a line in `warnings` and no list, never the run's end: each device is still tried,
    and fails alone, and the run is still recorded.
    """
    try:
        work = _new_work(state)
    except OSError as exc:
        warnings.append(
            dp_state.shown(
                "the device list was not read: no temporary folder for it "
                f"({type(exc).__name__}: {exc}); each device is tried without it"
            )
        )
        return None
    try:
        return dp_devicectl.list_devices(
            json_output=work / _LIST_JSON,
            timeout_seconds=config.timeout_seconds,
            runner=runner,
        )
    finally:
        _warn(warnings, remove_tree(work))


@dataclass(frozen=True)
class PullContext:
    """What every device's attempt in one run shares."""

    #: devicectl's device list, None when it failed or no device uses devicectl.
    listing: dp_devicectl.Listing | None
    #: The idevicecrashreport executable, None when not found or no device uses it.
    executable: str | None
    timeout_seconds: int
    runner: dp_devicectl.Runner


def _copy_devicectl(
    device: Device, work: Path, context: PullContext
) -> dp_idevice.Pulled:
    """Copy `device`'s domain through devicectl into a fresh folder under `work`."""
    copy = work / _COPY_NAME
    copy.mkdir(mode=WORK_DIR_MODE)
    error = dp_devicectl.copy_domain(
        device.id,
        copy,
        json_output=work / _COPY_JSON,
        timeout_seconds=context.timeout_seconds,
        runner=context.runner,
        cached_off=dp_devicectl.cached_developer_mode_off(context.listing, device.id),
    )
    if error is not None:
        return dp_idevice.Pulled(None, error)
    kind = dp_device_type.listed_type(context.listing, device.id)
    return dp_idevice.Pulled(copy, None, device_type=kind)


def _copy_idevice(
    device: Device, work: Path, context: PullContext
) -> dp_idevice.Pulled:
    """Copy `device`'s reports through idevicecrashreport, keeping them on the device."""
    if context.executable is None:
        return dp_idevice.Pulled(None, dp_idevice.NOT_FOUND)
    pulled = dp_idevice.copy_reports(
        context.executable,
        device.id,
        work,
        timeout_seconds=context.timeout_seconds,
        runner=context.runner,
    )
    if pulled.folder is None:
        return pulled
    # The run's devicectl list, when it read one, names the model ("iPhone 16 Pro");
    # ideviceinfo knows only the class ("iPhone"), so it is asked only when the list is not.
    kind = dp_device_type.listed_type(
        context.listing, device.id
    ) or dp_device_type.read_idevice_type(
        context.executable,
        device.id,
        network=pulled.over_network,
        runner=context.runner,
    )
    return dataclasses.replace(pulled, device_type=kind)


def _copy_and_flatten(
    device: Device, state: Path, context: PullContext, warnings: list[str]
) -> DeviceOutcome:
    """Copy `device`'s logs into a fresh folder, flatten them, and always remove the folder.

    A folder that cannot be removed is a line in `warnings`, never this device's outcome.
    """
    work = _new_work(state)
    try:
        if device.route == ROUTE_IDEVICECRASHREPORT:
            pulled = _copy_idevice(device, work, context)
        else:
            pulled = _copy_devicectl(device, work, context)
        if pulled.folder is None:
            error = dp_state.reason(pulled.error or "")
            return DeviceOutcome(device.id, UNREACHABLE, error=error)
        result = dp_flatten.flatten_tree(pulled.folder, device.destination)
    finally:
        _warn(warnings, remove_tree(work))
    first = result.failures[0] if result.failures else None
    return DeviceOutcome(
        device.id,
        FAILED if first is not None else COPIED,
        added=result.added,
        present=result.present,
        skipped=result.skipped,
        error=first,
        device_type=pulled.device_type,
    )


def pull_device(
    device: Device, state: Path, context: PullContext, warnings: list[str]
) -> DeviceOutcome:
    """One device's attempt; a local OSError is this device's failure, never the run's.

    A temporary folder that cannot be removed is a line in `warnings` instead.
    """
    try:
        return _copy_and_flatten(device, state, context, warnings)
    except OSError as exc:
        return DeviceOutcome(
            device.id,
            FAILED,
            error=dp_state.reason(f"{type(exc).__name__}: {exc}"),
        )


def updated_record(
    previous: dp_state.DeviceRecord | None, outcome: DeviceOutcome, stamp: str
) -> dp_state.DeviceRecord:
    """`previous` updated with `outcome`, attempted at `stamp`."""
    first = previous.first_attempt if previous is not None else stamp
    last_success = previous.last_success if previous is not None else None
    known_type = previous.device_type if previous is not None else None
    failure = {
        COPIED: None,
        UNREACHABLE: dp_state.FAILURE_DEVICE,
        FAILED: dp_state.FAILURE_LOCAL,
    }[outcome.kind]
    return dp_state.DeviceRecord(
        first_attempt=first,
        last_attempt=stamp,
        last_success=stamp if outcome.kind == COPIED else last_success,
        files_added=outcome.added,
        error=outcome.error,
        failure=failure,
        device_type=outcome.device_type or known_type,
    )


def _previous(state: Path) -> dp_state.RunRecord | None:
    """The previous record; a malformed one is replaced, so it reads as none."""
    return dp_state.read_last_run(state).record


@dataclass(frozen=True)
class Tools:
    """The run's two seams: the process runner, and the idevicecrashreport locator."""

    runner: dp_devicectl.Runner
    locate: dp_idevice.Locator


def _context(
    config: Config, state: Path, tools: Tools, warnings: list[str]
) -> PullContext:
    """What the run's devices share: each route's tool asked once, only when used.

    Only a switched-on device uses its route, so one switched off asks no tool.
    """
    routes = {device.route for device in config.devices if device.enabled}
    listing = (
        _list_devices(state, config, tools.runner, warnings)
        if ROUTE_DEVICECTL in routes
        else None
    )
    executable = (
        tools.locate(config.idevicecrashreport)
        if ROUTE_IDEVICECRASHREPORT in routes
        else None
    )
    return PullContext(listing, executable, config.timeout_seconds, tools.runner)


def _pull_all(
    config: Config,
    state: Path,
    tools: Tools,
    now: Callable[[], datetime],
    warnings: list[str],
) -> RunResult:
    """Try every configured device in order and build the run's record."""
    previous = _previous(state)
    known = previous.devices if previous is not None else {}
    context = _context(config, state, tools, warnings)
    outcomes: list[DeviceOutcome] = []
    devices: dict[str, dp_state.DeviceRecord] = {}
    for device in config.devices:
        if not device.enabled:
            outcomes.append(DeviceOutcome(device.id, SWITCHED_OFF))
            # The record holds only the devices written here, so a switched-off device
            # keeps its history only by being carried over.
            if device.id in known:
                devices[device.id] = known[device.id]
            continue
        stamp = now().isoformat(timespec="seconds")
        outcome = pull_device(device, state, context, warnings)
        outcomes.append(outcome)
        devices[device.id] = updated_record(known.get(device.id), outcome, stamp)
    # A switched-off device's folder is not checked: it may be gone on purpose.
    warnings.extend(
        staging_leftovers(d.destination for d in config.devices if d.enabled)
    )
    record = dp_state.RunRecord(now().isoformat(timespec="seconds"), devices)
    return RunResult(record, tuple(outcomes), tuple(warnings))


def run_once(
    config: Config,
    state: Path,
    *,
    runner: dp_devicectl.Runner,
    now: Callable[[], datetime],
    locate: dp_idevice.Locator,
) -> RunResult | None:
    """Run once under the lock and record the result; None when another run holds it.

    `runner` runs every devicectl and idevicecrashreport call; `locate` finds the
    idevicecrashreport executable, and is asked at most once.

    :raises OSError: the lock, the state folder, or the record could not be written.
    """
    lock = run_lock.acquire(state / dp_state.LOCK_NAME, private=True)
    if lock is None:
        return None
    with lock:
        warnings = _sweep_work(state)
        result = _pull_all(config, state, Tools(runner, locate), now, warnings)
        dp_state.write_last_run(state, result.record)
        return result

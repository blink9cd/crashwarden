"""Find the devices this Mac can copy from: paired ones by devicectl, USB ones by idevice_id.

`--mode init`, `doctor` and `add-device` share it. Everything a device or its tool says is
untrusted: a device is offered only by an identifier shaped as a UDID or a CoreDevice one, since
it goes on to reach a command line and a folder's name, unchanged, so no two devices share one.

devicectl also lists Simulators, watches and headsets. Only physical iPhones, iPads and
Apple TVs are offered, and one left out stays out when idevice_id names it too.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Final

import dp_config
import dp_devicectl
import dp_idevice

_DISCOVERY_TIMEOUT_S: Final = 15
_IDEVICE_ID_NAME: Final = "idevice_id"
#: A CoreDevice identifier's shape. It is hexadecimal, as a UDID is, but only devicectl
#: knows it, so a UDID is preferred: both routes take that.
_UUID_RE: Final = re.compile(r"^[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}\Z")
#: The platforms offered, lower case, and the `reality` of a Simulator.
_PLATFORMS: Final = frozenset({"ios", "ipados", "tvos"})
_SIMULATED: Final = "simulated"
_UDID_RE: Final = re.compile(r"^[0-9A-Fa-f-]{8,64}\Z")
_SLUG_CLEAN_RE: Final = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass(frozen=True)
class DiscoveredDevice:
    """One device discovered via devicectl or idevice_id (no serials or user names)."""

    udid: str
    model: str | None
    developer_mode: str | None
    route: str
    source: str
    #: Every identifier it goes by, any of which a config may already name.
    identifiers: tuple[str, ...]

    def as_json(self) -> dict[str, object]:
        """The object `init` and `doctor` print for it."""
        shown = asdict(self)
        del shown["identifiers"]
        return shown


def find_idevice_id(
    idevicecrashreport: str | None,
    *,
    path_env: str | None,
    extra_dirs: Sequence[str] = dp_idevice.HOMEBREW_DIRS,
) -> str | None:
    """Locate `idevice_id` beside `idevicecrashreport`, on `PATH`, or in Homebrew prefixes."""
    if idevicecrashreport is not None:
        sibling = Path(idevicecrashreport).parent / _IDEVICE_ID_NAME
        found = shutil.which(str(sibling))
        if found is not None:
            return found
    folders = [*(path_env or "").split(os.pathsep), *extra_dirs]
    searched = [folder for folder in folders if os.path.isabs(folder)]
    return shutil.which(_IDEVICE_ID_NAME, path=os.pathsep.join(searched))


def _is_id(value: str) -> bool:
    """Whether `value` passes the config's check, so it may reach a command and a path."""
    try:
        dp_config.check_id(value)
    except dp_config.ConfigError:
        return False
    return True


def is_core_id(name: str) -> bool:
    """Whether `name` has a CoreDevice identifier's shape, which only devicectl can match."""
    return _UUID_RE.match(name) is not None


def _is_offerable(name: str) -> bool:
    """Whether `name` may be a device's `id`: a UDID's or a UUID's shape, and its own folder.

    An id cleaned into another folder name could share one with a different device.
    """
    return (
        _is_id(name)
        and _UDID_RE.match(name) is not None
        and safe_folder_name(name) == name
    )


def preferred_udid(identifiers: Iterable[str]) -> str | None:
    """The identifier to know a device by: a UDID, else a UUID; None when it has neither."""
    names = sorted(filter(_is_offerable, identifiers))
    # False sorts first, so a UDID comes ahead of a CoreDevice identifier.
    return min(names, key=is_core_id, default=None)


def recommended_route(model: str | None) -> str:
    """`devicectl` for an Apple TV, else `auto`, which works with Developer Mode on or off."""
    lowered = (model or "").lower()
    if "apple tv" in lowered or "appletv" in lowered:
        return dp_config.ROUTE_DEVICECTL
    return dp_config.ROUTE_AUTO


def _discover_idevice_id(executable: str, runner: dp_devicectl.Runner) -> list[str]:
    """Run `idevice_id -l` through `runner` and return valid UDID lines."""
    try:
        done = runner([executable, "-l"], float(_DISCOVERY_TIMEOUT_S))
    except (subprocess.TimeoutExpired, OSError):
        return []
    if done.returncode != 0:
        return []
    udids: list[str] = []
    for raw in done.stdout.splitlines():
        token = raw.strip()
        if _is_offerable(token) and token not in udids:
            udids.append(token)
    return udids


def _is_offered(entry: dp_devicectl.ListedDevice) -> bool:
    """Whether `entry` is a physical iPhone, iPad or Apple TV, as far as devicectl says.

    A field an older devicectl does not send is no reason to leave a device out.
    """
    if (entry.reality or "").lower() == _SIMULATED:
        return False
    return entry.platform is None or entry.platform.lower() in _PLATFORMS


def _paired(listing: dp_devicectl.Listing, seen: set[str]) -> list[DiscoveredDevice]:
    """The devices offered from devicectl's list, each once.

    Every identifier in the list is added to `seen`, those of an entry left out included.
    """
    found = []
    for entry in listing:
        udid = preferred_udid(entry.identifiers)
        names = tuple(sorted(filter(_is_id, entry.identifiers)))
        lowered = {name.lower() for name in names}
        repeated = not seen.isdisjoint(lowered)
        seen |= lowered
        if udid is None or repeated or not _is_offered(entry):
            continue
        found.append(
            DiscoveredDevice(
                udid=udid,
                model=entry.model,
                developer_mode=entry.developer_mode,
                route=recommended_route(entry.model),
                source="devicectl",
                identifiers=names,
            )
        )
    return found


def _attached(udids: Iterable[str], seen: set[str]) -> list[DiscoveredDevice]:
    """idevice_id's devices that `seen` does not hold already."""
    return [
        DiscoveredDevice(
            udid=udid,
            model=None,
            developer_mode=None,
            route=recommended_route(None),
            source="idevice_id",
            identifiers=(udid,),
        )
        for udid in udids
        if udid.lower() not in seen
    ]


def discover_devices(
    *,
    runner: dp_devicectl.Runner,
    locate: dp_idevice.Locator,
    path_env: str | None,
    extra_dirs: Sequence[str] = dp_idevice.HOMEBREW_DIRS,
    configured: Path | None = None,
) -> tuple[list[DiscoveredDevice], bool, str | None, str | None]:
    """Discover paired and USB devices via devicectl and idevice_id.

    `configured` is the config's own `idevicecrashreport`, whose folder is looked in first.

    :returns: `(devices, devicectl_ok, idevicecrashreport_path, idevice_id_path)`.
    """
    with tempfile.TemporaryDirectory(prefix="dp-discover-") as tmp:
        listing = dp_devicectl.list_devices(
            json_output=Path(tmp) / "devices.json",
            timeout_seconds=_DISCOVERY_TIMEOUT_S,
            runner=runner,
        )
    seen: set[str] = set()
    found = _paired(listing or (), seen)
    idevice_bin = locate(configured)
    idevice_id_bin = find_idevice_id(
        idevice_bin, path_env=path_env, extra_dirs=extra_dirs
    )
    if idevice_id_bin is not None:
        found += _attached(_discover_idevice_id(idevice_id_bin, runner), seen)
    return found, listing is not None, idevice_bin, idevice_id_bin


def safe_folder_name(udid: str) -> str:
    """Turn a UDID into a safe single directory component."""
    cleaned = _SLUG_CLEAN_RE.sub("_", udid).strip("._-")
    return cleaned or "device"

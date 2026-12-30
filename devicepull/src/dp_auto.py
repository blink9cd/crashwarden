"""The auto route: devicectl first, then idevicecrashreport when devicectl does not copy.

An iPhone copies through devicectl only while Developer Mode is on, and through
idevicecrashreport without it (where the network try can fail where devicectl's does not),
so `route = "auto"` lets the user switch Developer Mode without editing the config. Any
devicectl failure (Developer Mode off, not reached, a timeout, a copy error) falls back to
idevicecrashreport, in its own USB-then-network order; success on either is the device's.

When both fail, the stored reason names all three tries, `devicectl: <line>;
idevicecrashreport: over USB: <line>; over the network: <line>`, each line spelled out
(`dp_state.shown`) and clipped to an equal share (`HALF_CHARS`) of
`dp_state.MAX_REASON_CHARS`, so no half is lost to the reason's own clip. A copy that
needed the fallback keeps devicectl's line for the run's output.

The tries are handed in as thunks, so this module needs nothing from `dp_run`.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from dataclasses import dataclass

import dp_devicectl
import dp_state
from dp_config import ROUTE_AUTO, ROUTE_DEVICECTL, ROUTE_IDEVICECRASHREPORT
from dp_idevice import NAME as IDEVICE_NAME
from dp_idevice import Pulled

DEVICECTL_NAME = "devicectl"
_DEVICECTL_LEAD = f"{DEVICECTL_NAME}: "
_IDEVICE_LEAD = f"; {IDEVICE_NAME}: "
_USB_LEAD = "over USB: "
_NETWORK_LEAD = "; over the network: "
#: The routes whose run reads devicectl's list, and those that locate idevicecrashreport.
DEVICECTL_ROUTES = frozenset({ROUTE_DEVICECTL, ROUTE_AUTO})
IDEVICE_ROUTES = frozenset({ROUTE_IDEVICECRASHREPORT, ROUTE_AUTO})
#: Each of the three lines' share of the reason, after the fixed words around them.
HALF_CHARS = (
    dp_state.MAX_REASON_CHARS
    - len(_DEVICECTL_LEAD + _IDEVICE_LEAD + _USB_LEAD + _NETWORK_LEAD)
) // 3


@dataclass(frozen=True)
class AutoPulled:
    """The copy the auto route made, the route that made it, and devicectl's fallback line."""

    pulled: Pulled
    #: The route that copied; None when neither did.
    via: str | None
    #: devicectl's reason when idevicecrashreport copied in its place; None otherwise.
    fallback: str | None = None


def clip(text: str, limit: int) -> str:
    """`text` spelled out, cut to at most `limit` characters, ending `...` when cut."""
    whole = dp_state.shown(text)
    if len(whole) <= limit:
        return whole
    return whole[: limit - len(dp_state.CLIPPED_MARK)] + dp_state.CLIPPED_MARK


def joined_reason(devicectl: str, idevice: Pulled) -> str:
    """The reason when both routes failed: devicectl's line, then idevicecrashreport's.

    idevicecrashreport's two tries are each clipped on their own when it ran; a reason of
    its own (its executable not found) stands as one line.
    """
    if len(idevice.errors) == 2:
        usb, network = idevice.errors
        second = f"{_USB_LEAD}{clip(usb, HALF_CHARS)}{_NETWORK_LEAD}{clip(network, HALF_CHARS)}"
    else:
        second = clip(idevice.error or "", 2 * HALF_CHARS)
    return f"{_DEVICECTL_LEAD}{clip(devicectl, HALF_CHARS)}{_IDEVICE_LEAD}{second}"


def copy_auto(
    try_devicectl: Callable[[], Pulled], try_idevice: Callable[[], Pulled]
) -> AutoPulled:
    """Copy through devicectl, else through idevicecrashreport; which one, and why."""
    first = try_devicectl()
    if first.folder is not None:
        return AutoPulled(first, DEVICECTL_NAME)
    reason = first.error or ""
    second = try_idevice()
    if second.folder is not None:
        fallback = clip(reason, dp_devicectl.MAX_LINE_CHARS)
        return AutoPulled(second, IDEVICE_NAME, fallback)
    failed = dataclasses.replace(second, error=joined_reason(reason, second))
    return AutoPulled(failed, None)


def by_route(
    route: str, try_devicectl: Callable[[], Pulled], try_idevice: Callable[[], Pulled]
) -> AutoPulled:
    """Copy by `route`; only the auto route names which route copied."""
    if route == ROUTE_AUTO:
        return copy_auto(try_devicectl, try_idevice)
    if route == ROUTE_IDEVICECRASHREPORT:
        return AutoPulled(try_idevice(), None)
    return AutoPulled(try_devicectl(), None)


def doctor_check(
    routes: frozenset[str], *, devicectl: bool, idevice: bool
) -> tuple[str, str] | None:
    """The doctor check `(status, detail)` for the auto route, or None when no device uses it.

    `routes` are the switched-on devices' routes; `devicectl` and `idevice` say whether
    each tool answered. Neither fails, since no copy could run; one alone warns that the
    device has no fallback.
    """
    if ROUTE_AUTO not in routes:
        return None
    if devicectl and idevice:
        return "ok", "both routes available: devicectl first, idevicecrashreport second"
    if devicectl or idevice:
        missing = IDEVICE_NAME if devicectl else DEVICECTL_NAME
        return "warn", f"only one route available: {missing} is missing, so no fallback"
    return "fail", "neither devicectl nor idevicecrashreport is available"

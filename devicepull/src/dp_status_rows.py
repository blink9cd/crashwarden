"""The rows `--mode status --format json` leads with: one per device, then the last pull.

They are there whatever the verdict (`dp_status`), since a client lists the devices from them.

Importing this module puts the shared libraries on `sys.path` first, through `dp_libs`, so
it imports alone as well as from the tool or the suite.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from types import MappingProxyType

import dp_libs

dp_libs.install(Path(__file__).resolve())

import cw_status  # noqa: E402 - findable only after dp_libs.install
import dp_device_type  # noqa: E402 - as above
from dp_config import Device  # noqa: E402 - as above
from dp_state import RunRecord, read_last_run, read_time, recorded_types  # noqa: E402 - as above

#: The label of the row giving the newest copy; it starts unlike "device ", so a client
#: never reads it as a device's switch.
LAST_PULL_LABEL = "last pull"
#: The last pull's value when no device counted has ever been copied.
NEVER_PULLED = "never"


def device_rows(
    devices: Sequence[Device], types: Mapping[str, str] = MappingProxyType({})
) -> tuple[cw_status.Row, ...]:
    """One status row per device, in config order: `device <id>`, `on|off <route>`.

    The value ends with a space and a label when the device has one: its config `name`,
    else its type from `types`, cleaned by `dp_device_type.clean_label`. A client (a
    menu-bar app, say) lists devices from these rows and accepts exactly two strings per
    row, so their shape is a contract, not a format to tidy: the route is one word, and
    the label all the rest.
    """
    return tuple(_device_row(device, types) for device in devices)


def _device_row(device: Device, types: Mapping[str, str]) -> cw_status.Row:
    """One device's row: its switch, its route, and its label when it has one."""
    value = f"{'on' if device.enabled else 'off'} {device.route}"
    label = dp_device_type.clean_label(device.name or types.get(device.id))
    return (f"device {device.id}", value if label is None else f"{value} {label}")


def last_pull_row(devices: Sequence[Device], record: RunRecord | None) -> cw_status.Row:
    """The `last pull` row: the newest last success among the devices counted, or never.

    The devices counted are those switched on in the config, or every configured device
    when none is on, so a switched-off agent or device still has a last pull. The value
    is the record's own text for that success (local time with its offset, as a run
    writes it), compared by instant; a time that cannot be read is passed over. It never
    names a device: it is the last pull overall.
    """
    counted = [device.id for device in devices if device.enabled] or [
        device.id for device in devices
    ]
    entries = record.devices if record is not None else {}
    copies = [
        (moment, text)
        for text in (entries[key].last_success for key in counted if key in entries)
        if text is not None and (moment := read_time(text)) is not None
    ]
    newest = max(copies)[1] if copies else NEVER_PULLED
    return (LAST_PULL_LABEL, newest)


def _last_pull_rows(
    devices: Sequence[Device], state: Path
) -> tuple[cw_status.Row, ...]:
    """The `last pull` row from the record in `state`; none when it cannot be read.

    An unreadable or malformed record is unknown, not never, so the row is left out and
    a client shows no time; the verdict, which reads the record itself, says what is wrong.
    No configured device (no config, or one that does not load) leaves it out too: there
    is nothing it could be the last pull of.
    """
    if not devices:
        return ()
    try:
        read = read_last_run(state)
    except OSError:
        return ()
    if read.malformed:
        return ()
    return (last_pull_row(devices, read.record),)


def every_row(devices: Sequence[Device], state: Path) -> tuple[cw_status.Row, ...]:
    """One row per device, then the last pull, from the config and the record in `state`."""
    return device_rows(devices, recorded_types(state)) + _last_pull_rows(devices, state)

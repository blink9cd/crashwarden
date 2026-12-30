"""`--mode snooze`, `unsnooze`, and `reset-snoozes`: devicepull.py's handlers, beside it.

Each prints one line on stdout either way, for a client (the menu-bar app) that reads only
stdout: `<id>: snoozed until <end>`, `<id>: unsnoozed` or `<id>: not snoozed`, exit 0; a
refusal is `snooze: <reason>` (or `unsnooze: ...`) on stdout and stderr, exit 2, with
nothing written. An id no device has is refused naming each configured device by its
label (its `name`, else its recorded type, else its route) and the last characters of its
id only, so the refusal never prints an identifier in full, nor echoes the one given.

`reset-snoozes` takes no id and needs no config: it moves a snooze file that cannot be used
aside and prints `snoozes: reset; the old file is kept as <name>`, or `snoozes: nothing to
reset`, exit 0 either way.

Importing this module needs the shared libraries on `sys.path`, as `dp_status` puts them.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TextIO

import dp_config
import dp_device_type
import dp_snooze
import dp_state

SNOOZE, UNSNOOZE, RESET = "snooze", "unsnooze", "reset-snoozes"
#: The modes `handle` runs.
MODES = (SNOOZE, UNSNOOZE, RESET)
EXIT_OK = 0
EXIT_USAGE = 2
#: The id characters a refusal shows, after an ellipsis, as the menu-bar app shows them.
SHOWN_ID_CHARS = 4
ELLIPSIS = "\N{HORIZONTAL ELLIPSIS}"


@dataclass(frozen=True)
class SnoozeRequest:
    """What one snooze or unsnooze was asked: the mode, the id, and the days (or None)."""

    mode: str
    device_id: str | None
    days: int | None


@dataclass(frozen=True)
class Place:
    """Where and when it runs: the config, the state folder, home, the time, the streams."""

    config_path: Path
    state: Path
    home: Path
    now: datetime
    out: TextIO
    err: TextIO


def _refuse(mode: str, reason: str, place: Place) -> int:
    """Say a refusal on stdout, which a client reads, and on stderr; exit 2."""
    clean = dp_state.shown(reason)
    print(f"{mode}: {clean}", file=place.out)
    print(f"devicepull: {clean}", file=place.err)
    return EXIT_USAGE


def _record(state: Path) -> dp_state.RunRecord | None:
    """The run record, or None when there is none or it cannot be read.

    A snooze needs it only for the last success, which decides whether a standing snooze
    keeps its start, so a record that cannot be read is taken as no copy.
    """
    try:
        return dp_state.read_last_run(state).record
    except OSError:
        return None


def _named(device: dp_config.Device, types: Mapping[str, str]) -> str:
    """A device as a refusal names it: its label or route, then its id's last characters."""
    label = dp_device_type.clean_label(device.name or types.get(device.id))
    return f"{label or device.route} ({ELLIPSIS}{device.id[-SHOWN_ID_CHARS:]})"


def _unknown(config: dp_config.Config, place: Place) -> str:
    """The refusal of an id no device has, naming every configured device."""
    types = dp_state.recorded_types(place.state)
    names = ", ".join(_named(device, types) for device in config.devices)
    return f"no device has that id; the config names {names or 'no device'}"


def _act(request: SnoozeRequest, device_id: str, place: Place) -> str:
    """Snooze or unsnooze `device_id`; the line saying what was done."""
    if request.mode == UNSNOOZE:
        return f"{device_id}: {dp_snooze.unsnooze(place.state, device_id)}"
    record = _record(place.state)
    entry = record.devices.get(device_id) if record is not None else None
    made = dp_snooze.snooze(
        place.state,
        device_id,
        request.days or dp_snooze.DEFAULT_DAYS,
        place.now,
        last_success=entry.last_success if entry is not None else None,
    )
    return f"{device_id}: snoozed until {made.until}"


def _reset(place: Place) -> int:
    """Move an unusable snooze file aside: exit 0 done or not needed, 2 not moved."""
    try:
        kept = dp_snooze.reset(place.state, place.now)
    except OSError as exc:
        return _refuse(RESET, str(exc), place)
    done = (
        "nothing to reset" if kept is None else f"reset; the old file is kept as {kept}"
    )
    print(f"snoozes: {dp_state.shown(done)}", file=place.out)
    return EXIT_OK


def handle(request: SnoozeRequest, place: Place) -> int:
    """Validate, then snooze or unsnooze one device, or reset: exit 0, or 2 refused."""
    if request.mode == RESET:
        return _reset(place)
    if request.device_id is None:
        return _refuse(request.mode, "needs --id", place)
    days = request.days
    if days is not None and not dp_snooze.MIN_DAYS <= days <= dp_snooze.MAX_DAYS:
        span = f"{dp_snooze.MIN_DAYS} to {dp_snooze.MAX_DAYS}"
        return _refuse(request.mode, f"--days takes {span}", place)
    try:
        config = dp_config.load_config(place.config_path, home=place.home)
        if request.device_id not in {device.id for device in config.devices}:
            return _refuse(request.mode, _unknown(config, place), place)
        line = _act(request, request.device_id, place)
    except (dp_config.ConfigError, OSError) as exc:
        return _refuse(request.mode, str(exc), place)
    print(dp_state.shown(line), file=place.out)
    return EXIT_OK

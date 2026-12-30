"""The device list a program shows: each device, its last pull, and what to do about it."""

from __future__ import annotations

from pathlib import Path
from typing import Final

import dp_config
import dp_device_type
import dp_folder
import dp_problem
import dp_state

_ID_TAIL: Final = 4


def label(device: dp_config.Device, device_type: str | None) -> str:
    """The device's `name`, else its recorded type, else the end of its id."""
    named = dp_device_type.clean_label(device.name or device_type)
    # The id check refuses only control characters, so its tail is cleaned as a label is.
    tail = "".join(filter(dp_device_type.is_plain, device.id[-_ID_TAIL:]))
    return named or f"Device ending {tail}"


def _problem(
    device: dp_config.Device, error: str | None, failure: str | None, home: Path
) -> str | None:
    """What is wrong with `device`, in plain words: its folder now, else its last try.

    A switched-off device's folder is not looked at, since it may be gone on purpose.
    """
    if device.enabled:
        folder = dp_folder.problem(device.destination, home)
        if folder is not None:
            return dp_state.shown(folder)
    return dp_problem.sentence(error, failure)


def _row(
    device: dp_config.Device, record: dp_state.DeviceRecord | None, home: Path
) -> dict[str, object]:
    """One device's object, with nulls where nothing has been recorded.

    The record is read as untrusted, so its failure is spelled out as status shows it.
    """
    recorded = record.error if record else None
    error = None if recorded is None else dp_state.shown(recorded)
    return {
        "id": device.id,
        "label": label(device, record.device_type if record else None),
        "enabled": device.enabled,
        "route": device.route,
        "destination": str(device.destination),
        "last_attempt": record.last_attempt if record else None,
        "last_success": record.last_success if record else None,
        "files_added": record.files_added if record else 0,
        "problem": _problem(device, error, record.failure if record else None, home),
        "detail": error,
    }


def listing(
    config: dp_config.Config,
    state: Path,
    *,
    home: Path,
    running: bool | None,
    agent: str,
) -> dict[str, object]:
    """The `devices` answer; a missing or malformed record lists every device untried.

    `home` is the home folder whose shared devices folder a run makes folders again in.

    :raises OSError: the run record is there but cannot be read.
    """
    record = dp_state.read_last_run(state).record
    known = record.devices if record is not None else {}
    return {
        "ok": True,
        "running": running,
        "agent": agent,
        "devices": [
            _row(device, known.get(device.id), home) for device in config.devices
        ],
    }

"""Wake crashkeep after a pull, by replacing one file at the top of the folder it watches."""

from __future__ import annotations

from pathlib import Path

import dp_libs

dp_libs.install(Path(__file__).resolve(), ("atomic_write", "cw_devices"))

import atomic_write  # noqa: E402 - found only once dp_libs.install above has run
import cw_devices  # noqa: E402 - as above

_MARKER_MODE = 0o600


def wake(home: Path, destination: Path, stamp: str) -> str | None:
    """Replace the marker when `destination` is in the shared folder; a warning, or None.

    A failure is only a warning: crashkeep's daily run takes the files anyway.
    """
    if destination.parent != cw_devices.devices_root(home):
        return None
    try:
        atomic_write.replace_bytes(
            cw_devices.marker_path(home), f"{stamp}\n".encode(), mode=_MARKER_MODE
        )
    except OSError as exc:
        return f"crashkeep could not be told of new reports: {exc}"
    return None

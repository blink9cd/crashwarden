"""What status reads about snoozes: each one, the snooze file's own problem, and the labels.

A snooze file that is malformed, or cannot be read at all, honors no snooze, and its problem
is an attention line, so a device's staleness is never hidden by accident. While it stands,
status also carries `FILE_ROW`, from which a client offers to reset the snoozes
(`dp_snooze.reset`); a client that does not know the row passes over it.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import dp_device_type
from dp_config import Device
from dp_snooze import Snooze, SnoozeRead, read_snoozes
from dp_state import recorded_types

#: The JSON row while the snooze file is unusable. Its label does not start as a device's
#: `snooze <id>` row does, so no client takes it for a device.
FILE_ROW: Final = ("snoozes", "unusable")
#: The attention line of a snooze file that does not parse.
SNOOZE_MALFORMED: Final = (
    "the snooze file is malformed, so no snooze is honored; reset the snoozes to move it "
    "aside"
)


def snooze_unreadable(exc: OSError) -> str:
    """The attention line of a snooze file that cannot be read."""
    return (
        f"the snooze file cannot be read ({exc}), so no snooze is honored; reset the "
        "snoozes to move it aside"
    )


@dataclass(frozen=True)
class SnoozeView:
    """What status reads for snoozes: each snooze, the file's problem if any, the labels."""

    snoozes: Mapping[str, Snooze]
    problem: str | None
    labels: Mapping[str, str]


def snooze_view(devices: Sequence[Device], state: Path) -> SnoozeView:
    """The snoozes in `state` and each device's label, for status's facts.

    The labels are the devices' `name`, else their recorded type, cleaned as the rows' are.
    """
    problem = None
    try:
        read = read_snoozes(state)
    except OSError as exc:
        read, problem = SnoozeRead(), snooze_unreadable(exc)
    types = recorded_types(state)
    labels = {
        device.id: label
        for device in devices
        if (label := dp_device_type.clean_label(device.name or types.get(device.id)))
    }
    if read.malformed:
        problem = SNOOZE_MALFORMED
    return SnoozeView(read.snoozes, problem, labels)

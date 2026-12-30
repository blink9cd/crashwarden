"""`--mode set-device`: devicepull.py's handler, kept beside it.

It prints one line on stdout either way, for a client (the menu-bar app) that reads only
stdout: `<id>: on` or `<id>: off`, exit 0; a refusal is `set-device: <reason>` on stdout
and `devicepull: <reason>` on stderr, exit 2.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

import dp_edit
import dp_state
import dp_switch

EXIT_OK = 0
EXIT_USAGE = 2
#: The two words `--enabled` takes, on first: set-device refuses any other.
SWITCH_WORDS = ("true", "false")


@dataclass(frozen=True)
class Place:
    """Where it runs: the config, the state folder holding its lock, and home."""

    config_path: Path
    state: Path
    home: Path


def refuse(reason: str, out: TextIO, err: TextIO) -> int:
    """Report a refused set-device on stdout, which a client program reads, and stderr."""
    clean = dp_state.shown(reason)
    print(f"set-device: {clean}", file=out)
    print(f"devicepull: {clean}", file=err)
    return EXIT_USAGE


def set_device(
    place: Place, device_id: str | None, word: str | None, out: TextIO, err: TextIO
) -> int:
    """Switch one device in the config, in place: `<id>: on|off`, exit 0; else exit 2.

    Only the device's `enabled` line changes, and nothing is written unless the edited
    text parses with the device reading back as asked. `dp_edit.apply` holds the config's
    lock throughout, and reads the file back once more after the write.
    """
    if device_id is None or word is None:
        return refuse("needs --id and --enabled", out, err)
    if word not in SWITCH_WORDS:
        return refuse("--enabled takes true or false", out, err)
    enabled = word == SWITCH_WORDS[0]
    try:
        dp_edit.apply(
            place.config_path,
            place.state,
            lambda text: dp_switch.set_enabled(text, device_id, enabled),
            home=place.home,
        )
    except dp_switch.SwitchError as exc:
        return refuse(str(exc), out, err)
    print(f"{dp_state.shown(device_id)}: {'on' if enabled else 'off'}", file=out)
    return EXIT_OK

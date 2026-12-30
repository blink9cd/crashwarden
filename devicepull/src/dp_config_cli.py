"""`--mode show-config` and `--mode set-config`: devicepull.py's config-reading and editing handlers.

`show-config` is read-only and never creates or modifies files; when no config exists it
reports defaults and `configured: false`. `set-config` validates `--daily-at HH:MM` against
`dp_config`'s rules and updates (or creates, privately at mode `0600`) `daily_at` under
`config.lock`, preserving comments and all `[[devices]]` tables.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final, TextIO

import dp_config
import dp_edit
import dp_state
from dp_switch import SwitchError

SHOW_CONFIG: Final = "show-config"
SET_CONFIG: Final = "set-config"
#: The modes `handle` runs.
MODES: Final = (SHOW_CONFIG, SET_CONFIG)
EXIT_OK: Final = 0
EXIT_USAGE: Final = 2


@dataclass(frozen=True)
class Place:
    """Where the config modes run: config path, state folder, home, and output streams."""

    config_path: Path
    state: Path
    home: Path
    out: TextIO
    err: TextIO


def format_daily_at(calendar: Mapping[str, int]) -> str:
    """Format a launchd `StartCalendarInterval` mapping as `"HH:MM"`."""
    return f"{calendar['Hour']:02d}:{calendar['Minute']:02d}"


def _refuse(mode: str, reason: str, form: str, place: Place) -> int:
    """Report a refusal as JSON or text on stdout and as a line on stderr; exit 2."""
    if form == "json":
        print(json.dumps({"ok": False, "error": reason}), file=place.out)
    else:
        print(f"{mode}: {reason}", file=place.out)
    print(f"devicepull: {reason}", file=place.err)
    return EXIT_USAGE


def _show_config(place: Place, form: str) -> int:
    """Report the current config or defaults when no config file exists."""
    if not place.config_path.exists() and not place.config_path.is_symlink():
        default_daily = format_daily_at(dp_config.DEFAULT_DAILY_AT)
        if form == "json":
            payload = {
                "configured": False,
                "config_path": str(place.config_path),
                "defaults": {"daily_at": default_daily},
                "device_count": 0,
            }
            print(json.dumps(payload), file=place.out)
        else:
            print(
                f"devicepull: config: {dp_state.shown(str(place.config_path))} (not configured)",
                file=place.out,
            )
            print(f"devicepull: daily_at: {default_daily} (default)", file=place.out)
            print("devicepull: devices: 0", file=place.out)
        return EXIT_OK
    config = dp_config.load_config(place.config_path, home=place.home)
    daily = format_daily_at(config.daily_at)
    if form == "json":
        payload = {
            "configured": True,
            "config_path": str(place.config_path),
            "daily_at": daily,
            "device_count": len(config.devices),
        }
        print(json.dumps(payload), file=place.out)
    else:
        print(
            f"devicepull: config: {dp_state.shown(str(place.config_path))}",
            file=place.out,
        )
        print(f"devicepull: daily_at: {daily}", file=place.out)
        print(f"devicepull: devices: {len(config.devices)}", file=place.out)
    return EXIT_OK


def _set_config(place: Place, daily_at: str | None, form: str) -> int:
    """Update top-level `daily_at` atomically under `config.lock`, creating if absent."""
    if daily_at is None:
        return _refuse(SET_CONFIG, "needs --daily-at", form, place)
    dp_edit.apply(
        place.config_path,
        place.state,
        lambda text: dp_edit.set_daily_at(text, daily_at),
        home=place.home,
        create=True,
    )
    if form == "json":
        payload = {
            "ok": True,
            "config_path": str(place.config_path),
            "daily_at": daily_at,
        }
        print(json.dumps(payload), file=place.out)
    else:
        print(f"devicepull: daily_at set to {daily_at}", file=place.out)
    return EXIT_OK


def handle(mode: str, place: Place, *, daily_at: str | None, form: str) -> int:
    """Run `show-config` or `set-config`, returning `EXIT_OK` or `EXIT_USAGE`."""
    try:
        if mode == SHOW_CONFIG:
            return _show_config(place, form)
        return _set_config(place, daily_at, form)
    except (SwitchError, dp_config.ConfigError, OSError) as exc:
        return _refuse(mode, dp_state.shown(str(exc)), form, place)

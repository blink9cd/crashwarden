"""devicepull's config file: where it lives, how it is parsed, and its destinations.

The file is TOML: four optional settings, `stale_days`, `timeout_seconds`,
`idevicecrashreport` (that executable's absolute path, else it is searched for at run
time) and `daily_at` (the agent's daily run as `"HH:MM"`, baked into its plist at install),
and one `[[devices]]` table per device (a config may hold none) with `id` (the identifier
`devicectl` and `idevicecrashreport` take), `destination` (the folder its crash logs land
in, flat), and an optional `route`: `devicectl` (the default), `idevicecrashreport`, or
`auto` (devicectl, then idevicecrashreport when it fails), and an optional `enabled` (a
boolean, default true; false switches the device off), and an optional `name` (1 to 40
characters with no control character), the label the device shows in status and its JSON in
place of its recorded type. A path starting `~/` is under the home folder; any other
relative path is relative to the config file's own folder, which is what lets a sample
config run from anywhere.

Importing it puts the shared libraries on `sys.path` first, through `dp_libs`, for
`launchd_agent`'s `"HH:MM"` parser, so the module imports alone as well as from the tool.
"""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Final

import dp_libs

dp_libs.install(Path(__file__).resolve())

import atomic_write  # noqa: E402 - findable only after dp_libs.install
import launchd_agent  # noqa: E402 - as above

SUITE = "crashwarden"
APP = "devicepull"
CONFIG_NAME = "devicepull.toml"
#: Upper bound on config file bytes read from disk.
MAX_CONFIG_BYTES = 1024 * 1024
DEFAULT_STALE_DAYS = 7
DEFAULT_TIMEOUT_SECONDS = 90
#: Ten years: beyond any useful warning, and well inside what a timedelta holds.
MAX_STALE_DAYS = 3650
#: An hour: far beyond the seconds a reachable device takes, so a larger value is a typo.
MAX_TIMEOUT_SECONDS = 3600
#: The longest `name`: short enough for one row's title in a client such as a menu-bar app.
MAX_NAME_LENGTH = 40
#: A UDID is 25 or 40 characters and a device name is short; a longer id is not one.
MAX_ID_LENGTH = 256
#: Copies through `xcrun devicectl`: an Apple TV, or an iPhone or iPad in Developer Mode.
ROUTE_DEVICECTL = "devicectl"
#: Copies through libimobiledevice's lockdown crash-report service: no Developer Mode.
ROUTE_IDEVICECRASHREPORT = "idevicecrashreport"
#: devicectl first, then idevicecrashreport when devicectl does not copy (`dp_auto`).
ROUTE_AUTO = "auto"
ROUTES = (ROUTE_DEVICECTL, ROUTE_IDEVICECRASHREPORT, ROUTE_AUTO)
#: The agent's daily run when the config names none: 12:40 local time.
DEFAULT_DAILY_AT: Final = MappingProxyType({"Hour": 12, "Minute": 40})
_KEYS = frozenset(
    {"stale_days", "timeout_seconds", "idevicecrashreport", "daily_at", "devices"}
)
_DEVICE_KEYS = frozenset({"id", "destination", "route", "enabled", "name"})
#: Code points below this are C0 control characters, which no id or path should carry.
_CONTROL_LIMIT = 0x20
_DELETE = "\x7f"


class ConfigError(Exception):
    """The config is missing, unreadable or invalid; the message says which and how to fix it."""


@dataclass(frozen=True)
class Device:
    """One device to copy from, and the folder its crash logs land in."""

    id: str
    destination: Path
    #: How it is copied: one of `ROUTES`.
    route: str = ROUTE_DEVICECTL
    #: False switches the device off: a run skips it and status does not judge it.
    enabled: bool = True
    #: The user's label for it, shown in place of its recorded type; None when unset.
    name: str | None = None


@dataclass(frozen=True)
class Config:
    """A validated config: the devices, `()` when it names none, and the settings."""

    devices: tuple[Device, ...]
    stale_days: int
    timeout_seconds: int
    #: The configured idevicecrashreport executable; None means search for it at run time.
    idevicecrashreport: Path | None = None
    #: The agent's daily run as a launchd `StartCalendarInterval`, read at install.
    daily_at: dict[str, int] = field(default_factory=lambda: dict(DEFAULT_DAILY_AT))


def _xdg_dir(env: Mapping[str, str], var: str, fallback: Path) -> Path:
    """Return `Path(env[var])` when set and absolute, else `fallback`."""
    raw = env.get(var, "")
    if raw:
        candidate = Path(raw)
        if candidate.is_absolute():
            return candidate
    return fallback


def default_config_path(env: Mapping[str, str], home: Path) -> Path:
    """`$XDG_CONFIG_HOME/crashwarden/devicepull.toml`, else under `<home>/.config`."""
    return _xdg_dir(env, "XDG_CONFIG_HOME", home / ".config") / SUITE / CONFIG_NAME


def default_state_dir(env: Mapping[str, str], home: Path) -> Path:
    """`$XDG_STATE_HOME/devicepull`, else `<home>/.local/state/devicepull`."""
    return _xdg_dir(env, "XDG_STATE_HOME", home / ".local" / "state") / APP


def _resolve(text: str, *, home: Path, base: Path) -> Path:
    """`~` and `~/...` under `home`; another relative path under `base`; absolute as is."""
    if text == "~":
        return home
    if text.startswith("~/"):
        return home / text[2:]
    path = Path(text)
    return path if path.is_absolute() else base / path


def _has_control(text: str) -> bool:
    """True when `text` holds a C0 control character or DEL."""
    return any(ord(c) < _CONTROL_LIMIT or c == _DELETE for c in text)


def _setting(data: Mapping[str, object], key: str, default: int, ceiling: int) -> int:
    """The positive integer at `key`, at most `ceiling`, else ConfigError."""
    value = data.get(key, default)
    if (
        isinstance(value, bool)
        or not isinstance(value, int)
        or not 0 < value <= ceiling
    ):
        raise ConfigError(f"`{key}` must be a whole number from 1 to {ceiling}")
    return value


def check_id(value: object) -> str:
    """`value` as a device's id: non-empty, short, no control character, no leading dash.

    :raises ConfigError: it is none of an id, so it may not reach a command or a path.
    """
    if (
        not isinstance(value, str)
        or not value
        or len(value) > MAX_ID_LENGTH
        or _has_control(value)
    ):
        raise ConfigError(
            f"each device's `id` must be a non-empty string of at most {MAX_ID_LENGTH} "
            "characters with no control character"
        )
    if value.startswith("-"):
        # devicectl would read it as an option rather than as the identifier.
        raise ConfigError("a device `id` may not start with '-'")
    return value


def _device(table: object, *, home: Path, base: Path) -> Device:
    """One `[[devices]]` table, validated."""
    if not isinstance(table, dict):
        raise ConfigError("`devices` must be a list of tables")
    unknown = sorted(set(table) - _DEVICE_KEYS)
    if unknown:
        raise ConfigError(f"unknown key(s) in a device: {', '.join(unknown)}")
    device_id = check_id(table.get("id"))
    destination = table.get("destination")
    if not isinstance(destination, str) or not destination or _has_control(destination):
        raise ConfigError(
            f"device {device_id!r}: `destination` must be a non-empty path with no "
            "control character"
        )
    enabled = table.get("enabled", True)
    if not isinstance(enabled, bool):
        raise ConfigError(f"device {device_id!r}: `enabled` must be true or false")
    return Device(
        device_id,
        _resolve(destination, home=home, base=base),
        _route(table, device_id),
        enabled,
        _name(table, device_id),
    )


def _name(table: Mapping[str, object], device_id: str) -> str | None:
    """The table's optional `name`: 1 to 40 characters, no control character."""
    value = table.get("name")
    if value is None:
        return None
    if (
        not isinstance(value, str)
        or not 0 < len(value) <= MAX_NAME_LENGTH
        or not value.strip()
        or _has_control(value)
    ):
        raise ConfigError(
            f"device {device_id!r}: `name` must be a string of 1 to {MAX_NAME_LENGTH} "
            "characters with no control character"
        )
    return value


def _route(table: Mapping[str, object], device_id: str) -> str:
    """The table's `route`, `devicectl` when absent, else ConfigError."""
    value = table.get("route", ROUTE_DEVICECTL)
    if not isinstance(value, str) or value not in ROUTES:
        raise ConfigError(
            f"device {device_id!r}: `route` must be one of: {', '.join(ROUTES)}"
        )
    return value


def _executable(data: Mapping[str, object], *, home: Path) -> Path | None:
    """The `idevicecrashreport` setting: an absolute or `~/` path, or None when unset."""
    value = data.get("idevicecrashreport")
    if value is None:
        return None
    if (
        not isinstance(value, str)
        or not value.startswith(("/", "~/"))
        or _has_control(value)
    ):
        raise ConfigError(
            "`idevicecrashreport` must be the executable's absolute path (or a `~/` "
            "path) with no control character"
        )
    return _resolve(value, home=home, base=home)


def _daily_at(data: Mapping[str, object]) -> dict[str, int]:
    """The `daily_at` setting as a calendar interval, the default when absent."""
    value = data.get("daily_at")
    if value is None:
        return dict(DEFAULT_DAILY_AT)
    problem = f'`daily_at` must be a string "HH:MM" on a 24-hour clock, not {value!r}'
    if not isinstance(value, str):
        raise ConfigError(problem)
    try:
        return launchd_agent.parse_daily_at(value)
    except ValueError as exc:
        raise ConfigError(problem) from exc


def _devices(value: object, *, home: Path, base: Path) -> tuple[Device, ...]:
    """The `devices` list, each id named once; none, or no key, is a config with no device."""
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ConfigError("`devices` must be a list of [[devices]] tables")
    devices = tuple(_device(table, home=home, base=base) for table in value)
    ids = [device.id for device in devices]
    for device_id in ids:
        if ids.count(device_id) > 1:
            raise ConfigError(f"device {device_id!r} is named more than once")
    return devices


def _load_toml(text: str) -> dict[str, object]:
    """Parse TOML, turning every failure into ConfigError."""
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"not valid TOML: {exc}") from exc
    except RecursionError:
        # tomllib parses nested arrays and tables recursively, so deep enough nesting
        # exhausts the stack before it can report a decode error.
        raise ConfigError("not valid TOML: nested too deeply") from None


# fuzz-target
def parse_config(text: str, *, home: Path, base: Path) -> Config:
    """Parse and validate config text; relative paths resolve against `base`.

    :raises ConfigError: the text is not TOML, or a key is missing, mistyped or unknown.
    """
    data = _load_toml(text)
    unknown = sorted(set(data) - _KEYS)
    if unknown:
        raise ConfigError(f"unknown key(s): {', '.join(unknown)}")
    return Config(
        devices=_devices(data.get("devices"), home=home, base=base),
        stale_days=_setting(data, "stale_days", DEFAULT_STALE_DAYS, MAX_STALE_DAYS),
        timeout_seconds=_setting(
            data, "timeout_seconds", DEFAULT_TIMEOUT_SECONDS, MAX_TIMEOUT_SECONDS
        ),
        idevicecrashreport=_executable(data, home=home),
        daily_at=_daily_at(data),
    )


def load_config(path: Path, *, home: Path) -> Config:
    """Read and parse the config at `path`.

    :raises ConfigError: the file is missing, unreadable, or invalid.
    """
    try:
        target = path.resolve(strict=True)
        raw = atomic_write.read_bytes_nofollow(target, max_bytes=MAX_CONFIG_BYTES).data
        text = raw.decode("utf-8")
    except FileNotFoundError:
        if path.is_symlink():
            raise ConfigError(f"cannot read {path}: broken symbolic link") from None
        raise ConfigError(
            f"no config at {path}: write one as devicepull.md describes"
        ) from None
    except (OSError, RuntimeError, UnicodeDecodeError) as exc:
        raise ConfigError(f"cannot read {path}: {exc}") from exc
    return parse_config(text, home=home, base=path.parent)


def bad_destinations(config: Config) -> tuple[str, ...]:
    """One line per switched-on device whose destination is not an existing folder.

    Nothing is created here. A run makes a missing folder of devicepull's own again, and
    never one the user chose (`dp_folder`). A switched-off device pulls nothing, so
    its folder is not checked: switching a device off is how one stops pulling into it.
    """
    return tuple(
        f"device {device.id!r}: the destination {device.destination} is not a folder"
        for device in config.devices
        if device.enabled and not device.destination.is_dir()
    )


def check_destinations(config: Config) -> None:
    """Raise ConfigError naming each destination that is not an existing folder."""
    lines = bad_destinations(config)
    if lines:
        raise ConfigError("; ".join(lines))

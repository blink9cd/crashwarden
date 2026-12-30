"""crashsieve's optional config file, and where crashkeep keeps its archive.

The config holds three optional paths: `store` (the known-signature file), `ledger` (the
markdown ledger) and `evidence_root`. `~/` is under the home folder; any other relative path
is relative to the config file's own folder. Command-line options override every key. It
may also hold `daily_at`, the alert agent's daily time as `"HH:MM"`, which install bakes
into the agent; a changed value takes effect only once the agent is reinstalled.
`buckets` names the bucket-rules file (`cs_buckets`), resolved as the paths are; with no
`buckets` key, every report is wild and the output is as it was before buckets existed.
`leads` names sourcewarden's leads file (`cs_leads`), resolved as the paths are; with no
`leads` key, no crash is compared with a sourcewarden lead and the output is unchanged.
It also names crashsieve's state folder and crashkeep's run record, the file the alert agent
watches.
"""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

# The caller puts the shared libraries on sys.path first, through cs_libs.install.
import atomic_write
import cw_windows
import launchd_agent

SUITE = "crashwarden"
CONFIG_NAME = "crashsieve.toml"
#: Far above any config file; a larger file is refused before decoding.
MAX_CONFIG_BYTES = 1024 * 1024
#: The three path keys, in SieveConfig's field order.
_KEYS = ("store", "ledger", "evidence_root")
#: The alert agent's daily time, the one key that is not a path.
_DAILY_AT = "daily_at"
#: The bucket-rules file's key: a path, kept out of `_KEYS` because it follows `daily_at`
#: in SieveConfig's field order.
_BUCKETS = "buckets"
#: sourcewarden's leads file's key: a path, after `buckets` in SieveConfig's field order.
_LEADS = "leads"
_ALL_KEYS = (*_KEYS, _DAILY_AT, _BUCKETS, _LEADS)
#: The alert agent's daily backstop when the config names none, a little after crashkeep's
#: own daily run so it sweeps that run's copies.
DEFAULT_DAILY_AT = {"Hour": 12, "Minute": 15}
#: No file system path can hold this; TOML lets it in through a `\u0000` escape.
_NUL = "\x00"


class ConfigError(Exception):
    """The config is missing when required, unreadable, or invalid."""


@dataclass(frozen=True)
class SieveConfig:
    """The paths crashsieve's config may set, None when unset, and the agent's daily time."""

    store: Path | None
    ledger: Path | None
    evidence_root: Path | None
    #: The alert agent's daily time, as launchd's `StartCalendarInterval` takes it.
    daily_at: dict[str, int] = field(default_factory=lambda: dict(DEFAULT_DAILY_AT))
    #: The bucket-rules file, None when the config names none (every report wild).
    buckets: Path | None = None
    #: sourcewarden's leads file, None when the config names none (no lead is compared).
    leads: Path | None = None


def _xdg_dir(env: Mapping[str, str], var: str, fallback: Path) -> Path:
    """Return `Path(env[var])` when set and absolute, else `fallback`."""
    raw = env.get(var, "")
    if raw:
        candidate = Path(raw)
        if candidate.is_absolute():
            return candidate
    return fallback


def default_config_path(env: Mapping[str, str], home: Path) -> Path:
    """`$XDG_CONFIG_HOME/crashwarden/crashsieve.toml`, else under `<home>/.config`."""
    return _xdg_dir(env, "XDG_CONFIG_HOME", home / ".config") / SUITE / CONFIG_NAME


def resolve(text: str, *, home: Path, base: Path) -> Path:
    """`~/x` under `home`, an absolute path as is, anything else under `base`."""
    if text == "~":
        return home
    if text.startswith("~/"):
        return home / text[2:]
    path = Path(text)
    return path if path.is_absolute() else base / path


def _load_toml(text: str) -> dict[str, object]:
    """Parse TOML text.

    :raises ConfigError: not valid TOML, or nested too deeply to parse.
    """
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"not valid TOML: {exc}") from exc
    except RecursionError:
        # tomllib parses nested arrays and tables recursively, so deep enough nesting
        # exhausts the stack before it can report a decode error.
        raise ConfigError("not valid TOML: nested too deeply") from None


def _optional_path(
    data: dict[str, object], key: str, *, home: Path, base: Path
) -> Path | None:
    """The resolved path under `key`, or None when the key is absent."""
    value = data.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise ConfigError(f"`{key}` must be a non-empty string")
    if _NUL in value:
        raise ConfigError(f"`{key}` holds a NUL character")
    return resolve(value, home=home, base=base)


def _daily_at(data: dict[str, object]) -> dict[str, int]:
    """The `daily_at` time as a calendar interval, or the default when it is absent.

    :raises ConfigError: not an `"HH:MM"` string on a 24-hour clock.
    """
    value = data.get(_DAILY_AT)
    if value is None:
        return dict(DEFAULT_DAILY_AT)
    if not isinstance(value, str):
        raise ConfigError(f'`{_DAILY_AT}` must be an "HH:MM" string')
    try:
        return launchd_agent.parse_daily_at(value)
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc


# fuzz-target
def parse_sieve_config(text: str, *, home: Path, base: Path) -> SieveConfig:
    """Parse config text; relative paths resolve against `base`.

    :raises ConfigError: not TOML, an unknown key, a path key that is not a non-empty
        string or holds a NUL, or a `daily_at` that is not `"HH:MM"`.
    """
    data = _load_toml(text)
    unknown = sorted(set(data) - set(_ALL_KEYS))
    if unknown:
        raise ConfigError(f"unknown key(s): {', '.join(unknown)}")
    store, ledger, evidence = (
        _optional_path(data, key, home=home, base=base) for key in _KEYS
    )
    buckets, leads = (
        _optional_path(data, key, home=home, base=base) for key in (_BUCKETS, _LEADS)
    )
    return SieveConfig(store, ledger, evidence, _daily_at(data), buckets, leads)


def load_sieve_config(path: Path, *, home: Path, required: bool) -> SieveConfig:
    """Read the config at `path`; a missing file is empty unless `required`.

    :raises ConfigError: required and missing, unreadable, or invalid.
    """
    try:
        text = atomic_write.read_bytes_nofollow(
            path, max_bytes=MAX_CONFIG_BYTES
        ).data.decode("utf-8")
    except FileNotFoundError:
        if required:
            raise ConfigError(f"no config at {path}") from None
        return SieveConfig(None, None, None)
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"cannot read {path}: {exc}") from exc
    return parse_sieve_config(text, home=home, base=path.parent)


def _default_archive(env: Mapping[str, str], platform: str) -> Path | None:
    """The archive of a crashkeep config that names none: on Windows alone there is one."""
    local = Path(env.get("LOCALAPPDATA") or "")
    if platform != cw_windows.WINDOWS or not local.is_absolute():
        return None
    return cw_windows.default_archive(local)


def crashkeep_archive(env: Mapping[str, str], home: Path, platform: str) -> Path | None:
    """The archive folder crashkeep's config means, or None when there is no usable one.

    Read directly, not through crashkeep's code, so crashsieve imports nothing of crashkeep's;
    only the `archive` key is needed. `~/` is under the home folder, and a relative path is
    under the config file's own folder. On Windows, by `platform`, a config with no such key
    means crashkeep's default there; no config at all is still no archive.
    """
    path = (
        _xdg_dir(env, "XDG_CONFIG_HOME", home / ".config") / "crashkeep" / "config.toml"
    )
    try:
        text = atomic_write.read_bytes_nofollow(
            path, max_bytes=MAX_CONFIG_BYTES
        ).data.decode("utf-8")
        data = _load_toml(text)
    except (OSError, UnicodeDecodeError, ConfigError):
        return None
    if "archive" not in data:
        return _default_archive(env, platform)
    archive = data["archive"]
    if not isinstance(archive, str) or not archive or _NUL in archive:
        return None
    return resolve(archive, home=home, base=path.parent)


#: crashkeep's own folder name under the state home, and its run record's name.
_CRASHKEEP = "crashkeep"
_CRASHKEEP_LAST_RUN = "last.json"


def _state_home(env: Mapping[str, str], home: Path) -> Path:
    """`$XDG_STATE_HOME`, else `<home>/.local/state`."""
    return _xdg_dir(env, "XDG_STATE_HOME", home / ".local" / "state")


def default_state_dir(env: Mapping[str, str], home: Path) -> Path:
    """The crashsieve state folder: `$XDG_STATE_HOME/crashwarden`, else under `.local/state`.

    It sits beside crashkeep's own state folder and holds the alert record and its lock.
    """
    return _state_home(env, home) / SUITE


def crashkeep_last_run(env: Mapping[str, str], home: Path) -> Path:
    """The crashkeep run record, which it rewrites at the end of every run.

    The default location crashkeep's install bakes into its agent: the alert agent watches
    this file, so it runs once after every crashkeep run.
    """
    return _state_home(env, home) / _CRASHKEEP / _CRASHKEEP_LAST_RUN

"""crashsieve's optional config file, and where crashkeep keeps its archive.

The config holds three optional paths: `store` (the known-signature file), `ledger` (the
markdown ledger) and `evidence_root`. `~/` is under the home folder; any other relative path
is relative to the config file's own folder. Command-line options override every key.
It also names crashsieve's state folder and crashkeep's run record, the file the alert agent
watches.
"""

from __future__ import annotations

import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

SUITE = "crashwarden"
CONFIG_NAME = "crashsieve.toml"
_KEYS = ("store", "ledger", "evidence_root")
#: No file system path can hold this; TOML lets it in through a `\u0000` escape.
_NUL = "\x00"


class ConfigError(Exception):
    """The config is missing when required, unreadable, or invalid."""


@dataclass(frozen=True)
class SieveConfig:
    """The paths crashsieve's config may set; None when unset."""

    store: Path | None
    ledger: Path | None
    evidence_root: Path | None


def default_config_path(env: Mapping[str, str], home: Path) -> Path:
    """`$XDG_CONFIG_HOME/crashwarden/crashsieve.toml`, else under `<home>/.config`."""
    return Path(env.get("XDG_CONFIG_HOME") or home / ".config") / SUITE / CONFIG_NAME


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


# fuzz-target
def parse_sieve_config(text: str, *, home: Path, base: Path) -> SieveConfig:
    """Parse config text; relative paths resolve against `base`.

    :raises ConfigError: not TOML, an unknown key, or a key that is not a non-empty string
        or holds a NUL.
    """
    data = _load_toml(text)
    unknown = sorted(set(data) - set(_KEYS))
    if unknown:
        raise ConfigError(f"unknown key(s): {', '.join(unknown)}")
    store, ledger, evidence = (
        _optional_path(data, key, home=home, base=base) for key in _KEYS
    )
    return SieveConfig(store, ledger, evidence)


def load_sieve_config(path: Path, *, home: Path, required: bool) -> SieveConfig:
    """Read the config at `path`; a missing file is empty unless `required`.

    :raises ConfigError: required and missing, unreadable, or invalid.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        if required:
            raise ConfigError(f"no config at {path}") from None
        return SieveConfig(None, None, None)
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"cannot read {path}: {exc}") from exc
    return parse_sieve_config(text, home=home, base=path.parent)


def crashkeep_archive(env: Mapping[str, str], home: Path) -> Path | None:
    """The archive folder named in crashkeep's config, or None when there is no usable one.

    Read directly, not through crashkeep's code: the two tools join the suite separately, and
    only the `archive` key is needed. `~/` is under the home folder, and a relative path is
    under the config file's own folder.
    """
    path = (
        Path(env.get("XDG_CONFIG_HOME") or home / ".config")
        / "crashkeep"
        / "config.toml"
    )
    try:
        data = _load_toml(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ConfigError):
        return None
    archive = data.get("archive")
    if not isinstance(archive, str) or not archive or _NUL in archive:
        return None
    return resolve(archive, home=home, base=path.parent)


#: crashkeep's own folder name under the state home, and its run record's name.
_CRASHKEEP = "crashkeep"
_CRASHKEEP_LAST_RUN = "last.json"


def _state_home(env: Mapping[str, str], home: Path) -> Path:
    """`$XDG_STATE_HOME`, else `<home>/.local/state`."""
    return Path(env.get("XDG_STATE_HOME") or home / ".local" / "state")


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

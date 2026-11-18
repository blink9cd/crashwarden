"""crashkeep's config file: where it lives, how it is parsed, and how a new one is written.

The file is TOML with three keys: `archive` (required), `sources` and `warn_size_mb`. A path
starting `~/` is under the home folder; any other relative path is relative to the config
file's own folder, which is what lets the samples run from anywhere.
"""

from __future__ import annotations

import json
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

APP = "crashkeep"
CONFIG_NAME = "config.toml"
DEFAULT_WARN_SIZE_MB = 500
#: The folders macOS writes crash reports to, per user and system-wide, each with the
#: Retired subfolder holding reports already submitted to Apple.
DEFAULT_SOURCES = (
    "~/Library/Logs/DiagnosticReports",
    "~/Library/Logs/DiagnosticReports/Retired",
    "/Library/Logs/DiagnosticReports",
    "/Library/Logs/DiagnosticReports/Retired",
)
_KEYS = frozenset({"archive", "sources", "warn_size_mb"})
#: Code points below this are C0 control characters, which no path in a config should carry.
_CONTROL_LIMIT = 0x20
_DELETE = "\x7f"


class ConfigError(Exception):
    """The config is missing, unreadable or invalid; the message says which and how to fix it."""


@dataclass(frozen=True)
class Config:
    """A validated config: where copies go, what is watched, and the size warning."""

    archive: Path
    sources: tuple[Path, ...]
    warn_size_mb: int


def default_config_path(env: Mapping[str, str], home: Path) -> Path:
    """`$XDG_CONFIG_HOME/crashkeep/config.toml`, else `<home>/.config/crashkeep/config.toml`."""
    return Path(env.get("XDG_CONFIG_HOME") or home / ".config") / APP / CONFIG_NAME


def default_state_dir(env: Mapping[str, str], home: Path) -> Path:
    """`$XDG_STATE_HOME/crashkeep`, else `<home>/.local/state/crashkeep`."""
    return Path(env.get("XDG_STATE_HOME") or home / ".local" / "state") / APP


def _resolve(text: str, *, home: Path, base: Path) -> Path:
    """`~` and `~/...` under `home`; another relative path under `base`; absolute as is."""
    if text == "~":
        return home
    if text.startswith("~/"):
        return home / text[2:]
    path = Path(text)
    return path if path.is_absolute() else base / path


def _string_list(value: object) -> list[str] | None:
    """`value` when it is a non-empty list of non-empty strings, else None."""
    if (
        isinstance(value, list)
        and value
        and all(isinstance(item, str) and item for item in value)
    ):
        return value
    return None


def _refuse_archive_in_source(config: Config) -> None:
    """Raise ConfigError when the archive is a source or inside one.

    Both sides are resolved first, so a symbolic link cannot hide the nesting.
    """
    try:
        archive = config.archive.resolve()
        sources = [source.resolve() for source in config.sources]
    except ValueError as exc:
        # A NUL byte, which TOML lets in through a `\u0000` escape and lstat refuses.
        # Non-strict resolve swallows OSError itself, so that is not caught here.
        raise ConfigError(f"a configured path cannot be resolved: {exc}") from exc
    for source, resolved in zip(config.sources, sources, strict=True):
        if archive.is_relative_to(resolved):
            raise ConfigError(
                f"the archive {config.archive} is inside the source {source}: "
                "every run would archive its own copies"
            )


# fuzz-target
def parse_config(text: str, *, home: Path, base: Path) -> Config:
    """Parse and validate config text; relative paths resolve against `base`.

    :raises ConfigError: the text is not TOML, or a key is missing, mistyped or unknown.
    """
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"not valid TOML: {exc}") from exc
    except RecursionError:
        # tomllib parses nested arrays and tables recursively, so deep enough nesting
        # exhausts the stack before it can report a decode error.
        raise ConfigError("not valid TOML: nested too deeply") from None
    unknown = sorted(set(data) - _KEYS)
    if unknown:
        raise ConfigError(f"unknown key(s): {', '.join(unknown)}")
    archive = data.get("archive")
    if not isinstance(archive, str) or not archive:
        raise ConfigError("`archive` must be a non-empty string")
    sources = _string_list(data.get("sources", list(DEFAULT_SOURCES)))
    if sources is None:
        raise ConfigError("`sources` must be a non-empty list of non-empty strings")
    warn = data.get("warn_size_mb", DEFAULT_WARN_SIZE_MB)
    if isinstance(warn, bool) or not isinstance(warn, int) or warn <= 0:
        raise ConfigError("`warn_size_mb` must be a positive integer")
    config = Config(
        archive=_resolve(archive, home=home, base=base),
        sources=tuple(_resolve(s, home=home, base=base) for s in sources),
        warn_size_mb=warn,
    )
    _refuse_archive_in_source(config)
    return config


def render_config(archive: Path) -> str:
    """Return the text of a new config naming `archive` and nothing else.

    :raises ConfigError: the path holds a control character, which no config should carry,
        or is not valid UTF-8, which a config cannot carry.
    """
    text = str(archive)
    if any(ord(c) < _CONTROL_LIMIT or c == _DELETE for c in text):
        raise ConfigError("the archive path holds a control character")
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        # A name that is not UTF-8 reaches Python as surrogate escapes, and json.dumps
        # would write them as \\udcXX, an escape TOML refuses: the config would not load.
        raise ConfigError("the archive path is not valid UTF-8") from None
    # json.dumps of a control-free string is a valid TOML basic string.
    return (
        "# crashkeep configuration: the keys are described in crashkeep.md.\n"
        f"archive = {json.dumps(text)}\n"
    )


def load_config(path: Path, *, home: Path) -> Config:
    """Read and parse the config at `path`.

    :raises ConfigError: the file is missing (naming the install step), unreadable, or invalid.
    """
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise ConfigError(
            f"no config at {path}: run --mode install --archive <folder> first"
        ) from None
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"cannot read {path}: {exc}") from exc
    return parse_config(text, home=home, base=path.parent)

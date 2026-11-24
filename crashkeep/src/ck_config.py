"""crashkeep's config file: where it lives, how it is parsed, and how a new one is written.

The file is TOML with six keys: `archive` (required), `sources`, `warn_size_mb`,
`discover_crashpad`, `daily_at`, and `inbox`. A path starting `~/` is under the home folder;
any other relative path is relative to the config file's own folder, which is what lets the
samples run from anywhere.

Importing it puts the shared libraries on `sys.path` first, through `ck_libs`, since
`daily_at` is read by `launchd_agent`'s own parser.
"""

from __future__ import annotations

import json
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import ck_libs

ck_libs.install(Path(__file__).resolve())

import launchd_agent  # noqa: E402 - the shared library is findable only after ck_libs.install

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
#: The agent's daily catch-up run, for anything a sleeping Mac's missed trigger left
#: behind, as launchd's `StartCalendarInterval`; `daily_at` replaces it. Every user takes
#: a copy, so no caller can change the default.
DEFAULT_DAILY_AT = {"Hour": 12, "Minute": 0}
_KEYS = frozenset(
    {"archive", "sources", "warn_size_mb", "discover_crashpad", "daily_at", "inbox"}
)
#: Code points below this are C0 control characters, which no path in a config should carry.
_CONTROL_LIMIT = 0x20
_DELETE = "\x7f"


def has_control_character(text: str) -> bool:
    """Whether `text` holds a C0 control character (NUL included) or DEL.

    The one test for a path no config, plist or watched-folder record may carry, shared by
    the config's archive check, the agent's plist check and the records' folder names.
    """
    return any(ord(c) < _CONTROL_LIMIT or c == _DELETE for c in text)


class ConfigError(Exception):
    """The config is missing, unreadable or invalid; the message says which and how to fix it."""


@dataclass(frozen=True)
class Config:
    """A validated config.

    Where copies go, what is watched, the size warning, whether each run and install also
    discovers the crash folders under Application Support, which sources it added, and the
    agent's daily time.
    """

    archive: Path
    sources: tuple[Path, ...]
    warn_size_mb: int
    #: Whether each run also watches the Crashpad folders found under Application Support.
    discover_crashpad: bool = True
    #: The sources discovery added, never read from the file: they keep only minidumps.
    discovered: tuple[Path, ...] = ()
    #: Every crash folder discovery found, relative to Application Support: set by
    #: discovery, never read from the file.
    discovered_names: tuple[str, ...] = ()
    #: Every folder discovery could not list, by path only: set by discovery, never read
    #: from the file.
    unlisted_names: tuple[str, ...] = ()
    #: The daily run's time as `StartCalendarInterval`, baked into the plist at install.
    daily_at: dict[str, int] = field(default_factory=lambda: dict(DEFAULT_DAILY_AT))
    #: The folder producers write sanitizer reports into; None, the default, is no inbox.
    inbox: Path | None = None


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


def _refuse_bad_inbox(config: Config) -> None:
    """Raise ConfigError when the inbox is the archive, inside it, or a source.

    An inbox inside the archive would take the archive's own files back in; one that is a
    source would be read twice, as crash reports and as sanitizer reports. Both sides are
    resolved first, so a symbolic link cannot hide either. The control-character check
    comes first: the inbox goes into the agent's plist, and a NUL cannot be resolved.
    """
    if config.inbox is None:
        return
    if has_control_character(str(config.inbox)):
        raise ConfigError("the inbox path holds a control character")
    inbox = config.inbox.resolve()
    if inbox.is_relative_to(config.archive.resolve()):
        raise ConfigError(
            f"the inbox {config.inbox} is the archive or inside it: every run would "
            "read its own copies"
        )
    for source in config.sources:
        if inbox == source.resolve():
            raise ConfigError(f"the inbox {config.inbox} is the source {source}")


def _inbox(value: object, *, home: Path, base: Path) -> Path | None:
    """`inbox` resolved like every other path, or None when absent.

    :raises ConfigError: the value is not a non-empty string.
    """
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise ConfigError("`inbox` must be a non-empty string")
    return _resolve(value, home=home, base=base)


def _daily_at(value: object) -> dict[str, int]:
    """`daily_at` as `StartCalendarInterval`, a copy of the default when absent.

    :raises ConfigError: the value is not an `"HH:MM"` string on a 24-hour clock.
    """
    if value is None:
        return dict(DEFAULT_DAILY_AT)
    if not isinstance(value, str):
        raise ConfigError('`daily_at` must be a string "HH:MM"')
    try:
        return launchd_agent.parse_daily_at(value)
    except ValueError as exc:
        raise ConfigError(str(exc)) from exc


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
    discover = data.get("discover_crashpad", True)
    if not isinstance(discover, bool):
        raise ConfigError("`discover_crashpad` must be true or false")
    config = Config(
        daily_at=_daily_at(data.get("daily_at")),
        archive=_resolve(archive, home=home, base=base),
        sources=tuple(_resolve(s, home=home, base=base) for s in sources),
        warn_size_mb=warn,
        discover_crashpad=discover,
        inbox=_inbox(data.get("inbox"), home=home, base=base),
    )
    _refuse_archive_in_source(config)
    _refuse_bad_inbox(config)
    return config


def render_config(archive: Path) -> str:
    """Return the text of a new config naming `archive` and nothing else.

    :raises ConfigError: the path holds a control character, which no config should carry,
        or is not valid UTF-8, which a config cannot carry.
    """
    text = str(archive)
    if has_control_character(text):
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

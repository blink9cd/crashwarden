"""crashkeep's config file: where it lives, how it is parsed, and how a new one is written.

The file is TOML with seven keys: `archive` (required), `sources`, `extra_sources`,
`warn_size_mb`, `discover_crashpad`, `daily_at`, and `inbox`. A path starting `~/` is under
the home folder; any other relative path is relative to the config file's own folder, which
is what lets the samples run from anywhere.

Windows reads the same file by its own rules, which the caller hands in as `WindowsRules`
(`ck_windows.config_rules`): `archive` has a default, `lab_programs` is a key, `daily_at` is
refused, and the archive must be where only the user's profile protects it.

Importing it puts the shared libraries on `sys.path` first, through `ck_libs`, since
`daily_at` is read by `launchd_agent`'s own parser.
"""

from __future__ import annotations

import json
import re
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

import ck_libs

ck_libs.install(Path(__file__).resolve())

import atomic_write  # noqa: E402 - the shared library is findable only after ck_libs.install
import launchd_agent  # noqa: E402 - the shared library is findable only after ck_libs.install

APP = "crashkeep"
CONFIG_NAME = "config.toml"
#: Far above any config file; a larger file is refused before decoding.
MAX_CONFIG_BYTES = 1024 * 1024
DEFAULT_WARN_SIZE_MB = 500
#: Windows', where every dump is kept and a lab program's full ones run to gigabytes.
WINDOWS_WARN_SIZE_MB = 5000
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
    {
        "archive",
        "sources",
        "extra_sources",
        "warn_size_mb",
        "discover_crashpad",
        "daily_at",
        "inbox",
    }
)
#: One lab program: an exact file name, since Windows' registry takes no wildcard there. It
#: becomes a registry key's name in a script, so nothing else is let through.
_LAB_PROGRAM = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,59}\.exe")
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
    #: Lines about sources that could not all be read: set by a scan, never read from the
    #: file, and reported with the run's unreadable sources.
    source_problems: tuple[str, ...] = ()
    #: The daily run's time as `StartCalendarInterval`, baked into the plist at install.
    daily_at: dict[str, int] = field(default_factory=lambda: dict(DEFAULT_DAILY_AT))
    #: The folder producers write sanitizer reports into; None, the default, is no inbox.
    inbox: Path | None = None
    #: Windows only: the programs whose full dumps are kept, by exact file name.
    lab_programs: tuple[str, ...] = ()
    #: Whether every source keeps minidumps only, as a discovered one does: so on Windows.
    dumps_only: bool = False
    #: Windows only: the one folder whose dumps may be as large as a lab program's full ones.
    lab_folder: Path | None = None
    #: Windows only: the folders that may themselves be reached through a link, as the user
    #: arranged it. Below one of them, or below a drive for a source in none, none is followed.
    link_bases: tuple[Path, ...] = ()


@dataclass(frozen=True)
class WindowsRules:
    """What Windows gives a config: its defaults, and where its archive may not be."""

    sources: tuple[Path, ...]
    archive: Path
    #: Cloud-synced folders by path, and by name directly inside the home folder.
    synced: tuple[Path, ...]
    synced_at_home: tuple[str, ...]
    #: The folder of the lab programs' full dumps.
    lab: Path | None = None


def _xdg_dir(env: Mapping[str, str], var: str, fallback: Path) -> Path:
    """Return `Path(env[var])` when set and absolute, else `fallback`."""
    raw = env.get(var, "")
    if raw:
        candidate = Path(raw)
        if candidate.is_absolute():
            return candidate
    return fallback


def default_config_path(env: Mapping[str, str], home: Path) -> Path:
    """`$XDG_CONFIG_HOME/crashkeep/config.toml`, else `<home>/.config/crashkeep/config.toml`."""
    return _xdg_dir(env, "XDG_CONFIG_HOME", home / ".config") / APP / CONFIG_NAME


def default_state_dir(env: Mapping[str, str], home: Path) -> Path:
    """`$XDG_STATE_HOME/crashkeep`, else `<home>/.local/state/crashkeep`."""
    return _xdg_dir(env, "XDG_STATE_HOME", home / ".local" / "state") / APP


def _resolve(text: str, *, home: Path, base: Path) -> Path:
    """`~` and `~/...` under `home`; another relative path under `base`; absolute as is."""
    if text == "~":
        return home
    if text.startswith("~/"):
        return home / text[2:]
    path = Path(text)
    return path if path.is_absolute() else base / path


def _string_list(value: object, *, allow_empty: bool = False) -> list[str] | None:
    """`value` when it is a list of non-empty strings (non-empty unless `allow_empty`), else None."""
    if (
        isinstance(value, list)
        and (allow_empty or value)
        and all(isinstance(item, str) and item for item in value)
    ):
        return value
    return None


def _refuse_archive_in_source(config: Config) -> None:
    """Raise ConfigError when the archive is a source or inside one.

    Both sides are resolved first, so a symbolic link cannot hide the nesting.
    """
    archive = config.archive.resolve()
    for source in config.sources:
        if archive.is_relative_to(source.resolve()):
            raise ConfigError(
                f"the archive {config.archive} is inside the source {source}: "
                "every run would archive its own copies"
            )


def _refuse_exposed_archive(config: Config, home: Path, rules: WindowsRules) -> None:
    """Raise ConfigError when the archive is outside `home` or in a cloud-synced folder.

    Windows ignores a copy's private mode, so only the profile's own permissions keep other
    accounts out. Both sides are resolved, so a link or a junction hides neither.
    """
    archive = config.archive.resolve()
    if not archive.is_relative_to(home.resolve()):
        raise ConfigError(
            f"the archive {config.archive} is outside the home folder, whose permissions "
            "are what keep it private on Windows"
        )
    for synced in (*rules.synced, *(home / name for name in rules.synced_at_home)):
        if archive.is_relative_to(synced.resolve()):
            raise ConfigError(
                f"the archive {config.archive} is inside the cloud-synced folder {synced}"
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


def _lab_programs(value: object) -> tuple[str, ...]:
    """`lab_programs`, a name repeated in another case kept once, as Windows sees it.

    :raises ConfigError: the value is not a list of exact `.exe` file names.
    """
    names = _string_list(value, allow_empty=True)
    if names is None or not all(_LAB_PROGRAM.fullmatch(name) for name in names):
        raise ConfigError(
            "`lab_programs` must be a list of program file names ending .exe, such as "
            '"sample.exe", with no folder and no wildcard'
        )
    return tuple({name.casefold(): name for name in names}.values())


def _parse_table(text: str, windows: WindowsRules | None) -> dict[str, object]:
    """The config's top-level keys and values, every key a known one.

    :raises ConfigError: the text is not TOML, or holds a key this system has no use for.
    """
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"not valid TOML: {exc}") from exc
    except RecursionError:
        # tomllib parses nested arrays and tables recursively, so deep enough nesting
        # exhausts the stack before it can report a decode error.
        raise ConfigError("not valid TOML: nested too deeply") from None
    known = _KEYS if windows is None else _KEYS | {"lab_programs"}
    unknown = sorted(set(data) - known)
    if unknown:
        raise ConfigError(f"unknown key(s): {', '.join(unknown)}")
    if windows is not None and "daily_at" in data:
        raise ConfigError("daily_at is for macOS; on Windows crashkeep runs every hour")
    return data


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
def parse_config(
    text: str, *, home: Path, base: Path, windows: WindowsRules | None = None
) -> Config:
    """Parse and validate config text; relative paths resolve against `base`.

    `windows` is what Windows gives a config, and None on any other system.

    :raises ConfigError: the text is not TOML, or a key is missing, mistyped or unknown.
    """
    data = _parse_table(text, windows)
    no_archive, no_sources, no_warn = (
        (None, list(DEFAULT_SOURCES), DEFAULT_WARN_SIZE_MB)
        if windows is None
        else (str(windows.archive), [*map(str, windows.sources)], WINDOWS_WARN_SIZE_MB)
    )
    archive = data.get("archive", no_archive)
    if not isinstance(archive, str) or not archive:
        raise ConfigError("`archive` must be a non-empty string")
    if has_control_character(archive):
        raise ConfigError("the archive path holds a control character")
    sources = _string_list(data.get("sources", no_sources))
    if sources is None:
        raise ConfigError("`sources` must be a non-empty list of non-empty strings")
    extra_sources = _string_list(data.get("extra_sources", []), allow_empty=True)
    if extra_sources is None:
        raise ConfigError("`extra_sources` must be a list of non-empty strings")
    if any(has_control_character(s) for s in (*sources, *extra_sources)):
        raise ConfigError("a source path holds a control character")
    warn = data.get("warn_size_mb", no_warn)
    if isinstance(warn, bool) or not isinstance(warn, int) or warn <= 0:
        raise ConfigError("`warn_size_mb` must be a positive integer")
    discover = data.get("discover_crashpad", True)
    if not isinstance(discover, bool):
        raise ConfigError("`discover_crashpad` must be true or false")
    combined_sources = tuple(
        dict.fromkeys(
            _resolve(s, home=home, base=base) for s in (*sources, *extra_sources)
        )
    )
    config = Config(
        daily_at=_daily_at(data.get("daily_at")),
        archive=_resolve(archive, home=home, base=base),
        sources=combined_sources,
        warn_size_mb=warn,
        discover_crashpad=discover,
        inbox=_inbox(data.get("inbox"), home=home, base=base),
        lab_programs=_lab_programs(data.get("lab_programs", [])),
        dumps_only=windows is not None,
        lab_folder=None if windows is None else windows.lab,
    )
    _refuse_archive_in_source(config)
    if windows is not None:
        _refuse_exposed_archive(config, home, windows)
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
    # json.dumps(..., ensure_ascii=False) of a control-free UTF-8 string is a valid
    # TOML basic string (avoiding JSON's UTF-16 surrogate pairs for non-BMP characters).
    return (
        "# crashkeep configuration: the keys are described in crashkeep.md.\n"
        f"archive = {json.dumps(text, ensure_ascii=False)}\n"
    )


def load_config(
    path: Path, *, home: Path, windows: WindowsRules | None = None
) -> Config:
    """Read and parse the config at `path`.

    :raises ConfigError: the file is missing (naming the install step), unreadable, or invalid.
    """
    try:
        raw = atomic_write.read_bytes_nofollow(path, max_bytes=MAX_CONFIG_BYTES).data
        text = raw.decode("utf-8")
    except FileNotFoundError:
        # On Windows the archive has a default, so install needs no other option.
        step = "--mode install" + ("" if windows else " --archive <folder>")
        raise ConfigError(f"no config at {path}: run {step} first") from None
    except (atomic_write.ReadRefused, OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"cannot read {path}: {exc}") from exc
    return parse_config(text, home=home, base=path.parent, windows=windows)

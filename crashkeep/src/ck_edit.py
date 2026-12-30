"""Show and edit crashkeep's `config.toml`: comment-preserving, locked, validated, atomic.

`show_config_payload` reports either the defaults when no config exists yet, or the current
validated settings when one does. `edit_toml_text` rewrites top-level keys in place while
preserving surrounding comments, blank lines, inline comments, and untouched keys.
`edit_config_file` serializes concurrent edits with a lock, validates the edited text through
`ck_config.parse_config` before writing, and replaces the file atomically at mode `0600`.

Importing this module puts the shared libraries on `sys.path` first, through `ck_libs`, so it
imports alone as well as from the entry point.
"""

from __future__ import annotations

import argparse
import json
import re
import tomllib
from collections.abc import Mapping, Set
from dataclasses import dataclass
from pathlib import Path

import ck_libs

ck_libs.install(Path(__file__).resolve())

import atomic_write  # noqa: E402 - found only once ck_libs.install above has run
import ck_config  # noqa: E402 - as above
import ck_windows  # noqa: E402 - as above
import cw_windows  # noqa: E402 - as above
import run_lock  # noqa: E402 - as above
from ck_host import EXIT_OK, EXIT_USAGE, Handler, Host  # noqa: E402 - as above

CONFIG_MODE = 0o600
PRIVATE_DIR_MODE = 0o700
CONFIG_LOCK_NAME = "config.lock"
#: Upper bound on config file size read by `show-config` / `set-config`.
MAX_CONFIG_BYTES = 1024 * 1024
_HEADER = "# crashkeep configuration: the keys are described in crashkeep.md.\n"
_KEY_LINE = re.compile(r"^[ \t]*([A-Za-z0-9_-]+)[ \t]*=(.*)$")
_SET_CONFIG_ONLY = (
    ("daily_at", "--daily-at"),
    ("inbox", "--inbox"),
    ("sources_json", "--sources-json"),
    ("extra_sources_json", "--extra-sources-json"),
)


@dataclass(frozen=True)
class _ScanState:
    """Multi-line TOML value state carried from one line to the next."""

    quote: str = ""
    depth: int = 0


def format_daily_at(interval: Mapping[str, int]) -> str:
    """Format a `StartCalendarInterval` dict (`Hour`, `Minute`) as `"HH:MM"`."""
    return f"{interval['Hour']:02d}:{interval['Minute']:02d}"


def _format_toml_string(value: str) -> str:
    """Encode `value` as a TOML basic string, refusing control chars and lone surrogates.

    :raises ck_config.ConfigError: `value` holds a control character or invalid UTF-8.
    """
    if ck_config.has_control_character(value):
        raise ck_config.ConfigError("a config value holds a control character")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise ck_config.ConfigError("a config value is not valid UTF-8") from None
    return json.dumps(value, ensure_ascii=False)


def _format_toml_value(value: object) -> str:
    """Format a supported config value (`str` or `list[str]`) as TOML text.

    :raises ck_config.ConfigError: `value` is not a `str` or `list[str]`, or is unsafe.
    """
    if isinstance(value, str):
        return _format_toml_string(value)
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        items = ", ".join(_format_toml_string(item) for item in value)
        return f"[{items}]"
    raise ck_config.ConfigError(
        f"unsupported config value type: {type(value).__name__}"
    )


def _skip_basic_string(line: str, start: int) -> int:
    """Advance past a single-line TOML basic string starting at the opening quote."""
    i = start + 1
    n = len(line)
    while i < n:
        ch = line[i]
        if ch == "\\":
            i += 2
        elif ch == '"':
            return i + 1
        else:
            i += 1
    return n


def _inline_comment(line: str, hash_pos: int) -> str:
    """Return `# ...` at `hash_pos` together with any immediately preceding spaces/tabs."""
    start = hash_pos
    while start > 0 and line[start - 1] in " \t":
        start -= 1
    return line[start:]


def _scan_value_line(line: str, state: _ScanState) -> tuple[_ScanState, str]:
    """Advance TOML value `state` across `line`; return `(next_state, inline_comment)`."""
    i, n = 0, len(line)
    quote, depth = state.quote, state.depth
    comment = ""
    while i < n:
        if quote:
            if quote == '"""' and line[i] == "\\" and i + 1 < n:
                i += 2
            elif line.startswith(quote, i):
                # TOML allows 1 or 2 trailing quotes before the closing triple-quote.
                end = i + 3
                while end < n and line[end] == quote[0] and end < i + 5:
                    end += 1
                quote = ""
                i = end
            else:
                i += 1
            continue
        ch = line[i]
        if ch == "#":
            if depth == 0:
                comment = _inline_comment(line, i)
            break
        if line.startswith('"""', i) or line.startswith("'''", i):
            quote = line[i : i + 3]
            i += 3
        elif ch == '"':
            i = _skip_basic_string(line, i)
        elif ch == "'":
            end = line.find("'", i + 1)
            i = n if end < 0 else end + 1
        else:
            if ch in "[{":
                depth += 1
            elif ch in "]}":
                depth = max(0, depth - 1)
            i += 1
    return _ScanState(quote=quote, depth=depth), comment


def _find_top_level_spans(
    lines: list[str],
) -> tuple[dict[str, tuple[int, int, str]], int]:
    """Locate each top-level assignment `(start, end, comment)` and any first `[section]`."""
    spans: dict[str, tuple[int, int, str]] = {}
    i = 0
    n = len(lines)
    while i < n:
        stripped = lines[i].lstrip(" \t")
        if stripped.startswith("["):
            return spans, i
        match = _KEY_LINE.match(lines[i])
        if match is None:
            i += 1
            continue
        key, rhs = match.group(1), match.group(2)
        state, comment = _scan_value_line(rhs, _ScanState())
        end = i
        while (state.quote or state.depth > 0) and end + 1 < n:
            end += 1
            state, comment = _scan_value_line(lines[end], state)
        spans[key] = (i, end, comment)
        i = end + 1
    return spans, n


# fuzz-target
def edit_toml_text(
    text: str,
    updates: Mapping[str, object],
    *,
    removals: Set[str] = frozenset(),
) -> str:
    """Rewrite top-level keys in TOML `text`, preserving comments and untouched keys.

    Keys in `updates` are replaced in place (keeping any trailing inline comment on the
    final line of the replaced value) or inserted at the end of the top-level section.
    Keys in `removals` are deleted. Never raises anything other than `ConfigError`.

    :raises ck_config.ConfigError: an update value is unsupported or carries control chars.
    """
    formatted = {key: _format_toml_value(val) for key, val in updates.items()}
    lines = text.splitlines()
    spans, insert_at = _find_top_level_spans(lines)

    replacements: dict[int, tuple[int, str | None]] = {}
    for key in removals:
        if key in spans:
            start, end, _ = spans[key]
            replacements[start] = (end, None)
    appended: list[str] = []
    for key, encoded in formatted.items():
        if key in spans:
            start, end, comment = spans[key]
            replacements[start] = (end, f"{key} = {encoded}{comment}")
        else:
            appended.append(f"{key} = {encoded}")

    out: list[str] = []
    i = 0
    while i < len(lines):
        if i == insert_at and appended:
            out.extend(appended)
            appended = []
        if i in replacements:
            end, new_line = replacements[i]
            if new_line is not None:
                out.append(new_line)
            i = end + 1
        else:
            out.append(lines[i])
            i += 1
    if appended:
        out.extend(appended)
    return "\n".join(out) + "\n" if out else ""


def _defaults_for(windows: ck_config.WindowsRules | None) -> tuple[list[str], int]:
    """Default `(sources, warn_size_mb)` for macOS or Windows."""
    if windows is None:
        return list(ck_config.DEFAULT_SOURCES), ck_config.DEFAULT_WARN_SIZE_MB
    return [str(p) for p in windows.sources], ck_config.WINDOWS_WARN_SIZE_MB


def _refuse_symlinks(path: Path) -> None:
    """Refuse reading or writing when `path` or its parent directory is a symbolic link."""
    if path.parent.is_symlink() or path.is_symlink():
        raise ck_config.ConfigError(f"refusing to access symlink config {path}")


def _read_config_text(path: Path) -> str:
    """Read UTF-8 config text from `path`, refusing symlinks and wrapping OS/decode errors."""
    _refuse_symlinks(path)
    try:
        return atomic_write.read_bytes_nofollow(
            path, max_bytes=MAX_CONFIG_BYTES
        ).data.decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ck_config.ConfigError(f"cannot read {path}: {exc}") from exc


def _opt_daily(windows: ck_config.WindowsRules | None, value: str) -> dict[str, object]:
    """Return `{'daily_at': value}` on macOS, or empty dict on Windows."""
    return {} if windows is not None else {"daily_at": value}


def show_config_payload(
    path: Path, *, home: Path, windows: ck_config.WindowsRules | None = None
) -> dict[str, object]:
    """Return the `show-config` payload for `path`: defaults when absent, settings when set."""
    _refuse_symlinks(path)
    default_sources, default_warn = _defaults_for(windows)
    if not path.exists():
        defaults: dict[str, object] = {
            "sources": default_sources,
            "extra_sources": [],
            "inbox": "",
            "discover_crashpad": True,
            "warn_size_mb": default_warn,
            **_opt_daily(windows, format_daily_at(ck_config.DEFAULT_DAILY_AT)),
        }
        return {"configured": False, "config_path": str(path), "defaults": defaults}
    text = _read_config_text(path)
    config = ck_config.parse_config(text, home=home, base=path.parent, windows=windows)
    raw = tomllib.loads(text)
    raw_archive, raw_sources = raw.get("archive"), raw.get("sources")
    raw_extra, raw_inbox = raw.get("extra_sources"), raw.get("inbox")
    return {
        "configured": True,
        "config_path": str(path),
        "archive": raw_archive if isinstance(raw_archive, str) else str(config.archive),
        "sources": raw_sources if isinstance(raw_sources, list) else default_sources,
        "extra_sources": raw_extra if isinstance(raw_extra, list) else [],
        "inbox": raw_inbox if isinstance(raw_inbox, str) else "",
        "discover_crashpad": config.discover_crashpad,
        "warn_size_mb": config.warn_size_mb,
        **_opt_daily(windows, format_daily_at(config.daily_at)),
    }


def _acquire_config_lock(lock_path: Path, platform: str) -> run_lock.Lock:
    """Take the config edit lock, private on POSIX and ordinary on Windows.

    :raises ck_config.ConfigError: another edit holds the lock.
    """
    lock = (
        run_lock.acquire(lock_path)
        if platform == cw_windows.WINDOWS
        else run_lock.acquire(lock_path, private=True)
    )
    if lock is None:
        raise ck_config.ConfigError(
            "another config edit is in progress; try again shortly"
        )
    return lock


def edit_config_file(
    config_path: Path,
    *,
    lock_path: Path,
    home: Path,
    windows: ck_config.WindowsRules | None = None,
    platform: str = "darwin",
    archive: str | None = None,
    daily_at: str | None = None,
    inbox: str | None = None,
    sources: list[str] | None = None,
    extra_sources: list[str] | None = None,
) -> dict[str, object]:
    """Apply requested edits to `config_path` under lock, validating before atomic write.

    :raises ck_config.ConfigError: lock contended, unreadable file, or invalid resulting
        config (leaving `config_path` untouched).
    """
    updates: dict[str, object] = {}
    removals: set[str] = set()
    for key, val in (
        ("archive", archive),
        ("daily_at", daily_at),
        ("sources", sources),
        ("extra_sources", extra_sources),
    ):
        if val is not None:
            updates[key] = val
    if inbox == "":
        removals.add("inbox")
    elif inbox is not None:
        updates["inbox"] = inbox

    with _acquire_config_lock(lock_path, platform):
        _refuse_symlinks(config_path)
        original = _read_config_text(config_path) if config_path.exists() else _HEADER
        updated = edit_toml_text(original, updates, removals=removals)
        ck_config.parse_config(
            updated, home=home, base=config_path.parent, windows=windows
        )
        config_path.parent.mkdir(parents=True, exist_ok=True, mode=PRIVATE_DIR_MODE)
        replaced = atomic_write.replace_text(
            config_path,
            updated,
            mode=CONFIG_MODE,
            before_rename=lambda _staging: (
                not config_path.is_symlink() and not config_path.parent.is_symlink()
            ),
        )
        if not replaced:
            raise ck_config.ConfigError(
                f"refusing to access symlink config {config_path}"
            )
    return show_config_payload(config_path, home=home, windows=windows)


def _parse_json_string_list(raw: str, flag: str, *, allow_empty: bool) -> list[str]:
    """Decode a JSON array of non-empty strings from CLI option `flag`.

    :raises ck_config.ConfigError: invalid JSON or wrong shape.
    """
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ck_config.ConfigError(f"{flag} must be valid JSON: {exc}") from exc
    if (
        not isinstance(parsed, list)
        or (not allow_empty and not parsed)
        or not all(isinstance(item, str) and item for item in parsed)
    ):
        kind = (
            "a list of non-empty strings"
            if allow_empty
            else "a non-empty list of non-empty strings"
        )
        raise ck_config.ConfigError(f"{flag} must be {kind}")
    return parsed


def validate_mode_options(args: argparse.Namespace) -> str | None:
    """Return a usage-error message when an option is invalid for `args.mode`, else None."""
    if args.archive is not None and args.mode not in ("install", "set-config"):
        return "crashkeep: --archive is only for --mode install or set-config"
    fmt_modes = ("status", "show-config", "set-config")
    if args.format != "table" and args.mode not in fmt_modes:
        return (
            "crashkeep: --format is only for --mode status, show-config, or set-config"
        )
    if args.mode != "set-config":
        for attr, flag in _SET_CONFIG_ONLY:
            if getattr(args, attr) is not None:
                return f"crashkeep: {flag} is only for --mode set-config"
    return None


def _print_show_text(payload: Mapping[str, object], host: Host) -> None:
    """Print `show_config_payload` as human-readable `crashkeep:` lines."""
    if not payload["configured"]:
        defaults = payload["defaults"]
        assert isinstance(defaults, dict)
        daily = (
            [f"default daily_at: {defaults['daily_at']}"]
            if "daily_at" in defaults
            else []
        )
        rows = [
            f"not configured (no config at {payload['config_path']})",
            f"default sources: {', '.join(defaults['sources'])}",
            *daily,
            f"default warn_size_mb: {defaults['warn_size_mb']}",
        ]
    else:
        sources, extra = payload["sources"], payload["extra_sources"]
        assert isinstance(sources, list) and isinstance(extra, list)
        discover = "true" if payload["discover_crashpad"] else "false"
        rows = [
            f"config: {payload['config_path']}",
            f"archive: {payload['archive']}",
            f"sources: {', '.join(sources)}",
            f"extra_sources: {', '.join(extra) or '(none)'}",
            f"inbox: {payload['inbox'] or '(none)'}",
            *([f"daily_at: {payload['daily_at']}"] if "daily_at" in payload else []),
            f"discover_crashpad: {discover}",
            f"warn_size_mb: {payload['warn_size_mb']}",
        ]
    for row in rows:
        print(f"crashkeep: {row}", file=host.out)


def _do_show_config(
    args: argparse.Namespace, config_path: Path, _state: Path, host: Host
) -> int:
    """Print the current configuration (or defaults when unconfigured)."""
    rules = ck_windows.config_rules(host.platform, host.env)
    payload = show_config_payload(config_path, home=host.home, windows=rules)
    if args.format == "json":
        print(json.dumps(payload), file=host.out)
    else:
        _print_show_text(payload, host)
    return EXIT_OK


def _do_set_config(
    args: argparse.Namespace, config_path: Path, state: Path, host: Host
) -> int:
    """Validate and apply requested configuration edits atomically under lock."""
    archive = str(args.archive) if args.archive is not None else None
    sources = (
        _parse_json_string_list(args.sources_json, "--sources-json", allow_empty=False)
        if args.sources_json is not None
        else None
    )
    extra_sources = (
        _parse_json_string_list(
            args.extra_sources_json, "--extra-sources-json", allow_empty=True
        )
        if args.extra_sources_json is not None
        else None
    )
    vals = (archive, args.daily_at, args.inbox, sources, extra_sources)
    if all(v is None for v in vals):
        err = "crashkeep: --mode set-config requires at least one setting to change"
        print(err, file=host.err)
        return EXIT_USAGE
    payload = edit_config_file(
        config_path,
        lock_path=state / CONFIG_LOCK_NAME,
        home=host.home,
        windows=ck_windows.config_rules(host.platform, host.env),
        platform=host.platform,
        archive=archive,
        daily_at=args.daily_at,
        inbox=args.inbox,
        sources=sources,
        extra_sources=extra_sources,
    )
    msg = f"crashkeep: updated {config_path}"
    print(json.dumps(payload) if args.format == "json" else msg, file=host.out)
    return EXIT_OK


#: The config inspection and editing modes, by the name `--mode` gives each.
HANDLERS: Mapping[str, Handler] = {
    "show-config": _do_show_config,
    "set-config": _do_set_config,
}

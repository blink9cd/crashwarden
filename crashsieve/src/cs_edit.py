"""Show and edit crashsieve's config file (`--mode show-config` and `--mode set-config`).

`show-config` reports either the unconfigured defaults (when `crashsieve.toml` does not
exist yet) or the parsed configuration values. `set-config` edits `crashsieve.toml` in
place, preserving comments and layout, under an exclusive state-folder lock, proving the
edited text parses back to the requested configuration before replacing the file atomically
at mode `0600`.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import re
import time
import tomllib
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from pathlib import Path
from typing import Final

import atomic_write
import cs_config
import cs_store
import launchd_agent
import run_lock
from cs_alert_modes import EXIT_OK, say, state_dir
from cs_alert_record import PRIVATE_LOCK, STATE_DIR_MODE
from cs_host import Host, UsageError

SHOW_CONFIG: Final = "show-config"
SET_CONFIG: Final = "set-config"
MODES: Final = (SHOW_CONFIG, SET_CONFIG)

#: Default `daily_at` formatted as `"HH:MM"`, derived from `cs_config.DEFAULT_DAILY_AT`.
DEFAULT_DAILY_AT: Final = f"{cs_config.DEFAULT_DAILY_AT['Hour']:02d}:{cs_config.DEFAULT_DAILY_AT['Minute']:02d}"
#: Sentence appended to `crashsieve.py`'s `--help` epilog.
EPILOG: Final = (
    "--mode show-config prints the current crashsieve.toml (or defaults when unconfigured); "
    "--mode set-config edits crashsieve.toml atomically at mode 0600 (creating it when "
    "absent) with --store, --create-store, --daily-at, --ledger, and --evidence-root."
)

CONFIG_LOCK_NAME: Final = "config.lock"
#: Escalating lock-retry waits in seconds (~3 s total).
LOCK_WAITS: Final = (0.05, 0.1, 0.2, 0.4, 0.8, 1.6)
_PRIVATE_FILE_MODE: Final = 0o600
_PRIVATE_DIR_MODE: Final = 0o700
_EMPTY_STORE_BYTES: Final = b"# Crashwarden signature store\n"
#: Folder used for pure-text parse verification when no path is touched on disk.
_ANYWHERE: Final = Path("/")
_ENDING: Final = re.compile(r"\r\n|\n|\r")
#: Split lines only at TOML line breaks (never U+2028/U+0085 inside comments).
_LINES: Final = re.compile(r"[^\r\n]*(?:\r\n|\n|\r)|[^\r\n]+\Z")
#: A single-line string assignment: preserves indent, `=` spacing, inline comment and EOL.
_ASSIGNMENT: Final = re.compile(
    r"^(?P<head>[ \t]*(?P<key>[A-Za-z_][A-Za-z0-9_-]*)[ \t]*=[ \t]*)"
    r"(?P<value>\"(?:[^\"\\]|\\.)*\"|'[^']*')"
    r"(?P<tail>[ \t]*(?:#[^\r\n]*)?(?:\r\n|\n|\r)?)\Z"
)
_SURROGATE: Final = re.compile("[\ud800-\udfff]")
_SHORT_ESCAPES: Final[Mapping[str, str]] = {
    '"': '\\"',
    "\\": "\\\\",
    "\b": "\\b",
    "\t": "\\t",
    "\n": "\\n",
    "\f": "\\f",
    "\r": "\\r",
}
_FIRST_PRINTABLE: Final = 0x20
_DELETE: Final = 0x7F
_BMP_MAX: Final = 0xFFFF
_PATH_KEYS: Final = ("store", "ledger", "evidence_root")

Handler = Callable[[argparse.Namespace, Host], int]
#: Injectable sleep seam for lock-retry tests.
_sleep: Callable[[float], None] = time.sleep


class EditError(cs_config.ConfigError):
    """The config edit was refused or could not be saved; the file was left untouched."""


def optional_path_arg(text: str) -> Path | str:
    """Parse a CLI path option while preserving `""` (empty string) for key removal."""
    return "" if text == "" else Path(text)


def add_options(parser: argparse.ArgumentParser) -> None:
    """Register `set-config` options (`--create-store`, `--daily-at`, `--evidence-root`)."""
    parser.add_argument(
        "--create-store",
        action="store_true",
        help="set-config: create an empty signature store at --store if it does not exist",
    )
    parser.add_argument(
        "--daily-at",
        help="set-config: alert agent daily time as HH:MM (24-hour clock)",
    )
    parser.add_argument(
        "--evidence-root",
        help="set-config: evidence root folder path; empty string removes evidence_root",
    )


def check_options(args: argparse.Namespace) -> None:
    """Refuse `set-config`-only flags outside `set-config`, and invalid flag combinations."""
    if args.mode != SET_CONFIG:
        if (
            args.create_store
            or args.daily_at is not None
            or args.evidence_root is not None
        ):
            raise UsageError(
                "--create-store, --daily-at, and --evidence-root are for --mode set-config only"
            )
        return
    if args.create_store and (args.store is None or str(args.store) == ""):
        raise UsageError("--create-store requires a non-empty --store path")
    if (
        args.store is None
        and args.daily_at is None
        and args.ledger is None
        and args.evidence_root is None
    ):
        raise UsageError(
            "set-config needs at least one of --store, --daily-at, --ledger, or --evidence-root"
        )


def _format_daily_at(interval: Mapping[str, int]) -> str:
    """Format a launchd calendar interval dict as `"HH:MM"`."""
    return f"{interval['Hour']:02d}:{interval['Minute']:02d}"


def show_config_payload(config_path: Path, *, home: Path) -> dict[str, object]:
    """Return the JSON-ready `show-config` payload for `config_path`.

    When `config_path` does not exist (and is not a symlink), reports `configured: False`
    and the defaults. Otherwise parses `config_path` strictly and returns its fields.
    """
    if not config_path.exists() and not config_path.is_symlink():
        return {
            "configured": False,
            "config_path": str(config_path),
            "defaults": {
                "daily_at": DEFAULT_DAILY_AT,
                "store": "",
                "ledger": "",
                "evidence_root": "",
                "buckets": "",
                "leads": "",
            },
        }
    cfg = cs_config.load_sieve_config(config_path, home=home, required=True)
    return {
        "configured": True,
        "config_path": str(config_path),
        "store": "" if cfg.store is None else str(cfg.store),
        "daily_at": _format_daily_at(cfg.daily_at),
        "ledger": "" if cfg.ledger is None else str(cfg.ledger),
        "evidence_root": "" if cfg.evidence_root is None else str(cfg.evidence_root),
        "buckets": "" if cfg.buckets is None else str(cfg.buckets),
        "leads": "" if cfg.leads is None else str(cfg.leads),
    }


def _escape_char(char: str) -> str:
    """Escape `char` for a TOML basic string."""
    if char in _SHORT_ESCAPES:
        return _SHORT_ESCAPES[char]
    code = ord(char)
    if code < _FIRST_PRINTABLE or code == _DELETE:
        return f"\\u{code:04X}"
    if code > _BMP_MAX:
        return f"\\U{code:08X}"
    return char


def _toml_quote(value: str) -> str:
    """Return `value` as a valid TOML basic string, quotes included."""
    return '"' + "".join(_escape_char(char) for char in value) + '"'


def _file_ending(text: str) -> str:
    r"""Return `text`'s first line ending, or `\n` when it has none."""
    found = _ENDING.search(text)
    return found.group() if found else "\n"


def _validate_updates(
    *,
    store: str | None,
    daily_at: str | None,
    ledger: str | None,
    evidence_root: str | None,
) -> tuple[dict[str, str], dict[str, int] | None]:
    """Validate requested config edits and return `(raw_updates, parsed_daily_at)`."""
    updates: dict[str, str] = {}
    for key, value in (
        ("store", store),
        ("ledger", ledger),
        ("evidence_root", evidence_root),
    ):
        if value is None:
            continue
        if "\x00" in value:
            raise EditError(f"`{key}` holds a NUL character")
        if _SURROGATE.search(value):
            raise EditError(f"`{key}` holds a lone surrogate code point")
        updates[key] = value
    parsed_daily: dict[str, int] | None = None
    if daily_at is not None:
        try:
            parsed_daily = launchd_agent.parse_daily_at(daily_at)
        except ValueError as exc:
            raise EditError(str(exc)) from exc
        updates["daily_at"] = daily_at
    return updates, parsed_daily


def _apply_key_edit(
    lines: list[str], key: str, value: str, *, present_in_toml: bool, eol: str
) -> None:
    """Update, remove, or append `key` in `lines` while preserving comments and layout."""
    match_idx: int | None = None
    match_obj: re.Match[str] | None = None
    for idx, line in enumerate(lines):
        found = _ASSIGNMENT.match(line)
        if found is not None and found["key"] == key:
            match_idx, match_obj = idx, found
            break
    if match_idx is not None and match_obj is not None:
        if value == "":
            del lines[match_idx]
        else:
            lines[match_idx] = (
                f"{match_obj['head']}{_toml_quote(value)}{match_obj['tail']}"
            )
        return
    if present_in_toml:
        raise EditError(
            f"`{key}` is written in a form that cannot be edited in place; "
            "rewrite it as a single-line assignment"
        )
    if value == "":
        return
    if lines and not lines[-1].endswith(("\n", "\r")):
        lines[-1] = lines[-1] + eol
    lines.append(f"{key} = {_toml_quote(value)}{eol}")


def _expected_config(
    before: cs_config.SieveConfig,
    updates: Mapping[str, str],
    parsed_daily: dict[str, int] | None,
) -> cs_config.SieveConfig:
    """Build the `SieveConfig` that `edit_config_text` must parse back to."""
    changes: dict[str, object] = {}
    for key in _PATH_KEYS:
        if key in updates:
            raw = updates[key]
            changes[key] = (
                None
                if raw == ""
                else cs_config.resolve(raw, home=_ANYWHERE, base=_ANYWHERE)
            )
    if parsed_daily is not None:
        changes["daily_at"] = parsed_daily
    return dataclasses.replace(before, **changes)  # type: ignore[arg-type]


# fuzz-target
def edit_config_text(
    text: str,
    *,
    store: str | None = None,
    daily_at: str | None = None,
    ledger: str | None = None,
    evidence_root: str | None = None,
) -> str:
    """Edit `crashsieve.toml` text preserving comments, verifying the result parses back.

    :raises EditError: `text` is invalid, a requested value is invalid, an existing key is
        not editable in place, or the edited text does not parse back as requested.
    """
    try:
        before = cs_config.parse_sieve_config(text, home=_ANYWHERE, base=_ANYWHERE)
    except cs_config.ConfigError as exc:
        raise EditError(f"config does not parse: {exc}") from exc
    updates, parsed_daily = _validate_updates(
        store=store,
        daily_at=daily_at,
        ledger=ledger,
        evidence_root=evidence_root,
    )
    raw_keys = set(tomllib.loads(text))
    lines = _LINES.findall(text)
    eol = _file_ending(text)
    for key, value in updates.items():
        _apply_key_edit(lines, key, value, present_in_toml=key in raw_keys, eol=eol)
    edited = "".join(lines)
    try:
        after = cs_config.parse_sieve_config(edited, home=_ANYWHERE, base=_ANYWHERE)
    except (
        cs_config.ConfigError
    ) as exc:  # pragma: no cover - guarded by _apply_key_edit
        raise EditError(f"the edited config does not parse: {exc}") from exc
    if after != _expected_config(before, updates, parsed_daily):
        raise EditError("the edited config does not read back as asked")
    return edited


def _refuse_symlinks(path: Path) -> None:
    """Refuse writing when `path` or its parent directory is a symbolic link."""
    if path.parent.is_symlink():
        raise EditError(f"refusing to write through symlink directory {path.parent}")
    if path.is_symlink():
        raise EditError(f"refusing to overwrite symlink {path}")


@contextmanager
def _config_lock(state: Path) -> Iterator[None]:
    """Hold `config.lock` in `state` with escalating retries."""
    state.mkdir(parents=True, exist_ok=True, mode=STATE_DIR_MODE)
    lock_path = state / CONFIG_LOCK_NAME
    lock = run_lock.acquire(lock_path, private=PRIVATE_LOCK)
    for wait in LOCK_WAITS:
        if lock is not None:
            break
        # Poll interval of an escalating retry, not a fixed settle delay.
        _sleep(wait)
        lock = run_lock.acquire(lock_path, private=PRIVATE_LOCK)
    if lock is None:
        raise EditError("another crashsieve is changing the config; try again")
    with lock:
        yield


def ensure_store(store_path: Path) -> bool:
    """Create an empty valid TOML store at `store_path` (mode `0600`) if absent.

    Returns True when a new store file was created, False when one already existed.
    """
    _refuse_symlinks(store_path)
    if store_path.exists():
        return False
    store_path.parent.mkdir(parents=True, exist_ok=True, mode=_PRIVATE_DIR_MODE)
    try:
        atomic_write.create_bytes(
            store_path, _EMPTY_STORE_BYTES, mode=_PRIVATE_FILE_MODE
        )
    except FileExistsError:
        return False
    cs_store.load_store(store_path)
    return True


def _write_config_atomic(config_path: Path, text: str) -> None:
    """Atomically write `text` to `config_path` at mode `0600`, refusing symlinks."""
    _refuse_symlinks(config_path)
    config_path.parent.mkdir(parents=True, exist_ok=True, mode=_PRIVATE_DIR_MODE)
    replaced = atomic_write.replace_bytes(
        config_path,
        text.encode("utf-8"),
        mode=_PRIVATE_FILE_MODE,
        before_rename=lambda _staging: (
            not config_path.is_symlink() and not config_path.parent.is_symlink()
        ),
    )
    if not replaced:  # pragma: no cover - TOCTOU symlink swap mid-write
        raise EditError(f"refusing to overwrite symlink {config_path}")


def _do_show_config(args: argparse.Namespace, host: Host) -> int:
    """Handle `--mode show-config`."""
    config_path = (
        args.config or cs_config.default_config_path(host.env, host.home)
    ).absolute()
    payload = show_config_payload(config_path, home=host.home)
    if args.format == "json":
        host.out.write(json.dumps(payload, indent=2, ensure_ascii=True) + "\n")
        return EXIT_OK
    if not payload["configured"]:
        say(f"config: {payload['config_path']} (not configured)", host.out)
        say(f"daily_at: {DEFAULT_DAILY_AT} (default)", host.out)
        return EXIT_OK
    say(f"config: {payload['config_path']}", host.out)
    for key in ("store", "daily_at", "ledger", "evidence_root", "buckets", "leads"):
        val = payload[key]
        say(f"{key}: {val if val else '(unset)'}", host.out)
    return EXIT_OK


def _do_set_config(args: argparse.Namespace, host: Host) -> int:
    """Handle `--mode set-config`: lock, edit, optionally create store, write, verify."""
    config_path = (
        args.config or cs_config.default_config_path(host.env, host.home)
    ).absolute()
    store_val = None if args.store is None else str(args.store)
    ledger_val = None if args.ledger is None else str(args.ledger)
    evidence_val = args.evidence_root
    state = state_dir(args, host)
    store_created = False
    created_store_path: Path | None = None
    with _config_lock(state):
        _refuse_symlinks(config_path)
        try:
            existing_text = atomic_write.read_bytes_nofollow(
                config_path, max_bytes=cs_config.MAX_CONFIG_BYTES
            ).data.decode("utf-8")
        except FileNotFoundError:
            existing_text = ""
        except (OSError, UnicodeDecodeError) as exc:
            raise EditError(f"cannot read {config_path}: {exc}") from exc
        edited = edit_config_text(
            existing_text,
            store=store_val,
            daily_at=args.daily_at,
            ledger=ledger_val,
            evidence_root=evidence_val,
        )
        if args.create_store and store_val:
            resolved_store = cs_config.resolve(
                store_val, home=host.home, base=config_path.parent
            )
            store_created = ensure_store(resolved_store)
            if store_created:
                created_store_path = resolved_store
        _write_config_atomic(config_path, edited)
        payload = show_config_payload(config_path, home=host.home)
    if args.format == "json":
        out_doc = dict(payload)
        out_doc["store_created"] = store_created
        host.out.write(json.dumps(out_doc, indent=2, ensure_ascii=True) + "\n")
        return EXIT_OK
    say(f"updated {config_path}", host.out)
    if created_store_path is not None:
        say(f"created store {created_store_path}", host.out)
    return EXIT_OK


HANDLERS: Mapping[str, Handler] = {
    SHOW_CONFIG: _do_show_config,
    SET_CONFIG: _do_set_config,
}

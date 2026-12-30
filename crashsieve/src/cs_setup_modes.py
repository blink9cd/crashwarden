"""crashsieve's setup modes: `--mode init` (starter buckets.toml) and `--mode doctor`.

`init` writes a starter `buckets.toml` and `crashsieve.toml` beside it, using atomic
writes and refusing symlinks, keeping existing files untouched unless `--force` is given.
`doctor` inspects Python, configuration, bucket rules, crashkeep archive, store, ledger,
evidence root, and optional sourcewarden leads, returning exit 0 when no check fails and
exit 1 when any check fails.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Final

import atomic_write
import cs_buckets
import cs_config
import cs_leads
import cs_ledger
import cs_store
from cs_alert_modes import EXIT_OK, say
from cs_host import Host, UsageError

INIT: Final = "init"
DOCTOR: Final = "doctor"
MODES: Final = (INIT, DOCTOR)
EXIT_ATTENTION: Final = 1
_PRIVATE_FILE_MODE: Final = 0o600
_PRIVATE_DIR_MODE: Final = 0o700
_MAX_LEDGER_BYTES: Final = 16 * 1024 * 1024
_BUCKETS_FILENAME: Final = "buckets.toml"
#: The sentence crashsieve's --help epilog gives the setup modes.
EPILOG: Final = (
    "--mode init writes starter crashsieve.toml and buckets.toml files (use --force to "
    "overwrite existing files); --mode doctor checks prerequisites, config, buckets, "
    "archive, store, ledger, evidence root, and leads (exit 0 ok/warn, 1 fail)."
)

STARTER_BUCKETS_TOML: Final = """\
# Starter bucket rules for crashsieve. Edit patterns to match your local tools.
# Rules are evaluated top down; unmatched reports stay in the `wild` headline bucket.

[[rule]]
bucket = "lab"
display = "quiet"
process = "lab_*"

[[rule]]
bucket = "fuzz"
display = "headline"
producer = ["libfuzzer"]

[[rule]]
bucket = "build"
display = "silent"
process = "probe_*"
"""

STARTER_CONFIG_TOML: Final = """\
# Starter crashsieve configuration. Paths without ~/ resolve relative to this folder.
buckets = "buckets.toml"
# store = "signatures.toml"
# ledger = "triage-ledger.md"
# evidence_root = "evidence"
# leads = "../sourcewarden/leads.json"
"""

Handler = Callable[[argparse.Namespace, Host], int]


@dataclass(frozen=True)
class CheckResult:
    """One diagnostic check reported by `--mode doctor`."""

    name: str
    status: str
    detail: str


def add_options(parser: argparse.ArgumentParser) -> None:
    """Add setup-mode options (`--force` and `--force-buckets` for `--mode init`)."""
    parser.add_argument(
        "--force",
        action="store_true",
        help="init: overwrite existing starter crashsieve.toml and buckets.toml files",
    )
    parser.add_argument(
        "--force-buckets",
        action="store_true",
        help="init: overwrite an existing buckets.toml without overwriting crashsieve.toml",
    )


def check_options(args: argparse.Namespace) -> None:
    """Refuse `--force` and `--force-buckets` outside `--mode init`."""
    if args.force and args.mode != INIT:
        raise UsageError("--force is for --mode init only")
    if args.force_buckets and args.mode != INIT:
        raise UsageError("--force-buckets is for --mode init only")


def _refuse_symlinks(path: Path) -> None:
    """Refuse writing when `path` or its parent directory is a symbolic link."""
    if path.parent.is_symlink():
        raise UsageError(f"refusing to write through symlink directory {path.parent}")
    if path.is_symlink():
        raise UsageError(f"refusing to overwrite symlink {path}")


def _write_starter(
    path: Path, text: str, *, force: bool, created: list[str], kept: list[str]
) -> None:
    """Write `text` atomically to `path` unless it exists and `force` is False."""
    _refuse_symlinks(path)
    data = text.encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True, mode=_PRIVATE_DIR_MODE)
    if not force:
        try:
            atomic_write.create_bytes(path, data, mode=_PRIVATE_FILE_MODE)
        except FileExistsError:
            kept.append(str(path))
            return
        created.append(str(path))
        return
    replaced = atomic_write.replace_bytes(
        path,
        data,
        mode=_PRIVATE_FILE_MODE,
        before_rename=lambda _staging: (
            not path.is_symlink() and not path.parent.is_symlink()
        ),
    )
    if not replaced:  # pragma: no cover - TOCTOU symlink swap mid-write
        raise UsageError(f"refusing to overwrite symlink {path}")
    created.append(str(path))


def _do_init(args: argparse.Namespace, host: Host) -> int:
    """Write starter `buckets.toml` and `crashsieve.toml` files."""
    config_path = (
        args.config or cs_config.default_config_path(host.env, host.home)
    ).absolute()
    buckets_path = config_path.parent / _BUCKETS_FILENAME
    # Validate both targets before creating or writing either file (no partial writes).
    _refuse_symlinks(buckets_path)
    _refuse_symlinks(config_path)
    created: list[str] = []
    kept: list[str] = []
    _write_starter(
        buckets_path,
        STARTER_BUCKETS_TOML,
        force=args.force or getattr(args, "force_buckets", False),
        created=created,
        kept=kept,
    )
    _write_starter(
        config_path,
        STARTER_CONFIG_TOML,
        force=args.force,
        created=created,
        kept=kept,
    )
    if args.format == "json":
        payload = {
            "ok": True,
            "config_path": str(config_path),
            "buckets_path": str(buckets_path),
            "created": created,
            "kept": kept,
        }
        host.out.write(json.dumps(payload, indent=2, ensure_ascii=True) + "\n")
        return EXIT_OK
    for path in created:
        say(f"created {path}", host.out)
    for path in kept:
        say(f"kept existing {path}", host.out)
    return EXIT_OK


def _check_config(
    config_path: Path, host: Host
) -> tuple[CheckResult, cs_config.SieveConfig | None]:
    """Check `crashsieve.toml` existence and validity."""
    if not config_path.exists() and not config_path.is_symlink():
        return (
            CheckResult(
                "config",
                "warn",
                f"no config at {config_path}; run --mode init to create starter files",
            ),
            None,
        )
    try:
        cfg = cs_config.load_sieve_config(config_path, home=host.home, required=True)
    except cs_config.ConfigError as exc:
        return CheckResult("config", "fail", str(exc)), None
    return CheckResult("config", "ok", f"valid config at {config_path}"), cfg


def _check_buckets(cfg: cs_config.SieveConfig | None) -> CheckResult:
    """Check configured `buckets.toml` rules."""
    if cfg is None or cfg.buckets is None:
        return CheckResult(
            "buckets",
            "warn",
            "no buckets file configured; run --mode init to generate buckets.toml",
        )
    try:
        rules = cs_buckets.load_buckets(cfg.buckets)
    except cs_buckets.BucketsError as exc:
        return CheckResult("buckets", "fail", str(exc))
    return CheckResult("buckets", "ok", f"{len(rules.rules)} rule(s) in {cfg.buckets}")


def _check_archive(host: Host) -> CheckResult:
    """Check crashkeep archive discovery."""
    archive = cs_config.crashkeep_archive(host.env, host.home, host.platform)
    if archive is None:
        return CheckResult(
            "crashkeep_archive",
            "warn",
            "crashkeep config not found; use --path or install crashkeep",
        )
    if not archive.is_dir():
        return CheckResult(
            "crashkeep_archive",
            "warn",
            f"archive folder does not exist yet: {archive}",
        )
    return CheckResult("crashkeep_archive", "ok", f"archive folder ready at {archive}")


def _check_store(cfg: cs_config.SieveConfig | None) -> CheckResult:
    """Check configured signatures store."""
    if cfg is None or cfg.store is None:
        return CheckResult("store", "warn", "no store configured in crashsieve.toml")
    try:
        store = cs_store.load_store(cfg.store)
    except cs_store.StoreError as exc:
        return CheckResult("store", "fail", str(exc))
    return CheckResult(
        "store", "ok", f"{len(store.entries)} entry/entries in {cfg.store}"
    )


def _check_ledger(cfg: cs_config.SieveConfig | None) -> CheckResult:
    """Check configured markdown ledger and its generated block markers."""
    if cfg is None or cfg.ledger is None:
        return CheckResult("ledger", "warn", "no ledger configured in crashsieve.toml")
    try:
        raw = atomic_write.read_bytes_nofollow(
            cfg.ledger, max_bytes=_MAX_LEDGER_BYTES
        ).data.decode("utf-8")
        cs_ledger.replace_block(raw, "\n")
    except (OSError, UnicodeDecodeError, cs_ledger.LedgerError) as exc:
        return CheckResult("ledger", "fail", f"{cfg.ledger}: {exc}")
    return CheckResult("ledger", "ok", f"ledger markers valid in {cfg.ledger}")


def _check_evidence(cfg: cs_config.SieveConfig | None) -> CheckResult:
    """Check configured evidence root directory."""
    if cfg is None or cfg.evidence_root is None:
        return CheckResult(
            "evidence_root",
            "warn",
            "no evidence_root configured in crashsieve.toml",
        )
    if not cfg.evidence_root.is_dir():
        return CheckResult(
            "evidence_root",
            "warn",
            f"evidence_root is not mounted or missing: {cfg.evidence_root}",
        )
    return CheckResult(
        "evidence_root", "ok", f"evidence_root ready at {cfg.evidence_root}"
    )


def _check_leads(cfg: cs_config.SieveConfig | None) -> CheckResult:
    """Check optional sourcewarden leads file."""
    if cfg is None or cfg.leads is None:
        return CheckResult(
            "leads", "warn", "no sourcewarden leads file configured (optional)"
        )
    try:
        leads = cs_leads.load_leads(cfg.leads)
    except cs_leads.LeadsError as exc:
        return CheckResult("leads", "fail", str(exc))
    return CheckResult("leads", "ok", f"{len(leads)} open lead(s) in {cfg.leads}")


def _do_doctor(args: argparse.Namespace, host: Host) -> int:
    """Run prerequisite and configuration diagnostics for crashsieve."""
    config_path = (
        args.config or cs_config.default_config_path(host.env, host.home)
    ).absolute()
    cfg_check, cfg = _check_config(config_path, host)
    checks = [
        CheckResult(
            "python",
            "ok",
            f"Python {sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
        ),
        cfg_check,
        _check_buckets(cfg),
        _check_archive(host),
        _check_store(cfg),
        _check_ledger(cfg),
        _check_evidence(cfg),
        _check_leads(cfg),
    ]
    failed = any(check.status == "fail" for check in checks)
    if args.format == "json":
        payload = {
            "ok": not failed,
            "config_path": str(config_path),
            "checks": [asdict(check) for check in checks],
        }
        host.out.write(json.dumps(payload, indent=2, ensure_ascii=True) + "\n")
    else:
        for check in checks:
            say(f"[{check.status}] {check.name}: {check.detail}", host.out)
    return EXIT_ATTENTION if failed else EXIT_OK


HANDLERS: Mapping[str, Handler] = {
    INIT: _do_init,
    DOCTOR: _do_doctor,
}

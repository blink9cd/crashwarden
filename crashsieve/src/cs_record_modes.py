"""crashsieve's `record` mode: attach a signature to a store entry, creating it if asked.

With `--bucket`, every new signature of that bucket in the sweep (narrowed by `--since`)
is attached to the one entry instead, folded into the store in memory and written once; a
signature another entry already holds is never moved. With `--lead-only`, an open lead is
filed with no signature at all, for a finding that is not a crash (a hang, a slow input): it
covers no report until a later `record` attaches a signature to it. `record` writes the store, the one
file crashsieve writes on a person's word alone, then rebuilds the default page when that
store is the one the alert agent reads (`cs_page_modes.refresh_after_record`). The store
and the ledger are often version-controlled, so both are written readable by everyone
(`write_readable`).

The shared `atomic_write` library must already be importable: the caller installs it
through `cs_libs.install` first.
"""

from __future__ import annotations

import argparse
import contextlib
import time
from collections.abc import Callable, Iterator, Mapping
from pathlib import Path

import atomic_write
import cs_bucketing
import cs_config
import cs_page_modes
import cs_store
import cs_sweep
import run_lock
from cs_alert import OPEN_LEAD
from cs_alert_modes import (
    archive_paths,
    require_inputs,
    say,
    state_dir,
    window,
)
from cs_alert_record import PRIVATE_LOCK, STATE_DIR_MODE
from cs_group import by_signature
from cs_host import Host, UsageError

EXIT_OK = 0
# The store and ledger are often version-controlled, so they are readable by everyone.
COMMITTED_MODE = 0o644
STORE_LOCK_NAME = "store.lock"
_LOCK_WAITS: tuple[float, ...] = (0.05, 0.1, 0.25, 0.5)
_sleep = time.sleep

Handler = Callable[[argparse.Namespace, cs_config.SieveConfig, Host], int]


def add_options(parser: argparse.ArgumentParser) -> None:
    """The options `record` adds: one bucket by its name, and a lead with no signature."""
    parser.add_argument(
        "--bucket",
        help="sweep, record: a bucket name from the rules file the config's buckets "
        "key names; wild is every report no rule matches. record attaches every new "
        "signature of the bucket to --entry, instead of --signature",
    )
    parser.add_argument(
        "--lead-only",
        action="store_true",
        help="record: file --entry as a new open lead with no signature, for a finding "
        "that is not a crash; needs --verdict open-lead, --label and --summary, and "
        "takes no --signature or --bucket",
    )


def new_entry(args: argparse.Namespace, host: Host) -> cs_store.Entry | None:
    """The entry `--verdict`, `--label`, `--summary` and `--link` describe, if any.

    :raises UsageError: a verdict without a label and a summary, or entry fields without
        a verdict.
    """
    if args.verdict is None:
        if args.label or args.summary or args.link:
            raise UsageError(
                "--label, --summary and --link describe a new entry: give --verdict too"
            )
        return None
    if not args.label or not args.summary:
        raise UsageError("a new entry needs --label and --summary with --verdict")
    return cs_store.Entry(
        slug=args.entry,
        label=args.label,
        verdict=args.verdict,
        first_seen=host.now().date().isoformat(),
        summary=args.summary,
        link=args.link or "",
        signatures=(),
    )


def refuse_symlinks(path: Path) -> None:
    """Refuse writing when `path` or its parent directory is a symbolic link."""
    if path.parent.is_symlink():
        raise OSError(f"refusing to write through symlink directory {path.parent}")
    if path.is_symlink():
        raise OSError(f"refusing to overwrite symlink {path}")


def write_readable(path: Path, text: str) -> None:
    """Replace the stored file at `path` with `text` in one step, readable by everyone."""
    refuse_symlinks(path)
    replaced = atomic_write.replace_bytes(
        path,
        text.encode("utf-8"),
        mode=COMMITTED_MODE,
        before_rename=lambda _staging: (
            not path.is_symlink() and not path.parent.is_symlink()
        ),
    )
    if not replaced:  # pragma: no cover - TOCTOU symlink swap mid-write
        raise OSError(f"refusing to overwrite symlink {path}")


@contextlib.contextmanager
def _store_lock(state: Path) -> Iterator[None]:
    """Serialize concurrent store updates with an escalating retry lock in `state`."""
    state.mkdir(parents=True, exist_ok=True, mode=STATE_DIR_MODE)
    lock_path = state / STORE_LOCK_NAME
    lock = run_lock.acquire(lock_path, private=PRIVATE_LOCK)
    for wait in _LOCK_WAITS:
        if lock is not None:
            break
        # Poll interval of an escalating retry, not a fixed settle delay.
        _sleep(wait)
        lock = run_lock.acquire(lock_path, private=PRIVATE_LOCK)
    if lock is None:
        raise UsageError("another crashsieve is updating the store; try again")
    with lock:
        yield


def _write_store(path: Path, store: cs_store.Store) -> None:
    """Write `store` to `path`, re-checked against every rule the store file holds."""
    text = cs_store.render_store(store)
    # Parsed once more right before writing: every rule the store file holds, the
    # home-folder path refusal included, is checked on the exact text that is written.
    cs_store.parse_store(text)
    write_readable(path, text)


def do_record(
    args: argparse.Namespace, config: cs_config.SieveConfig, host: Host
) -> int:
    """Attach a signature to a store entry, creating the entry when `--verdict` is given.

    With `--bucket`, attach every new signature of that bucket instead (`_record_bucket`);
    with `--lead-only`, file an open lead with no signature (`_record_lead_only`).
    """
    path = args.store or config.store
    if path is None:
        raise UsageError("record needs --store, or a store in the config")
    if args.lead_only:
        return _record_lead_only(args, config, host, path)
    if args.bucket is not None:
        return _record_bucket(args, config, host, path)
    if not args.signature or not args.entry:
        raise UsageError("record needs --signature and --entry")
    new = new_entry(args, host)
    with _store_lock(state_dir(args, host)):
        updated = cs_store.record(
            cs_store.load_store(path),
            signature=args.signature,
            slug=args.entry,
            new=new,
        )
        _write_store(path, updated)
    added = f"added {args.entry} ({args.verdict}); " if new is not None else ""
    say(f"{added}recorded {args.signature} in {args.entry}", host.out)
    cs_page_modes.refresh_after_record(args, config, host, path)
    return EXIT_OK


def _record_lead_only(
    args: argparse.Namespace, config: cs_config.SieveConfig, host: Host, path: Path
) -> int:
    """File `--entry` as a new open lead with no signature, writing the store once.

    :raises UsageError: `--signature` or `--bucket` too, no `--entry`, a verdict other
        than open-lead, or no `--label` or `--summary`.
    :raises cs_store.StoreError: the slug exists, or the store could not hold the entry.
    """
    if args.signature is not None or args.bucket is not None:
        raise UsageError("record --lead-only takes no --signature and no --bucket")
    if not args.entry:
        raise UsageError("record --lead-only needs --entry")
    # Any other verdict is a decision, and a decided finding needs no lead to wait on.
    new = new_entry(args, host) if args.verdict == OPEN_LEAD else None
    if new is None:
        raise UsageError(f"record --lead-only needs --verdict {OPEN_LEAD}")
    with _store_lock(state_dir(args, host)):
        _write_store(path, cs_store.add(cs_store.load_store(path), new))
    say(f"added {new.slug} ({new.verdict}), a lead with no signature", host.out)
    cs_page_modes.refresh_after_record(args, config, host, path)
    return EXIT_OK


def _unrecorded(
    args: argparse.Namespace,
    config: cs_config.SieveConfig,
    host: Host,
    store: cs_store.Store,
) -> list[str]:
    """The signatures of bucket `--bucket` in the sweep that `store` does not know.

    :raises UsageError: no `--path` and no crashkeep archive to read, or a path that
        does not exist.
    :raises cs_buckets.BucketsError: the rules file is refused, or names no such bucket.
    """
    paths = archive_paths(args, host)
    if paths is None:
        raise UsageError("no reports to read: give --path, or install crashkeep")
    require_inputs(paths, None)
    rules = cs_bucketing.rules_for(config)
    swept = cs_sweep.sweep(paths, since=args.since, window=window(args), rules=rules)
    chosen = cs_sweep.only_bucket(swept, args.bucket, rules)
    return [s for s in by_signature(chosen.rows) if store.lookup(s) is None]


def _record_bucket(
    args: argparse.Namespace, config: cs_config.SieveConfig, host: Host, path: Path
) -> int:
    """Attach every new signature of `--bucket` to `--entry`, writing the store once.

    Only unrecorded signatures are taken, so no verdict is ever overwritten. The first
    signature brings the new entry when `--verdict` is given.

    :raises UsageError: `--signature` too, or no `--entry`.
    """
    if args.signature is not None:
        raise UsageError("record takes --signature or --bucket, not both")
    if not args.entry:
        raise UsageError("record --bucket needs --entry")
    new = new_entry(args, host)
    with _store_lock(state_dir(args, host)):
        store = cs_store.load_store(path)
        signatures = _unrecorded(args, config, host, store)
        if not signatures:
            say(f"nothing to record in {args.bucket}", host.out)
            return EXIT_OK
        updated = store
        for index, signature in enumerate(signatures):
            updated = cs_store.record(
                updated,
                signature=signature,
                slug=args.entry,
                new=None if index else new,
            )
        _write_store(path, updated)
    if new is not None:
        say(f"added {args.entry} ({args.verdict})", host.out)
    for signature in signatures:
        say(f"recorded {signature} in {args.entry}", host.out)
    cs_page_modes.refresh_after_record(args, config, host, path)
    return EXIT_OK


HANDLERS: Mapping[str, Handler] = {"record": do_record}

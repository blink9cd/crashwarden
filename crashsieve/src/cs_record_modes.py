"""crashsieve's `record` mode: attach a signature to a store entry, creating it if asked.

With `--bucket`, every new signature of that bucket in the sweep (narrowed by `--since`)
is attached to the one entry instead, folded into the store in memory and written once; a
signature another entry already holds is never moved. `record` writes the store, the one
file crashsieve writes on a person's word alone, then rebuilds the default page when that
store is the one the alert agent reads (`cs_page_modes.refresh_after_record`). The store
and the ledger are often version-controlled, so both are written readable by everyone
(`write_readable`).

The shared `atomic_write` library must already be importable: the caller installs it
through `cs_libs.install` first.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Mapping
from pathlib import Path

import atomic_write
import cs_bucketing
import cs_config
import cs_page_modes
import cs_store
import cs_sweep
from cs_alert_modes import archive_paths, require_inputs, say, window
from cs_group import by_signature
from cs_host import Host, UsageError

EXIT_OK = 0
# The store and ledger are often version-controlled, so they are readable by everyone.
COMMITTED_MODE = 0o644

Handler = Callable[[argparse.Namespace, cs_config.SieveConfig, Host], int]


def add_options(parser: argparse.ArgumentParser) -> None:
    """The option the bucket work adds: one bucket, by its name in the rules file."""
    parser.add_argument(
        "--bucket",
        help="sweep, record: a bucket name from the rules file the config's buckets "
        "key names; wild is every report no rule matches. record attaches every new "
        "signature of the bucket to --entry, instead of --signature",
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


def write_readable(path: Path, text: str) -> None:
    """Replace the stored file at `path` with `text` in one step, readable by everyone."""
    atomic_write.replace_bytes(path, text.encode("utf-8"), mode=COMMITTED_MODE)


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

    With `--bucket`, attach every new signature of that bucket instead (`_record_bucket`).
    """
    path = args.store or config.store
    if path is None:
        raise UsageError("record needs --store, or a store in the config")
    if args.bucket is not None:
        return _record_bucket(args, config, host, path)
    if not args.signature or not args.entry:
        raise UsageError("record needs --signature and --entry")
    new = new_entry(args, host)
    updated = cs_store.record(
        cs_store.load_store(path), signature=args.signature, slug=args.entry, new=new
    )
    _write_store(path, updated)
    added = f"added {args.entry} ({args.verdict}); " if new is not None else ""
    say(f"{added}recorded {args.signature} in {args.entry}", host.out)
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
    store = cs_store.load_store(path)
    signatures = _unrecorded(args, config, host, store)
    if not signatures:
        say(f"nothing to record in {args.bucket}", host.out)
        return EXIT_OK
    updated = store
    for index, signature in enumerate(signatures):
        updated = cs_store.record(
            updated, signature=signature, slug=args.entry, new=None if index else new
        )
    _write_store(path, updated)
    if new is not None:
        say(f"added {args.entry} ({args.verdict})", host.out)
    for signature in signatures:
        say(f"recorded {signature} in {args.entry}", host.out)
    cs_page_modes.refresh_after_record(args, config, host, path)
    return EXIT_OK


HANDLERS: Mapping[str, Handler] = {"record": do_record}

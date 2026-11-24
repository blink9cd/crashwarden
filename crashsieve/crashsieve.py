#!/usr/bin/env python3
"""crashsieve: triage crash reports into signatures and bursts, and record the verdicts.

Entry point. `--mode sweep` prints one row per report, grouped by signature, with known
signatures marked from the store; `--mode record` adds a verdict to the store; `--mode
ledger` regenerates the triage ledger's tables from the store; `--mode capture` freezes one
signature's or one burst's reports as evidence. `--mode alert` notifies about new
signatures, suspect bursts and grown open leads; `--mode session-check` prints one line
naming each unrecorded signature and each open lead grown since its store entry last
changed. `--mode page` writes the sweep page; `--mode icon` writes the mark's teal tile, a
standalone SVG, to `--out`. `--mode install`, `uninstall`, `status`, `enable` and
`disable` manage, judge and switch the alert agent.
Design: crashsieve.md.

The script puts its own `src/` folder on `sys.path`, then the shared libraries
through `cs_libs`, so it runs from any working directory with no install step.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable, Mapping
from datetime import date, datetime, timedelta
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE / "src"))
import cs_libs  # noqa: E402 - follows the sys.path bootstrap above

cs_libs.install(_HERE / "src" / "cs_libs.py")
import atomic_write  # noqa: E402 - follows the library bootstrap above
import cs_agent  # noqa: E402 - as above
import cs_agent_modes  # noqa: E402 - as above
import cs_alert_modes  # noqa: E402 - as above
import cs_capture  # noqa: E402 - as above
import cs_config  # noqa: E402 - as above
import cs_ledger  # noqa: E402 - as above
import cs_notify  # noqa: E402 - as above
import cs_page_modes  # noqa: E402 - as above
import cs_store  # noqa: E402 - as above
import cs_sweep  # noqa: E402 - as above
import cw_launcher  # noqa: E402 - as above
import help_formatter  # noqa: E402 - as above
import launchd_agent  # noqa: E402 - as above
import stdio_utf8  # noqa: E402 - as above
from cs_alert_modes import say  # noqa: E402 - as above
from cs_host import Host, UsageError  # noqa: E402 - as above

_OWN_MODES = ("sweep", "record", "ledger", "capture")
MODES = (
    *_OWN_MODES,
    *cs_alert_modes.MODES,
    *cs_page_modes.MODES,
    *cs_agent_modes.MODES,
)
FORMATS = ("table", "json")
EXIT_OK = 0
EXIT_CONFLICT = 1
EXIT_USAGE = 2
DEFAULT_WINDOW_MINUTES = 10
# The store and the ledger are committed files, so they are written readable by everyone.
COMMITTED_MODE = 0o644
EPILOG = (
    "Prerequisites: Python 3.12 or later; nothing to install. --mode sweep, capture, alert, "
    "session-check, and page read the reports under --path, or crashkeep's archive when --path is "
    "not given. The store and the ledger come from --store and --ledger, else from the "
    "optional config file; record and ledger write them, alert only reads the store. Exit 0 "
    "on success, 1 when capture found a conflict or alert cannot alert or did not write the "
    "sweep page, 2 on a usage or input error; session-check exits 0 once its options parse. --mode page "
    "writes the sweep page, one static HTML file, to --to or sweep.html in the state folder, "
    "mode 0600; either is refused inside a git work tree, and --to also refuses a file that "
    "is not an earlier page. --mode icon writes the teal tile, one SVG file, to --out, "
    "whose folder must exist. " + cs_agent_modes.EPILOG
)


def real_host() -> (
    Host
):  # pragma: no cover - the real process seam, replaced in every test
    """The running process's host: environment, home, clock, streams, notifier, launchd."""
    return Host(
        env=os.environ,
        home=Path.home(),
        now=lambda: datetime.now().astimezone(),
        out=sys.stdout,
        err=sys.stderr,
        notify=lambda title, text: cs_notify.notify(
            title, text, run=cs_notify.real_run
        ),
        launchctl=launchd_agent.real_launchctl,
        python=sys.executable,
        script=Path(__file__).resolve(),
        fstab=cs_agent.LIVE_FSTAB,
        prefix=sys.prefix,
        base_prefix=sys.base_prefix,
    )


def _iso_date(text: str) -> date:
    """`--since`'s value as a date."""
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a YYYY-MM-DD date") from None


def _positive_int(text: str) -> int:
    """`--window-minutes`'s value as a positive integer."""
    try:
        value = int(text)
    except ValueError:
        value = 0
    if value < 1:
        raise argparse.ArgumentTypeError(f"{text!r} is not a positive integer")
    return value


def _add_input_options(parser: argparse.ArgumentParser) -> None:
    """The options that choose which reports a sweep or a capture reads."""
    parser.add_argument(
        "--path",
        type=Path,
        action="append",
        help="sweep, capture, alert, session-check, page: a report file or folder "
        "(repeatable); unset means crashkeep's archive. A folder is searched for .ips, "
        ".hang, .dmp and .sanitizer files; a file named here is read whatever its name",
    )
    parser.add_argument(
        "--since",
        type=_iso_date,
        help="sweep, capture: YYYY-MM-DD; drop reports captured before that day",
    )
    parser.add_argument(
        "--window-minutes",
        type=_positive_int,
        default=DEFAULT_WINDOW_MINUTES,
        help="sweep, capture, alert, session-check, page: the longest gap between two "
        "reports of one build that keeps them in one burst",
    )


def _add_record_options(parser: argparse.ArgumentParser) -> None:
    """The options that name a signature, a burst, or an entry and its fields."""
    parser.add_argument(
        "--signature",
        help="record, capture, sweep: a 12-character signature ID; sweep shows only its "
        "reports, every field of each",
    )
    parser.add_argument(
        "--burst",
        help="capture, sweep: a burst ID, instead of --signature; sweep shows only its "
        "reports, every field of each",
    )
    parser.add_argument(
        "--entry",
        help="record: the store entry's slug; capture: names the evidence folder",
    )
    parser.add_argument(
        "--verdict",
        choices=cs_store.VERDICTS,
        help="record: create the entry with this verdict",
    )
    parser.add_argument("--label", help="record: a new entry's name in the ledger")
    parser.add_argument("--summary", help="record: a new entry's one-line finding")
    parser.add_argument("--link", help="record: a new entry's reference link")


def build_parser() -> argparse.ArgumentParser:
    """The command line: every argument is a named option."""
    parser = stdio_utf8.EscapingArgumentParser(
        description="Triage crash reports into signatures and bursts, and record verdicts.",
        epilog=EPILOG,
        formatter_class=help_formatter.UnsetHidingFormatter,
    )
    parser.add_argument("--mode", required=True, choices=MODES, help="what to do")
    _add_input_options(parser)
    parser.add_argument(
        "--format",
        choices=FORMATS,
        default="table",
        help="sweep and status: the output's form",
    )
    parser.add_argument(
        "--config",
        type=Path,
        help="the config file; unset means $XDG_CONFIG_HOME/crashwarden/crashsieve.toml, "
        "else ~/.config/crashwarden/crashsieve.toml, read only if it exists",
    )
    parser.add_argument(
        "--store",
        type=Path,
        help="sweep, record, ledger, alert, session-check, page, install: the store "
        "file; overrides the config's store",
    )
    parser.add_argument(
        "--ledger",
        type=Path,
        help="ledger: the ledger file; overrides the config's ledger",
    )
    _add_record_options(parser)
    parser.add_argument(
        "--to",
        type=Path,
        help="capture: the destination folder; overrides the config's evidence_root. "
        "page: the page file, with waiting.json written beside it; default sweep.html in "
        "the state folder",
    )
    parser.add_argument("--out", type=Path, help="icon only: the SVG file to write")
    cs_alert_modes.add_options(parser)
    return parser


def _inputs(args: argparse.Namespace, host: Host) -> list[Path]:
    """The report paths: `--path`, else crashkeep's archive.

    :raises UsageError: neither is available.
    """
    if args.path:
        return list(args.path)
    archive = cs_config.crashkeep_archive(host.env, host.home)
    if archive is None:
        raise UsageError("no reports to read: give --path, or install crashkeep")
    return [archive]


def _run_sweep(args: argparse.Namespace, host: Host) -> cs_sweep.Sweep:
    """Sweep the chosen inputs with the chosen `--since` and window."""
    return cs_sweep.sweep(
        _inputs(args, host),
        since=args.since,
        window=timedelta(minutes=args.window_minutes),
    )


def _store(path: Path | None) -> cs_store.Store:
    """The store at `path`, or an empty one when no store is named."""
    return cs_store.Store(()) if path is None else cs_store.load_store(path)


def _selected_files(args: argparse.Namespace, result: cs_sweep.Sweep) -> list[str]:
    """The files of `--signature`, else of `--burst`, in `result`.

    :raises UsageError: no report has the ID.
    """
    files = cs_sweep.select_files(result, signature=args.signature, burst=args.burst)
    if not files:
        wanted = args.signature if args.signature is not None else args.burst
        raise UsageError(f"no reports for {wanted}")
    return files


def _render_detail(
    args: argparse.Namespace, result: cs_sweep.Sweep, store: cs_store.Store
) -> str:
    """One signature or one burst: its detail view, or the JSON restricted to its rows."""
    chosen = cs_sweep.restrict(result, set(_selected_files(args, result)))
    if args.format == "json":
        return cs_sweep.render_json(chosen, store)
    if args.signature is not None:
        return cs_sweep.render_signature_detail(args.signature, chosen.rows, store)
    # The chosen files are exactly one burst's, so it is the only burst kept.
    return cs_sweep.render_burst_detail(chosen.bursts[0], chosen.rows)


def _do_sweep(
    args: argparse.Namespace, config: cs_config.SieveConfig, host: Host
) -> int:
    """Print the sweep as a table or as JSON, or one signature's or burst's detail."""
    if args.signature is not None and args.burst is not None:
        raise UsageError("sweep takes at most one of --signature and --burst")
    result = _run_sweep(args, host)
    store = _store(args.store or config.store)
    if args.signature is not None or args.burst is not None:
        host.out.write(_render_detail(args, result, store))
        return EXIT_OK
    render = cs_sweep.render_json if args.format == "json" else cs_sweep.render_table
    host.out.write(render(result, store))
    return EXIT_OK


def _new_entry(args: argparse.Namespace, host: Host) -> cs_store.Entry | None:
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


def _write_committed(path: Path, text: str) -> None:
    """Replace the committed file at `path` with `text`, in one step."""
    atomic_write.replace_bytes(path, text.encode("utf-8"), mode=COMMITTED_MODE)


def _do_record(
    args: argparse.Namespace, config: cs_config.SieveConfig, host: Host
) -> int:
    """Attach a signature to a store entry, creating the entry when `--verdict` is given."""
    path = args.store or config.store
    if path is None:
        raise UsageError("record needs --store, or a store in the config")
    if not args.signature or not args.entry:
        raise UsageError("record needs --signature and --entry")
    new = _new_entry(args, host)
    updated = cs_store.record(
        cs_store.load_store(path), signature=args.signature, slug=args.entry, new=new
    )
    text = cs_store.render_store(updated)
    # Parsed once more right before writing: every rule the store file holds, the
    # home-folder path refusal included, is checked on the exact text that is committed.
    cs_store.parse_store(text)
    _write_committed(path, text)
    added = f"added {args.entry} ({args.verdict}); " if new is not None else ""
    say(f"{added}recorded {args.signature} in {args.entry}", host.out)
    return EXIT_OK


def _read_ledger(path: Path) -> str:
    """The ledger's text, line endings kept, so a CRLF ledger stays CRLF.

    :raises cs_ledger.LedgerError: the file is not UTF-8.
    """
    try:
        return path.read_bytes().decode("utf-8")
    except UnicodeDecodeError as exc:
        raise cs_ledger.LedgerError(f"{path} is not UTF-8 text: {exc}") from exc


def _do_ledger(
    args: argparse.Namespace, config: cs_config.SieveConfig, host: Host
) -> int:
    """Regenerate the ledger's marked block from the store."""
    store_path = args.store or config.store
    ledger_path = args.ledger or config.ledger
    if store_path is None or ledger_path is None:
        raise UsageError("ledger needs --store and --ledger, or both in the config")
    store = cs_store.load_store(store_path)
    text = cs_ledger.replace_block(
        _read_ledger(ledger_path), cs_ledger.render_block(store)
    )
    _write_committed(ledger_path, text)
    count = len(store.entries)
    say(
        f"wrote {count} {'entry' if count == 1 else 'entries'} into {ledger_path}",
        host.out,
    )
    return EXIT_OK


def _capture_files(args: argparse.Namespace, host: Host) -> list[Path]:
    """The report files of `--signature` or of `--burst`.

    :raises UsageError: not exactly one ID given, or no report has it.
    """
    if (args.signature is None) == (args.burst is None):
        raise UsageError("capture needs exactly one of --signature and --burst")
    return [Path(f) for f in _selected_files(args, _run_sweep(args, host))]


def _do_capture(
    args: argparse.Namespace, config: cs_config.SieveConfig, host: Host
) -> int:
    """Copy one signature's or one burst's reports into an evidence folder."""
    files = _capture_files(args, host)
    dest = cs_capture.destination(
        to=args.to, root=config.evidence_root, slug=args.entry
    )
    result = cs_capture.capture(files, dest)
    conflicts = len(result.conflicts) + len(result.refused)
    say(
        f"{len(result.copied)} copied, {len(result.present)} already present, "
        f"{conflicts} in conflict, in {dest}",
        host.out,
    )
    for name in result.conflicts:
        say(
            f"conflict: {_shown(name)} is already in {dest} and was left as it is",
            host.err,
        )
    for name, reason in result.refused:
        say(f"conflict: {_shown(name)}: {_shown(reason)}", host.err)
    return EXIT_CONFLICT if conflicts else EXIT_OK


def _shown(text: str) -> str:
    """`text` with each character a terminal would act on spelled as its escape."""
    return stdio_utf8.spell_unsafe(text)


_Handler = Callable[[argparse.Namespace, cs_config.SieveConfig, Host], int]
_HANDLERS: Mapping[str, _Handler] = {
    "sweep": _do_sweep,
    "record": _do_record,
    "ledger": _do_ledger,
    "capture": _do_capture,
    **cs_alert_modes.HANDLERS,
    **cs_page_modes.HANDLERS,
    **cs_agent_modes.HANDLERS,
}
_ERRORS = (
    UsageError,
    cs_config.ConfigError,
    cs_store.StoreError,
    cs_ledger.LedgerError,
    cs_capture.CaptureError,
    launchd_agent.LaunchdError,
    OSError,
)


class _ReportedConfigError(Exception):
    """A config error already printed as a JSON status report, carrying its exit code."""

    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


def _load_config(args: argparse.Namespace, host: Host) -> cs_config.SieveConfig:
    """The config `--config` names, else the default one when it exists.

    :raises _ReportedConfigError: a broken config, already printed by status: off for a
        switched-off agent, else `--format json`'s cannot-judge report.
    :raises cs_config.ConfigError: a broken config, for any other mode to report.
    """
    try:
        return cs_config.load_sieve_config(
            args.config or cs_config.default_config_path(host.env, host.home),
            home=host.home,
            required=args.config is not None,
        )
    except cs_config.ConfigError as exc:
        code = cs_agent_modes.refused_config(args, exc, host)
        if code is None:
            raise
        raise _ReportedConfigError(code) from exc


def main(argv: list[str] | None = None, host: Host | None = None) -> int:
    """Parse `argv`, run the chosen mode, and return its exit code.

    A missing option, a refused config, store or ledger, an unusable evidence folder, or
    an operating-system error (an unreadable report, say) is one line on stderr and exit
    2, never a traceback. argparse handles its own two exits by raising SystemExit rather
    than returning: 2 for an option it refuses, 0 after printing `--help`. `alert` exits 1
    when alerting is not working; `session-check` exits 0 once its options parse, its
    failures one line. `enable` and `disable` read no config, and print their outcome on
    stdout too; status prints off for a switched-off agent whatever its config, and
    `status --format json` prints a refused config as its cannot-judge object.
    """
    host = host or real_host()
    stdio_utf8.force_utf8_streams(host.out, host.err)
    args = build_parser().parse_args(argv)
    try:
        # Before session-check too: a JSON form asked of a mode without one is a usage
        # error, exit 2, like an option argparse refuses.
        cs_agent_modes.check_format(args)
        if args.mode == cs_alert_modes.SESSION_CHECK:
            # Before the config load: session-check reports every failure as its one
            # line and exits 0, where any other mode exits 2.
            return cs_alert_modes.session_check(args, host)
        if args.mode in cs_agent_modes.SWITCH_MODES:
            # Before the config load too: a broken config must not block a switch.
            return cs_agent_modes.switch(args, host)
        return _HANDLERS[args.mode](args, _load_config(args, host), host)
    except _ReportedConfigError as reported:
        return reported.code
    except cw_launcher.LauncherRefused as exc:
        # The client's refusal, worded for every consumer of the launcher alike.
        stdio_utf8.print_escaped(f"ERROR: {exc}", host.err)
        return EXIT_USAGE
    except _ERRORS as exc:
        say(str(exc), host.err)
        return EXIT_USAGE


if __name__ == "__main__":  # pragma: no cover - the CLI entry point
    sys.exit(main())

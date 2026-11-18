#!/usr/bin/env python3
"""Scrub a macOS crash report (.ips) for filing, check one, or excerpt one as text.

Three modes, each reading one report once, size-bounded, as untrusted input:

* ``--mode scrub --ips IN --out OUT``: keep only the keep-list's keys, at the top level and
  inside each kept object, replace every other value with ``"<redacted>"`` (naming on stderr
  any key on no list), keep ``roots_installed``, rewrite home and per-user temp paths to
  ``<home>`` and ``<temp-dir>``, then run the leftover check on the result. OUT is written,
  atomically, only when the check passes; a refusal leaves an earlier OUT as it was.
* ``--mode check --ips FILE``: the leftover check alone, as a packaging script runs it on
  every ``.ips`` it ships.
* ``--mode excerpt --ips SCRUBBED --out OUT``: the plain-text excerpt filed beside a report,
  refused when its input fails the check.

The keep-lists, each kept key's reason, and the decisions behind them are in
``ips_scrub.md``. Entry point assumptions: this file sits beside its ``src/``, and the
shared libraries ``help_formatter`` and ``stdio_utf8`` are within the bounded search of
``src/ips_libs.py``. The account's names are read at run time from the account database,
the home folder, and the environment (``src/ips_account.py``).
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE / "src"))
import ips_libs  # noqa: E402 - follows the sys.path bootstrap above

ips_libs.install(_HERE / "src" / "ips_libs.py")

import help_formatter  # noqa: E402 - import follows the sys.path bootstrap above
import ips_account  # noqa: E402 - same bootstrap
import ips_check  # noqa: E402 - same bootstrap
import ips_excerpt  # noqa: E402 - same bootstrap
import ips_redact  # noqa: E402 - same bootstrap
import ips_report  # noqa: E402 - same bootstrap
import stdio_utf8  # noqa: E402 - same bootstrap
from ips_report import IpsError, ReadError  # noqa: E402 - same bootstrap

EXIT_OK, EXIT_REFUSED, EXIT_USAGE = 0, 1, 2
_MODES = ("scrub", "check", "excerpt")

_EPILOG = """\
Prerequisites: Python 3.12 or later; nothing is fetched or run.

Exit codes: 0 = written (scrub, excerpt) or clean (check); 1 = refused: the input is not a
crash report, or the leftover check failed (each reason printed as file: reason; scrub and
excerpt then write nothing); 2 = usage or could not run (a missing option, --out with
--mode check, --out naming the input, or a file that could not be read or written)."""


class _UsageError(Exception):
    """A request this tool will not run (exit 2)."""


def build_parser() -> argparse.ArgumentParser:
    """The CLI: named options only, defaults shown in --help."""
    # The description is the docstring's first line, kept free of markup because --help
    # prints it as plain text. The formatter keeps the epilog's line breaks and shows no
    # default for --out, whose None means "not given", not a value a person could type.
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n", 1)[0],
        epilog=_EPILOG,
        formatter_class=help_formatter.RawNoneHidingFormatter,
    )
    parser.add_argument(
        "--mode",
        required=True,
        choices=_MODES,
        help="Scrub a report, check one, or write a scrubbed one's text excerpt.",
    )
    parser.add_argument("--ips", required=True, type=Path, help="The report to read.")
    parser.add_argument(
        "--out", type=Path, help="Where scrub and excerpt write; not taken by check."
    )
    return parser


def _refuse(path: Path, reasons: Sequence[str]) -> int:
    """Print each reason as ``path: reason`` and return the refusal exit code."""
    for reason in reasons:
        print(f"{path}: {reason}", file=sys.stderr)
    return EXIT_REFUSED


def _write(path: Path, text: str) -> None:
    """Write *text* to *path* atomically, a failure being could-not-run."""
    try:
        ips_report.write_atomic(path, text)
    except OSError as exc:
        raise _UsageError(f"{path}: could not write: {exc.strerror or exc}") from exc


def _scrub(args: argparse.Namespace, names: Sequence[str]) -> int:
    """Scrub, check the result, and write it only when the check passes."""
    done = ips_redact.scrub(
        ips_report.read_report(args.ips),
        key_ok=lambda key: ips_check.key_is_clean(key, names),
    )
    for key in done.unknown:
        print(
            f"{args.ips}: unknown key {key} redacted; add it to the keep-list if it is diagnostic",
            file=sys.stderr,
        )
    text = ips_report.dump_report(done.report)
    written = ips_report.parse_report(text.encode("utf-8"))
    problems = ips_check.leftover_problems(written, names, done.removed)
    if problems:
        # Named by --out, unwritten: the findings are in the scrubbed result meant for it.
        return _refuse(args.out, problems)
    _write(args.out, text)
    return EXIT_OK


def _check(args: argparse.Namespace, names: Sequence[str]) -> int:
    """Run the leftover check on one file."""
    problems = ips_check.leftover_problems(ips_report.read_report(args.ips), names)
    return _refuse(args.ips, problems) if problems else EXIT_OK


def _excerpt(args: argparse.Namespace, names: Sequence[str]) -> int:
    """Write the text excerpt of a report that passes the check."""
    report = ips_report.read_report(args.ips)
    problems = ips_check.leftover_problems(report, names)
    if problems:
        return _refuse(
            args.ips, ["fails the leftover check; scrub it first", *problems]
        )
    _write(args.out, ips_excerpt.render_excerpt(report))
    return EXIT_OK


def _refuse_same_file(out: Path, ips: Path) -> None:
    """Refuse an *out* that is the input under any name: another case, a link, a path.

    Compared by file identity, not by spelling, because a case-insensitive volume (macOS's
    default) and a hard link both give one file two names that resolve differently.
    """
    try:
        same = os.path.samefile(out, ips)
    except OSError:  # out does not exist yet (or ips does not): it cannot be the input
        return
    if same:
        raise _UsageError(f"{out}: --out would overwrite the input report")


def _run(args: argparse.Namespace, names: Sequence[str]) -> int:
    """Validate the option combination, then run the mode."""
    if args.mode == "check" and args.out is not None:
        raise _UsageError("--mode check takes no --out: it writes nothing")
    if args.mode != "check" and args.out is None:
        raise _UsageError(f"--mode {args.mode} needs --out")
    if args.out is not None:
        _refuse_same_file(args.out, args.ips)
    modes = {"scrub": _scrub, "check": _check, "excerpt": _excerpt}
    try:
        return modes[args.mode](args, names)
    except IpsError as exc:
        return _refuse(args.ips, [str(exc)])
    except ReadError as exc:
        raise _UsageError(f"{args.ips}: {exc}") from exc


def main(
    argv: Sequence[str] | None = None, *, user_names: Sequence[str] | None = None
) -> int:
    """CLI entry point; tests pass *user_names* so the verdict does not depend on the host."""
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    args = build_parser().parse_args(argv)
    names = (
        ips_account.current_account_names() if user_names is None else tuple(user_names)
    )
    try:
        return _run(args, names)
    except _UsageError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE


if __name__ == "__main__":  # pragma: no cover - CLI entry point
    sys.exit(main())

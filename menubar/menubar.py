#!/usr/bin/env python3
"""menubar: build, install, and check crashwarden's menu-bar app.

The app has two halves. The Swift package under ``app/`` is the menu-bar app; this file
is the command line that builds and installs it. Both read one layout file,
``layout.json`` beside this file, through `mb_layout` here and through constants a Swift
test holds equal to it there.

The modes are ``version``, ``build``, ``install``, ``uninstall``, ``status``, ``enable``
and ``disable``; what each does is in ``menubar.md`` and in the modules under ``src/``
that hold it (``enable`` and ``disable``, which switch the app's own login agent in
launchd's override record, are here):
`mb_bundle` (build and sign), `mb_agent` (install and uninstall), `mb_status` (status and
its two forms), `mb_host` (the process facts every mode reads), `mb_layout` (the names,
the paths and the settings), and `mb_libs` (the library lookup). A refusal is one
``ERROR:`` line and exit 2; a build, sign or launchd step that fails, or any other
``OSError``, is one ``ERROR:`` line and exit 1, never a traceback. ``enable`` and
``disable`` are run by the app itself, which shows their first stdout line: each prints
one outcome line there (``menubar: switched on``, or ``menubar: could not switch on:
<reason>``), and a failure also its ``ERROR:`` line, exit 0 done and 2 could not.

Importing this module puts ``src/`` on ``sys.path``, then the shared libraries and
signed_app through `mb_libs`, so it runs from any working directory with no install step.

Entry point assumptions: run as a script, or imported for `main` by the test suite.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Final

#: This tool's private modules.
SRC_DIR: Final = Path(__file__).resolve().parent / "src"
sys.path.insert(0, str(SRC_DIR))

import mb_libs  # noqa: E402 - after the bootstrap above

mb_libs.install(SRC_DIR / "mb_libs.py")
import signed_app  # noqa: E402, F401 - puts signed_app's src/ and libraries on sys.path
import cw_status  # noqa: E402 - on sys.path once mb_libs.install has run
import help_formatter  # noqa: E402 - as above
import launchd_agent  # noqa: E402 - as above
import mb_agent  # noqa: E402 - as above
import mb_bundle  # noqa: E402 - as above
import mb_host  # noqa: E402 - as above
import mb_layout  # noqa: E402 - as above
import mb_status  # noqa: E402 - as above
import stdio_utf8  # noqa: E402 - as above

#: The layout file every mode reads; a test points it elsewhere.
LAYOUT_FILE: Path = mb_layout.LAYOUT_FILE
#: The interpreter `install` names in the settings: this process's own, as launched,
#: never resolved (a virtual environment's interpreter is a link). A test points it
#: elsewhere.
INTERPRETER: str = sys.executable
MODES: Final = (
    "version",
    "build",
    "install",
    "uninstall",
    "status",
    "enable",
    "disable",
)
#: How status answers: text lines for a person, or one JSON object for a program.
FORMATS: Final = ("table", "json")
#: A step that failed: a build, a signature, or launchd.
EXIT_FAILED: Final = 1
#: A mode that could not run, as argparse's usage errors also exit.
EXIT_CANNOT: Final = 2
#: The parser's epilog: what the tool needs, and its exit codes. The signing setting's
#: path is layout.json's `signing_config`, which a test holds this text to.
EPILOG: Final = (
    "Prerequisites: the Python release requires-python names in the project's "
    "pyproject.toml, and macOS 14 or later. build and install need "
    "the Swift toolchain; build --sign and install also need codesign and a signing "
    "identity set in ~/.config/swift_gate/signing.toml, outside every checkout. Run "
    "install from a copy that is not a linked git worktree, with the "
    "interpreter the app should run every status command under; see menubar.md. Exit "
    "codes: 0 done or, for status, healthy; 1 a build, sign, verify, launchd, or "
    "file-system step that failed, an installed app not confirmed running, or, for "
    "status, needs attention; 2 could not run or refused, or, for status, cannot "
    "judge, not installed included; for enable and disable, 0 switched and 2 could not. "
    "A switched-off app's status is off, exit 0; turn it back on with --mode enable."
)
#: The failures that end a mode with exit 1, and the refusals that end it with 2.
#: OSError is a failure too: any the modes do not turn into one of their own (an
#: uninstall's plist that cannot be removed, say) is still one ERROR line.
_FAILURES: Final = (mb_bundle.BuildFailed, launchd_agent.LaunchdError, OSError)
_REFUSALS: Final = (mb_bundle.Refused, mb_layout.LayoutError)
#: How a mode gets its host: built only when the mode needs one.
HostSource = Callable[[], mb_host.Host]


class UsageError(Exception):
    """An option given with a mode it does not belong to; its text says which."""


def real_host() -> mb_host.Host:
    """This process's host, with this file as the entry script and no fstab."""
    return mb_host.real_host(Path(__file__).resolve(), fstab=mb_agent.LIVE_FSTAB)


def build_parser() -> argparse.ArgumentParser:
    """The command line: every argument is a named option."""
    parser = argparse.ArgumentParser(
        description="Build, install, and check crashwarden's menu-bar app.",
        epilog=EPILOG,
        formatter_class=help_formatter.UnsetHidingFormatter,
    )
    parser.add_argument("--mode", required=True, choices=MODES, help="what to do")
    parser.add_argument(
        "--format",
        choices=FORMATS,
        default="table",
        help="how --mode status answers: text lines, or one JSON object",
    )
    parser.add_argument(
        "--out",
        type=Path,
        default=None,
        metavar="DIR",
        help="for --mode build: the folder to assemble the bundle in; it must not "
        "already hold one",
    )
    parser.add_argument(
        "--sign",
        action="store_true",
        help="for --mode build: sign the bundle with the configured identity, then "
        "verify it",
    )
    return parser


def _check_pairing(args: argparse.Namespace) -> None:
    """Refuse an option given with a mode it does not belong to."""
    if args.mode == "build" and args.out is None:
        raise UsageError("--mode build needs --out")
    if args.mode != "build" and (args.out is not None or args.sign):
        raise UsageError("--out and --sign are for --mode build only")
    if args.mode != "status" and args.format != "table":
        raise UsageError(f"--format {args.format} is for --mode status only")


def _status(host: mb_host.Host, form: str) -> int:
    """Print the health report in `form`, and exit by it."""
    report = mb_status.gather_status(host, mb_layout.load_layout(LAYOUT_FILE))
    if form == "json":
        print(cw_status.report_json(report), file=host.out)
    else:
        for line in mb_status.format_lines(report):
            print(line, file=host.out)
    return report.exit_code


def _uninstall(host: mb_host.Host) -> int:
    """Unload the agent; keep the app and its settings."""
    mb_agent.uninstall(host, mb_layout.load_layout(LAYOUT_FILE))
    return 0


def _switch(source: HostSource, *, on: bool) -> int:
    """Switch the app's own agent on or off in launchd, and print the one outcome line.

    Off keeps the agent loaded (``unload=False``): the app runs this command on itself,
    and a bootout would end the app before the switch was confirmed. The switch then
    holds from the next login. On loads the agent when it is not loaded, which starts
    the app, and kickstarts a loaded app that is not running (`mb_agent.switch_on`),
    so an app that switched itself off and quit comes back in the same login. The host
    is built inside the handling too, since building the real one makes launchctl,
    which can fail; with no host the outcome goes to this process's own streams.
    """
    word = "on" if on else "off"
    host: mb_host.Host | None = None
    try:
        host = source()
        layout = mb_layout.load_layout(LAYOUT_FILE)
        label = layout.launchd_label
        if on:
            plist = layout.paths(host.home).launch_agent_plist
            mb_agent.switch_on(host, label, plist)
        else:
            launchd_agent.disable_agent(host.launchctl, label=label, unload=False)
    # LayoutError is a ValueError, as is a label launchd_agent refuses; OSError is a
    # plist enable_agent cannot even check (a folder it may not search).
    except (ValueError, launchd_agent.LaunchdError, OSError) as error:
        out, err = (sys.stdout, sys.stderr) if host is None else (host.out, host.err)
        print(f"{mb_status.TOOL}: could not switch {word}: {error}", file=out)
        print(f"ERROR: {error}", file=err)
        return EXIT_CANNOT
    print(f"{mb_status.TOOL}: switched {word}", file=host.out)
    return 0


def run_mode(args: argparse.Namespace, host: HostSource, env: Mapping[str, str]) -> int:
    """Run the parsed mode; the host is built only by a mode that needs one."""
    if args.mode == "version":
        print(mb_layout.load_layout(LAYOUT_FILE).version)
        return 0
    if args.mode in ("enable", "disable"):
        return _switch(host, on=args.mode == "enable")
    built = host()
    if args.mode == "build":
        layout = mb_layout.load_layout(LAYOUT_FILE)
        return mb_bundle.run_build(built, layout, args.out, sign=args.sign)
    if args.mode == "install":
        layout = mb_layout.load_layout(LAYOUT_FILE)
        return mb_agent.install(built, layout, python=INTERPRETER, env=env)
    if args.mode == "uninstall":
        return _uninstall(built)
    return _status(built, args.format)


def main(
    argv: Sequence[str] | None = None,
    *,
    host: mb_host.Host | None = None,
    env: Mapping[str, str] | None = None,
) -> int:
    """Run one mode and return its exit code; `host` and `env` replace this process's."""
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    args = build_parser().parse_args(argv)
    built: list[mb_host.Host] = []

    def source() -> mb_host.Host:
        # Each mode asks once; the host is kept so a failure prints on its stream.
        built.append(host if host is not None else real_host())
        return built[-1]

    try:
        _check_pairing(args)
        return run_mode(args, source, os.environ if env is None else env)
    except (UsageError, *_REFUSALS) as error:
        return _report(error, built, host, EXIT_CANNOT)
    except _FAILURES as error:
        return _report(error, built, host, EXIT_FAILED)


def _report(
    error: Exception, built: list[mb_host.Host], given: mb_host.Host | None, code: int
) -> int:
    """Print `error` as one ERROR line on the host's stderr, and return `code`.

    A host already built, or one the caller handed in, owns the stream; otherwise this
    process's stderr, as the real host's would be.
    """
    owner = built[0] if built else given
    print(f"ERROR: {error}", file=owner.err if owner is not None else sys.stderr)
    return code


if __name__ == "__main__":  # pragma: no cover - the CLI entry point; main() is tested
    sys.exit(main())

#!/usr/bin/env python3
"""tray: the command line of crashwarden's Windows system tray.

Manages the Windows taskbar tray for crashwarden through `tray_kit`:
``install`` publishes the shared `TrayKit.Shell` executable, writes `settings.json`
pointing at crashwarden's state folder (`tray.json` and `sweep.html`), registers the
Start-menu shortcut AUMID and Task Scheduler login task, and confirms the tray is
running; ``uninstall`` stops any running copy and removes the task and shortcut while
keeping the data folder; ``status`` reports health via `status_report` (exit 0, 1, or 2);
and ``enable`` / ``disable`` switch the login task on or off (invoked by the tray itself);
``check-now`` runs ``crashkeep --mode run`` followed by ``crashsieve --mode page`` to
refresh ``sweep.html`` and ``tray.json`` on demand; ``triage-action`` executes one JSON
bridge request for the interactive PageApp triage window.

Importing this module puts the shared libraries (`tray_kit`, `status_report`,
`stdio_utf8`, `help_formatter`) on `sys.path` via a bounded upward search, so it runs
from any working directory with no install step.

Entry point assumptions: run as a script, or imported for `main` by the test suite.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Final, TextIO

#: This file, resolved: the entry script recorded in settings.json.
ENTRY_SCRIPT: Final = Path(__file__).resolve()
#: This tray's layout file, beside this script.
LAYOUT_FILE: Final = ENTRY_SCRIPT.parent / "layout.json"
#: Sibling crashkeep and crashsieve entry scripts, derived relative to this file.
CRASHKEEP_SCRIPT: Final = ENTRY_SCRIPT.parents[1] / "crashkeep" / "crashkeep.py"
CRASHSIEVE_SCRIPT: Final = ENTRY_SCRIPT.parents[1] / "crashsieve" / "crashsieve.py"
#: Interactive triage web assets shared with the macOS menubar app.
WEB_ROOT: Final = (ENTRY_SCRIPT.parents[1] / "menubar" / "web").resolve()
#: Shared libraries imported directly by this module.
LIBRARIES: Final = (
    "tray_kit",
    "bounded_run",
    "status_report",
    "stdio_utf8",
    "help_formatter",
)
#: Bounded upward search depth from `<root>/tray/tray.py` to `<root>`.
_ANCESTORS: Final = 2


def _find_library(name: str, start: Path) -> Path:
    """Locate `<name>/<name>.py` under an ancestor."""
    for base in list(start.parents)[:_ANCESTORS]:
        for container in ("",):
            candidate = base / container / name
            if (candidate / f"{name}.py").is_file():
                return candidate
    raise ImportError(f"{start.name}: library {name} not found")


def _put_first(folder: Path) -> None:
    """Insert *folder* at the front of `sys.path` when not already present."""
    text = str(folder)
    if text not in sys.path:
        sys.path.insert(0, text)


def _bootstrap(start: Path = ENTRY_SCRIPT) -> None:
    """Put private tray modules and all required shared libraries on `sys.path`."""
    _put_first(start.parent / "src")
    for folder in (_find_library(name, start) for name in LIBRARIES):
        _put_first(folder)


_bootstrap()

import bounded_run  # noqa: E402 - after sys.path bootstrap
import cw_triage_win  # noqa: E402 - after sys.path bootstrap
import help_formatter  # noqa: E402 - after sys.path bootstrap
import status_report  # noqa: E402 - after sys.path bootstrap
import stdio_utf8  # noqa: E402 - after sys.path bootstrap
import tray_kit  # noqa: E402 - after sys.path bootstrap

#: Supported CLI modes.
MODES: Final = (
    "install",
    "uninstall",
    "status",
    "enable",
    "disable",
    "check-now",
    "triage-action",
)
#: Modes that accept `--state`.
_STATE_MODES: Final = frozenset(("install", "check-now", "triage-action"))
#: Filename of the generated PageApp bridge configuration beside `settings.json`.
PAGE_APP_NAME: Final = cw_triage_win.PAGE_APP_NAME
#: Per-step timeout (seconds) for `--mode check-now`.
CHECK_STEP_TIMEOUT_S: Final = 120.0
#: Action timeout (seconds) recorded in settings.json for "Check for new crashes now".
CHECK_ACTION_TIMEOUT_S: Final = 300
#: Maximum characters of subprocess stderr/stdout included in a check-now error line.
_ERROR_TAIL_CHARS: Final = 240
#: The interpreter recorded in settings.json: this process's own, as launched.
INTERPRETER: Final = sys.executable
#: Contract format integer for settings.json.
SETTINGS_FORMAT: Final = 1
#: Key in crashwarden's tray.json holding attention items.
ATTENTION_KEY: Final = "attention"
#: Minutes before a tray.json timestamp is treated as stale (25 hours for daily sweeps).
STALE_AFTER_MINUTES: Final = 1500
#: State filenames read by the tray.
TRAY_FILE_NAME: Final = "tray.json"
STATUS_PAGE_NAME: Final = "sweep.html"
#: Icon filenames under `menubar/icon/`.
ICON_SMALL_NAME: Final = "app-icon-small.svg"
ICON_LARGE_NAME: Final = "app-icon.svg"
#: Default crashwarden state directory when XDG_STATE_HOME is unset.
DEFAULT_STATE: Final = "$HOME/.local/state/crashwarden"
#: Leading path token expanded by `resolve_state`.
HOME_TOKEN: Final = "$HOME"
#: Exit code for option misuse, layout errors, or pre-write refusals.
EXIT_CANNOT: Final = 2

EPILOG: Final = (
    "Prerequisites: Windows 10 or 11, Python 3.12 or later, the .NET 10 SDK (dotnet) "
    "for --mode install, and LOCALAPPDATA and APPDATA set in the environment. "
    "Run order: install crashsieve's alert agent so it writes tray.json and sweep.html "
    "into the state folder, then run --mode install (with --state if using a "
    "non-default state folder) using the Python interpreter the tray should invoke for "
    "--mode enable and --mode disable. Use --mode status to check health (add --json "
    "for one-line ASCII JSON), --mode disable / --mode enable to toggle Start at login, "
    "and --mode uninstall to remove the scheduled task and Start-menu shortcut while "
    "keeping the data folder. Use --mode check-now (with --state if non-default) to run "
    "crashkeep then crashsieve on demand and refresh sweep.html and tray.json. "
    "The tray's Open triage window invokes --mode triage-action --request <file> "
    "(with --state if non-default). Exit "
    "codes: 0 done or healthy (or off for status); "
    "1 installed but not confirmed running, or needs attention for status; "
    "2 invalid options, refusal, failure, or cannot judge for status."
)


class UsageError(Exception):
    """An option was passed with a mode it does not belong to."""


def resolve_state(value: str, *, home: Path | None = None) -> Path:
    """Resolve *value*, expanding a leading `$HOME` component, and require an absolute path.

    :raises ValueError: the resolved path is relative.
    """
    base_home = Path.home() if home is None else home
    if value == HOME_TOKEN:
        path = base_home
    elif value.startswith((f"{HOME_TOKEN}/", f"{HOME_TOKEN}\\")):
        rest = value[len(HOME_TOKEN) + 1 :].replace("\\", "/")
        path = base_home / rest if rest else base_home
    else:
        path = Path(value)
    if not path.is_absolute():
        raise ValueError(
            f"the state directory must be an absolute path or start with $HOME: {value!r}"
        )
    return path


def default_state(
    *, home: Path | None = None, env: Mapping[str, str] | None = None
) -> Path:
    """Return `$XDG_STATE_HOME/crashwarden` when set and absolute, else `DEFAULT_STATE`."""
    active_env = os.environ if env is None else env
    xdg = active_env.get("XDG_STATE_HOME", "")
    if xdg and Path(xdg).is_absolute():
        return resolve_state(str(Path(xdg) / "crashwarden"), home=home)
    return resolve_state(DEFAULT_STATE, home=home)


def shell_project_path() -> Path:
    """Return the path to `TrayKit.Shell.csproj`, derived from `tray_kit`'s location."""
    kit_dir = Path(tray_kit.__file__).resolve().parent
    return kit_dir / "windows" / "Shell" / "TrayKit.Shell.csproj"


def real_host() -> tray_kit.TrayHost:  # pragma: no cover - real Windows host seam
    """Build a `TrayHost` wired to the real Windows host (Task Scheduler and dotnet)."""
    return tray_kit.real_host(shell_project_path())


def build_page_app_settings(
    state_dir: Path,
    *,
    interpreter: str = INTERPRETER,
) -> dict[str, object]:
    """Build the `page-app.json` payload pointing triage actions at *state_dir*."""
    return cw_triage_win.build_page_app_settings(state_dir, interpreter=interpreter)


def build_settings(
    layout: tray_kit.TrayLayout,
    state_dir: Path,
    *,
    page_app_file: Path,
    interpreter: str = INTERPRETER,
) -> dict[str, object]:
    """Build the format-1 `settings.json` payload pointing at *state_dir*."""
    icon_dir = ENTRY_SCRIPT.parents[1] / "menubar" / "icon"
    return {
        "format": SETTINGS_FORMAT,
        "display_name": layout.display_name,
        "version": layout.version,
        "python": interpreter,
        "command": str(ENTRY_SCRIPT),
        "tray_file": str(state_dir / TRAY_FILE_NAME),
        "attention_key": ATTENTION_KEY,
        "stale_after_minutes": STALE_AFTER_MINUTES,
        "pages": [
            {"name": "Open status page", "path": str(state_dir / STATUS_PAGE_NAME)},
        ],
        "actions": [
            {
                "name": "Open triage\u2026",
                "kind": "page_app",
                "settings_path": str(page_app_file),
                "web_root": str(WEB_ROOT),
            },
            {
                "name": "Check for new crashes now",
                "kind": "command",
                "command": str(ENTRY_SCRIPT),
                "args": ["--mode", "check-now", "--state", str(state_dir)],
                "timeout_seconds": CHECK_ACTION_TIMEOUT_S,
                "busy_label": "Checking\u2026",
            },
        ],
        "login_job": layout.job_name,
        "icon_small": str((icon_dir / ICON_SMALL_NAME).resolve()),
        "icon_large": str((icon_dir / ICON_LARGE_NAME).resolve()),
    }


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI parser; every argument is a named option."""
    parser = argparse.ArgumentParser(
        description=(
            "Install, uninstall, check, and switch crashwarden's Windows system tray."
        ),
        epilog=EPILOG,
        formatter_class=help_formatter.UnsetHidingFormatter,
    )
    parser.add_argument("--mode", required=True, choices=MODES, help="action to run")
    parser.add_argument(
        "--state",
        default=None,
        metavar="DIR",
        help=(
            "for --mode install, --mode check-now, or --mode triage-action: "
            "crashwarden state directory containing tray.json and sweep.html "
            f"(absolute or starting with $HOME; unset uses {DEFAULT_STATE})"
        ),
    )
    parser.add_argument(
        "--request",
        default=None,
        metavar="FILE",
        help="for --mode triage-action: path to the JSON bridge request file",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="for --mode status: emit one-line ASCII status_report JSON",
    )
    return parser


def _check_pairing(args: argparse.Namespace) -> None:
    """Refuse options passed with a mode that does not accept them."""
    if args.json and args.mode != "status":
        raise UsageError("--json is for --mode status only")
    if args.state is not None and args.mode not in _STATE_MODES:
        raise UsageError(
            "--state is for --mode install, --mode check-now, or --mode triage-action only"
        )
    if args.request is not None and args.mode != "triage-action":
        raise UsageError("--request is for --mode triage-action only")
    if args.mode == "triage-action" and args.request is None:
        raise UsageError("--mode triage-action requires --request")


def _run_step(
    cmd: list[str], timeout: float
) -> subprocess.CompletedProcess[str]:  # pragma: no cover - real subprocess seam
    """Run one check-now child script with captured UTF-8 output and a tree-kill timeout."""
    return bounded_run.run_bounded(cmd, timeout=timeout, hide_window=True)


def _output_tail(completed: subprocess.CompletedProcess[str]) -> str:
    """Return the last non-empty stderr or stdout snippet, trimmed to a single line."""
    raw = (completed.stderr or "").strip() or (completed.stdout or "").strip()
    if not raw:
        return ""
    snippet = " ".join(raw.split())
    if len(snippet) > _ERROR_TAIL_CHARS:
        return f"...{snippet[-_ERROR_TAIL_CHARS:]}"
    return snippet


def _run_check_now(
    state_dir: Path,
    err_stream: TextIO,
    *,
    interpreter: str = INTERPRETER,
    run: Callable[[list[str], float], subprocess.CompletedProcess[str]] = _run_step,
) -> int:
    """Run crashkeep then crashsieve to refresh sweep.html and tray.json."""
    steps: tuple[tuple[str, list[str]], ...] = (
        ("crashkeep", [interpreter, str(CRASHKEEP_SCRIPT), "--mode", "run"]),
        (
            "crashsieve",
            [
                interpreter,
                str(CRASHSIEVE_SCRIPT),
                "--mode",
                "page",
                "--state",
                str(state_dir),
            ],
        ),
    )
    failed = False
    for label, cmd in steps:
        try:
            completed = run(cmd, CHECK_STEP_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            print(
                f"ERROR: {label} timed out after {CHECK_STEP_TIMEOUT_S:g}s",
                file=err_stream,
            )
            failed = True
            continue
        except OSError as error:
            print(f"ERROR: {label} could not start: {error}", file=err_stream)
            failed = True
            continue
        if completed.returncode != 0:
            tail = _output_tail(completed)
            suffix = f": {tail}" if tail else ""
            print(
                f"ERROR: {label} exited {completed.returncode}{suffix}",
                file=err_stream,
            )
            failed = True
    return EXIT_CANNOT if failed else 0


def _run_status(
    host: tray_kit.TrayHost, layout: tray_kit.TrayLayout, *, as_json: bool
) -> int:
    """Print the tray health report in text or JSON form and return its exit code."""
    report = tray_kit.check_tray(host, layout)
    if as_json:
        print(status_report.report_json(report), file=host.out)
    else:
        for line in status_report.format_lines(report):
            print(line, file=host.out)
    return report.exit_code


def _run_mode(
    args: argparse.Namespace,
    host: tray_kit.TrayHost,
    layout: tray_kit.TrayLayout,
    *,
    home: Path | None,
    env: Mapping[str, str] | None = None,
) -> int:
    """Dispatch the validated CLI mode against *host* and *layout*."""
    if args.mode == "install":
        state_dir = (
            resolve_state(args.state, home=home)
            if args.state is not None
            else default_state(home=home, env=env)
        )
        paths = layout.paths(host.local_app_data)
        page_app_file = paths.data_dir / PAGE_APP_NAME
        settings = build_settings(layout, state_dir, page_app_file=page_app_file)
        tray_kit.validate_settings(settings)
        if not host.shell_project.is_file():
            raise ValueError(f"shell project not found: {host.shell_project}")
        cw_triage_win.write_page_app_settings(
            page_app_file, state_dir, interpreter=INTERPRETER
        )
        return tray_kit.install_tray(host, layout, settings)
    if args.mode == "uninstall":
        return tray_kit.uninstall_tray(host, layout)
    if args.mode == "status":
        return _run_status(host, layout, as_json=args.json)
    return tray_kit.switch_login(host, layout, on=(args.mode == "enable"))


def main(
    argv: Sequence[str] | None = None,
    *,
    host: tray_kit.TrayHost | None = None,
    host_factory: Callable[[], tray_kit.TrayHost] = real_host,
    home: Path | None = None,
    env: Mapping[str, str] | None = None,
    layout_file: Path = LAYOUT_FILE,
    run: Callable[[list[str], float], subprocess.CompletedProcess[str]] = _run_step,
) -> int:
    """Run one CLI mode and return its exit code."""
    stdio_utf8.force_utf8_streams(sys.stdout, sys.stderr)
    args = build_parser().parse_args(argv)
    active_host: tray_kit.TrayHost | None = host
    try:
        _check_pairing(args)
        if args.mode == "triage-action":
            triage_state = (
                resolve_state(args.state, home=home) if args.state is not None else None
            )
            return cw_triage_win.run_triage_request(
                Path(args.request),
                state_dir=triage_state,
                interpreter=INTERPRETER,
                env=env,
            )
        if args.mode == "check-now":
            state_dir = (
                resolve_state(args.state, home=home)
                if args.state is not None
                else default_state(home=home, env=env)
            )
            err_stream = active_host.err if active_host is not None else sys.stderr
            return _run_check_now(state_dir, err_stream, run=run)
        layout = tray_kit.load_layout(layout_file)
        if active_host is None:
            active_host = host_factory()
        return _run_mode(args, active_host, layout, home=home, env=env)
    except (UsageError, tray_kit.LayoutError, ValueError, OSError) as error:
        err_stream = active_host.err if active_host is not None else sys.stderr
        print(f"ERROR: {error}", file=err_stream)
        return EXIT_CANNOT


if __name__ == "__main__":  # pragma: no cover - CLI entry point; main() is tested
    sys.exit(main(sys.argv[1:]))

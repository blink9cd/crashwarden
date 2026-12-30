"""Windows triage backend host and action runner for Crashwarden's PageApp window.

Constructs a Windows-safe `app_host.Host` (no `os.getuid()`, no `launchctl`, no
macOS-only `ENOSYS`) and delegates one JSON bridge request file to
`mb_triage.run_triage_action(..., settings=..., platform="win32")`.

Entry point assumptions: imported by `tray.py` or tests; bootstrapping puts
`menubar/src` and the shared libraries (`menubar_kit`, `signed_app`,
`bounded_run`, `atomic_write`, `launchd_agent`) on `sys.path`.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Final, TextIO

#: This module, resolved.
THIS_FILE: Final = Path(__file__).resolve()
#: Crashwarden suite directory (`projects/crashwarden/`).
SUITE_DIR: Final = THIS_FILE.parents[2]
#: Menubar private modules (`projects/crashwarden/menubar/src/`).
MENUBAR_SRC: Final = SUITE_DIR / "menubar" / "src"
#: Windows tray entry script (`projects/crashwarden/tray/tray.py`), at the same
#: directory depth as `menubar/menubar.py` so sibling lookups resolve identically.
TRAY_SCRIPT: Final = THIS_FILE.parents[1] / "tray.py"
#: Exit code for missing request file or usage errors.
EXIT_CANNOT: Final = 2
#: Platform token passed to `mb_triage` for Windows behavior.
WINDOWS_PLATFORM: Final = "win32"
#: Filename of the generated PageApp bridge configuration beside `settings.json`.
PAGE_APP_NAME: Final = "page-app.json"
#: Slug identifier recorded in `page-app.json` (`^[a-z][a-z0-9-]{1,40}$`).
PAGE_APP_SLUG: Final = "crashwarden"
#: Window title recorded in `page-app.json`.
PAGE_APP_DISPLAY_NAME: Final = "Crashwarden Triage"
#: Default action budget (seconds) when an action is absent from `ACTION_BUDGETS_S`.
DEFAULT_ACTION_BUDGET_S: Final = 60.0
#: Extra seconds added to each action budget for process startup and JSON framing.
ACTION_TIMEOUT_SLACK_S: Final = 10
#: Safe extensions accepted by the PageApp native `open-file` action.
OPEN_FILE_EXTENSIONS: Final[tuple[str, ...]] = (".html",)


def _bootstrap() -> None:
    """Put `menubar/src` and the shared libraries on `sys.path`."""
    menubar_src = str(MENUBAR_SRC)
    if menubar_src not in sys.path:
        sys.path.insert(0, menubar_src)
    import mb_libs  # noqa: PLC0415 - importable once MENUBAR_SRC is on sys.path

    mb_libs.install(MENUBAR_SRC / "mb_libs.py")
    import signed_app  # noqa: F401, PLC0415 - puts signed_app/src and swift_gate/src on sys.path


_bootstrap()

import app_host  # noqa: E402 - after sys.path bootstrap
import atomic_write  # noqa: E402 - after sys.path bootstrap
import bounded_run  # noqa: E402 - after sys.path bootstrap
import launchd_agent  # noqa: E402 - after sys.path bootstrap
import mb_layout  # noqa: E402 - after sys.path bootstrap
import mb_triage  # noqa: E402 - after sys.path bootstrap
import mk_layout  # noqa: E402 - after sys.path bootstrap
from swgate_model import RunFn  # noqa: E402 - after sys.path bootstrap

#: Re-exported authoritative allowlist of triage bridge actions.
ALLOWED_ACTIONS: Final[tuple[str, ...]] = mb_triage.ALLOWED_ACTIONS
#: Re-exported per-action timeout budgets for `page-app.json` generation.
ACTION_BUDGETS_S: Final[Mapping[str, float]] = mb_triage.ACTION_BUDGETS_S


def _refuse_launchctl(
    argv: Sequence[str], timeout: float
) -> subprocess.CompletedProcess[str]:
    """Fail fast if any code path tries to invoke macOS `launchctl` on Windows."""
    del argv, timeout
    raise launchd_agent.LaunchdError("launchctl is not available on Windows")


def _run_windows(
    argv: Sequence[str], *, cwd: Path, timeout: float
) -> subprocess.CompletedProcess[
    str
]:  # pragma: no cover - real Windows subprocess seam
    """Run one sibling tool bounded with no console window on Windows."""
    return bounded_run.run_bounded(
        list(argv), timeout=timeout, cwd=cwd, hide_window=True
    )


def default_state_dir(env: Mapping[str, str], home: Path) -> Path:
    """Return `$XDG_STATE_HOME/crashwarden` when set and absolute, else `<home>/.local/state/crashwarden`."""
    xdg = env.get("XDG_STATE_HOME", "")
    base = Path(xdg) if xdg and Path(xdg).is_absolute() else home / ".local" / "state"
    return base / mb_layout.STATE_FOLDER


def windows_host(
    *,
    home: Path | None = None,
    script: Path = TRAY_SCRIPT,
    out: TextIO | None = None,
    err: TextIO | None = None,
    run: RunFn = _run_windows,
) -> app_host.Host:
    """Build a Windows-safe `app_host.Host` without POSIX-only `os.getuid()` or `launchctl`."""
    return app_host.Host(
        home=Path.home() if home is None else home,
        uid=0,
        pid=os.getpid(),
        script=script,
        now=time.time,
        clock=time.monotonic,
        sleep=time.sleep,
        launchctl=launchd_agent.Launchctl(
            run=_refuse_launchctl,
            uid=0,
            clock=time.monotonic,
            sleep=time.sleep,
        ),
        run=run,
        out=sys.stdout if out is None else out,
        err=sys.stderr if err is None else err,
        fstab=None,
    )


def windows_settings(
    *,
    state_dir: Path,
    interpreter: str = sys.executable,
    suite_dir: Path = SUITE_DIR,
    tray_script: Path = TRAY_SCRIPT,
) -> mb_layout.NamedFiles:
    """Resolve `NamedFiles` for Windows from the Crashwarden suite and state directory."""
    return mb_layout.NamedFiles(
        python=Path(interpreter),
        crashkeep=suite_dir / "crashkeep" / "crashkeep.py",
        crashsieve=suite_dir / "crashsieve" / "crashsieve.py",
        devicepull=None,
        waiting_file=state_dir / mb_layout.WAITING_NAME,
        page_file=state_dir / mb_layout.PAGE_NAME,
        menubar=tray_script,
        state_dir=state_dir,
    )


def build_page_app_settings(
    state_dir: Path,
    *,
    interpreter: str = sys.executable,
) -> dict[str, object]:
    """Build the `page-app.json` payload matching `TrayKit.Core.PageAppSettingsReader`."""
    tray_script = str(TRAY_SCRIPT)
    state_text = str(state_dir)
    actions: dict[str, dict[str, object]] = {
        action: {
            "command": [
                "{python}",
                tray_script,
                "--mode",
                "triage-action",
                "--state",
                state_text,
                "--request",
                "{request}",
            ],
            "timeout_seconds": (
                int(ACTION_BUDGETS_S.get(action, DEFAULT_ACTION_BUDGET_S))
                + ACTION_TIMEOUT_SLACK_S
            ),
            "cancelable": False,
        }
        for action in ALLOWED_ACTIONS
    }
    return {
        "name": PAGE_APP_SLUG,
        "display_name": PAGE_APP_DISPLAY_NAME,
        "python": interpreter,
        "open_file_extensions": list(OPEN_FILE_EXTENSIONS),
        "actions": actions,
    }


def write_page_app_settings(
    path: Path,
    state_dir: Path,
    *,
    interpreter: str = sys.executable,
) -> Path:
    """Atomically write `page-app.json` for *state_dir* to *path* and return *path*."""
    if path.parent.is_symlink() or path.is_symlink():
        raise ValueError(f"refusing to write page-app settings through symlink: {path}")
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = build_page_app_settings(state_dir, interpreter=interpreter)
    replaced = atomic_write.replace_text(
        path,
        json.dumps(payload, indent=2) + "\n",
        before_rename=lambda _staging: (
            not path.is_symlink() and not path.parent.is_symlink()
        ),
    )
    if not replaced:
        raise ValueError(f"refusing to write page-app settings through symlink: {path}")
    return path


def run_triage_request(
    request_path: Path,
    *,
    state_dir: Path | None = None,
    interpreter: str = sys.executable,
    host: app_host.Host | None = None,
    layout: mk_layout.Layout | None = None,
    env: Mapping[str, str] | None = None,
) -> int:
    """Execute one triage bridge JSON request file on Windows and print its schema-1 reply.

    Returns `0` once a JSON envelope has been emitted, or `2` if `request_path` does not
    exist.
    """
    active_host = windows_host() if host is None else host
    if not request_path.exists() and not request_path.is_symlink():
        print(f"ERROR: request file not found: {request_path}", file=active_host.err)
        return EXIT_CANNOT
    active_env = os.environ if env is None else env
    resolved_state = (
        default_state_dir(active_env, active_host.home)
        if state_dir is None
        else state_dir
    )
    settings = windows_settings(state_dir=resolved_state, interpreter=interpreter)
    active_layout = mb_layout.load_layout() if layout is None else layout
    return mb_triage.run_triage_action(
        active_host,
        active_layout,
        request_path,
        settings=settings,
        platform=WINDOWS_PLATFORM,
    )

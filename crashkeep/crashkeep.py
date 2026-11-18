#!/usr/bin/env python3
"""crashkeep: copy macOS crash reports to an archive before the system prunes them.

Entry point. `--mode install --archive <folder>` writes the config and installs a user
LaunchAgent; the agent runs `--mode run` whenever a report folder changes, at login and once a
day. `--mode status` judges health; `--mode uninstall` removes the agent and keeps the config,
the state, and every archived copy. Design: crashkeep.md.

The script puts its own `src/` folder on `sys.path`, then the shared libraries
through `ck_libs`, so it runs from any working directory with no install step.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import TextIO

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE / "src"))
import ck_libs  # noqa: E402 - follows the sys.path bootstrap above

ck_libs.install(_HERE / "src" / "ck_libs.py")
import atomic_write  # noqa: E402 - follows the library bootstrap above
import ck_agent  # noqa: E402 - as above
import ck_config  # noqa: E402 - as above
import ck_run  # noqa: E402 - as above
import ck_state  # noqa: E402 - as above
import ck_status  # noqa: E402 - as above
import help_formatter  # noqa: E402 - as above
import launchd_agent  # noqa: E402 - as above
import stdio_utf8  # noqa: E402 - as above

MODES = ("run", "status", "install", "uninstall")
EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
CONFIG_MODE = 0o600
PRIVATE_DIR_MODE = 0o700
EPILOG = (
    "Prerequisites: macOS and Python 3.12 or later. Run --mode install --archive <folder> "
    "once: it writes the config and installs a user LaunchAgent, which runs --mode run "
    "whenever a report folder changes, at login and once a day. --mode status exits 0 when "
    "healthy, 1 when something needs attention, 2 when not installed or never run."
)


@dataclass(frozen=True)
class Host:
    """The process facts a mode uses, injected so tests never touch the real host."""

    env: Mapping[str, str]
    home: Path
    launchctl: Callable[[], launchd_agent.Launchctl]
    now: Callable[[], datetime]
    python: str
    script: Path
    out: TextIO
    err: TextIO


def real_host() -> (
    Host
):  # pragma: no cover - the real process seam, replaced in every test
    """The running process's host: its environment, home, launchctl, clock and streams."""
    return Host(
        env=os.environ,
        home=Path.home(),
        launchctl=launchd_agent.real_launchctl,
        now=lambda: datetime.now().astimezone(),
        python=sys.executable,
        script=Path(__file__).resolve(),
        out=sys.stdout,
        err=sys.stderr,
    )


def build_parser() -> argparse.ArgumentParser:
    """The command line: every argument is a named option."""
    parser = argparse.ArgumentParser(
        description="Copy macOS crash reports to an archive before the system prunes them.",
        epilog=EPILOG,
        formatter_class=help_formatter.UnsetHidingFormatter,
    )
    parser.add_argument("--mode", required=True, choices=MODES, help="what to do")
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="the config file; unset means $XDG_CONFIG_HOME/crashkeep/config.toml, "
        "else ~/.config/crashkeep/config.toml",
    )
    parser.add_argument(
        "--state",
        type=Path,
        default=None,
        help="the state folder (last run, lock); unset means $XDG_STATE_HOME/crashkeep, "
        "else ~/.local/state/crashkeep",
    )
    parser.add_argument(
        "--archive",
        type=Path,
        default=None,
        help="install only: the folder copies go to, written into a new config",
    )
    return parser


def _do_run(
    args: argparse.Namespace, config_path: Path, state: Path, host: Host
) -> int:
    """Keep every real crash report once; exit 1 when any item failed."""
    config = ck_config.load_config(config_path, home=host.home)
    record = ck_run.run_once(config, state, now=host.now)
    if record is None:
        print(
            "crashkeep: another run is in progress; it takes these reports",
            file=host.out,
        )
        return EXIT_OK
    print(
        f"crashkeep: {record.copied} new, {record.present} already kept, "
        f"{record.skipped} skipped, {record.failed} failed",
        file=host.out,
    )
    for line in (*record.unreadable, *record.failures):
        print(f"crashkeep: {line}", file=host.err)
    return EXIT_FAILED if record.failed else EXIT_OK


def _write_new_config(config_path: Path, archive: Path, host: Host) -> None:
    """Write a config naming `archive`, private, after proving it would load.

    The rendered text is parsed against the config's own folder first, so an archive the
    config would refuse (inside a source, say) leaves no file behind.
    """
    text = ck_config.render_config(archive)
    ck_config.parse_config(text, home=host.home, base=config_path.parent)
    config_path.parent.mkdir(parents=True, exist_ok=True, mode=PRIVATE_DIR_MODE)
    atomic_write.replace_bytes(config_path, text.encode(), mode=CONFIG_MODE)


def _install_config(
    config_path: Path, archive: Path | None, host: Host
) -> ck_config.Config:
    """Load the config, writing it first when absent; refuse a second, different archive."""
    if not config_path.exists():
        if archive is None:
            raise ck_config.ConfigError(
                f"no config at {config_path}: give --archive <folder>"
            )
        _write_new_config(config_path, archive, host)
    config = ck_config.load_config(config_path, home=host.home)
    if archive is not None and archive.resolve() != config.archive.resolve():
        raise ck_config.ConfigError(
            f"{config_path} already names the archive {config.archive}; "
            "edit it there to change it"
        )
    return config


def _do_install(
    args: argparse.Namespace, config_path: Path, state: Path, host: Host
) -> int:
    """Write the config if needed and load the agent watching every existing source."""
    archive = args.archive.absolute() if args.archive is not None else None
    config = _install_config(config_path, archive, host)
    watch = ck_agent.watched_sources(config.sources)
    if not watch:
        raise ck_config.ConfigError(
            "none of the configured sources exists, so there is nothing to watch"
        )
    config.archive.mkdir(parents=True, exist_ok=True, mode=PRIVATE_DIR_MODE)
    state.mkdir(parents=True, exist_ok=True, mode=PRIVATE_DIR_MODE)
    spec = ck_agent.AgentSpec(
        home=host.home,
        python=host.python,
        script=host.script,
        config_path=config_path,
        state_dir=state,
        watch=watch,
    )
    target = ck_agent.install(spec, host.launchctl())
    print(
        f"crashkeep: installed {spec.label} ({target}), watching {len(watch)} "
        "folder(s); it runs now",
        file=host.out,
    )
    return EXIT_OK


def _do_uninstall(
    args: argparse.Namespace, config_path: Path, state: Path, host: Host
) -> int:
    """Remove the agent; keep the config, the state, and every archived copy."""
    ck_agent.uninstall(host.home, host.launchctl())
    print(
        "crashkeep: removed the agent; the config, the state, and every archived copy "
        "are kept",
        file=host.out,
    )
    return EXIT_OK


def _status_config(config_path: Path, host: Host) -> ck_config.Config | int:
    """The config, or the exit code when there is none (2) or it is invalid (1)."""
    if not config_path.exists():
        print(f"crashkeep: not set up: no config at {config_path}", file=host.out)
        return ck_status.EXIT_UNJUDGED
    try:
        return ck_config.load_config(config_path, home=host.home)
    except ck_config.ConfigError as exc:
        print(f"crashkeep: the config needs attention: {exc}", file=host.out)
        return ck_status.EXIT_ATTENTION


def _do_status(
    args: argparse.Namespace, config_path: Path, state: Path, host: Host
) -> int:
    """Judge health: 0 healthy, 1 needs attention, 2 not installed or never run."""
    config = _status_config(config_path, host)
    if isinstance(config, int):
        return config
    try:
        read = ck_state.read_last_run(state)
    except OSError as exc:
        print(f"crashkeep: the last-run record cannot be read: {exc}", file=host.out)
        return ck_status.EXIT_ATTENTION
    verdict = ck_status.judge(
        ck_status.StatusFacts(
            agent=ck_agent.state(host.launchctl()),
            record=read.record,
            record_malformed=read.malformed,
            archive_bytes=ck_status.archive_bytes(config.archive),
            warn_size_mb=config.warn_size_mb,
            now=host.now(),
        )
    )
    for line in verdict.lines:
        print(f"crashkeep: {line}", file=host.out)
    return verdict.code


_Handler = Callable[[argparse.Namespace, Path, Path, Host], int]
_HANDLERS: Mapping[str, _Handler] = {
    "run": _do_run,
    "status": _do_status,
    "install": _do_install,
    "uninstall": _do_uninstall,
}


def main(argv: list[str] | None = None, host: Host | None = None) -> int:
    """Parse `argv`, run the chosen mode, and return its exit code.

    A refused config, a launchd that does not settle, or an operating-system error (an
    unwritable state folder, say) is one line on stderr and exit 2, never a traceback.
    """
    host = host or real_host()
    stdio_utf8.force_utf8_streams(host.out, host.err)
    args = build_parser().parse_args(argv)
    if args.archive is not None and args.mode != "install":
        print("crashkeep: --archive is only for --mode install", file=host.err)
        return EXIT_USAGE
    # Made absolute once, here, so a relative --config's relative paths resolve to
    # absolute ones and every mode, the agent's plist included, sees the same folders.
    config_path = (
        args.config or ck_config.default_config_path(host.env, host.home)
    ).absolute()
    state = (args.state or ck_config.default_state_dir(host.env, host.home)).absolute()
    try:
        return _HANDLERS[args.mode](args, config_path, state, host)
    except (
        ck_config.ConfigError,
        launchd_agent.LaunchdError,
        ValueError,
        OSError,
    ) as exc:
        print(f"crashkeep: {exc}", file=host.err)
        return EXIT_USAGE


if __name__ == "__main__":  # pragma: no cover - the CLI entry point
    sys.exit(main())

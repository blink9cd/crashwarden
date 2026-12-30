"""CLI option registration and helpers for `crashsieve --mode plugins` and `--plugin-dir`.

Kept separate from `crashsieve.py` so the entry-point script stays strictly under the
500-line file-length cap.
"""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import Final

import cs_plugin_macos
import cs_plugins
from cs_host import Host

#: Mode name for listing built-in and loaded plugins.
PLUGINS: Final = "plugins"
#: Modes registered by this module.
MODES: Final = (PLUGINS,)
#: Sentence appended to `crashsieve.py`'s `--help` epilog.
EPILOG: Final = "--mode plugins lists built-in and loaded plugins (--plugin-dir, --format text|json)."


def add_options(parser: argparse.ArgumentParser) -> None:
    """Register `--plugin-dir` on `parser`."""
    parser.add_argument(
        "--plugin-dir",
        type=Path,
        action="append",
        default=None,
        help="plugins, sweep: directory containing crashwarden plugin modules (repeatable)",
    )


def run_plugins(args: argparse.Namespace, host: Host) -> int:
    """Dispatch `--mode plugins` using `host.out` and `host.err`."""
    return cs_plugins.run_plugins_cli(args, out=host.out, err=host.err)


def custom_parsers(
    args: argparse.Namespace,
    *,
    entry_points_fn: cs_plugins.EntryPointsFn | None = None,
) -> tuple[cs_plugins.ReportParserPlugin, ...]:
    """Return non-built-in `ReportParserPlugin`s from entry points and `--plugin-dir`."""
    plugin_dirs = cs_plugins.normalize_plugin_dirs(getattr(args, "plugin_dir", None))
    registry = cs_plugins.build_registry(
        plugin_dirs=plugin_dirs,
        entry_points_fn=entry_points_fn,
    )
    return tuple(
        parser
        for name, parser in sorted(registry.parsers.items())
        if name not in cs_plugin_macos.BUILTIN_PARSER_NAMES
    )

"""Read each added device's crash logs: devicepull's shared folder, scanned every run.

These folders are not configured sources, so they are never compared with what install
recorded: a device added later needs no edit here and no reinstall.
"""

from __future__ import annotations

import dataclasses
from pathlib import Path

import ck_libs

ck_libs.install(Path(__file__).resolve(), ("cw_devices",))

import cw_devices  # noqa: E402 - found only once ck_libs.install above has run
from ck_config import Config  # noqa: E402 - as above


def with_devices(config: Config, *, home: Path) -> Config:
    """`config` with each device's folder appended to its sources, none repeated."""
    found = cw_devices.device_folders(home)
    extra = tuple(path for path in found.folders if path not in config.sources)
    problems = () if found.problem is None else (found.problem,)
    return dataclasses.replace(
        config,
        sources=config.sources + extra,
        source_problems=config.source_problems + problems,
    )


def watched(watch: tuple[Path, ...], *, home: Path) -> tuple[Path, ...]:
    """`watch` with the shared folder, made when missing.

    :raises OSError: a link or a file stands in its place, or it cannot be made private.
    """
    root = cw_devices.ensure_root(home)
    return watch if root in watch else (*watch, root)

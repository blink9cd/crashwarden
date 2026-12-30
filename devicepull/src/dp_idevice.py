"""The idevicecrashreport route: an iPhone's or iPad's crash logs with no Developer Mode.

`idevicecrashreport` (libimobiledevice, run as an external program) reads the lockdown
crash-report service Finder sync uses, so it needs no developer disk image and therefore no
Developer Mode, where `devicectl` needs both on an iPhone or iPad. It copies the reports
with their subfolders, as devicectl does, so the run flattens its copy the same way.

**Nothing is ever removed from the device.** Without `-k` the tool MOVES each report off the
device, and `--remove-all` deletes every one, so every command this module builds carries
`-k` and never `--remove-all`; `copy_argv` is the only place a command is built.

The executable is found once per run: the config's `idevicecrashreport` path when set, else
a search of `PATH` followed by the standard Homebrew prefixes, which launchd's minimal
`PATH` lacks. Nothing is written back to the config.

Each copy tries USB first, then once over the network (`-n`), each into its own fresh
folder, so a partial first try never mixes into the second. Both go through the same runner
and process bound as devicectl (`dp_devicectl.process_timeout`), and the same output cap
(`dp_devicectl.MAX_OUTPUT_BYTES`): the tool prints a line per report it copies.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import dp_devicectl

NAME = "idevicecrashreport"
#: Where Homebrew installs on Apple silicon and on Intel; launchd's PATH has neither.
HOMEBREW_DIRS = ("/opt/homebrew/bin", "/usr/local/bin")
NOT_FOUND = "idevicecrashreport not found; install libimobiledevice (Homebrew: libimobiledevice)"
#: Keep the reports on the device: copy, never move. Every command carries it.
KEEP = "-k"
NETWORK = "-n"
_USB_FOLDER = "usb"
_NETWORK_FOLDER = "network"
_FOLDER_MODE = 0o700

#: Finds the executable given the configured path (or None): its path, or None.
Locator = Callable[[Path | None], str | None]


@dataclass(frozen=True)
class Pulled:
    """The folder a successful copy filled, or the reason both tries failed."""

    folder: Path | None
    error: str | None
    #: True when the copy that succeeded went over the network (`-n`), not USB.
    over_network: bool = False
    #: What the device is, read after the copy succeeded; None when unread.
    device_type: str | None = None
    #: The first line of each failed try, USB then network, when both ran and failed.
    errors: tuple[str, ...] = ()


def find_executable(
    configured: Path | None,
    *,
    path_env: str | None,
    extra_dirs: Sequence[str] = HOMEBREW_DIRS,
) -> str | None:
    """The executable to run, or None when it is not found.

    A configured path is the answer when it is an executable file, and nothing else is
    searched in its place; otherwise `path_env`'s folders, then `extra_dirs`, are searched.
    Only absolute folders count: a relative `PATH` entry such as `.` would make the answer
    depend on the working directory.
    """
    if configured is not None:
        return shutil.which(str(configured))
    folders = [*(path_env or "").split(os.pathsep), *extra_dirs]
    searched = [folder for folder in folders if os.path.isabs(folder)]
    return shutil.which(NAME, path=os.pathsep.join(searched))


def real_locator(configured: Path | None) -> str | None:
    """`find_executable` over this process's own `PATH` and the Homebrew prefixes."""
    return find_executable(configured, path_env=os.environ.get("PATH"))


def copy_argv(
    executable: str, device_id: str, destination: Path, *, network: bool
) -> list[str]:
    """The command copying, never moving, `device_id`'s reports into `destination`."""
    over = [NETWORK] if network else []
    return [executable, KEEP, "-u", device_id, *over, str(destination)]


def _one_try(
    argv: Sequence[str], bound: float, runner: dp_devicectl.Runner
) -> str | None:
    """Run one copy: None on success, else the first line of why it failed."""
    try:
        done = runner(argv, bound)
    except subprocess.TimeoutExpired:
        return f"{NAME} did not finish within {bound:.0f} s"
    except dp_devicectl.OutputTooLarge as exc:
        return str(exc)
    except OSError as exc:
        return f"{NAME} could not start: {exc.strerror or exc}"
    if done.returncode == 0:
        return None
    return (
        dp_devicectl.first_line(done.stderr or "")
        or dp_devicectl.first_line(done.stdout or "")
        or f"{NAME} exited with code {done.returncode}"
    )


def copy_reports(
    executable: str,
    device_id: str,
    work: Path,
    *,
    timeout_seconds: int,
    runner: dp_devicectl.Runner,
) -> Pulled:
    """Copy over USB, else once over the network, each into a fresh folder under `work`.

    An unreachable device is a reason, never an exception.

    :raises OSError: a folder under `work` could not be made.
    """
    bound = dp_devicectl.process_timeout(timeout_seconds)
    errors: list[str] = []
    for name, network in ((_USB_FOLDER, False), (_NETWORK_FOLDER, True)):
        folder = work / name
        folder.mkdir(mode=_FOLDER_MODE)
        argv = copy_argv(executable, device_id, folder, network=network)
        error = _one_try(argv, bound, runner)
        if error is None:
            return Pulled(folder, None, over_network=network)
        errors.append(error)
    usb, over_network = errors
    return Pulled(
        None,
        f"over USB: {usb}; over the network: {over_network}",
        errors=(usb, over_network),
    )

"""The Devices panel's bridge actions: each runs one of devicepull's device modes.

The page is given devicepull's own JSON, so what it shows is what the tool said. Requests are
checked here as well as there, so nothing unchecked ever reaches an argument list.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Final

import mb_layout
import mb_triage_setup
import mk_status
from launchd_agent import LAUNCHCTL_TIMEOUT_S

if TYPE_CHECKING:
    import subprocess
    from app_host import Host

ACTIONS: Final = (
    "devices",
    "device-add",
    "device-rename",
    "device-remove",
    "device-switch",
    "device-pull",
)
#: Starting a pull asks launchd two things then may install the agent.
PULL_TIMEOUT_S: Final = (
    2 * LAUNCHCTL_TIMEOUT_S + mb_triage_setup.INSTALL_TIMEOUT_S + 10.0
)
#: Adding searches first (devicectl's list, bounded at 45 s, then idevice_id at 15 s), waits
#: up to about 6 s for two locks, then starts a pull. Each part is bounded, so this stops only
#: a tool that hangs past its own bounds.
ADD_TIMEOUT_S: Final = PULL_TIMEOUT_S + 70.0
#: Every other action's bound: a config edit, which asks launchd nothing.
ACTION_TIMEOUT_S: Final = 50.0
#: `devices` asks launchd three things: whether a pull is running, the switch, and the agent.
LIST_TIMEOUT_S: Final = 3 * LAUNCHCTL_TIMEOUT_S + 20.0
_TIMEOUTS: Final[Mapping[str, float]] = {
    "device-add": ADD_TIMEOUT_S,
    "device-pull": PULL_TIMEOUT_S,
    "devices": LIST_TIMEOUT_S,
}
#: All the bounded time an action may take, for the actions over `ACTION_TIMEOUT_S`.
BUDGETS_S: Final[Mapping[str, float]] = {
    **_TIMEOUTS,
    "devices": LIST_TIMEOUT_S + LAUNCHCTL_TIMEOUT_S,  # `_archiving`
}
_MAX_ID: Final = 128
_MAX_NAME: Final = 40
_JSON: Final = ("--format", "json")
#: The actions devicepull answers in JSON; the others print one line.
_JSON_ACTIONS: Final = ("devices", "device-add", "device-pull")
#: crashkeep's agent, and its plist relative to the home folder.
CRASHKEEP_LABEL: Final = "local.crashkeep"
CRASHKEEP_PLIST: Final = Path(f"Library/LaunchAgents/{CRASHKEEP_LABEL}.plist")

Run = Callable[..., "subprocess.CompletedProcess[str]"]


def _text(req: Mapping[str, object], key: str, cap: int, error: type[Exception]) -> str:
    """The printable string at `key`, at most `cap` characters."""
    value = req.get(key)
    if not isinstance(value, str) or len(value) > cap or not value.isprintable():
        raise error(f"{key} must be plain text of at most {cap} characters")
    return value


def _device_id(req: Mapping[str, object], error: type[Exception]) -> str:
    """The request's device id; one that could read as an option is refused."""
    value = _text(req, "id", _MAX_ID, error)
    if not value or value.startswith("-"):
        raise error("id must name a device")
    return value


def _arguments(
    action: str, req: Mapping[str, object], error: type[Exception]
) -> list[str]:
    """The arguments devicepull takes for `action`, after `--mode`."""
    if action == "devices":
        return ["devices", *_JSON]
    if action == "device-pull":
        return ["pull-now", *_JSON]
    if action == "device-add":
        chosen = [] if req.get("id") is None else ["--id", _device_id(req, error)]
        return ["add-device", *_JSON, *chosen]
    device = ["--id", _device_id(req, error)]
    if action == "device-remove":
        return ["remove-device", *device]
    if action == "device-rename":
        # Joined with "=", so a name starting with a dash is not read as an option.
        return [
            "rename-device",
            *device,
            f"--name={_text(req, 'name', _MAX_NAME, error)}",
        ]
    enabled = req.get("enabled")
    if not isinstance(enabled, bool):
        raise error("enabled must be true or false")
    return ["set-device", *device, "--enabled", "true" if enabled else "false"]


def _reason(line: str) -> str:
    """A tool's error line without the name it leads with."""
    head, found, rest = line.partition(": ")
    return rest if found and " " not in head else line


def _archiving(host: Host) -> bool:
    """Whether crashkeep's agent is installed and not switched off, so reports are archived.

    A switch launchd does not answer about is taken as on, as status takes one.
    """
    if not (host.home / CRASHKEEP_PLIST).is_file():
        return False
    off, _rows, _reasons = mk_status.check_switch(host, CRASHKEEP_LABEL)
    return not off


def handle(
    action: str,
    host: Host,
    named: mb_layout.NamedFiles | None,
    req: Mapping[str, object],
    *,
    run_tool: Run,
    error_tail: Callable[["subprocess.CompletedProcess[str]", str], str],
    error_cls: type[Exception],
    platform: str = "darwin",
) -> dict[str, object]:
    """Run one device action and return its reply."""
    if platform == "win32":
        if action == "devices":
            return {
                "ok": True,
                "unsupported": True,
                "running": False,
                "agent": "off",
                "archiving": False,
                "devices": [],
            }
        raise error_cls("devicepull is not supported on Windows")
    arguments = _arguments(action, req, error_cls)
    python, _crashsieve, devicepull = mb_triage_setup.tool_paths(host, named)
    if devicepull is None:
        raise error_cls("devicepull.py was not found beside menubar")
    argv = [str(python), str(devicepull), "--mode", *arguments]
    label = f"devicepull {arguments[0]}"
    timeout = _TIMEOUTS.get(action, ACTION_TIMEOUT_S)
    done = run_tool(host, argv, label=label, timeout=timeout)
    if action not in _JSON_ACTIONS:
        if done.returncode != 0:
            raise error_cls(_reason(error_tail(done, f"{label} failed")))
        return {"ok": True}
    try:
        reply = json.loads(done.stdout)
    except (ValueError, RecursionError):
        reply = None
    if not isinstance(reply, dict):
        raise error_cls(_reason(error_tail(done, f"{label} gave no answer")))
    if not reply.get("ok") and "message" in reply:
        reply["error"] = reply["message"]
    if action == "devices":
        reply["archiving"] = _archiving(host)
    return reply

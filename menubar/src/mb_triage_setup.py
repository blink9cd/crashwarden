"""In-app `doctor` and `init-setup` bridge handlers for Crashwarden's PageAppLive window.

Both actions work even before `menubar.py --mode install` has written `settings.json`,
falling back to the running Python interpreter and sibling `crashsieve` and `devicepull`
scripts beside `menubar/`.
"""

from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Final

import atomic_write
import mb_layout

if TYPE_CHECKING:
    import subprocess
    from app_host import Host

ToolRunner = Callable[..., "subprocess.CompletedProcess[str]"]
ErrorTail = Callable[["subprocess.CompletedProcess[str]", str], str]

#: crashsieve alone: devicepull's init replaces the device list, so no window action runs it.
_ALLOWED_TARGETS: Final = ("crashsieve",)
_MAX_PATH_LEN: Final = 4096
#: Maximum size of a scrubbed plain-text excerpt read back into the bridge reply.
_MAX_EXCERPT_BYTES: Final = 1024 * 1024
#: An agent install at its worst, about 490 s: the launcher's answer, three launchctl calls,
#: and a wait each side of them. Stopped sooner, it would leave the agent unloaded.
INSTALL_TIMEOUT_S: Final = 500.0
_NUL: Final = "\x00"


def state_args(named: mb_layout.NamedFiles | None) -> list[str]:
    """Return `[f'--state={named.state_dir}']` when a custom state directory is set."""
    if named is not None and named.state_dir is not None:
        return [f"--state={named.state_dir}"]
    return []


def crashkeep_path(host: Host, named: mb_layout.NamedFiles | None) -> Path:
    """Return `crashkeep.py` from settings, or beside `menubar/` when unconfigured."""
    if named is not None:
        return named.crashkeep
    return host.script.parent.parent / "crashkeep" / "crashkeep.py"


def tool_paths(
    host: Host,
    named: mb_layout.NamedFiles | None,
    *,
    platform: str = "darwin",
) -> tuple[Path, Path, Path | None]:
    """Return `(python, crashsieve_script, devicepull_script_or_None)`."""
    suite_dir = host.script.parent.parent
    python = named.python if named is not None else Path(sys.executable)
    crashsieve = (
        named.crashsieve
        if named is not None
        else suite_dir / "crashsieve" / "crashsieve.py"
    )
    if platform == "win32":
        devicepull: Path | None = None
    elif named is not None and named.devicepull is not None:
        devicepull = named.devicepull
    else:
        candidate = suite_dir / "devicepull" / "devicepull.py"
        devicepull = candidate if candidate.is_file() else None
    return python, crashsieve, devicepull


def _run_json_tool(
    host: Host,
    argv: list[str],
    *,
    label: str,
    run_tool: ToolRunner,
    error_tail: ErrorTail,
) -> dict[str, object]:
    """Run one sibling CLI returning JSON, turning parse or exit failures into dicts."""
    done = run_tool(host, argv, label=label)
    try:
        parsed = json.loads(done.stdout)
    except (ValueError, RecursionError):
        return {
            "ok": False,
            "error": error_tail(done, f"{label} failed (exit {done.returncode})"),
        }
    if not isinstance(parsed, dict):
        return {"ok": False, "error": f"{label} did not return a JSON object"}
    return parsed


def handle_doctor(
    host: Host,
    named: mb_layout.NamedFiles | None,
    *,
    run_tool: ToolRunner,
    error_tail: ErrorTail,
    platform: str = "darwin",
) -> dict[str, object]:
    """Run `crashsieve --mode doctor` and `devicepull --mode doctor` as JSON."""
    python, crashsieve, devicepull = tool_paths(host, named, platform=platform)
    cs_doc = _run_json_tool(
        host,
        [
            str(python),
            str(crashsieve),
            "--mode",
            "doctor",
            "--format",
            "json",
            *state_args(named),
        ],
        label="crashsieve doctor",
        run_tool=run_tool,
        error_tail=error_tail,
    )
    dp_doc: dict[str, object] | None = None
    if devicepull is not None:
        dp_doc = _run_json_tool(
            host,
            [str(python), str(devicepull), "--mode", "doctor", "--format", "json"],
            label="devicepull doctor",
            run_tool=run_tool,
            error_tail=error_tail,
        )
    return {"ok": True, "crashsieve": cs_doc, "devicepull": dp_doc}


def handle_init_setup(
    host: Host,
    named: mb_layout.NamedFiles | None,
    req: Mapping[str, object],
    *,
    run_tool: ToolRunner,
    error_tail: ErrorTail,
    error_cls: type[Exception],
) -> dict[str, object]:
    """Run `crashsieve --mode init` as JSON; the device list is never this action's to write."""
    target = req.get("target", "crashsieve")
    if not isinstance(target, str) or target not in _ALLOWED_TARGETS:
        raise error_cls(f"target must be one of: {', '.join(_ALLOWED_TARGETS)}")
    force = req.get("force", False)
    if not isinstance(force, bool):
        raise error_cls("force must be a boolean")
    python, crashsieve, _devicepull = tool_paths(host, named)
    extra = ["--force-buckets"] if force else []
    cs_doc = _run_json_tool(
        host,
        [
            str(python),
            str(crashsieve),
            "--mode",
            "init",
            "--format",
            "json",
            *state_args(named),
            *extra,
        ],
        label="crashsieve init",
        run_tool=run_tool,
        error_tail=error_tail,
    )
    payload: dict[str, object] = {"ok": bool(cs_doc.get("ok")), "crashsieve": cs_doc}
    if not payload["ok"]:
        payload["error"] = f"crashsieve: {cs_doc.get('error', 'init failed')}"
    return payload


def _validate_ips_path(value: object, error_cls: type[Exception]) -> Path:
    """Validate that `value` names an existing regular `.ips` file, never a symlink."""
    if (
        not isinstance(value, str)
        or not value
        or len(value) > _MAX_PATH_LEN
        or _NUL in value
    ):
        raise error_cls("path must be a non-empty file path")
    path = Path(value)
    if not path.is_absolute():
        raise error_cls("path must be an absolute file path")
    if path.suffix.lower() != ".ips":
        raise error_cls("scrub-excerpt only accepts .ips crash reports")
    try:
        info = os.lstat(path)
    except OSError:
        raise error_cls("crash report file does not exist") from None
    if not stat.S_ISREG(info.st_mode):
        raise error_cls(
            "crash report path must be a regular file, not a symlink or folder"
        )
    return path


def handle_scrub_excerpt(
    host: Host,
    named: mb_layout.NamedFiles,
    req: Mapping[str, object],
    *,
    run_tool: ToolRunner,
    error_tail: ErrorTail,
    error_cls: type[Exception],
) -> dict[str, object]:
    """Handle `scrub-excerpt`: scrub a `.ips` file and return its plain-text excerpt."""
    ips_path = _validate_ips_path(req.get("path"), error_cls)
    ips_scrub = host.script.parent.parent / "ips_scrub" / "ips_scrub.py"
    if not ips_scrub.is_file():
        raise error_cls("ips_scrub tool was not found beside menubar")
    with tempfile.TemporaryDirectory(prefix="cw-scrub-") as tmp:
        tmp_dir = Path(tmp)
        scrubbed = tmp_dir / "scrubbed.ips"
        excerpt = tmp_dir / "excerpt.txt"
        done_scrub = run_tool(
            host,
            [
                str(named.python),
                str(ips_scrub),
                "--mode",
                "scrub",
                f"--ips={ips_path}",
                f"--out={scrubbed}",
            ],
            label="ips_scrub scrub",
        )
        if done_scrub.returncode != 0:
            raise error_cls(
                error_tail(
                    done_scrub, f"ips_scrub scrub failed (exit {done_scrub.returncode})"
                )
            )
        done_excerpt = run_tool(
            host,
            [
                str(named.python),
                str(ips_scrub),
                "--mode",
                "excerpt",
                f"--ips={scrubbed}",
                f"--out={excerpt}",
            ],
            label="ips_scrub excerpt",
        )
        if done_excerpt.returncode != 0:
            raise error_cls(
                error_tail(
                    done_excerpt,
                    f"ips_scrub excerpt failed (exit {done_excerpt.returncode})",
                )
            )
        try:
            text = atomic_write.read_bytes_nofollow(
                excerpt, max_bytes=_MAX_EXCERPT_BYTES
            ).data.decode("utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise error_cls(f"could not read excerpt: {exc}") from None
    return {"ok": True, "excerpt": text}


def handle_reinstall_crashkeep(
    host: Host,
    named: mb_layout.NamedFiles,
    *,
    run_tool: ToolRunner,
    error_tail: ErrorTail,
    load_state: Callable[[Host, mb_layout.NamedFiles], dict[str, object]],
    error_cls: type[Exception],
) -> dict[str, object]:
    """Handle `reinstall-crashkeep`: reinstall crashkeep and return refreshed state."""
    done = run_tool(
        host,
        [str(named.python), str(named.crashkeep), "--mode", "install"],
        label="crashkeep install",
        timeout=INSTALL_TIMEOUT_S,
    )
    if done.returncode != 0:
        raise error_cls(
            error_tail(done, f"crashkeep install failed (exit {done.returncode})")
        )
    return load_state(host, named)

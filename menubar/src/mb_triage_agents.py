"""Setup, config-editing, and agent lifecycle bridge actions for Crashwarden's window.

Implements `setup-state`, `install-agent`, `reinstall-agent`, `uninstall-agent`, and
`save-config` for `crashkeep`, `crashsieve`, and `devicepull`. Every action works even
before `settings.json` exists by resolving sibling scripts beside `menubar/`, and shells
out using `--flag=<value>` argv elements (never a shell).
"""

from __future__ import annotations

import json
import os
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Final

import mb_layout
import mb_triage_fields
import mb_triage_setup

if TYPE_CHECKING:
    from app_host import Host

ToolRunner = Callable[..., "subprocess.CompletedProcess[str]"]
ErrorTail = Callable[["subprocess.CompletedProcess[str]", str], str]

#: Agents managed by the Setup panel.
AGENTS: Final = ("crashkeep", "crashsieve", "devicepull")
#: Bridge action names delegated to this module.
ACTIONS: Final = (
    "setup-state",
    "install-agent",
    "reinstall-agent",
    "uninstall-agent",
    "save-config",
)
#: Per-agent LaunchAgent labels under `~/Library/LaunchAgents/`.
AGENT_LABELS: Final[Mapping[str, str]] = {
    "crashkeep": "local.crashkeep",
    "crashsieve": "local.crashsieve.alert",
    "devicepull": "local.devicepull",
}

SHOW_CONFIG_TIMEOUT_S: Final = 30.0
STATUS_TIMEOUT_S: Final = 90.0
SET_CONFIG_TIMEOUT_S: Final = 60.0
RUN_TIMEOUT_S: Final = 120.0
UNINSTALL_TIMEOUT_S: Final = 120.0
_SCHTASKS_TIMEOUT_S: Final = 15.0
SETUP_STATE_BUDGET_S: Final = 3 * (
    SHOW_CONFIG_TIMEOUT_S + STATUS_TIMEOUT_S + _SCHTASKS_TIMEOUT_S
)

_INST_T: Final = mb_triage_setup.INSTALL_TIMEOUT_S
_STATE_B: Final = SETUP_STATE_BUDGET_S
#: Worst-case bounded budgets per action, baked into `page-app.json` by `mb_bundle`.
BUDGETS_S: Final[Mapping[str, float]] = {
    "setup-state": _STATE_B,
    "install-agent": 2 * _INST_T + SET_CONFIG_TIMEOUT_S + _STATE_B,
    "reinstall-agent": _INST_T + _STATE_B,
    "uninstall-agent": UNINSTALL_TIMEOUT_S + _STATE_B,
    "save-config": SET_CONFIG_TIMEOUT_S + _SCHTASKS_TIMEOUT_S + _INST_T + _STATE_B,
}

_WIN_TASK_FOLDER: Final = "LocalAgents"
_WIN_UNSUPPORTED: Final = frozenset({"devicepull"})


@dataclass(frozen=True)
class _Ctx:
    """Injected runner, error formatter, and exception type for one bridge call."""

    host: Host
    named: mb_layout.NamedFiles | None
    run_tool: ToolRunner
    error_tail: ErrorTail
    error_cls: type[Exception]
    platform: str = "darwin"

    def run_mode(
        self,
        python: Path,
        script: Path,
        mode: str,
        extra: list[str] | None = None,
        *,
        timeout: float,
    ) -> None:
        """Run `python script --mode mode [*extra]` and raise `error_cls` on failure."""
        argv = [str(python), str(script), "--mode", mode, *(extra or [])]
        label = f"{script.stem} {mode}"
        done = self.run_tool(self.host, argv, label=label, timeout=timeout)
        if done.returncode != 0:
            raise self.error_cls(
                self.error_tail(done, f"{label} failed (exit {done.returncode})")
            )

    def set_config(self, python: Path, script: Path, args: list[str]) -> None:
        """Run `set-config` with `--format=json` and `SET_CONFIG_TIMEOUT_S`."""
        self.run_mode(
            python,
            script,
            "set-config",
            [*args, "--format=json"],
            timeout=SET_CONFIG_TIMEOUT_S,
        )

    def state(self) -> dict[str, object]:
        """Return refreshed `_setup_state` for this context."""
        return _setup_state(
            self.host,
            self.named,
            run_tool=self.run_tool,
            platform=self.platform,
            error_cls=self.error_cls,
        )

    def resolve(
        self, req: Mapping[str, object]
    ) -> tuple[str, Path, Path, dict[str, Path | None]]:
        """Validate `req['agent']` and return `(agent, python, script, scripts)`."""
        agent = _validate_agent(
            req.get("agent"), self.error_cls, platform=self.platform
        )
        python, scripts = _agent_scripts(self.host, self.named, platform=self.platform)
        return agent, python, _require_script(scripts, agent, self.error_cls), scripts


def _agent_scripts(
    host: Host, named: mb_layout.NamedFiles | None, *, platform: str = "darwin"
) -> tuple[Path, dict[str, Path | None]]:
    """Return `(python, {agent: script_or_None})` for all three Crashwarden agents."""
    python, crashsieve, devicepull = mb_triage_setup.tool_paths(host, named)
    crashkeep = mb_triage_setup.crashkeep_path(host, named)
    dp = None if platform == "win32" else devicepull
    return python, {
        "crashkeep": crashkeep if crashkeep.is_file() else None,
        "crashsieve": crashsieve if crashsieve.is_file() else None,
        "devicepull": dp if dp is not None and dp.is_file() else None,
    }


def _is_installed(host: Host, agent: str, *, platform: str = "darwin") -> bool:
    """Whether `agent` is installed (LaunchAgent plist on macOS, Task Scheduler on Windows)."""
    label = AGENT_LABELS[agent]
    if platform == "win32":
        argv = ["schtasks.exe", "/Query", "/TN", f"\\{_WIN_TASK_FOLDER}\\{label}"]
        try:
            done = host.run(argv, cwd=host.script.parent, timeout=_SCHTASKS_TIMEOUT_S)
        except (OSError, subprocess.TimeoutExpired):
            return False
        return done.returncode == 0
    return (host.home / "Library" / "LaunchAgents" / f"{label}.plist").is_file()


def _crashkeep_last_json(host: Host) -> Path:
    """Default path of crashkeep's `last.json` under `XDG_STATE_HOME` or `host.home`."""
    xdg = os.environ.get("XDG_STATE_HOME", "")
    ok = bool(xdg) and Path(xdg).is_absolute()
    return (
        (Path(xdg) if ok else host.home / ".local" / "state")
        / "crashkeep"
        / "last.json"
    )


def _reinstall_reason(status_doc: Mapping[str, object] | None) -> str | None:
    """Return the first status reason mentioning reinstall, or None."""
    reasons = status_doc.get("reasons") if status_doc is not None else None
    if not isinstance(reasons, list):
        return None
    for item in reasons:
        text = item.get("text") if isinstance(item, dict) else None
        if isinstance(text, str) and "reinstall" in text.lower():
            return text
    return None


def _run_json_optional(
    host: Host,
    argv: list[str],
    *,
    label: str,
    timeout: float,
    run_tool: ToolRunner,
    error_cls: type[Exception] | None = None,
) -> dict[str, object] | None:
    """Run one sibling tool returning JSON; return None on error or invalid JSON."""
    caught: tuple[type[BaseException], ...] = (
        OSError,
        subprocess.SubprocessError,
        ValueError,
        RecursionError,
        *((error_cls,) if error_cls is not None else ()),
    )
    try:
        done = run_tool(host, argv, label=label, timeout=timeout)
        parsed = json.loads(done.stdout)
    except caught:
        return None
    return parsed if isinstance(parsed, dict) else None


def _state_extra(agent: str, named: mb_layout.NamedFiles | None) -> list[str]:
    """Return `crashsieve`'s custom `--state` flag when `agent == 'crashsieve'`."""
    return mb_triage_setup.state_args(named) if agent == "crashsieve" else []


def _status_argv(
    python: Path, script: Path, agent: str, named: mb_layout.NamedFiles | None
) -> list[str]:
    """Build `<python> <script> --mode status --format json [--state=...]`."""
    base = [str(python), str(script), "--mode", "status", "--format", "json"]
    return [*base, *_state_extra(agent, named)]


def collect_reinstall_notices(
    host: Host,
    named: mb_layout.NamedFiles | None,
    *,
    run_tool: ToolRunner,
    platform: str = "darwin",
    error_cls: type[Exception] | None = None,
) -> list[dict[str, str]]:
    """Query `--mode status --format json` for all available agents and collect notices."""
    python, scripts = _agent_scripts(host, named, platform=platform)
    notices: list[dict[str, str]] = []
    for agent in AGENTS:
        script = scripts[agent]
        if script is None:
            continue
        status_doc = _run_json_optional(
            host,
            _status_argv(python, script, agent, named),
            label=f"{agent} status",
            timeout=STATUS_TIMEOUT_S,
            run_tool=run_tool,
            error_cls=error_cls,
        )
        reason = _reinstall_reason(status_doc)
        if reason is not None:
            notices.append({"agent": agent, "note": reason})
    return notices


def _validate_agent(
    value: object, error_cls: type[Exception], *, platform: str = "darwin"
) -> str:
    """Validate that `value` names one of `AGENTS` supported on `platform`."""
    if not isinstance(value, str) or value not in AGENTS:
        raise error_cls(f"agent must be one of: {', '.join(AGENTS)}")
    if platform == "win32" and value in _WIN_UNSUPPORTED:
        raise error_cls(f"{value} is not supported on Windows")
    return value


def _require_script(
    scripts: Mapping[str, Path | None], agent: str, error_cls: type[Exception]
) -> Path:
    """Return `scripts[agent]` or raise `error_cls` if absent."""
    script = scripts[agent]
    if script is None:
        raise error_cls(f"{agent}.py was not found beside menubar")
    return script


def _setup_state(
    host: Host,
    named: mb_layout.NamedFiles | None,
    *,
    run_tool: ToolRunner,
    platform: str = "darwin",
    error_cls: type[Exception] | None = None,
) -> dict[str, object]:
    """Aggregate show-config, status, installation, and reinstall notices for all agents."""
    python, scripts = _agent_scripts(host, named, platform=platform)
    agents_out: dict[str, object] = {}
    notices: list[dict[str, str]] = []
    for agent in AGENTS:
        script = scripts[agent]
        if script is None:
            agents_out[agent] = {
                "available": False,
                "unsupported": platform == "win32" and agent in _WIN_UNSUPPORTED,
                "configured": False,
                "installed": False,
                "needs_reinstall": False,
                "reinstall_reason": None,
                "config": {},
                "defaults": {},
                "status": None,
            }
            continue
        cfg = _run_json_optional(
            host,
            [str(python), str(script), "--mode", "show-config", "--format", "json"],
            label=f"{agent} show-config",
            timeout=SHOW_CONFIG_TIMEOUT_S,
            run_tool=run_tool,
            error_cls=error_cls,
        )
        status = _run_json_optional(
            host,
            _status_argv(python, script, agent, named),
            label=f"{agent} status",
            timeout=STATUS_TIMEOUT_S,
            run_tool=run_tool,
            error_cls=error_cls,
        )
        reason = _reinstall_reason(status)
        if reason is not None:
            notices.append({"agent": agent, "note": reason})
        defaults = cfg.get("defaults") if cfg is not None else None
        agents_out[agent] = {
            "available": True,
            "configured": bool(cfg.get("configured")) if cfg is not None else False,
            "installed": _is_installed(host, agent, platform=platform),
            "needs_reinstall": reason is not None,
            "reinstall_reason": reason,
            "config": cfg if cfg is not None else {},
            "defaults": defaults if isinstance(defaults, dict) else {},
            "status": (
                {k: status.get(k) for k in ("verdict", "summary", "exit_code")}
                if status is not None
                else None
            ),
        }
    return {
        "ok": True,
        "platform": platform,
        "agents": agents_out,
        "reinstall_notices": notices,
    }


def _crashkeep_set_args(
    req: Mapping[str, object],
    *,
    include_archive: bool,
    error_cls: type[Exception],
    platform: str = "darwin",
) -> list[str]:
    """Build validated `--mode set-config` flags for `crashkeep`."""
    args: list[str] = []
    if include_archive and req.get("archive") is not None:
        val = mb_triage_fields.validate_path(
            req.get("archive"), field="archive", allow_empty=False, error_cls=error_cls
        )
        args.append(f"--archive={val}")
    if platform != "win32" and req.get("daily_at") is not None:
        args.append(
            f"--daily-at={mb_triage_fields.validate_daily_at(req.get('daily_at'), error_cls)}"
        )
    if req.get("inbox") is not None:
        val = mb_triage_fields.validate_path(
            req.get("inbox"), field="inbox", allow_empty=True, error_cls=error_cls
        )
        args.append(f"--inbox={val}")
    for key, flag, allow_empty in (
        ("sources", "--sources-json", False),
        ("extra_sources", "--extra-sources-json", True),
    ):
        if req.get(key) is not None:
            items = mb_triage_fields.validate_path_list(
                req.get(key), field=key, allow_empty=allow_empty, error_cls=error_cls
            )
            args.append(f"{flag}={json.dumps(items)}")
    return args


def _crashsieve_set_args(
    req: Mapping[str, object], *, error_cls: type[Exception]
) -> list[str]:
    """Build validated `--mode set-config` flags for `crashsieve`."""
    args: list[str] = []
    store_val: str | None = None
    if req.get("store") is not None:
        store_val = mb_triage_fields.validate_path(
            req.get("store"), field="store", allow_empty=False, error_cls=error_cls
        )
        args.append(f"--store={store_val}")
    create_store = req.get("create_store", False)
    if not isinstance(create_store, bool):
        raise error_cls("create_store must be a boolean")
    if create_store and store_val:
        args.append("--create-store")
    if req.get("daily_at") is not None:
        args.append(
            f"--daily-at={mb_triage_fields.validate_daily_at(req.get('daily_at'), error_cls)}"
        )
    for key, flag in (("ledger", "--ledger"), ("evidence_root", "--evidence-root")):
        if req.get(key) is not None:
            val = mb_triage_fields.validate_path(
                req.get(key), field=key, allow_empty=True, error_cls=error_cls
            )
            args.append(f"{flag}={val}")
    return args


def _handle_install_agent(ctx: _Ctx, req: Mapping[str, object]) -> dict[str, object]:
    """Handle `install-agent` for `crashkeep`, `crashsieve`, or `devicepull`."""
    agent, python, script, scripts = ctx.resolve(req)
    inst_t = mb_triage_setup.INSTALL_TIMEOUT_S
    if agent == "crashkeep":
        archive = mb_triage_fields.validate_path(
            req.get("archive"),
            field="archive",
            allow_empty=False,
            error_cls=ctx.error_cls,
        )
        extra = _crashkeep_set_args(
            req, include_archive=False, error_cls=ctx.error_cls, platform=ctx.platform
        )
        ctx.run_mode(
            python, script, "install", [f"--archive={archive}"], timeout=inst_t
        )
        if extra:
            ctx.set_config(python, script, extra)
            ctx.run_mode(python, script, "install", timeout=inst_t)
    elif agent == "crashsieve":
        store = mb_triage_fields.validate_path(
            req.get("store"), field="store", allow_empty=False, error_cls=ctx.error_cls
        )
        set_args = _crashsieve_set_args(req, error_cls=ctx.error_cls)
        ctx.set_config(
            python, script, [*set_args, *_state_extra("crashsieve", ctx.named)]
        )
        ck = scripts["crashkeep"]
        if ck is not None and not _crashkeep_last_json(ctx.host).exists():
            ctx.run_mode(python, ck, "run", timeout=RUN_TIMEOUT_S)
        install_args = [f"--store={store}", *_state_extra("crashsieve", ctx.named)]
        ctx.run_mode(python, script, "install", install_args, timeout=inst_t)
    else:
        if req.get("daily_at") is not None:
            daily_at = mb_triage_fields.validate_daily_at(
                req.get("daily_at"), ctx.error_cls
            )
            ctx.set_config(python, script, [f"--daily-at={daily_at}"])
        ctx.run_mode(python, script, "install", timeout=inst_t)
    return {**ctx.state(), "agent": agent}


def _handle_save_config(ctx: _Ctx, req: Mapping[str, object]) -> dict[str, object]:
    """Handle `save-config`: update config, and reinstall if the agent is installed."""
    agent, python, script, _scripts = ctx.resolve(req)
    if agent == "crashkeep":
        args = _crashkeep_set_args(
            req, include_archive=True, error_cls=ctx.error_cls, platform=ctx.platform
        )
    elif agent == "crashsieve":
        args = _crashsieve_set_args(req, error_cls=ctx.error_cls)
    else:
        daily = mb_triage_fields.validate_daily_at(req.get("daily_at"), ctx.error_cls)
        args = [f"--daily-at={daily}"]
    if not args:
        raise ctx.error_cls(f"save-config for {agent} requires at least one setting")
    ctx.set_config(python, script, [*args, *_state_extra(agent, ctx.named)])
    reinstalled = _is_installed(ctx.host, agent, platform=ctx.platform)
    if reinstalled:
        ctx.run_mode(
            python,
            script,
            "install",
            _state_extra(agent, ctx.named),
            timeout=mb_triage_setup.INSTALL_TIMEOUT_S,
        )
    return {**ctx.state(), "agent": agent, "reinstalled": reinstalled}


def handle(
    action: str,
    host: Host,
    named: mb_layout.NamedFiles | None,
    req: Mapping[str, object],
    *,
    run_tool: ToolRunner,
    error_tail: ErrorTail,
    error_cls: type[Exception],
    platform: str = "darwin",
) -> dict[str, object]:
    """Dispatch one agent setup/config action and return its JSON reply."""
    if action == "setup-state":
        return _setup_state(
            host, named, run_tool=run_tool, platform=platform, error_cls=error_cls
        )
    ctx = _Ctx(host, named, run_tool, error_tail, error_cls, platform=platform)
    if action == "install-agent":
        return _handle_install_agent(ctx, req)
    if action == "save-config":
        return _handle_save_config(ctx, req)
    agent, python, script, _scripts = ctx.resolve(req)
    mode = "install" if action == "reinstall-agent" else "uninstall"
    timeout = _INST_T if mode == "install" else UNINSTALL_TIMEOUT_S
    extra = _state_extra(agent, ctx.named) if mode == "install" else None
    ctx.run_mode(python, script, mode, extra, timeout=timeout)
    return {**ctx.state(), "agent": agent}

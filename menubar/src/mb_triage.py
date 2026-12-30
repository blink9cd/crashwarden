"""Allowlisted JSON triage bridge for Crashwarden's interactive PageAppLive window.

`menubar.py --mode triage-action --request <file>` hands control to `run_triage_action`,
which reads one bounded JSON request file (refusing symlinks and oversized inputs),
validates every field strictly against the allowlist, invokes the sibling crashwarden
tools (`crashsieve`, `crashkeep`, `ips_scrub`) through the injected host runner, and
prints one compact ASCII JSON envelope carrying ``"schema": 1`` to `host.out`.

Supported actions:

* ``load``: reads the ``waiting.json`` that ``settings.json`` names (on a Homebrew install
  without one, `mb_portable`'s) and queries
  ``crashkeep --mode status --format json`` for discovered-folder or config-drift notices.
* ``detail``: runs ``crashsieve --mode sweep --signature <sig> --format json``.
* ``record``: validates verdict fields and runs ``crashsieve --mode record``, then
  returns refreshed ``load`` state.
* ``scrub-excerpt``: validates a regular ``.ips`` file (no symlinks) and runs
  ``ips_scrub --mode scrub`` followed by ``ips_scrub --mode excerpt`` in a temporary
  directory, returning the scrubbed plain-text excerpt.
* ``reinstall-crashkeep``: runs ``crashkeep --mode install`` to approve discovered
  folders or apply config changes, then returns refreshed ``load`` state.
* The Devices panel's actions (`mb_triage_devices.ACTIONS`): each runs one of devicepull's
  device modes, with or without ``settings.json``.

Entry point assumptions: imported by `menubar.py`, with `src/`, `menubar_kit/src`, and
the shared libraries (`atomic_write`, etc.) already on `sys.path`.
"""

from __future__ import annotations

import functools
import json
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Final

import atomic_write
import mb_layout
import mb_portable
import mb_status
import mb_triage_agents
import mb_triage_devices
import mb_triage_fields
import mb_triage_ops
import mb_triage_setup
from mb_triage_fields import TriageError

if TYPE_CHECKING:
    from app_host import Host
    from mk_layout import Layout

#: Envelope schema version required by `PageAppCore.ReplyShaper`.
ENVELOPE_SCHEMA: Final = 1
#: Maximum request file size accepted from the bridge (64 KiB).
MAX_REQUEST_BYTES: Final = 64 * 1024
#: Maximum waiting.json size read (matches `cs_waiting.WAITING_MAX_BYTES`).
MAX_WAITING_BYTES: Final = 64 * 1024
#: Maximum settings.json size read (matches `MenubarSettings.maxBytes`).
MAX_SETTINGS_BYTES: Final = 64 * 1024
#: Per-call subprocess timeout in seconds for sibling crashwarden tools.
TOOL_TIMEOUT_S: Final = 60.0
#: crashkeep's status, which may wait out two launchctl calls of 30 s each before it answers.
STATUS_TIMEOUT_S: Final = 90.0
#: crashsieve's record, which then rebuilds the page: up to 60 s for an alert run's lock and
#: 40 s for the page's health, besides the sweep. Stopping it there would call a verdict
#: already written a failure.
RECORD_TIMEOUT_S: Final = 150.0
#: The bounded calls each action makes one after another, added up, for the actions that make
#: more than one call of `TOOL_TIMEOUT_S`; `mb_bundle` gives the app a limit past each.
ACTION_BUDGETS_S: Final[Mapping[str, float]] = {
    "load": 3 * STATUS_TIMEOUT_S,
    "record": RECORD_TIMEOUT_S + 3 * STATUS_TIMEOUT_S,
    "record-bucket": RECORD_TIMEOUT_S + 3 * STATUS_TIMEOUT_S,
    "scrub-excerpt": 2 * TOOL_TIMEOUT_S,
    "doctor": 2 * TOOL_TIMEOUT_S,
    "reinstall-crashkeep": mb_triage_setup.INSTALL_TIMEOUT_S + 3 * STATUS_TIMEOUT_S,
    **mb_triage_devices.BUDGETS_S,
    **mb_triage_agents.BUDGETS_S,
}

#: Allowlisted bridge action names.
ALLOWED_ACTIONS: Final = (
    "load",
    "detail",
    "record",
    "scrub-excerpt",
    "reinstall-crashkeep",
    "capture",
    "record-bucket",
    "ledger-view",
    "ledger-sync",
    "confirm-sourcewarden",
    "doctor",
    "init-setup",
    *mb_triage_devices.ACTIONS,
    *mb_triage_agents.ACTIONS,
)
#: Allowlisted crashsieve verdict names.
ALLOWED_VERDICTS: Final = (
    "open-lead",
    "candidate",
    "filed",
    "fixed-upstream",
    "ours",
    "not-worth-reporting",
)
_MAX_LABEL_LEN: Final = 200
_MAX_SUMMARY_LEN: Final = 1000


def _emit(host: Host, payload: Mapping[str, object]) -> int:
    """Write one schema-1 JSON envelope to `host.out` and return exit 0."""
    envelope: dict[str, object] = {"schema": ENVELOPE_SCHEMA, **payload}
    print(json.dumps(envelope, ensure_ascii=True), file=host.out)
    return 0


def _read_request(path: Path) -> dict[str, object]:
    """Read and parse the bounded JSON object in `path`, refusing symlinks."""
    try:
        raw = atomic_write.read_bytes_nofollow(path, max_bytes=MAX_REQUEST_BYTES).data
    except (atomic_write.ReadRefused, OSError) as exc:
        raise TriageError(f"could not read request file: {exc}") from None
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        raise TriageError("request file is not valid UTF-8 JSON") from None
    if not isinstance(parsed, dict):
        raise TriageError("request payload must be a JSON object")
    return parsed


def _load_settings(
    host: Host,
    layout: Layout,
    *,
    settings: mb_layout.NamedFiles | None = None,
) -> mb_layout.NamedFiles | None:
    """Return injected settings, `settings.json`'s files, a Homebrew install's, or None."""
    if settings is not None:
        return settings
    settings_path = layout.paths(host.home).settings_file
    try:
        raw = mb_status.read_owned_settings(settings_path)
        return mb_layout.parse_settings(raw)
    except FileNotFoundError:
        return mb_portable.named_files(host)
    except (atomic_write.ReadRefused, OSError, mb_layout.SettingsError) as exc:
        raise TriageError(f"settings file cannot be used: {exc}") from None


def _require_settings(
    host: Host,
    layout: Layout,
    *,
    settings: mb_layout.NamedFiles | None = None,
) -> mb_layout.NamedFiles:
    """Return parsed `settings.json`, or raise `TriageError` when unconfigured."""
    named = _load_settings(host, layout, settings=settings)
    if named is None:
        raise TriageError(
            "Crashwarden is not set up yet. Open Setup to configure Crashwarden."
        )
    return named


def _run_tool(
    host: Host, argv: list[str], *, label: str, timeout: float = TOOL_TIMEOUT_S
) -> subprocess.CompletedProcess[str]:
    """Run one sibling tool through `host.run` with a bounded timeout."""
    try:
        return host.run(argv, cwd=host.script.parent, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise TriageError(f"{label} timed out after {timeout:g}s") from None
    except OSError as exc:
        raise TriageError(f"could not run {label}: {type(exc).__name__}") from None


def _error_tail(done: subprocess.CompletedProcess[str], fallback: str) -> str:
    """Return the last non-empty line of stderr/stdout, or `fallback`."""
    lines = (done.stderr or done.stdout).strip().splitlines()
    return lines[-1] if lines else fallback


def _read_waiting(path: Path) -> tuple[str | None, dict[str, object], list[object]]:
    """Read `waiting.json` safely, returning `(built, groups, waiting)`."""
    try:
        raw = atomic_write.read_bytes_nofollow(path, max_bytes=MAX_WAITING_BYTES).data
        parsed = json.loads(raw.decode("utf-8"))
    except (
        atomic_write.ReadRefused,
        OSError,
        UnicodeDecodeError,
        ValueError,
        RecursionError,
    ):
        return None, {}, []
    if not isinstance(parsed, dict):
        return None, {}, []
    built = parsed.get("built")
    groups = parsed.get("groups")
    waiting = parsed.get("waiting")
    return (
        built if isinstance(built, str) else None,
        groups if isinstance(groups, dict) else {},
        waiting if isinstance(waiting, list) else [],
    )


def _load_state(
    host: Host, named: mb_layout.NamedFiles, *, platform: str = "darwin"
) -> dict[str, object]:
    """Assemble the `load` response payload for a configured installation."""
    built, groups, waiting = _read_waiting(named.waiting_file)
    notices = mb_triage_agents.collect_reinstall_notices(
        host, named, run_tool=_run_tool, platform=platform, error_cls=TriageError
    )
    ck_note = next((n["note"] for n in notices if n["agent"] == "crashkeep"), None)
    return {
        "ok": True,
        "configured": True,
        "platform": platform,
        "built": built,
        "groups": groups,
        "waiting": waiting,
        "page_file": str(named.page_file) if named.page_file.is_file() else None,
        "crashkeep_needs_reinstall": ck_note is not None,
        "crashkeep_note": ck_note,
        "reinstall_notices": notices,
        "buckets": mb_triage_ops.configured_buckets(host),
    }


def _handle_load(
    host: Host,
    layout: Layout,
    *,
    settings: mb_layout.NamedFiles | None = None,
    platform: str = "darwin",
) -> dict[str, object]:
    """Handle the `load` action, returning an unconfigured payload if settings are absent."""
    named = _load_settings(host, layout, settings=settings)
    if named is None:
        return {
            "ok": True,
            "configured": False,
            "platform": platform,
            "built": None,
            "groups": {},
            "waiting": [],
            "page_file": None,
            "crashkeep_needs_reinstall": False,
            "crashkeep_note": None,
            "reinstall_notices": [],
            "buckets": mb_triage_ops.configured_buckets(host),
        }
    return _load_state(host, named, platform=platform)


def _handle_detail(
    host: Host,
    layout: Layout,
    req: Mapping[str, object],
    *,
    settings: mb_layout.NamedFiles | None = None,
) -> dict[str, object]:
    """Handle `detail`: sweep one signature as JSON through crashsieve."""
    named = _require_settings(host, layout, settings=settings)
    sig = mb_triage_fields.validate_signature(req.get("signature"))
    argv = [
        str(named.python),
        str(named.crashsieve),
        "--mode",
        "sweep",
        f"--signature={sig}",
        "--format",
        "json",
        *mb_triage_setup.state_args(named),
    ]
    done = _run_tool(host, argv, label="crashsieve sweep")
    if done.returncode != 0:
        raise TriageError(
            _error_tail(done, f"crashsieve sweep failed (exit {done.returncode})")
        )
    try:
        detail = json.loads(done.stdout)
    except (ValueError, RecursionError):
        raise TriageError("crashsieve sweep did not return valid JSON") from None
    leads = (
        mb_triage_ops.matching_sourcewarden_leads(host, detail)
        if isinstance(detail, dict)
        else []
    )
    return {
        "ok": True,
        "signature": sig,
        "detail": detail,
        "sourcewarden_leads": leads,
    }


def _handle_record(
    host: Host,
    layout: Layout,
    req: Mapping[str, object],
    *,
    settings: mb_layout.NamedFiles | None = None,
    platform: str = "darwin",
) -> dict[str, object]:
    """Handle `record`: validate fields, record verdict, and return refreshed state."""
    named = _require_settings(host, layout, settings=settings)
    sig = mb_triage_fields.validate_signature(req.get("signature"))
    verdict = req.get("verdict")
    if not isinstance(verdict, str) or verdict not in ALLOWED_VERDICTS:
        raise TriageError(f"verdict must be one of: {', '.join(ALLOWED_VERDICTS)}")
    entry = mb_triage_fields.validate_slug(req.get("entry"))
    label = mb_triage_fields.validate_bounded_text(
        req.get("label"), field="label", max_len=_MAX_LABEL_LEN
    )
    summary = mb_triage_fields.validate_bounded_text(
        req.get("summary"),
        field="summary",
        max_len=_MAX_SUMMARY_LEN,
        allow_newlines=True,
    )
    link = mb_triage_fields.validate_link(req.get("link"))
    argv = [
        str(named.python),
        str(named.crashsieve),
        "--mode",
        "record",
        f"--signature={sig}",
        f"--entry={entry}",
        f"--verdict={verdict}",
        f"--label={label}",
        f"--summary={summary}",
        *mb_triage_setup.state_args(named),
    ]
    if link:
        argv.append(f"--link={link}")
    done = _run_tool(host, argv, label="crashsieve record", timeout=RECORD_TIMEOUT_S)
    if done.returncode != 0:
        raise TriageError(
            _error_tail(done, f"crashsieve record failed (exit {done.returncode})")
        )
    return _load_state(host, named, platform=platform)


def _dispatch_action(
    action: str,
    host: Host,
    layout: Layout,
    req: Mapping[str, object],
    *,
    settings: mb_layout.NamedFiles | None = None,
    platform: str = "darwin",
) -> dict[str, object]:
    """Route one validated action name to its handler."""
    load_state = functools.partial(_load_state, platform=platform)
    if action == "load":
        return _handle_load(host, layout, settings=settings, platform=platform)
    if action == "detail":
        return _handle_detail(host, layout, req, settings=settings)
    if action == "record":
        return _handle_record(host, layout, req, settings=settings, platform=platform)
    if action == "scrub-excerpt":
        return mb_triage_setup.handle_scrub_excerpt(
            host,
            _require_settings(host, layout, settings=settings),
            req,
            run_tool=_run_tool,
            error_tail=_error_tail,
            error_cls=TriageError,
        )
    if action == "reinstall-crashkeep":
        return mb_triage_setup.handle_reinstall_crashkeep(
            host,
            _require_settings(host, layout, settings=settings),
            run_tool=_run_tool,
            error_tail=_error_tail,
            load_state=load_state,
            error_cls=TriageError,
        )
    if action == "ledger-view":
        return mb_triage_ops.handle_ledger_view(host)
    if action == "doctor":
        return mb_triage_setup.handle_doctor(
            host,
            _load_settings(host, layout, settings=settings),
            run_tool=_run_tool,
            error_tail=_error_tail,
            platform=platform,
        )
    if action == "init-setup":
        return mb_triage_setup.handle_init_setup(
            host,
            _load_settings(host, layout, settings=settings),
            req,
            run_tool=_run_tool,
            error_tail=_error_tail,
            error_cls=TriageError,
        )
    if action in mb_triage_devices.ACTIONS:
        return mb_triage_devices.handle(
            action,
            host,
            _load_settings(host, layout, settings=settings),
            req,
            run_tool=_run_tool,
            error_tail=_error_tail,
            error_cls=TriageError,
            platform=platform,
        )
    if action in mb_triage_agents.ACTIONS:
        return mb_triage_agents.handle(
            action,
            host,
            _load_settings(host, layout, settings=settings),
            req,
            run_tool=_run_tool,
            error_tail=_error_tail,
            error_cls=TriageError,
            platform=platform,
        )
    named = _require_settings(host, layout, settings=settings)
    if action == "capture":
        return mb_triage_ops.handle_capture(
            host,
            named,
            req,
            validate_sig=mb_triage_fields.validate_signature,
            validate_slug=mb_triage_fields.validate_slug,
            run_tool=_run_tool,
            error_tail=_error_tail,
            error_cls=TriageError,
        )
    if action == "record-bucket":
        return mb_triage_ops.handle_record_bucket(
            host,
            named,
            req,
            allowed_verdicts=ALLOWED_VERDICTS,
            validate_slug=mb_triage_fields.validate_slug,
            validate_text=mb_triage_fields.validate_bounded_text,
            validate_link=mb_triage_fields.validate_link,
            run_tool=functools.partial(_run_tool, timeout=RECORD_TIMEOUT_S),
            error_tail=_error_tail,
            load_state=load_state,
            error_cls=TriageError,
        )
    if action == "ledger-sync":
        return mb_triage_ops.handle_ledger_sync(
            host,
            named,
            run_tool=_run_tool,
            error_tail=_error_tail,
            error_cls=TriageError,
        )
    return mb_triage_ops.handle_confirm_sourcewarden(
        host,
        named,
        req,
        validate_sig=mb_triage_fields.validate_signature,
        run_tool=_run_tool,
        error_tail=_error_tail,
        error_cls=TriageError,
    )


def run_triage_action(
    host: Host,
    layout: Layout,
    request_path: Path,
    *,
    settings: mb_layout.NamedFiles | None = None,
    platform: str = "darwin",
) -> int:
    """Execute one allowlisted triage bridge request and print its JSON envelope."""
    try:
        req = _read_request(request_path)
        action = req.get("action")
        if not isinstance(action, str) or action not in ALLOWED_ACTIONS:
            raise TriageError(f"unsupported action: {action!r}")
        payload = _dispatch_action(
            action, host, layout, req, settings=settings, platform=platform
        )
    except TriageError as error:
        return _emit(host, {"ok": False, "error": str(error)})
    return _emit(host, payload)

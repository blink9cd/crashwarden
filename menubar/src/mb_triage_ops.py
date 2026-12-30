"""Interactive triage action handlers: capture, bulk-record bucket, ledger, Sourcewarden.

Split out of `mb_triage.py` to keep each module focused and well under the file-length cap.
Every external subprocess uses `--flag=<value>` argv elements (never shell expansion) and
strict allowlist validation.
"""

from __future__ import annotations

import json
import os
import re
import tomllib
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Final

import atomic_write
import mb_layout
import mb_triage_setup

if TYPE_CHECKING:
    import subprocess
    from app_host import Host

#: Maximum crashsieve.toml / buckets.toml size read (64 KiB).
MAX_CONFIG_BYTES: Final = 64 * 1024
#: Maximum ledger markdown file size read for in-app viewing (256 KiB).
MAX_LEDGER_BYTES: Final = 256 * 1024
#: Maximum sourcewarden leads.json size read (16 MiB).
MAX_LEADS_BYTES: Final = 16 * 1024 * 1024
#: Number of top crash frames compared against sourcewarden leads.
TOP_FRAMES: Final = 5

#: Maximum length of a function symbol in `leads.json` (matches `cs_leads`).
MAX_FUNCTION_CHARS: Final = 1024

_BUCKET_RE: Final = re.compile(r"^[a-z][a-z-]{0,63}\Z")
_LEAD_ID_RE: Final = re.compile(r"^[0-9a-f]{16}\Z")
_ABI_TAG_RE: Final = re.compile(r"\[abi:[^\]]*\]")
_OPERATOR_END_RE: Final = re.compile(r"(?<![A-Za-z0-9_])operator$")
_WORD_QUALIFIERS: Final = ("const", "volatile", "noexcept")
_QUALIFIERS: Final = (*_WORD_QUALIFIERS, "&&", "&")
_NUL: Final = "\x00"
_MAX_PATH_LEN: Final = 4096

ToolRunner = Callable[..., "subprocess.CompletedProcess[str]"]
ErrorTail = Callable[["subprocess.CompletedProcess[str]", str], str]
StateLoader = Callable[["Host", mb_layout.NamedFiles], dict[str, object]]
Validator = Callable[[object], str]


def _crashsieve_config_path(host: Host) -> Path:
    """Default `crashsieve.toml` path under `XDG_CONFIG_HOME` (when absolute) or `host.home`."""
    xdg = os.environ.get("XDG_CONFIG_HOME", "")
    base = Path(xdg) if xdg and Path(xdg).is_absolute() else host.home / ".config"
    return base / "crashwarden" / "crashsieve.toml"


def _resolve_config_path(text: str, *, home: Path, base: Path) -> Path:
    """Resolve `~/...` against `home`, absolute as-is, or relative against `base`."""
    if text.startswith("~/"):
        return home / text[2:]
    path = Path(text)
    return path if path.is_absolute() else base / path


def _read_crashsieve_config(host: Host) -> tuple[Path, dict[str, object]]:
    """Read `crashsieve.toml` safely without following symlinks; empty dict on absence."""
    cfg_path = _crashsieve_config_path(host)
    try:
        raw = atomic_write.read_bytes_nofollow(
            cfg_path, max_bytes=MAX_CONFIG_BYTES
        ).data
        data = tomllib.loads(raw.decode("utf-8"))
    except (
        atomic_write.ReadRefused,
        OSError,
        UnicodeDecodeError,
        tomllib.TOMLDecodeError,
        RecursionError,
    ):
        return cfg_path, {}
    return cfg_path, data


def _config_path_field(
    data: Mapping[str, object], key: str, *, home: Path, base: Path
) -> Path | None:
    """Resolve one optional path key from `crashsieve.toml`, or None if absent/invalid."""
    value = data.get(key)
    if not isinstance(value, str) or not value or _NUL in value:
        return None
    return _resolve_config_path(value, home=home, base=base)


def configured_buckets(host: Host) -> list[str]:
    """Return configured bucket names from `buckets.toml` (plus `wild`), never raising."""
    cfg_path, data = _read_crashsieve_config(host)
    buckets_path = _config_path_field(
        data, "buckets", home=host.home, base=cfg_path.parent
    )
    names: list[str] = []
    if buckets_path is not None:
        try:
            raw = atomic_write.read_bytes_nofollow(
                buckets_path, max_bytes=MAX_CONFIG_BYTES
            ).data
            parsed = tomllib.loads(raw.decode("utf-8"))
        except (
            atomic_write.ReadRefused,
            OSError,
            UnicodeDecodeError,
            tomllib.TOMLDecodeError,
            RecursionError,
        ):
            parsed = {}
        rules = parsed.get("rule")
        if isinstance(rules, list):
            for rule in rules:
                if isinstance(rule, dict):
                    name = rule.get("bucket")
                    if isinstance(name, str) and name and name not in names:
                        names.append(name)
    if "wild" not in names:
        names.append("wild")
    return names


def _ends_in_operator(text: str) -> bool:
    """Whether `text` ends in the keyword `operator`."""
    return _OPERATOR_END_RE.search(text.rstrip()) is not None


def _is_qualifier(word: str, head: str) -> bool:
    """Whether `word`, following `head`, is a trailing C++ qualifier (matches `cs_leads`)."""
    if _ends_in_operator(head):
        return False
    if word[0].isalpha():
        return head == "" or head[-1] in " )&"
    return head.rstrip().endswith((")", *_WORD_QUALIFIERS))


def _drop_qualifiers(text: str) -> str:
    """Strip trailing member-function qualifiers while preserving identifiers and operators."""
    while True:
        stripped = text.rstrip()
        for word in _QUALIFIERS:
            head = stripped[: -len(word)]
            if stripped.endswith(word) and _is_qualifier(word, head):
                text = head
                break
        else:
            return stripped


def _drop_parameters(text: str) -> str:
    """Strip a trailing balanced parameter list while preserving `operator()`."""
    if not text.endswith(")"):
        return text
    depth = 0
    for idx in range(len(text) - 1, -1, -1):
        ch = text[idx]
        depth += 1 if ch == ")" else (-1 if ch == "(" else 0)
        if depth == 0:
            head = text[:idx].rstrip()
            return text if _ends_in_operator(head) else head
    return text


def _normalize_fn(name: str) -> str:
    """Normalize a C/C++ symbol name matching `cs_leads.normalize_function`."""
    text = _ABI_TAG_RE.sub("", name).strip()
    return _drop_parameters(_drop_qualifiers(text))


def _open_leads(leads_path: Path) -> list[tuple[str, str]]:
    """Read open leads from `leads.json`, returning `[(id, normalized_fn), ...]`."""
    try:
        raw = atomic_write.read_bytes_nofollow(
            leads_path, max_bytes=MAX_LEADS_BYTES
        ).data
        doc = json.loads(raw.decode("utf-8"))
    except (
        atomic_write.ReadRefused,
        OSError,
        UnicodeDecodeError,
        ValueError,
        RecursionError,
    ):
        return []
    if (
        not isinstance(doc, dict)
        or type(doc.get("format")) is not int
        or doc.get("format") != 2
        or doc.get("kind") != "sourcewarden.leads"
        or not isinstance(doc.get("leads"), list)
    ):
        return []
    open_leads: list[tuple[str, str]] = []
    for item in doc["leads"]:
        if not isinstance(item, dict):
            continue
        lead_id, fn = item.get("id"), item.get("function")
        if "state" in item and item["state"] not in ("waiting", "believed"):
            continue
        if (
            isinstance(lead_id, str)
            and _LEAD_ID_RE.match(lead_id)
            and isinstance(fn, str)
            and len(fn) <= MAX_FUNCTION_CHARS
            and fn.isprintable()
        ):
            norm = _normalize_fn(fn)
            if norm:
                open_leads.append((lead_id, norm))
    return open_leads


def matching_sourcewarden_leads(
    host: Host, detail: Mapping[str, object]
) -> list[dict[str, str]]:
    """Match a sweep detail's top symbols against configured `leads.json`, if present."""
    cfg_path, data = _read_crashsieve_config(host)
    leads_path = _config_path_field(data, "leads", home=host.home, base=cfg_path.parent)
    rows = detail.get("rows")
    if leads_path is None or not isinstance(rows, list):
        return []
    open_leads = _open_leads(leads_path)
    if not open_leads:
        return []
    top_symbols: list[str] = []
    for depth in range(TOP_FRAMES):
        for row in rows:
            symbols = row.get("symbols") if isinstance(row, dict) else None
            if isinstance(symbols, list) and depth < len(symbols):
                sym = symbols[depth]
                norm = _normalize_fn(sym) if isinstance(sym, str) else ""
                if norm and norm not in top_symbols:
                    top_symbols.append(norm)
    matches: list[dict[str, str]] = []
    seen_ids: set[str] = set()
    for sym in top_symbols:
        for lead_id, fn in open_leads:
            if fn == sym and lead_id not in seen_ids:
                seen_ids.add(lead_id)
                matches.append({"id": lead_id, "function": fn})
    return matches


def handle_capture(
    host: Host,
    named: mb_layout.NamedFiles,
    req: Mapping[str, object],
    *,
    validate_sig: Validator,
    validate_slug: Validator,
    run_tool: ToolRunner,
    error_tail: ErrorTail,
    error_cls: type[Exception],
) -> dict[str, object]:
    """Handle `capture`: freeze one signature's reports via `crashsieve --mode capture`."""
    sig = validate_sig(req.get("signature"))
    entry_raw = req.get("entry")
    to_raw = req.get("to")
    argv = [
        str(named.python),
        str(named.crashsieve),
        "--mode",
        "capture",
        f"--signature={sig}",
        *mb_triage_setup.state_args(named),
    ]
    if to_raw is not None and to_raw != "":
        if (
            not isinstance(to_raw, str)
            or len(to_raw) > _MAX_PATH_LEN
            or any(ord(ch) < 0x20 or ch == "\x7f" for ch in to_raw)
            or not Path(to_raw).is_absolute()
        ):
            raise error_cls("to must be a valid absolute folder path")
        argv.append(f"--to={to_raw}")
    elif entry_raw is not None and entry_raw != "":
        argv.append(f"--entry={validate_slug(entry_raw)}")
    else:
        raise error_cls("capture requires either an entry slug or a destination folder")
    done = run_tool(host, argv, label="crashsieve capture")
    if done.returncode not in (0, 1):
        raise error_cls(
            error_tail(done, f"crashsieve capture failed (exit {done.returncode})")
        )
    return {
        "ok": True,
        "signature": sig,
        "conflicts": done.returncode == 1,
        "output": done.stdout.strip(),
        "stderr": done.stderr.strip(),
    }


def handle_record_bucket(
    host: Host,
    named: mb_layout.NamedFiles,
    req: Mapping[str, object],
    *,
    allowed_verdicts: tuple[str, ...],
    validate_slug: Validator,
    validate_text: Callable[..., str],
    validate_link: Validator,
    run_tool: ToolRunner,
    error_tail: ErrorTail,
    load_state: StateLoader,
    error_cls: type[Exception],
) -> dict[str, object]:
    """Handle `record-bucket`: bulk-record every unrecorded signature in a bucket."""
    bucket = req.get("bucket")
    if not isinstance(bucket, str) or _BUCKET_RE.match(bucket) is None:
        raise error_cls("bucket must be 1-64 lowercase letters or hyphens")
    verdict = req.get("verdict")
    if not isinstance(verdict, str) or verdict not in allowed_verdicts:
        raise error_cls(f"verdict must be one of: {', '.join(allowed_verdicts)}")
    entry = validate_slug(req.get("entry"))
    label = validate_text(req.get("label"), field="label", max_len=200)
    summary = validate_text(
        req.get("summary"), field="summary", max_len=1000, allow_newlines=True
    )
    link = validate_link(req.get("link"))
    argv = [
        str(named.python),
        str(named.crashsieve),
        "--mode",
        "record",
        f"--bucket={bucket}",
        f"--entry={entry}",
        f"--verdict={verdict}",
        f"--label={label}",
        f"--summary={summary}",
        *mb_triage_setup.state_args(named),
    ]
    if link:
        argv.append(f"--link={link}")
    done = run_tool(host, argv, label="crashsieve record --bucket")
    if done.returncode != 0:
        raise error_cls(
            error_tail(
                done, f"crashsieve record --bucket failed (exit {done.returncode})"
            )
        )
    state = load_state(host, named)
    state["message"] = done.stdout.strip()
    return state


def handle_ledger_view(host: Host) -> dict[str, object]:
    """Handle `ledger-view`: read configured triage ledger markdown safely."""
    cfg_path, data = _read_crashsieve_config(host)
    ledger_path = _config_path_field(
        data, "ledger", home=host.home, base=cfg_path.parent
    )
    store_path = _config_path_field(data, "store", home=host.home, base=cfg_path.parent)
    if ledger_path is None:
        return {
            "ok": True,
            "configured": False,
            "ledger_path": None,
            "store_path": str(store_path) if store_path else None,
            "exists": False,
            "content": "",
        }
    error: str | None = None
    try:
        raw = atomic_write.read_bytes_nofollow(
            ledger_path, max_bytes=MAX_LEDGER_BYTES
        ).data
        content = raw.decode("utf-8")
        exists = True
    except FileNotFoundError:
        content = ""
        exists = False
    except (atomic_write.ReadRefused, OSError, UnicodeDecodeError) as exc:
        content = ""
        exists = False
        error = f"could not read ledger: {exc}"
    return {
        "ok": error is None,
        "configured": True,
        "ledger_path": str(ledger_path),
        "store_path": str(store_path) if store_path else None,
        "exists": exists,
        "content": content,
        **({"error": error} if error is not None else {}),
    }


def handle_ledger_sync(
    host: Host,
    named: mb_layout.NamedFiles,
    *,
    run_tool: ToolRunner,
    error_tail: ErrorTail,
    error_cls: type[Exception],
) -> dict[str, object]:
    """Handle `ledger-sync`: regenerate the ledger via `crashsieve --mode ledger`."""
    done = run_tool(
        host,
        [
            str(named.python),
            str(named.crashsieve),
            "--mode",
            "ledger",
            *mb_triage_setup.state_args(named),
        ],
        label="crashsieve ledger",
    )
    if done.returncode != 0:
        raise error_cls(
            error_tail(done, f"crashsieve ledger failed (exit {done.returncode})")
        )
    view = handle_ledger_view(host)
    view["message"] = done.stdout.strip()
    return view


def handle_confirm_sourcewarden(
    host: Host,
    named: mb_layout.NamedFiles,
    req: Mapping[str, object],
    *,
    validate_sig: Validator,
    run_tool: ToolRunner,
    error_tail: ErrorTail,
    error_cls: type[Exception],
) -> dict[str, object]:
    """Handle `confirm-sourcewarden`: confirm a lead with a crash signature ID."""
    lead = req.get("lead")
    if not isinstance(lead, str) or _LEAD_ID_RE.match(lead) is None:
        raise error_cls("lead must be 16 lowercase hexadecimal characters")
    sig = validate_sig(req.get("signature"))
    sw_script = host.script.parent.parent.parent / "sourcewarden" / "sourcewarden.py"
    if sw_script.is_symlink() or not sw_script.is_file():
        raise error_cls("sourcewarden.py was not found beside crashwarden")
    done = run_tool(
        host,
        [
            str(named.python),
            str(sw_script),
            "--mode",
            "confirm",
            f"--lead={lead}",
            f"--crash-id={sig}",
        ],
        label="sourcewarden confirm",
    )
    if done.returncode != 0:
        raise error_cls(
            error_tail(done, f"sourcewarden confirm failed (exit {done.returncode})")
        )
    return {
        "ok": True,
        "lead": lead,
        "signature": sig,
        "output": done.stdout.strip(),
    }

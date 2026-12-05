"""crashsieve's alert text, and the macOS notification that carries it.

A notification holds process names, exception types and signature or burst IDs, the same
fields the committed store holds, and, for a new signature that may match a sourcewarden
lead, that lead's function name; never a file path, which names the home folder.
Report fields are untrusted, so each is spelled safe before use, and only the findings part
of a message is bounded, so the command to look always fits.

The notification goes through `osascript`, the title and message handed to AppleScript as
argv items after `--`, never pasted into the script text, so a quote, a backslash or a
leading dash in a process name cannot change what runs. The process runner is a seam:
tests pass a fake, so a test run never shows a notification, and `real_run` is the one real seam.

The shared `stdio_utf8` and `bounded_run` libraries must already be importable: the caller
installs them through `cs_libs.install` first.
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import stdio_utf8
from bounded_run import run_bounded

TITLE = "crashsieve"
#: The three kinds of finding.
NEW = "new"
BURST = "burst"
LEAD = "lead"
#: How many findings a folded notification names before it counts the rest.
FOLD_SHOWN = 3
#: The most characters a message holds; Notification Center cuts a banner short anyway.
MESSAGE_LIMIT = 240
ELLIPSIS = "\N{HORIZONTAL ELLIPSIS}"
#: The most characters of a sourcewarden lead's function name a finding's text shows.
SOURCEWARDEN_LEAD_SHOWN = 60
#: Said first when the record was missing or refused, so a burst of old findings is explained.
FRESH_NOTE = "New alert record: everything new is listed once."
OSASCRIPT = "/usr/bin/osascript"
OSASCRIPT_TIMEOUT_S = 30.0
END_OF_OPTIONS = "--"
_SCRIPT = (
    "on run argv",
    # prose: ignore[item-tag] AppleScript's own list syntax, not a cross-reference
    "display notification (item 2 of argv) with title (item 1 of argv)",
    "end run",
)
_SWEEP = "crashsieve.py --mode sweep"

#: Runs one argv under a timeout in seconds and returns its exit code.
RunCmd = Callable[[Sequence[str], float], int]


@dataclass(frozen=True)
class Finding:
    """One thing an alert announces.

    `key` is the signature ID (`NEW`, `LEAD`) or the burst ID (`BURST`); `count` is the
    reports of a new signature or a lead, or the signatures of a burst. `bucket` names a
    new signature's headline bucket other than `wild`, so its text says which (`fuzz`);
    it is empty otherwise, and with no bucket rules always. `sourcewarden_lead` is the
    function of a sourcewarden lead a new signature may match (`cs_leads`), empty when
    none does or no leads file is configured.
    """

    kind: str
    key: str
    process: str
    exception: str
    count: int
    bucket: str = ""
    sourcewarden_lead: str = ""


def safe_text(text: str) -> str:
    """`text` with lone surrogates and terminal control characters spelled out.

    A field holding a line break or an escape sequence would otherwise forge a line, and a
    lone surrogate would make a strict UTF-8 stream raise; a NUL is spelled out too, so no
    argv item can carry one.
    """
    return stdio_utf8.spell_unsafe(stdio_utf8.printable(text))


def _sourcewarden_phrase(finding: Finding) -> str:
    """`, may match sourcewarden lead <function>`, shortened; empty with no such lead."""
    if not finding.sourcewarden_lead:
        return ""
    function = bounded(safe_text(finding.sourcewarden_lead), SOURCEWARDEN_LEAD_SHOWN)
    return f", may match sourcewarden lead {function}"


def finding_text(finding: Finding) -> str:
    """One finding as a short phrase: what it is, the process, the exception and the ID.

    A new signature that may match a sourcewarden lead ends with that lead's function.
    """
    process, exception = safe_text(finding.process), safe_text(finding.exception)
    if finding.kind == BURST:
        return (
            f"possible memory corruption in {process}, {finding.count} signatures "
            f"(burst {finding.key})"
        )
    if finding.kind == LEAD:
        return (
            f"open lead seen again: {process} {exception} ({finding.key}), "
            f"{finding.count} reports"
        )
    if finding.bucket:
        bucket = safe_text(finding.bucket)
        return (
            f"new {bucket} crash: {process} {exception} ({finding.key})"
            + _sourcewarden_phrase(finding)
        )
    return f"new: {process} {exception} ({finding.key})" + _sourcewarden_phrase(finding)


def look_command(findings: Sequence[Finding]) -> str:
    """The sweep to run: one finding's own detail view, else the whole sweep."""
    if len(findings) != 1:
        return _SWEEP
    option = "--burst" if findings[0].kind == BURST else "--signature"
    return f"{_SWEEP} {option} {findings[0].key}"


def bounded(text: str, limit: int) -> str:
    """`text`, cut to at most `limit` characters ending in an ellipsis when longer."""
    if len(text) <= limit:
        return text
    return text[: limit - len(ELLIPSIS)] + ELLIPSIS


def alert_message(findings: Sequence[Finding], *, fresh: bool) -> str:
    """The one notification for a run: the first few findings, a count, and where to look.

    `findings` is not empty. The fixed parts (the fresh-record note and the command) are
    never cut; the findings part is bounded to what is left of `MESSAGE_LIMIT`.
    """
    shown = [finding_text(finding) for finding in findings[:FOLD_SHOWN]]
    rest = len(findings) - len(shown)
    summary = "; ".join(shown) + (f"; and {rest} more" if rest else "")
    head = f"{FRESH_NOTE} " if fresh else ""
    tail = f". Look: {look_command(findings)}"
    return head + bounded(summary, MESSAGE_LIMIT - len(head) - len(tail)) + tail


def failure_message(reason: str) -> str:
    """The notification that alerting is not working; `reason` is a fixed phrase, no path."""
    return f"Alerts are not working: {reason}. Run crashsieve.py --mode status."


def notify(title: str, message: str, *, run: RunCmd) -> bool:
    """Post `message` under `title`; True only when osascript accepted it."""
    argv = [OSASCRIPT]
    for line in _SCRIPT:
        argv += ["-e", line]
    argv += [END_OF_OPTIONS, title, message]
    try:
        return run(argv, OSASCRIPT_TIMEOUT_S) == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def real_run(
    argv: Sequence[str], timeout: float
) -> int:  # pragma: no cover - the real process seam, replaced in every test
    """Run `argv` with a real tree-killing timeout and return its exit code."""
    return run_bounded(argv, timeout=timeout).returncode

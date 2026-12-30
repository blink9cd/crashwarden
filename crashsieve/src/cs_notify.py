"""crashsieve's alert text, and the desktop notification that carries it.

A notification holds process names, exception types and signature or burst IDs, the same
fields the committed store holds, and, for a new signature that may match a sourcewarden
lead, that lead's function name; never a file path, which names the home folder. A dump can
give a whole path as its process name, so only the last component is shown (`shown_process`).
Report fields are untrusted, so each is spelled safe, cut to a cap, and quoted when it is
not plainly a name (`shown_name`): the session line goes to an assistant, and a dump must not
speak there in the tool's own voice. Only the findings part of a message is bounded, so the
count of the rest and the command to look always fit, and no long name crowds another
finding out.

On macOS, notifications are delivered only through `Crashwarden.app` when the state folder's
`app-notifications.json` says `{"allowed": true}`: it writes `alert-notice.json` (`0600`)
atomically in the state folder and runs `/usr/bin/open -g crashwarden://alert` so the app
posts a native `UNUserNotificationCenter` banner whose click opens the triage window. When the
permission file is absent, false, or invalid, or when `open` fails, macOS stays silent and
never falls back to `osascript`. On Windows, which has no such app, it uses
`desktop_notify.notify`, which shows a Windows toast without splicing text into script code.
The process runner is a seam: tests pass a fake, so a test run never shows a notification,
and `real_run` is the one real seam.

The shared `atomic_write`, `stdio_utf8`, `bounded_run`, and `desktop_notify` libraries must
already be importable: the caller installs them through `cs_libs.install` first.
"""

from __future__ import annotations

import os
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import cs_minidump
import cs_windows
import desktop_notify
import stdio_utf8
import tray_kit
from bounded_run import run_bounded
from cs_party import THIRD_PARTY
from cs_access import EXEC, READ, WRITE
from cs_row import HANG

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
#: The most characters of a report's own text shown as one name.
NAME_LIMIT = 64
#: The shorter caps tried, in order, when a message's findings do not fit.
_TIGHTER_LIMITS = (32, 16)
#: An exception is never cut shorter: every Windows one crashsieve names fits in this.
_EXCEPTION_FLOOR = 24
#: A name shown as it is: only these characters,
_PLAIN = re.compile(r"[A-Za-z0-9 ._\-+()]*\Z")
#: and nothing that reads as crashsieve's own ID or count,
_BORROWED = re.compile(r"[0-9a-f]{12}|\band [0-9]+ more\b", re.IGNORECASE)
#: and no more than two words. More can be a sentence, which an assistant reading the line
#: could take as an order, whatever is written between them.
_PLAIN_WORDS = 2
#: A capital starts a word too (`RunThisNow`), and a run of them is one (`EXCBad`).
_WORD = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+")
#: Not counted among them: a program's ending, and what browsers add for their helpers.
_USUAL_END = re.compile(
    r"(\.exe|\.dll| Helper( \((Alerts|GPU|Plugin|Renderer)\))?)\Z", re.IGNORECASE
)
#: The only exceptions shown as they are, with a code: the systems' own, crashsieve's own for
#: a hang, none at all, and the kinds a sanitizer's or libFuzzer's summary most often names.
_KNOWN_EXCEPTIONS = frozenset(
    {
        *cs_minidump.MACH_NAMES.values(),
        *cs_windows.EXCEPTION_NAMES.values(),
        HANG,
        "",
        "ABRT",
        "BUS",
        "FPE",
        "ILL",
        "SEGV",
        "TRAP",
        "alloc-dealloc-mismatch",
        "bad-free",
        "container-overflow",
        "deadly",
        "double-free",
        "dynamic-stack-buffer-overflow",
        "global-buffer-overflow",
        "heap-buffer-overflow",
        "heap-use-after-free",
        "initialization-order-fiasco",
        "intra-object-overflow",
        "new-delete-type-mismatch",
        "out-of-memory",
        "stack-buffer-overflow",
        "stack-buffer-underflow",
        "stack-overflow",
        "stack-use-after-return",
        "stack-use-after-scope",
        "timeout",
        "undefined-behavior",
        "use-after-poison",
        "use-of-uninitialized-value",
    }
)
#: An exception with no name of its own: a dump's code is 32 bits. More digits could read as
#: a signature ID.
_CODE = re.compile(r"0x[0-9a-fA-F]{1,8}\Z")
#: Quote marks, alone or in a run, which could seem to close a name's own.
_QUOTES = re.compile("[\"'`]+")
#: Everything a quoted name spells out: a lookalike quote, an invisible character, any other.
_NOT_ASCII = re.compile(r"[^\x00-\x7f]")
_FINDING_JOIN = "; "
#: The most characters of a sourcewarden lead's function name a finding's text shows.
SOURCEWARDEN_LEAD_SHOWN = 60
#: Said first when the record was missing or refused, so a burst of old findings is explained.
FRESH_NOTE = "New alert record: everything new is listed once."
#: Said first when the record is full (`cs_alert_full`), with what to do about it.
FULL_NOTE = "Alert record full: judge signatures or delete old dumps."
#: Crashwarden.app notification hand-off files, mode, and limits in the state folder.
NOTIFICATIONS_FILE: Final = "app-notifications.json"
ALERT_NOTICE_FILE: Final = "alert-notice.json"
NOTICE_FILE_MODE: Final = 0o600
MAX_NOTIFICATIONS_BYTES: Final = 1024
#: macOS URL hand-off via `/usr/bin/open -g crashwarden://alert`.
OPEN: Final = "/usr/bin/open"
OPEN_BACKGROUND: Final = "-g"
ALERT_SCHEME: Final = "crashwarden"
ALERT_URL: Final = f"{ALERT_SCHEME}://alert"
OPEN_TIMEOUT_S: Final = 10.0
#: Windows Start-menu shortcut lookup for the tray AppUserModelID.
APP_DATA: Final = "APPDATA"
TRAY_DISPLAY_NAME: Final = "Crashwarden"
TRAY_APP_ID: Final = "local.crashwarden.tray"
_SWEEP = "crashsieve.py --mode sweep"
_CLI_HINT_RE: Final = re.compile(
    r"\. (?:Look: crashsieve\.py [^\n]+|Run crashsieve\.py --mode status\.?)\Z"
)

#: Runs one argv under a timeout in seconds, optionally in `env`, returning its exit code.
RunCmd = Callable[[Sequence[str], float, Mapping[str, str] | None], int]


@dataclass(frozen=True)
class Finding:
    """One thing an alert announces.

    `key` is the signature ID (`NEW`, `LEAD`) or the burst ID (`BURST`); `count` is the
    reports of a new signature or a lead, or the signatures of a burst. `bucket` names a
    new signature's headline bucket other than `wild`, so its text says which (`fuzz`);
    it is empty otherwise, and with no bucket rules always. `sourcewarden_lead` is the
    function of a sourcewarden lead a new signature may match (`cs_leads`), empty when
    none does or no leads file is configured. `size` and `access` are a signature's
    (`cs_size.signature_triage`), which rank it among a run's findings; both are empty
    for a burst.
    """

    kind: str
    key: str
    process: str
    exception: str
    count: int
    bucket: str = ""
    sourcewarden_lead: str = ""
    #: A signature's size, access, and party (`cs_size.signature_triage`), which rank it;
    #: empty for a burst. A known access is named in the phrase.
    size: str = ""
    access: str = ""
    party: str = THIRD_PARTY


def safe_text(text: str) -> str:
    """`text` with lone surrogates and terminal control characters spelled out.

    A field holding a line break or an escape sequence would otherwise forge a line, and a
    lone surrogate would make a strict UTF-8 stream raise; a NUL is spelled out too, so no
    argv item can carry one.
    """
    return stdio_utf8.spell_unsafe(stdio_utf8.printable(text))


def _is_plain(name: str) -> bool:
    """Whether `name` can be shown unquoted, as nothing but a program's or library's name."""
    if not _PLAIN.match(name) or _BORROWED.search(name):
        return False
    words = _WORD.findall(_USUAL_END.sub("", name))
    return len(words) <= _PLAIN_WORDS


def shown_name(text: str, limit: int = NAME_LIMIT) -> str:
    """A report's `text` for an announcement: itself when plainly a short name, else quoted.

    `_quoted` says how. A plain name is ASCII letters, digits and a few marks, none a quote.
    """
    if len(text) <= limit and _is_plain(text):
        return text
    return _quoted(text, limit)


def _quoted(text: str, limit: int) -> str:
    """`text` in double quotes, cut to `limit` characters, ending in an ellipsis when cut.

    Quote marks inside become one single quote, and anything but ASCII is spelled out rather
    than checked against a list of lookalikes, so the text cannot close its own quotes. A
    backslash is doubled, so it cannot seem to escape the closing quote or spell a character.
    """
    # Quotes are shortened before the cut, or a run of them would hide that text was dropped.
    # Spelling a character out only lengthens it, so nothing past this cut can be shown.
    text = _QUOTES.sub("'", text)[: limit + 1].replace("\\", "\\\\")
    shown = _NOT_ASCII.sub(lambda found: ascii(found[0])[1:-1], safe_text(text))
    return '"' + bounded(shown, limit) + '"'


def _shown_exception(exception: str, limit: int) -> str:
    """One of `_KNOWN_EXCEPTIONS`, or a code, as itself; any other `exception` quoted.

    A minidump's is looked up from its code. A macOS or sanitizer report states its own, so any
    other could be text of its writer's choosing. Even one word is quoted: beside an unquoted
    process name it could finish a sentence.
    """
    known = exception in _KNOWN_EXCEPTIONS or _CODE.match(exception)
    if known and len(exception) <= limit:
        return exception
    return _quoted(exception, limit)


def shown_process(process: str, limit: int = NAME_LIMIT) -> str:
    """`process` for an announcement: its last component on either separator, as a name.

    A dump that does not say it is a Windows one keeps a Windows path whole, since a
    backslash is an ordinary character in a macOS name. The row and its signature keep it.
    """
    if "/" in process or "\\" in process:
        process = cs_windows.basename(process)
    return shown_name(process, limit)


def _sourcewarden_phrase(finding: Finding) -> str:
    """`, may match sourcewarden lead "<function>"`, quoted and ASCII-escaped; empty if unset."""
    if not finding.sourcewarden_lead:
        return ""
    function = _quoted(finding.sourcewarden_lead, SOURCEWARDEN_LEAD_SHOWN)
    return f", may match sourcewarden lead {function}"


def _access_word(finding: Finding) -> str:
    """` <access>` for a known access class, else empty: unknown would only add noise.

    An allow-list, so a string outside the classes never reaches the phrase.
    """
    return f" {finding.access}" if finding.access in (EXEC, WRITE, READ) else ""


def _opening(finding: Finding, limit: int) -> str:
    """A finding's phrase up to and including its process: what it is, and where."""
    process = shown_process(finding.process, limit)
    if finding.kind == BURST:
        return f"possible memory corruption in {process}"
    if finding.kind == LEAD:
        return f"open lead seen again: {process}"
    if finding.bucket:
        return f"new {safe_text(finding.bucket)} crash: {process}"
    return f"new: {process}"


def finding_text(finding: Finding, limit: int = NAME_LIMIT) -> str:
    """One finding as a short phrase: what it is, the process, the exception and the ID.

    `limit` caps the process name, and the exception down to `_EXCEPTION_FLOOR`. A known
    access follows the exception. A new signature that may match a sourcewarden lead ends
    with that lead's function.
    """
    opening = _opening(finding, limit)
    if finding.kind == BURST:
        return f"{opening}, {finding.count} signatures (burst {finding.key})"
    # The access is one of four constants, never report text, so it needs no cap.
    exception = _shown_exception(finding.exception, max(limit, _EXCEPTION_FLOOR))
    text = f"{opening} {exception}{_access_word(finding)} ({finding.key})"
    if finding.kind == LEAD:
        return f"{text}, {finding.count} reports"
    return text + _sourcewarden_phrase(finding)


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


def _cut_phrase(text: str, limit: int) -> str:
    """`text` cut as `bounded` does, with any quote the cut left open closed inside `limit`.

    Left open, it would seem to close at the next finding's opening quote, and that finding's
    name would read as crashsieve's own words.
    """
    cut = bounded(text, limit)
    if cut.count('"') % 2 == 0:
        return cut
    # One shorter, for the quote; that may drop the opening quote, and then none is owed.
    cut = bounded(text, limit - 1)
    return cut + '"' if cut.count('"') % 2 else cut


def _shared(texts: Sequence[str], room: int) -> str:
    """`texts` joined in at most `room` characters, only the longest cut, all to one length."""
    share = left = room - len(_FINDING_JOIN) * (len(texts) - 1)
    while sum(min(len(text), share) for text in texts) > left:
        share -= 1
    return _FINDING_JOIN.join(_cut_phrase(text, share) for text in texts)


def _has_quoted_name(findings: Sequence[Finding]) -> bool:
    """True when any finding's process or exception had to be quoted."""
    for finding in findings:
        if '"' in _opening(finding, NAME_LIMIT):
            return True
        if finding.kind != BURST and '"' in _shown_exception(
            finding.exception, max(NAME_LIMIT, _EXCEPTION_FLOOR)
        ):
            return True
    return False


def _crowded_out(findings: Sequence[Finding], room: int) -> bool:
    """Whether cutting short, plain names at `room` characters hides the last finding.

    Names no longer than the tightest cap gain nothing from it, so the last is counted.
    """
    texts = [finding_text(finding) for finding in findings]
    return (
        len(findings) > 1
        and not _has_quoted_name(findings)
        and texts == [finding_text(f, _TIGHTER_LIMITS[-1]) for f in findings]
        and _end_of_names(findings, texts) >= room
    )


def _end_of_names(findings: Sequence[Finding], texts: Sequence[str]) -> int:
    """How far into the joined `texts` the last finding's process ends."""
    before = sum(len(text) + len(_FINDING_JOIN) for text in texts[:-1])
    return before + len(_opening(findings[-1], NAME_LIMIT))


def _folded(findings: Sequence[Finding], room: int) -> str:
    """`findings` joined in at most `room` characters, each still naming its process.

    Plain names are cut at the end while that leaves the last finding's process in view.
    Otherwise the names are cut shorter first, then the phrases.
    """
    texts = [finding_text(finding) for finding in findings]
    joined = _FINDING_JOIN.join(texts)
    # Only a name that was cut or is not plain, or an exception not known, is quoted.
    plain = not _has_quoted_name(findings)
    seen = _end_of_names(findings, texts) < room
    if len(joined) <= room or (plain and seen):
        return _cut_phrase(joined, room)
    for limit in _TIGHTER_LIMITS:
        texts = [finding_text(finding, limit) for finding in findings]
        joined = _FINDING_JOIN.join(texts)
        if len(joined) <= room:
            return joined
    return _shared(texts, room)


def alert_message(
    findings: Sequence[Finding], *, fresh: bool, full: bool = False
) -> str:
    """The one notification for a run: the first few findings, a count, and where to look.

    `findings` is not empty. The fixed parts (the note, the count and the command) are never
    cut; the findings part is bounded to what is left of `MESSAGE_LIMIT`. A full record's
    note takes the place of a fresh one's: there is room for one, and only the first asks
    for something to be done.
    """
    note = FULL_NOTE if full else FRESH_NOTE if fresh else ""
    head = f"{note} " if note else ""
    look = f". Look: {look_command(findings)}"
    shown = findings[:FOLD_SHOWN]
    # Any other message is already cut to size name by name (`_folded`).
    usual = len(findings) <= FOLD_SHOWN and not full
    while True:
        rest = len(findings) - len(shown)
        tail = (f"; and {rest} more" if rest else "") + look
        room = MESSAGE_LIMIT - len(head) - len(tail)
        if not (usual and _crowded_out(shown, room)):
            return head + _folded(shown, room) + tail
        shown = shown[:-1]


def failure_message(reason: str) -> str:
    """The notification that alerting is not working; `reason` is a fixed phrase, no path."""
    return f"Alerts are not working: {reason}. Run crashsieve.py --mode status."


def app_notifications_allowed(state: Path) -> bool:
    """Whether `state / app-notifications.json` is a regular file saying `{"allowed": true}`."""
    return desktop_notify.app_notifications_allowed(state)


def _strip_cli_hint(message: str) -> str:
    """Remove trailing CLI-only command hints before handing a notification to the app."""
    return _CLI_HINT_RE.sub("", message)


def tray_app_id(platform: str, environ: Mapping[str, str]) -> str | None:
    """Return the Windows tray AUMID when its Start-menu shortcut exists, else None.

    Windows silently drops toasts under an unregistered AUMID, so the tray ID is used
    only once the tray install has written its Start-menu shortcut.
    """
    raw = environ.get(APP_DATA, "")
    if platform != desktop_notify.WIN32 or not raw:
        return None
    shortcut = tray_kit.shortcut_path(Path(raw), TRAY_DISPLAY_NAME)
    return TRAY_APP_ID if shortcut.is_file() else None


def handoff(
    state: Path,
    title: str,
    message: str,
    *,
    run: RunCmd,
    environ: Mapping[str, str] = os.environ,
) -> bool:
    """Hand `(title, message)` to Crashwarden.app when allowed; False otherwise."""
    result = desktop_notify.handoff(
        state,
        ALERT_SCHEME,
        title,
        _strip_cli_hint(message),
        run=run,
        environ=environ,
        timeout_s=OPEN_TIMEOUT_S,
    )
    return result is desktop_notify.NotifyResult.SHOWN


def notify(
    title: str,
    message: str,
    *,
    run: RunCmd,
    state: Path | None = None,
    platform: str = sys.platform,
    environ: Mapping[str, str] = os.environ,
) -> bool:
    """Post `message` under `title`: via Crashwarden.app on macOS, or desktop_notify on Windows."""
    if platform == desktop_notify.DARWIN:
        return state is not None and handoff(
            state, title, message, run=run, environ=environ
        )
    app_id = tray_app_id(platform, environ)
    shown = _strip_cli_hint(message) if app_id is not None else message
    result = desktop_notify.notify(
        title,
        shown,
        platform=platform,
        run=run,
        environ=environ,
        app_id=app_id,
    )
    return result is desktop_notify.NotifyResult.SHOWN


def real_run(
    argv: Sequence[str],
    timeout: float,
    env: Mapping[str, str] | None = None,
) -> int:  # pragma: no cover - the real process seam, replaced in every test
    """Run `argv` with a real tree-killing timeout and return its exit code."""
    return run_bounded(argv, timeout=timeout, env=env, hide_window=True).returncode

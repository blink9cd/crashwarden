"""Add, rename or remove one device in devicepull's config, keeping every other line.

Each edit works on the text, then proves itself: the result must parse to exactly the old
config with that one change, or nothing is written. The config may be hand-written, so its
comments and layout are the user's and stay.
"""

from __future__ import annotations

import dataclasses
import re
import time
import tomllib
from collections.abc import Callable
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Final

import dp_config
import dp_lock
import dp_switch
from dp_switch import SwitchError

import atomic_write  # findable once dp_config installs shared libraries
import launchd_agent  # as above

CONFIG_LOCK_NAME: Final = "config.lock"
_PRIVATE_DIR_MODE: Final = 0o700
#: A `devices = []` line, written out: `tail` keeps any comment and the line's ending.
_EMPTY_LIST: Final = re.compile(
    r"^[ \t]*devices[ \t]*=[ \t]*\[[ \t]*\][ \t]*(?P<tail>(?:#[^\r\n]*)?[\r\n]*)\Z"
)
#: The folder paths resolve against while checking text: any, since none is read.
_ANYWHERE: Final = Path("/")
#: A `name` line, split around its value: a basic or literal string, then any comment.
_NAME: Final = re.compile(
    r"^(?P<head>[ \t]*name[ \t]*=[ \t]*)"
    r"(?P<value>\"(?:[^\"\\]|\\.)*\"|'[^']*')(?P<tail>.*)\Z",
    re.DOTALL,
)
#: A top-level `daily_at` line, split around its basic or literal string value.
_DAILY_AT: Final = re.compile(
    r"^(?P<head>[ \t]*daily_at[ \t]*=[ \t]*)"
    r"(?P<value>\"(?:[^\"\\]|\\.)*\"|'[^']*')(?P<tail>[ \t]*(?:#[^\r\n]*)?[\r\n]*)\Z"
)


def quote(value: str) -> str:
    """`value` as a TOML basic string, a control character written as its escape."""
    pieces = []
    for char in value:
        if char in '"\\':
            pieces.append(f"\\{char}")
        elif ord(char) < 0x20 or char == "\x7f":
            pieces.append(f"\\u{ord(char):04x}")
        else:
            pieces.append(char)
    return f'"{"".join(pieces)}"'


def _parse(text: str, what: str) -> dp_config.Config:
    """`text` parsed, or SwitchError saying `what` does not parse."""
    try:
        return dp_config.parse_config(text, home=_ANYWHERE, base=_ANYWHERE)
    except dp_config.ConfigError as exc:
        raise SwitchError(f"{what} does not parse: {exc}") from exc


def _proved_config(expected: dp_config.Config, edited: str) -> str:
    """`edited`, once it parses to `expected`."""
    after = _parse(edited, "the edited config")
    if after != expected:
        raise SwitchError("the edited config does not read back as asked")
    return edited


def _proved(
    before: dp_config.Config, edited: str, devices: tuple[dp_config.Device, ...]
) -> str:
    """`edited`, once it parses to `before` with exactly `devices`."""
    return _proved_config(dataclasses.replace(before, devices=devices), edited)


def _is_blank(line: str) -> bool:
    """Whether `line` holds nothing but white space."""
    return not line.strip()


def _is_comment(line: str) -> bool:
    """Whether `line` is a comment and nothing else."""
    return line.lstrip(" \t").startswith("#")


def _gap(text: str, eol: str) -> str:
    """What sets a new table one blank line apart from `text`'s end, none doubled."""
    if not text:
        return ""
    if not text.endswith(("\n", "\r")):
        return eol * 2
    return "" if _is_blank(dp_switch.LINES.findall(text)[-1]) else eol


def _without_empty_list(text: str) -> str:
    """`text`, which names no device, without a `devices = []` written out.

    TOML lets no `[[devices]]` table follow one, so the line goes; its comment stays.

    :raises SwitchError: the empty list is written some other way than on one plain line.
    """
    pieces = []
    for line in dp_switch.LINES.findall(text):
        found = _EMPTY_LIST.match(line)
        tail = found["tail"] if found else line
        pieces.append("" if found and _is_blank(tail) else tail)
    edited = "".join(pieces)
    if "devices" in tomllib.loads(edited):
        raise SwitchError(
            "the config names no device, but lists that in a way no device can be added "
            "to; delete the empty `devices` list from the file, then try again"
        )
    return edited


def _refuse_inline_list(text: str) -> None:
    """Refuse `text`, which parses, when its devices are written inside `devices = [...]`.

    TOML lets no `[[devices]]` table follow such a list, which is how one is told apart, and
    a device in it has no lines of its own to edit.

    :raises SwitchError: the devices are written that way.
    """
    try:
        tomllib.loads(f"{text}\n[[devices]]\n")
    except tomllib.TOMLDecodeError:
        raise SwitchError(
            "the config lists its devices inside `devices = [...]`, where none can be "
            "added, renamed or removed; in the file, write each device as its own "
            "`[[devices]]` table instead, then try again"
        ) from None


# fuzz-target
def add_device(text: str, device: dp_config.Device) -> str:
    """`text` with a table for `device` after its last line.

    :raises SwitchError: the config or the device does not parse (its id, name or route is
        refused), its id is already there, its destination is not absolute, or a non-empty
        `devices` list is written inline (leaving no room for a `[[devices]]` table).
    """
    before = _parse(text, "the config")
    if any(known.id == device.id for known in before.devices):
        raise SwitchError(f"{device.id} is already added")
    if not before.devices:
        text = _without_empty_list(text)
    _refuse_inline_list(text)
    eol = dp_switch.file_ending(text)
    lines = [
        "[[devices]]",
        f"id = {quote(device.id)}",
        f"destination = {quote(str(device.destination))}",
        f"route = {quote(device.route)}",
        f"enabled = {'true' if device.enabled else 'false'}",
    ]
    if device.name is not None:
        lines.append(f"name = {quote(device.name)}")
    edited = text + _gap(text, eol) + eol.join(lines) + eol
    return _proved(before, edited, (*before.devices, device))


def _comment_top(lines: list[str], header: int) -> int:
    """Where the unbroken comment block directly above line `header` starts."""
    top = header
    while top > 0 and _is_comment(lines[top - 1]):
        top -= 1
    return top


def _table_stop(lines: list[str], start: int, limit: int) -> int:
    """Where the table headed at `start` stops, at most `limit`: past its last key.

    Comments directly under that key are the table's own; one set apart by a blank line is
    the user's, about something else, so it is not the table's.
    """
    stop = limit
    while _is_blank(lines[stop - 1]) or _is_comment(lines[stop - 1]):
        stop -= 1  # Ends at the header at the latest, which is neither.
    while stop < limit and _is_comment(lines[stop]):
        stop += 1
    return stop


# fuzz-target
def remove_device(text: str, device_id: str) -> str:
    """`text` without `device_id`'s table and the comment block directly above it.

    :raises SwitchError: the config does not parse, lists its devices inline, or names no
        device with that id.
    """
    before = _parse(text, "the config")
    _refuse_inline_list(text)
    lines = dp_switch.LINES.findall(text)
    start, end, _id_line = dp_switch.table_span(lines, device_id)
    # The next header's own comment stays with it.
    limit = _comment_top(lines, end) if end < len(lines) else end
    stop = _table_stop(lines, start, limit)
    top = _comment_top(lines, start)
    # The blank lines after the table go with it, unless they are all that would keep the
    # next comment apart from the line above.
    if top == 0 or _is_blank(lines[top - 1]):
        while stop < len(lines) and _is_blank(lines[stop]):
            stop += 1
    edited = "".join(lines[:top] + lines[stop:])
    kept = tuple(device for device in before.devices if device.id != device_id)
    return _proved(before, edited, kept)


# fuzz-target
def rename_device(text: str, device_id: str, name: str | None) -> str:
    """`text` with `device_id`'s `name` set, or removed when `name` is None.

    :raises SwitchError: the config does not parse or lists its devices inline, no device
        has that id, or the name is not one the config takes.
    """
    before = _parse(text, "the config")
    _refuse_inline_list(text)
    lines = dp_switch.LINES.findall(text)
    start, end, id_line = dp_switch.table_span(lines, device_id)
    found = next(
        ((i, m) for i in range(start, end) if (m := _NAME.match(lines[i]))), None
    )
    if name is None:
        if found is not None:
            del lines[found[0]]
    elif found is not None:
        lines[found[0]] = f"{found[1]['head']}{quote(name)}{found[1]['tail']}"
    else:
        dp_switch.insert_after(
            lines, id_line, f"name = {quote(name)}", dp_switch.file_ending(text)
        )
    devices = tuple(
        dataclasses.replace(device, name=name) if device.id == device_id else device
        for device in before.devices
    )
    return _proved(before, "".join(lines), devices)


def _insert_daily_at(lines: list[str], top_end: int, daily_at: str, eol: str) -> None:
    """Insert `daily_at` at top level before `top_end`, keeping the first table's comment."""
    insert_at = _comment_top(lines, top_end) if top_end < len(lines) else top_end
    while insert_at > 0 and _is_blank(lines[insert_at - 1]):
        insert_at -= 1
    entry = f"daily_at = {quote(daily_at)}{eol}"
    if insert_at > 0:
        if not lines[insert_at - 1].endswith(("\n", "\r")):
            lines[insert_at - 1] += eol
        lines.insert(insert_at, entry)
        return
    if top_end < len(lines) and not _is_blank(lines[0]):
        lines[0:0] = [entry, eol]
    else:
        lines.insert(0, entry)


# fuzz-target
def set_daily_at(text: str, daily_at: str) -> str:
    """`text` with top-level `daily_at` set to `daily_at`, keeping comments and devices.

    :raises SwitchError: `daily_at` is not `"HH:MM"` on a 24-hour clock, or the config
        does not parse or does not read back with the new time.
    """
    try:
        wanted = launchd_agent.parse_daily_at(daily_at)
    except ValueError as exc:
        raise SwitchError(str(exc)) from exc
    before = _parse(text, "the config")
    lines = dp_switch.LINES.findall(text)
    top_end = next(
        (i for i, line in enumerate(lines) if dp_switch.TABLE.match(line)), len(lines)
    )
    found = next(
        ((i, m) for i in range(top_end) if (m := _DAILY_AT.match(lines[i]))), None
    )
    if found is not None:
        lines[found[0]] = f"{found[1]['head']}{quote(daily_at)}{found[1]['tail']}"
    else:
        _insert_daily_at(lines, top_end, daily_at, dp_switch.file_ending(text))
    return _proved_config(dataclasses.replace(before, daily_at=wanted), "".join(lines))


class ConfigBusy(OSError):
    """The config's lock stayed held through every wait; nothing was written."""


def config_lock(
    state: Path, sleep: Callable[[float], None] = time.sleep
) -> AbstractContextManager[None]:
    """Hold the one lock every edit of the config takes, `init`'s included.

    :raises ConfigBusy: it was still held after the last wait.
    :raises OSError: the state folder or the lock file cannot be used.
    """
    busy = ConfigBusy("another devicepull is changing the config; try again")
    return dp_lock.held(state, CONFIG_LOCK_NAME, busy, sleep)


def _read(path: Path) -> tuple[Path, str]:
    """The file `path` leads to, and its text, every line with its own ending."""
    try:
        target = path.resolve(strict=True)
        raw = atomic_write.read_bytes_nofollow(
            target, max_bytes=dp_config.MAX_CONFIG_BYTES
        ).data
        return target, raw.decode("utf-8")
    except (OSError, RuntimeError, UnicodeError) as exc:
        raise SwitchError(f"cannot read {path}: {exc}") from exc


def _rewrite(
    path: Path, edit: Callable[[str], str], home: Path, *, create: bool
) -> None:
    """Read, `edit`, replace and read back the config at `path`; the caller holds the lock.

    A linked config is followed to its target, which is the file replaced, so the link
    survives. With `create`, a missing one is edited as empty text; a link leading nowhere
    is not a missing one.
    """
    fresh = create and not path.exists() and not path.is_symlink()
    target, text = (path, "") if fresh else _read(path)
    edited = edit(text)
    try:
        if fresh:
            path.parent.mkdir(parents=True, exist_ok=True, mode=_PRIVATE_DIR_MODE)
        dp_switch.write_config(target, edited)
    except (OSError, UnicodeError) as exc:
        # UnicodeError: a name holding half of a surrogate pair has no UTF-8 form.
        raise SwitchError(f"cannot write: {exc}") from exc
    try:
        after = dp_config.load_config(target, home=home)
        asked = dp_config.parse_config(edited, home=home, base=target.parent)
    except dp_config.ConfigError as exc:
        raise SwitchError(f"the config did not read back: {exc}") from exc
    if after != asked:
        raise SwitchError("the config did not read back: it is not what was written")


def apply(
    path: Path,
    state: Path,
    edit: Callable[[str], str],
    *,
    home: Path,
    create: bool = False,
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Read the config at `path`, `edit` it and write it back, under the config's lock.

    `edit` returns text it has proved parses, as each edit here and `dp_switch.set_enabled`
    does, or raises SwitchError. With `create`, a missing config is made, privately, once
    the edit has proved itself, so a refused one leaves none behind.

    :raises SwitchError: it could not be locked, read, edited or written. The file is as it
        was, unless the message says it did not read back.
    """
    try:
        with config_lock(state, sleep):
            _rewrite(path, edit, home, create=create)
    except ConfigBusy as exc:
        raise SwitchError(str(exc)) from exc
    except OSError as exc:
        raise SwitchError(f"cannot lock the config: {exc}") from exc

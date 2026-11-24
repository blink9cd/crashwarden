"""Switch one devicepull device on or off by editing its config's one `enabled` line.

The config is written by hand, so the edit touches only that line, or inserts it after the
device's `id` line, and keeps every comment and the layout; the result must re-parse, with
the device reading back as asked, before it is kept. `write_config` then replaces the file
atomically at mode 0600, as `--mode set-device` does.

The re-parse uses `dp_config.parse_config`, which reads no disk and checks no destination,
so the edit is judged by the text alone: a destination missing on this Mac does not stop a
device being switched (switching a device off is how one stops pulling into it).
"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from typing import Final

import dp_config

#: A table header line, `[name]` or `[[name]]`: where a device's table ends.
_TABLE: Final = re.compile(r"^\s*\[")
#: A device's `id` line, a basic string; any other spelling is not found, so refused.
_ID: Final = re.compile(r'^\s*id\s*=\s*"(?P<id>[^"\\]*)"')
#: An `enabled` line, split around its value token, so only that token is rewritten:
#: `head` keeps the indent and the `=` spacing, `tail` any comment and the line's ending.
_ENABLED: Final = re.compile(
    r"^(?P<head>[ \t]*enabled[ \t]*=[ \t]*)(?P<value>[^\s#]*)(?P<tail>.*)\Z", re.DOTALL
)
_ENDING: Final = re.compile(r"\r\n|\n|\r")
#: The text's lines, each with its ending, split only where TOML breaks a line. Not
#: str.splitlines, which also breaks at U+2028, U+0085 and the like, all legal in a TOML
#: comment, and would then misplace an inserted line inside one.
_LINES: Final = re.compile(r"[^\r\n]*(?:\r\n|\n|\r)|[^\r\n]+\Z")
#: The folder `parse_config` resolves paths against here: any, since none is read.
_ANYWHERE: Final = Path("/")
PRIVATE_FILE_MODE: Final = 0o600


class SwitchError(Exception):
    """The config could not be switched; nothing was written."""


def _table_span(lines: list[str], device_id: str) -> tuple[int, int, int]:
    """The device's table as (start, end, id line), `lines[start:end]` being its body."""
    for index, line in enumerate(lines):
        found = _ID.match(line)
        if found and found["id"] == device_id:
            start = max((i for i in range(index) if _TABLE.match(lines[i])), default=0)
            end = next(
                (i for i in range(index + 1, len(lines)) if _TABLE.match(lines[i])),
                len(lines),
            )
            return start, end, index
    raise SwitchError(f"no device has id {device_id}")


def _file_ending(text: str) -> str:
    """The text's first line ending, a line feed when it has none."""
    found = _ENDING.search(text)
    return found.group() if found else "\n"


def _insert_after(lines: list[str], index: int, body: str, fallback: str) -> None:
    """Insert `body` after line `index`, with that line's indent and line ending.

    An id line ending the file without a break takes `fallback`, the file's own ending,
    so the inserted line does not run on from it.
    """
    line = lines[index]
    # A line from _LINES holds a line break, if any, only at its end.
    ending = _ENDING.search(line)
    if ending is None:
        lines[index] = line + fallback
        eol = fallback
    else:
        eol = ending.group()
    indent = line[: len(line) - len(line.lstrip(" \t"))]
    lines.insert(index + 1, f"{indent}{body}{eol}")


# fuzz-target
def set_enabled(text: str, device_id: str, enabled: bool) -> str:
    """`text` with `device_id`'s `enabled` set, checked by re-parsing.

    :raises SwitchError: no device has that id, or the edited text does not parse or does
        not read back as asked.
    """
    lines = _LINES.findall(text)
    start, end, id_line = _table_span(lines, device_id)
    word = "true" if enabled else "false"
    existing = [
        (i, found) for i in range(start, end) if (found := _ENABLED.match(lines[i]))
    ]
    if existing:
        index, found = existing[0]
        lines[index] = f"{found['head']}{word}{found['tail']}"
    else:
        _insert_after(lines, id_line, f"enabled = {word}", _file_ending(text))
    edited = "".join(lines)
    try:
        config = dp_config.parse_config(edited, home=_ANYWHERE, base=_ANYWHERE)
    except dp_config.ConfigError as error:
        raise SwitchError(f"the edited config does not parse: {error}") from error
    confirm_config(config, device_id, enabled)
    return edited


def confirm_config(config: dp_config.Config, device_id: str, enabled: bool) -> None:
    """Confirm `config` holds `device_id` once, switched as asked; else SwitchError."""
    match = [device for device in config.devices if device.id == device_id]
    if len(match) != 1 or match[0].enabled is not enabled:
        raise SwitchError(f"{device_id} does not read back as enabled = {enabled}")


def switch_device(
    path: Path, device_id: str, enabled: bool, *, home: Path
) -> str | None:
    """Edit, write and read back the config at `path`; None when done, else the reason.

    Nothing is written unless the edit checks out; the read-back uses the normal loader.
    A symlinked config is followed to its target, which is the file replaced, so the
    link survives. The text is read as bytes, so every line keeps its own ending.
    """
    try:
        path = path.resolve(strict=True)
        text = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        return f"cannot read {path}: {exc}"
    try:
        edited = set_enabled(text, device_id, enabled)
    except SwitchError as exc:
        return str(exc)
    try:
        write_config(path, edited)
    except OSError as exc:
        return f"cannot write: {exc}"
    try:
        confirm_config(dp_config.load_config(path, home=home), device_id, enabled)
    except (dp_config.ConfigError, SwitchError) as exc:
        return f"the config did not read back: {exc}"
    return None


def write_config(path: Path, text: str) -> None:
    """Replace `path` with `text` atomically, at mode 0600; the old file stays on failure."""
    descriptor, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as handle:
            handle.write(text)
        os.chmod(temp, PRIVATE_FILE_MODE)
        os.replace(temp, path)
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise

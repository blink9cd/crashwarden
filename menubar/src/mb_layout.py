"""The menu-bar app's layout and settings: its names, version, paths, and settings.json.

One JSON file, ``layout.json`` beside this module's folder, holds the names and the
home-relative paths, and both halves read it: this module at runtime, and the Swift app
through constants its `LayoutTests` holds equal to the file. Every other module reads a
path only through `load_layout` and `Layout.paths`, so a name or a folder changes in one
place.

The file is read and checked by menubar_kit's `mk_layout`, which holds the keys every
tray shares; this tray declares its two own, the labels of the sibling agents the
app's Check action starts (`NAME_KEYS`), which land in `Layout.extras`. A layout file the
loader cannot trust (unreadable, not a JSON object, a missing, unknown, empty or
non-string key, a path value that is not home-relative or holds a ".." part, or a name
that is not one path part) is a `LayoutError` naming the problem, never a partial
layout. Those last two refusals keep every derived path under the home a caller names.

`settings_document` is what `--mode install` writes to `settings.json`, the keys the app's
`MenubarSettings` decodes: the interpreter, each agent's script (devicepull's only when
its script is there, whether or not a device is set up), crashsieve's waiting list and
sweep page, and this tool's own entry script under `menubar`, which the app runs to
switch its own login agent on and off. `parse_settings` reads such a file back for
`status`, with the app's own checks: format 1, and every path absolute. Two keys are
optional there, as in the app's decoder: `devicepull`, which install leaves out when
its script is missing, and `menubar`, so a settings file without it (one written by hand)
still reads, and the app then shows no switch row for itself.

Both readers also refuse what JSON readers disagree on, so the two can never name
different files: a key given twice in any object (the app's decoder keeps the first, this
one the last), a `format` written as anything but the integer token 1 (`1.0` and `1e0`
decode to 1 in the app), and a NUL in any path (the app's `posix_spawn` would stop at it
and run the prefix). `tests/settings_vectors.json` holds the cases, and both suites read
it. The optional `requirement` is the app's designated requirement as install read it
from the signed bundle, which `status` verifies the installed app against; an install
older than the key wrote none.

Entry point assumptions: imported with this folder on ``sys.path`` (`menubar.py` arranges
it); reads no environment and never touches the real home, which a caller passes to
`Layout.paths`.
"""

from __future__ import annotations

import dataclasses
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import mk_layout

#: The layout file, beside this module's ``src/`` folder.
LAYOUT_FILE: Final = Path(__file__).resolve().parents[1] / "layout.json"
#: The tray's own name keys, beyond the kit's: its two sibling agents' labels. The
#: command line never reads them; they are here so the app's constants have one source.
NAME_KEYS: Final = frozenset({"alert_label", "crashkeep_label", "devicepull_label"})
#: crashsieve's state folder under the state home, and the two files in it.
STATE_FOLDER: Final = "crashwarden"
WAITING_NAME: Final = "waiting.json"
PAGE_NAME: Final = "sweep.html"
#: The one settings format the app reads (`MenubarSettings.supportedFormat`).
SETTINGS_FORMAT: Final = 1
#: The character no path or requirement may hold: C strings end at it.
_NUL: Final = "\x00"


#: Re-exported so the entry script refuses one family of layout errors.
LayoutError = mk_layout.LayoutError


class SettingsError(ValueError):
    """settings.json is not a settings file the app would read; the text says why."""


@dataclass(frozen=True)
class NamedFiles:
    """What the settings name: the interpreter, the scripts, and crashsieve's two files.

    One shape for both directions: install writes it, status reads it back. `menubar` is
    this tool's own entry script, which the app runs to switch itself on and off.
    `requirement` is not a file but the signer the files are checked against: the app's
    designated requirement, recorded at install, so status can tell a re-signed app.
    """

    python: Path
    crashkeep: Path
    crashsieve: Path
    devicepull: Path | None
    waiting_file: Path
    page_file: Path
    menubar: Path | None
    requirement: str | None = None
    state_dir: Path | None = None


def load_layout(path: Path = LAYOUT_FILE) -> mk_layout.Layout:
    """Read and check the layout file through the kit, with the tray's name keys."""
    return mk_layout.load_layout(path, name_keys=NAME_KEYS)


def settings_document(named: NamedFiles) -> dict[str, object]:
    """The settings `install` writes: the format, then each path as given.

    An optional key with no path (devicepull, menubar) is left out, never written as
    null. No path is resolved: the interpreter must stay as launched, since a virtual
    environment's is a link.
    """
    document: dict[str, object] = {"format": SETTINGS_FORMAT}
    for field in dataclasses.fields(NamedFiles):
        value = getattr(named, field.name)
        if value is not None:
            document[field.name] = str(value)
    return document


def _refuse_repeated_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """One JSON object's members as a dict; SettingsError when a key is given twice.

    Keys are compared once their escapes are decoded, as JSON compares them.
    """
    document = dict(pairs)
    if len(document) != len(pairs):
        raise SettingsError("the settings name a key twice")
    return document


def _settings_object(data: bytes) -> dict[str, object]:
    """The JSON object in `data`, or a SettingsError saying why there is none."""
    try:
        document = json.loads(
            data.decode("utf-8"), object_pairs_hook=_refuse_repeated_keys
        )
    # RecursionError: nesting too deep for the parser is as unreadable as bad JSON.
    except (UnicodeDecodeError, json.JSONDecodeError, RecursionError):
        raise SettingsError("the settings are not JSON") from None
    if not isinstance(document, dict):
        raise SettingsError("the settings are not a JSON object")
    return document


def _is_absolute_path(value: str) -> bool:
    """True when `value` is absolute on this host or a POSIX absolute path."""
    if sys.platform == "win32":  # pragma: only-on win32
        return Path(value).is_absolute() or value.startswith("/")
    return Path(value).is_absolute()  # pragma: only-on posix


def _file_path(document: dict[str, object], key: str) -> Path:
    """The nonempty absolute path under `key`; SettingsError when it is anything else."""
    value = document.get(key)
    if not isinstance(value, str) or not value:
        raise SettingsError(f"{key} is not a path")
    # The app refuses a relative path too: it would resolve against the app's own
    # working folder, not where install found the file.
    if not _is_absolute_path(value):
        raise SettingsError(f"{key} is not an absolute path")
    if _NUL in value:
        raise SettingsError(f"{key} holds a NUL character")
    return Path(value)


def _optional_path(document: dict[str, object], key: str) -> Path | None:
    """The path under an optional `key`, or None when it is absent or null."""
    return None if document.get(key) is None else _file_path(document, key)


def _optional_text(document: dict[str, object], key: str) -> str | None:
    """The nonempty text under an optional `key`, or None when it is absent or null."""
    value = document.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or not value:
        raise SettingsError(f"{key} is not text")
    # It travels to codesign as one argument, which a NUL would cut short.
    if _NUL in value:
        raise SettingsError(f"{key} holds a NUL character")
    return value


# fuzz-target
def parse_settings(data: bytes) -> NamedFiles:
    """The settings in `data`, checked as the app checks them; SettingsError when refused.

    The format must be exactly `SETTINGS_FORMAT` (a JSON true is not 1), and each path
    nonempty, absolute and free of NUL; devicepull's and menubar's only when present, a
    null reading as absent, as the app's decoder reads it, and the requirement likewise
    optional nonempty text. A key given twice anywhere refuses the file. The format's
    type check is what refuses `1.0` and `1e0`, which Python reads as floats.
    """
    document = _settings_object(data)
    form = document.get("format")
    if type(form) is not int or form != SETTINGS_FORMAT:
        raise SettingsError(f"format is not {SETTINGS_FORMAT}")
    return NamedFiles(
        python=_file_path(document, "python"),
        crashkeep=_file_path(document, "crashkeep"),
        crashsieve=_file_path(document, "crashsieve"),
        devicepull=_optional_path(document, "devicepull"),
        waiting_file=_file_path(document, "waiting_file"),
        page_file=_file_path(document, "page_file"),
        menubar=_optional_path(document, "menubar"),
        requirement=_optional_text(document, "requirement"),
    )

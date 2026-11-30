"""The names and limits the tool repeats from elsewhere, held equal to their owners.

Install writes paths into the settings that crashsieve and devicepull own (the state
folder, the waiting list and page in it, devicepull's config), and `status` judges the
settings as the app does (its size cap, its refusal words). Each is a copy, so each is
held here to its source: crashsieve's and devicepull's own modules, imported from their
folders beside this tool's, and the app's Swift constants, read from their source text.

Entry point assumptions: run under `test_menubar.py`'s loader, from any folder; it reads
the sibling folders and the app's sources relative to this file, never the real home.
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mb_fixtures  # noqa: E402, F401 - puts the tool's modules on sys.path
import mb_agent  # noqa: E402 - on sys.path once _mb_fixtures is imported
import mb_status  # noqa: E402 - on sys.path once _mb_fixtures is imported

#: crashwarden's folder, which holds this tool's folder and its siblings'.
_SUITE = Path(__file__).resolve().parents[2]
for _sibling in ("crashsieve", "devicepull"):
    sys.path.insert(0, str(_SUITE / _sibling / "src"))

import cs_libs  # noqa: E402 - findable once crashsieve's src/ is on sys.path

# crashsieve's page modules import its own libraries (ips_parse among them), which its
# search puts on the path, as crashsieve.py does at its start.
cs_libs.install(_SUITE / "crashsieve" / "src" / "cs_libs.py")

import cs_config  # noqa: E402 - findable once crashsieve's src/ is on sys.path
import cs_page_write  # noqa: E402 - findable once crashsieve's src/ is on sys.path
import cs_waiting  # noqa: E402 - findable once crashsieve's src/ is on sys.path
import dp_config  # noqa: E402 - findable once devicepull's src/ is on sys.path

#: The app's MenubarCore sources.
_CORE = _SUITE / "menubar" / "app" / "Sources" / "MenubarCore"
#: An invented home: only path arithmetic is done under it.
_HOME = Path("/opt/sample/home")


def _swift_product(source: str, name: str) -> int:
    """The value of `static let <name> = a * b ...`, an integer product, in `source`."""
    found = re.search(rf"static let {name} = ([\d *]+)\n", source)
    if found is None:
        raise AssertionError(f"no integer constant {name}")
    product = 1
    for factor in found.group(1).split("*"):
        product *= int(factor)
    return product


def _swift_string(source: str, name: str) -> str:
    """The value of `static let <name> = "<text>"` in `source`."""
    found = re.search(rf'static let {name} = "([^"]*)"\n', source)
    if found is None:
        raise AssertionError(f"no string constant {name}")
    return found.group(1)


class CrashsieveNamesTest(unittest.TestCase):
    """The waiting list and page install names are where crashsieve writes them."""

    def test_the_state_folder_is_crashsieves_default(self) -> None:
        for env in ({}, {"XDG_STATE_HOME": "/opt/sample/state"}):
            with self.subTest(env=env):
                state_home = Path(env.get("XDG_STATE_HOME") or _HOME / ".local/state")
                self.assertEqual(
                    state_home / mb_agent._STATE_FOLDER,
                    cs_config.default_state_dir(env, _HOME),
                )

    def test_the_file_names_are_crashsieves(self) -> None:
        self.assertEqual(mb_agent._WAITING_NAME, cs_waiting.WAITING_NAME)
        self.assertEqual(mb_agent._PAGE_NAME, cs_page_write.PAGE_NAME)


class DevicepullNamesTest(unittest.TestCase):
    """The config install looks for is the one devicepull reads."""

    def test_the_config_is_devicepulls(self) -> None:
        for env in ({}, {"XDG_CONFIG_HOME": "/opt/sample/config"}):
            with self.subTest(env=env):
                config_home = Path(env.get("XDG_CONFIG_HOME") or _HOME / ".config")
                self.assertEqual(
                    config_home / mb_agent._DEVICEPULL_CONFIG,
                    dp_config.default_config_path(env, _HOME),
                )


class AppConstantsTest(unittest.TestCase):
    """`status` judges the settings by the app's own cap and words."""

    def test_the_settings_cap_is_the_apps(self) -> None:
        source = (_CORE / "Settings.swift").read_text(encoding="utf-8")
        self.assertEqual(
            mb_status.SETTINGS_MAX_BYTES, _swift_product(source, "maxBytes")
        )

    def test_the_refusal_words_are_the_apps(self) -> None:
        source = (_CORE / "MenuText.swift").read_text(encoding="utf-8")
        self.assertEqual(mb_status.NOT_OWNED, _swift_string(source, "notOwnedByYou"))
        self.assertEqual(
            mb_status.WRITABLE_BY_OTHERS, _swift_string(source, "writableByOthers")
        )

    def test_a_constant_the_source_lacks_is_an_error(self) -> None:
        with self.assertRaises(AssertionError):
            _swift_product("", "maxBytes")
        with self.assertRaises(AssertionError):
            _swift_string("", "notOwnedByYou")

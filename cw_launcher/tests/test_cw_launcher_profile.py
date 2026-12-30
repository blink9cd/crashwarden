"""The tree's own crashwarden launcher profile: its identity, its icons, its allowlist.

Loads the real profile through the tree's `launcher_layout`, inside a fresh
``sys.modules`` and ``sys.path``; ``RealProfileTest`` skips in a published copy, which
holds no stable_launcher, while ``CliTrustedTest`` runs unconditionally. Moved out of
``test_cw_launcher.py``, which sits at the length cap.

Entry point assumptions: discovered by the folder's gate, or folded into
``test_cw_launcher.py``'s run by its ``load_tests``.
"""

from __future__ import annotations

import importlib
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

_FOLDER = Path(__file__).resolve().parents[1]
# import-alone: ..
sys.path.insert(0, str(_FOLDER))

import cw_launcher  # noqa: E402 - import follows the sys.path bootstrap above
from test_cw_launcher import (  # noqa: E402 - as above
    CLIENT_DIR,
    PROBE,
    PROFILE_DIR,
    PROFILE_SCRIPTS,
    fresh_imports,
)

#: The profile's two icon drawings, relative to the checkout's root (warden_icons).
ICONS = (
    "projects/crashwarden/menubar/icon/launcher-icon.svg",
    "projects/crashwarden/menubar/icon/launcher-icon-small.svg",
)


class RealProfileTest(unittest.TestCase):
    """The tree's own crashwarden profile loads, and names icons and a probe it holds."""

    def setUp(self) -> None:
        """Find the tree's root and its layout loader, or skip in a published copy."""
        root = cw_launcher._launcher_root(Path(cw_launcher.__file__).resolve())
        loader = None if root is None else root / CLIENT_DIR / "launcher_layout.py"
        if root is None or loader is None or not loader.is_file():
            self.skipTest("this tree holds no stable_launcher (a published copy)")
        self.root = root
        self.folder = root / PROFILE_DIR
        imports = fresh_imports()
        imports.__enter__()
        self.addCleanup(imports.__exit__, None, None, None)
        sys.modules.pop("launcher_layout", None)
        sys.path.insert(0, str(root / CLIENT_DIR))
        self.layout = importlib.import_module("launcher_layout").load_layout(
            self.folder / "layout.json"
        )

    def test_the_identity_is_crashwarden_launcher_s(self) -> None:
        names = (
            "bundle_id",
            "check_label",
            "display_name",
            "app_name",
            "data_dir",
            "app_dir",
        )
        self.assertEqual(
            {name: getattr(self.layout, name) for name in names},
            {
                "bundle_id": "local.crashwarden.launcher",
                "check_label": "local.crashwarden.launcher.check",
                "display_name": "Crashwarden Launcher",
                "app_name": "Crashwarden Launcher.app",
                "data_dir": "Library/Application Support/crashwarden/launcher",
                "app_dir": "Applications",
            },
        )

    def test_the_icons_are_the_launcher_drawings_in_this_tree(self) -> None:
        self.assertEqual((self.layout.icon, self.layout.small_icon), ICONS)
        for icon in ICONS:
            with self.subTest(icon=icon):
                self.assertTrue((self.root / icon).is_file())

    def test_the_allowlist_holds_the_three_commands_and_the_probe(self) -> None:
        text = (self.folder / "allowlist.json").read_text(encoding="utf-8")
        scripts = json.loads(text)["scripts"]
        self.assertEqual(scripts, PROFILE_SCRIPTS)
        self.assertEqual(self.layout.probe, PROBE)
        self.assertIn(PROBE, [Path(script).name for script in scripts])
        for script in scripts:
            with self.subTest(script=script):
                self.assertTrue((self.root / script).is_file())


class CliTrustedTest(unittest.TestCase):
    """Trust checks on the launcher CLI that do not need a real profile in the tree."""

    def test_cli_lstat_oserror_returns_untrusted(self) -> None:
        with mock.patch.object(cw_launcher, "_lstat", side_effect=PermissionError):
            self.assertFalse(cw_launcher._cli_trusted(Path.cwd(), 0))


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()

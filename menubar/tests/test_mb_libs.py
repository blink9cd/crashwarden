"""mb_libs: menubar_kit found by a bounded upward search, then the libraries through it.

The real tree is searched only read-only; every other tree is an invented one in a
temporary folder, and `sys.path` is restored after each test that changes it.
"""

from __future__ import annotations

import importlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mb_fixtures as fx  # noqa: E402 - puts the tool's modules on sys.path
import mb_libs  # noqa: E402 - on sys.path once _mb_fixtures is imported
import mk_libs  # noqa: E402 - on sys.path once _mb_fixtures is imported

#: The module each library folder is imported by, where it is not the folder's name.
_MODULE = {"menubar_kit": "mk_status"}
#: The real mb_libs, the start of every search through the real tree.
_SRC = Path(mb_libs.__file__).resolve()


class TreeCase(unittest.TestCase):
    """An invented tree under a temporary root."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()

    def make_tree(self, kit_file: str, depth: int = 2) -> Path:
        """Make `kit_file` under the root; return a start `depth` folders below the root.

        The default depth is the real layout's: `<root>/menubar/src`.
        """
        fx.touch(self.root / kit_file)
        return self.root.joinpath(*(["below"] * depth)) / "mb_libs.py"


class KitSearchTest(TreeCase):
    """The kit's source folder is found flat at the root, and nowhere else."""

    def test_a_kit_under_a_container_folder_is_not_found(self) -> None:
        start = self.make_tree("lib/menubar_kit/src/mk_libs.py")
        with self.assertRaisesRegex(
            ImportError, "crashwarden menubar: menubar_kit not found"
        ):
            mb_libs.kit_src(start)

    def test_the_export_shape_at_an_ancestor(self) -> None:
        start = self.make_tree("menubar_kit/src/mk_libs.py")
        self.assertEqual(mb_libs.kit_src(start), self.root / "menubar_kit/src")

    def test_a_kit_past_the_bound_is_not_found(self) -> None:
        start = self.make_tree("menubar_kit/src/mk_libs.py", depth=3)
        with self.assertRaisesRegex(
            ImportError, "crashwarden menubar: menubar_kit not found"
        ):
            mb_libs.kit_src(start)


class InstallTest(unittest.TestCase):
    """install puts the kit first, then each library after the own src/, once each."""

    def test_the_kit_and_every_library_go_on_the_path(self) -> None:
        own = str(_SRC.parent)
        with mock.patch.object(sys, "path", [own, "x"]):
            mb_libs.install()
            self.assertEqual(sys.path[0], str(mb_libs.kit_src(_SRC)))
            self.assertEqual(sys.path[-1], "x")
            for folder in mk_libs.library_dirs(_SRC, mb_libs.LIBRARIES):
                with self.subTest(folder=folder.name):
                    self.assertIn(str(folder), sys.path)

    def test_a_second_install_adds_nothing(self) -> None:
        with mock.patch.object(sys, "path", ["x"]):
            mb_libs.install(_SRC)
            before = list(sys.path)
            mb_libs.install(_SRC)
            self.assertEqual(sys.path, before)


class BootstrapTest(unittest.TestCase):
    """The real tree: every library imports, and the list is the tray's."""

    def test_the_libraries_import(self) -> None:
        for name in mb_libs.LIBRARIES:
            with self.subTest(name=name):
                importlib.import_module(_MODULE.get(name, name))

    def test_the_list_names_the_kit_and_not_cw_status(self) -> None:
        self.assertIn("menubar_kit", mb_libs.LIBRARIES)
        self.assertIn("signed_app", mb_libs.LIBRARIES)
        self.assertNotIn("cw_status", mb_libs.LIBRARIES)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()

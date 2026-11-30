"""mb_libs: each shared library and signed_app found by a bounded upward search.

The real tree is searched only read-only; every other tree is an invented one in a
temporary folder, and `sys.path` is restored after each test that changes it.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mb_fixtures as fx  # noqa: E402 - puts the tool's modules on sys.path
import mb_libs  # noqa: E402 - on sys.path once _mb_fixtures is imported

_SRC = Path(mb_libs.__file__).resolve()


class TreeCase(unittest.TestCase):
    """An invented tree under a temporary root."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        # Where mb_libs sits in this layout: two folders below the root.
        self.start = self.root / "menubar/src/mb_libs.py"

    def library(self, relative: str) -> Path:
        """Make a library folder at `relative`, holding its own module; return it."""
        folder = self.root / relative
        fx.touch(folder / f"{folder.name}.py")
        return folder


class LibraryDirsTest(TreeCase):
    """A library is found flat at the root, and nowhere else."""

    def test_a_library_under_a_utilities_folder_is_not_found(self) -> None:
        self.library("utilities/cw_status")
        with self.assertRaises(ImportError) as caught:
            mb_libs.library_dirs(self.start, ("cw_status",))
        self.assertIn("cw_status", str(caught.exception))

    def test_the_layout_at_the_root(self) -> None:
        found = self.library("cw_status")
        self.assertEqual(mb_libs.library_dirs(self.start, ("cw_status",)), [found])

    def test_a_library_past_the_bound_is_not_found(self) -> None:
        start = self.root / "a/menubar/src/mb_libs.py"
        self.library("signed_app")
        with self.assertRaises(ImportError) as caught:
            mb_libs.library_dirs(start, ("signed_app",))
        self.assertIn("signed_app", str(caught.exception))

    def test_signed_app_folder_finds_the_real_one(self) -> None:
        folder = mb_libs.signed_app_folder(_SRC)
        self.assertTrue((folder / "signed_app.py").is_file())


class InstallTest(TreeCase):
    """install puts each folder on sys.path once, right after the tool's own src/."""

    def test_folders_go_after_the_own_src_entry(self) -> None:
        first = self.library("one")
        second = self.library("two")
        own = str(self.start.parent)
        with mock.patch.object(sys, "path", ["x", own, "y"]):
            mb_libs.install(self.start, ("one", "two"))
            self.assertEqual(sys.path, ["x", own, str(first), str(second), "y"])

    def test_without_an_own_src_entry_they_go_first(self) -> None:
        first = self.library("one")
        with mock.patch.object(sys, "path", ["x"]):
            mb_libs.install(self.start, ("one",))
            self.assertEqual(sys.path, [str(first), "x"])

    def test_a_folder_already_on_the_path_stays_where_it_is(self) -> None:
        first = self.library("one")
        with mock.patch.object(sys, "path", ["x", str(first)]):
            mb_libs.install(self.start, ("one",))
            self.assertEqual(sys.path, ["x", str(first)])

    def test_a_missing_library_changes_nothing(self) -> None:
        self.library("one")
        with mock.patch.object(sys, "path", ["x"]):
            with self.assertRaises(ImportError):
                mb_libs.install(self.start, ("one", "absent"))
            self.assertEqual(sys.path, ["x"])


class BootstrapTest(unittest.TestCase):
    """Importing the tool puts every library it imports on sys.path."""

    def test_the_libraries_import(self) -> None:
        import app_bundle  # noqa: F401 - the import is the assertion
        import atomic_write  # noqa: F401 - the import is the assertion
        import cw_status  # noqa: F401 - the import is the assertion
        import launchd_agent  # noqa: F401 - the import is the assertion
        import swgate_signing  # noqa: F401 - the import is the assertion

    def test_the_list_names_signed_app_launchd_agent_and_cw_status(self) -> None:
        for name in ("signed_app", "launchd_agent", "cw_status"):
            with self.subTest(name=name):
                self.assertIn(name, mb_libs.LIBRARIES)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()

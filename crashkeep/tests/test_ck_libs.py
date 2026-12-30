"""Tests for ck_libs: the bounded library lookup.

Each invented layout is built from the module's own `CONTAINERS` and `ANCESTORS_SEARCHED`,
so the suite holds both in the author's source tree and in the published layout, whose
export narrows the two.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

import ck_libs


def _make_lib(root: Path, container: str, name: str) -> Path:
    """Create a library folder holding an empty `<name>.py` under `root/container`."""
    folder = root / container / name
    folder.mkdir(parents=True)
    (folder / f"{name}.py").write_text("", encoding="utf-8", newline="\n")
    return folder


class LibraryDirsTest(unittest.TestCase):
    """library_dirs, against an invented tree as deep as the search reaches."""

    def setUp(self) -> None:
        """Lay out a start file whose last searched ancestor is a temporary root."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "top" / "root"
        depth = ck_libs.ANCESTORS_SEARCHED - 1
        self.start = self.root.joinpath(*["d"] * depth) / "ck_libs.py"
        self.start.parent.mkdir(parents=True)

    def test_finds_a_library_in_each_container_of_the_last_ancestor(self) -> None:
        for container in ck_libs.CONTAINERS:
            with self.subTest(container=container):
                lib = _make_lib(self.root, container, f"alpha{len(container)}")
                self.assertEqual(ck_libs.library_dirs(self.start, (lib.name,)), [lib])

    def test_a_missing_library_raises_import_error_naming_it(self) -> None:
        with self.assertRaisesRegex(ImportError, "'alpha'"):
            ck_libs.library_dirs(self.start, ("alpha",))

    def test_nothing_above_the_last_ancestor_is_searched(self) -> None:
        for container in ck_libs.CONTAINERS:
            _make_lib(self.root.parent, container, "alpha")
        with self.assertRaises(ImportError):
            ck_libs.library_dirs(self.start, ("alpha",))

    def test_the_search_stops_after_the_ancestor_bound(self) -> None:
        _make_lib(self.root, ck_libs.CONTAINERS[0], "alpha")
        bound = ck_libs.ANCESTORS_SEARCHED - 1
        with self.assertRaises(ImportError):
            ck_libs.library_dirs(self.start, ("alpha",), ancestors=bound)

    def test_the_real_libraries_are_found_from_the_real_module(self) -> None:
        """Every name in LIBRARIES resolves from where ck_libs actually lives."""
        found = ck_libs.library_dirs(Path(ck_libs.__file__).resolve())
        self.assertEqual([folder.name for folder in found], list(ck_libs.LIBRARIES))

    def test_cw_status_is_found_beside_cw_launcher(self) -> None:
        """The shared status module is a sibling of the launcher loader, in the source layout."""
        names = list(ck_libs.LIBRARIES)
        self.assertEqual(names[names.index("cw_launcher") + 1], "cw_status")
        found = ck_libs.library_dirs(
            Path(ck_libs.__file__).resolve(), ("cw_launcher", "cw_status")
        )
        self.assertEqual(found[1], found[0].parent / "cw_status")

    def test_cw_devices_is_found_beside_cw_status(self) -> None:
        """The shared devices folder's module is a sibling of the status module."""
        names = list(ck_libs.LIBRARIES)
        self.assertEqual(names[names.index("cw_status") + 1], "cw_devices")
        found = ck_libs.library_dirs(
            Path(ck_libs.__file__).resolve(), ("cw_status", "cw_devices")
        )
        self.assertEqual(found[1], found[0].parent / "cw_devices")

    def test_the_real_bound_is_exact(self) -> None:
        """One ancestor fewer misses the libraries: the bound has no margin to search."""
        with self.assertRaises(ImportError):
            ck_libs.library_dirs(
                Path(ck_libs.__file__).resolve(),
                ancestors=ck_libs.ANCESTORS_SEARCHED - 1,
            )


class InstallTest(unittest.TestCase):
    """install puts each library folder on sys.path once, ahead of site-packages."""

    def setUp(self) -> None:
        """Lay out two libraries, and a sys.path holding src/ and a site-packages."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "top" / "root"
        depth = ck_libs.ANCESTORS_SEARCHED - 1
        self.start = root.joinpath(*["d"] * depth) / "ck_libs.py"
        self.start.parent.mkdir(parents=True)
        container = ck_libs.CONTAINERS[0]
        self.libs = (
            str(_make_lib(root, container, "alpha")),
            str(_make_lib(root, container, "beta")),
        )
        self.src = str(self.start.parent)
        self.site = str(root / "site-packages")
        saved = list(sys.path)
        self.addCleanup(sys.path.__setitem__, slice(None), saved)

    def test_install_puts_the_folders_right_after_its_own_src_entry(self) -> None:
        # Appended, a same-named module in site-packages would shadow the copy found here.
        sys.path[:] = ["first", self.src, self.site]
        ck_libs.install(self.start, ("alpha", "beta"))
        self.assertEqual(sys.path, ["first", self.src, *self.libs, self.site])

    def test_install_without_its_src_entry_puts_the_folders_first(self) -> None:
        sys.path[:] = [self.site]
        ck_libs.install(self.start, ("alpha", "beta"))
        self.assertEqual(sys.path, [*self.libs, self.site])

    def test_install_adds_each_folder_once(self) -> None:
        sys.path[:] = [self.src, self.site]
        ck_libs.install(self.start, ("alpha", "beta"))
        ck_libs.install(self.start, ("alpha", "beta"))
        self.assertEqual(sys.path, [self.src, *self.libs, self.site])

    def test_install_of_a_missing_library_changes_nothing(self) -> None:
        sys.path[:] = [self.src, self.site]
        with self.assertRaises(ImportError):
            ck_libs.install(self.start, ("alpha", "gamma"))
        self.assertEqual(sys.path, [self.src, self.site])


if __name__ == "__main__":
    unittest.main()

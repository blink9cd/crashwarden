"""Tests for cs_libs: the bounded library lookup, against invented layouts only.

Each invented tree is as deep as the module's own `ANCESTORS_SEARCHED` reaches, so the suite
holds both in the author's source tree and in the published layout, whose export narrows it.
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

import cs_libs
from cs_libs import Libraries

#: The entries found from the suite folder, beside crashsieve, rather than at the root.
SIBLINGS = ("ips_parse", "cw_launcher", "cw_status", "cw_agent", "cw_windows")


def _start(root: Path) -> Path:
    """A start file whose last searched ancestor is `root`, its folder created."""
    start = root.joinpath(*["d"] * (cs_libs.ANCESTORS_SEARCHED - 1)) / "cs_libs.py"
    start.parent.mkdir(parents=True)
    return start


def _make_lib(root: Path, rel: str, name: str) -> Path:
    """Create the folder `root/rel` holding an empty `<name>.py`, and return it."""
    folder = root / rel
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{name}.py").write_text("", encoding="utf-8", newline="\n")
    return folder


class LibraryDirsTest(unittest.TestCase):
    """library_dirs, against an invented tree as deep as the search reaches."""

    def setUp(self) -> None:
        """Lay out a start file whose last searched ancestor is a temporary root."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "top" / "root"
        self.start = _start(self.root)

    def test_finds_a_library_under_utilities_at_the_repository_root(self) -> None:
        lib = _make_lib(self.root, "utilities/alpha", "alpha")
        got = cs_libs.library_dirs(self.start, (("alpha", ("utilities/alpha",)),))
        self.assertEqual(got, [lib])

    def test_finds_a_library_in_a_tools_src_folder(self) -> None:
        lib = _make_lib(self.root, "utilities/scrub/src", "parse")
        got = cs_libs.library_dirs(self.start, (("parse", ("utilities/scrub/src",)),))
        self.assertEqual(got, [lib])

    def test_finds_a_library_in_a_later_candidate(self) -> None:
        lib = _make_lib(self.root, "second/beta", "beta")
        libraries = (("beta", ("first/beta", "second/beta")),)
        self.assertEqual(cs_libs.library_dirs(self.start, libraries), [lib])

    def test_the_first_candidate_wins_when_both_hold_the_library(self) -> None:
        first = _make_lib(self.root, "first/beta", "beta")
        _make_lib(self.root, "second/beta", "beta")
        libraries = (("beta", ("first/beta", "second/beta")),)
        self.assertEqual(cs_libs.library_dirs(self.start, libraries), [first])

    def test_the_nearest_ancestor_wins(self) -> None:
        near = _make_lib(self.start.parents[1], "lib/gamma", "gamma")
        _make_lib(self.root, "lib/gamma", "gamma")
        got = cs_libs.library_dirs(self.start, (("gamma", ("lib/gamma",)),))
        self.assertEqual(got, [near])

    def test_a_folder_without_the_module_file_is_skipped(self) -> None:
        (self.start.parents[1] / "lib" / "gamma").mkdir(parents=True)
        lib = _make_lib(self.root, "lib/gamma", "gamma")
        got = cs_libs.library_dirs(self.start, (("gamma", ("lib/gamma",)),))
        self.assertEqual(got, [lib])

    def test_returns_one_folder_per_library_in_order(self) -> None:
        alpha = _make_lib(self.root, "utilities/alpha", "alpha")
        beta = _make_lib(self.root, "utilities/beta", "beta")
        libraries = (("beta", ("utilities/beta",)), ("alpha", ("utilities/alpha",)))
        self.assertEqual(cs_libs.library_dirs(self.start, libraries), [beta, alpha])

    def test_a_missing_library_raises_import_error_naming_it(self) -> None:
        _make_lib(self.root, "utilities/alpha", "alpha")
        libraries = (("alpha", ("utilities/alpha",)), ("delta", ("utilities/delta",)))
        with self.assertRaisesRegex(ImportError, "'delta'"):
            cs_libs.library_dirs(self.start, libraries)

    def test_the_search_stops_after_the_ancestor_bound(self) -> None:
        _make_lib(self.root, "utilities/alpha", "alpha")
        libraries = (("alpha", ("utilities/alpha",)),)
        bound = cs_libs.ANCESTORS_SEARCHED
        self.assertTrue(cs_libs.library_dirs(self.start, libraries, ancestors=bound))
        with self.assertRaisesRegex(ImportError, f"within {bound - 1} folders"):
            cs_libs.library_dirs(self.start, libraries, ancestors=bound - 1)

    def test_nothing_above_the_last_ancestor_is_searched(self) -> None:
        _make_lib(self.root.parent, "alpha", "alpha")
        with self.assertRaises(ImportError):
            cs_libs.library_dirs(self.start, (("alpha", ("alpha",)),))

    def test_the_real_bound_is_exact(self) -> None:
        """One ancestor fewer misses the libraries: the bound has no margin to search."""
        start = Path(cs_libs.__file__).resolve()
        self.assertTrue(cs_libs.library_dirs(start))
        with self.assertRaises(ImportError):
            cs_libs.library_dirs(start, ancestors=cs_libs.ANCESTORS_SEARCHED - 1)


class InstallTest(unittest.TestCase):
    """install puts each library folder on sys.path once, ahead of site-packages."""

    def setUp(self) -> None:
        """Lay out a temporary tree as deep as the search, and restore sys.path afterwards."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "top" / "root"
        self.start = _start(self.root)
        self.src = str(self.start.parent)
        self.site = str(self.root / "site-packages")
        saved = list(sys.path)
        self.addCleanup(sys.path.__setitem__, slice(None), saved)

    def _two(self) -> tuple[Libraries, list[str]]:
        """Two invented libraries, and their folders in table order."""
        alpha = _make_lib(self.root, "utilities/alpha", "alpha")
        beta = _make_lib(self.root, "utilities/beta", "beta")
        libraries = (("alpha", ("utilities/alpha",)), ("beta", ("utilities/beta",)))
        return libraries, [str(alpha), str(beta)]

    def test_install_puts_the_folders_right_after_its_own_src_entry(self) -> None:
        # Appended, a same-named module in site-packages would shadow the copy found here.
        libraries, folders = self._two()
        sys.path[:] = ["first", self.src, self.site]
        cs_libs.install(self.start, libraries)
        self.assertEqual(sys.path, ["first", self.src, *folders, self.site])

    def test_install_without_its_src_entry_puts_the_folders_first(self) -> None:
        libraries, folders = self._two()
        sys.path[:] = [self.site]
        cs_libs.install(self.start, libraries)
        self.assertEqual(sys.path, [*folders, self.site])

    def test_install_adds_each_folder_once(self) -> None:
        libraries, folders = self._two()
        sys.path[:] = [self.src, self.site]
        cs_libs.install(self.start, libraries)
        cs_libs.install(self.start, libraries)
        self.assertEqual(sys.path, [self.src, *folders, self.site])

    def test_install_leaves_a_folder_already_on_the_path_where_it_is(self) -> None:
        alpha = _make_lib(self.root, "utilities/alpha", "alpha")
        sys.path.insert(0, str(alpha))
        cs_libs.install(self.start, (("alpha", ("utilities/alpha",)),))
        self.assertEqual(sys.path.index(str(alpha)), 0)
        self.assertEqual(sys.path.count(str(alpha)), 1)

    def test_install_of_a_missing_library_changes_nothing(self) -> None:
        before = list(sys.path)
        with self.assertRaises(ImportError):
            cs_libs.install(self.start, (("alpha", ("utilities/alpha",)),))
        self.assertEqual(sys.path, before)


class LibrariesTableTest(unittest.TestCase):
    """The shape of the real LIBRARIES table, without touching the real tree."""

    def test_every_library_has_a_relative_candidate(self) -> None:
        for name, candidates in cs_libs.LIBRARIES:
            with self.subTest(name=name):
                self.assertTrue(candidates)
                for relative in candidates:
                    self.assertFalse(Path(relative).is_absolute())

    def test_ips_parse_is_looked_up_in_the_sibling_ips_scrub_command(self) -> None:
        # Relative to the suite folder, so the lookup holds in the source tree and in
        # the published layout alike.
        table = dict(cs_libs.LIBRARIES)
        self.assertEqual(table["ips_parse"], ("ips_scrub/src",))
        # The launcher loader is the suite's own sibling folder, in both layouts alike.
        self.assertEqual(table["cw_launcher"], ("cw_launcher",))
        # The shared status module sits beside it, found the same way.
        self.assertEqual(table["cw_status"], ("cw_status",))
        self.assertEqual(
            [name for name, _ in cs_libs.LIBRARIES],
            [
                "stdio_utf8",
                "help_formatter",
                "atomic_write",
                "ips_parse",
                "run_lock",
                "bounded_run",
                "os_schedule_gen",
                "cw_launcher",
                "cw_status",
                "cw_agent",
                "cw_windows",
                "status_report",
                "launchd_agent",
                "scratch_layout",
                "desktop_notify",
                "schtasks_agent",
                "agent_scheduler",
                "tray_kit",
            ],
        )

    def test_the_real_table_resolves_in_an_invented_tree_of_its_layout(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "top" / "root"
        start = _start(root)
        # Each shared library sits in its first candidate under the last ancestor searched,
        # and ips_parse in the folder holding crashsieve, as in both real layouts.
        suite = start.parents[2]
        expected = [
            _make_lib(suite if name in SIBLINGS else root, rel[0], name)
            for name, rel in cs_libs.LIBRARIES
        ]
        self.assertEqual(cs_libs.library_dirs(start), expected)

    def test_the_real_table_resolves_in_an_invented_export(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        # Nested two folders down, so the search reads nothing outside the temporary folder.
        root = Path(tmp.name) / "a" / "export"
        start = root / "crashsieve" / "src" / "cs_libs.py"
        # The published layout has no utilities/ folder: each shared library sits flat at
        # the root, and ips_scrub sits beside crashsieve, as in the source tree.
        expected = [
            _make_lib(root, rel[0] if name in SIBLINGS else name, name)
            for name, rel in cs_libs.LIBRARIES
        ]
        self.assertEqual(cs_libs.library_dirs(start), expected)


if __name__ == "__main__":
    unittest.main()

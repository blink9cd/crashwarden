"""Tests for `--mode page`, through crashsieve.main and a fake Host.

Reports, the store and the state are invented under a temporary folder. The Host's script
sits in that folder too, so the page looks for its siblings there, finds none, and runs no
real status; launchd's answer is stubbed.
"""

from __future__ import annotations

import contextlib
import io
import stat
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_page_build  # noqa: E402 - needs the library path installed above
import cs_page_mark  # noqa: E402 - as above
import cs_page_modes  # noqa: E402 - as above
import launchd_agent  # noqa: E402 - as above
from _cs_cli_harness import CliCase  # noqa: E402 - as above
from cs_page_build import BuiltPage  # noqa: E402 - as above
from cs_page_render import PAGE_OPENING  # noqa: E402 - as above
from cs_tray import TRAY_OPENING  # noqa: E402 - as above
from cs_waiting import WAITING_OPENING  # noqa: E402 - as above

_FOREIGN = "<!doctype html>\n<p>an invented page someone else wrote</p>\n"


def _no_run(argv: object, timeout: float) -> None:
    """A runner that must never be reached: the siblings are absent."""
    raise AssertionError(f"a sibling status ran: {argv!r} {timeout}")


class PageModeTest(CliCase):
    """--mode page."""

    def setUp(self) -> None:
        """Point the Host's script into the temporary folder and stub the seams."""
        super().setUp()
        self.host = replace(
            self.host, script=self.root / "crashsieve" / "crashsieve.py"
        )
        for target, name, value in (
            (cs_page_build, "real_run", _no_run),
            (
                launchd_agent,
                "print_service",
                lambda ctl, label: launchd_agent.ServicePrint(
                    launchd_agent.AgentState.ABSENT, "", ""
                ),
            ),
        ):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def page(self, *extra: str) -> int:
        """Run page over the invented reports into this case's state folder."""
        return self.main(
            "--mode",
            "page",
            "--path",
            str(self.reports),
            "--state",
            str(self.state),
            *extra,
        )

    def test_the_constants(self) -> None:
        self.assertEqual(cs_page_modes.PAGE, "page")
        self.assertEqual(cs_page_modes.MODES, ("page",))
        self.assertEqual(set(cs_page_modes.HANDLERS), {"page"})

    def favicon_at(self, path: Path) -> None:
        """Point the favicon at `path` for this test, with the cached read cleared."""
        cs_page_mark.favicon_href.cache_clear()
        self.addCleanup(cs_page_mark.favicon_href.cache_clear)
        patcher = mock.patch.object(cs_page_mark, "FAVICON_FILE", path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def assert_refused_for_the_favicon(self, path: Path) -> None:
        """page exits 2, names the favicon file on stderr, and writes no page."""
        self.assertEqual(self.page(), 2)
        err = self.err.getvalue()
        self.assertTrue(str(path) in err or repr(str(path)) in err, err)
        self.assertFalse((self.state / "sweep.html").exists())

    def test_a_missing_favicon_file_exits_2(self) -> None:
        missing = self.root / "absent" / "app-icon-small.svg"
        self.favicon_at(missing)
        self.assert_refused_for_the_favicon(missing)

    def test_a_favicon_file_that_is_not_utf8_exits_2(self) -> None:
        latin = self.root / "app-icon-small.svg"
        latin.write_bytes(b"<svg>\xff\xfe</svg>")
        self.favicon_at(latin)
        self.assert_refused_for_the_favicon(latin)

    def test_page_writes_the_default_page_privately(self) -> None:
        self.assertEqual(self.page(), 0, self.err.getvalue())
        path = self.state / "sweep.html"
        self.assertTrue(path.read_text("utf-8").startswith(PAGE_OPENING))
        self.assertIn(f"page written: {path}", self.out.getvalue())
        waiting = self.state / "waiting.json"
        self.assertTrue(waiting.read_text("ascii").startswith(WAITING_OPENING))
        self.assertIn(f"waiting list written: {waiting}", self.out.getvalue())
        tray_file = self.state / "tray.json"
        self.assertTrue(tray_file.read_text("ascii").startswith(TRAY_OPENING))
        self.assertIn(f"tray file written: {tray_file}", self.out.getvalue())
        if sys.platform != "win32":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(self.state.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(waiting.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(tray_file.stat().st_mode), 0o600)

    def test_page_reads_a_named_store(self) -> None:
        self.write_store((self.first,))
        self.assertEqual(self.page("--store", str(self.store)), 0, self.err.getvalue())
        page = (self.state / "sweep.html").read_text("utf-8")
        self.assertIn("an invented overflow", page)

    def test_the_record_command_names_the_store_the_page_read(self) -> None:
        self.write_store((self.first,))
        self.assertEqual(self.page("--store", str(self.store)), 0, self.err.getvalue())
        page = (self.state / "sweep.html").read_text("utf-8")
        self.assertIn(f"--store &#x27;{self.store.absolute()}&#x27;", page)

    def test_a_page_with_no_store_has_the_store_placeholder(self) -> None:
        self.assertEqual(self.page(), 0, self.err.getvalue())
        page = (self.state / "sweep.html").read_text("utf-8")
        self.assertIn("--store &#x27;&lt;store&gt;&#x27;", page)

    def test_a_bad_store_exits_2(self) -> None:
        self.store.write_text("not = [valid", encoding="utf-8", newline="\n")
        self.assertEqual(self.page("--store", str(self.store)), 2)
        self.assertFalse((self.state / "sweep.html").exists())

    def test_to_writes_the_named_page(self) -> None:
        target = self.root / "out" / "page.html"
        target.parent.mkdir()
        self.assertEqual(self.page("--to", str(target)), 0, self.err.getvalue())
        self.assertTrue(target.read_text("utf-8").startswith(PAGE_OPENING))
        self.assertIn(f"page written: {target}", self.out.getvalue())
        waiting = target.parent / "waiting.json"
        self.assertTrue(waiting.read_text("ascii").startswith(WAITING_OPENING))
        self.assertIn(f"waiting list written: {waiting}", self.out.getvalue())
        if sys.platform != "win32":
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(waiting.stat().st_mode), 0o600)
        self.assertFalse((self.state / "sweep.html").exists())
        self.assertFalse((self.state / "waiting.json").exists())
        self.assertFalse((self.state / "tray.json").exists())
        self.assertFalse((target.parent / "tray.json").exists())

    def test_to_beside_a_foreign_waiting_file_exits_2_and_writes_nothing(self) -> None:
        target = self.root / "out" / "page.html"
        target.parent.mkdir()
        foreign = target.parent / "waiting.json"
        foreign.write_text(_FOREIGN, encoding="utf-8", newline="\n")
        self.assertEqual(self.page("--to", str(target)), 2)
        self.assertIn("does not begin with", self.err.getvalue())
        self.assertFalse(target.exists())
        self.assertEqual(foreign.read_text("utf-8"), _FOREIGN)

    def test_a_default_waiting_link_exits_2_and_writes_nothing(self) -> None:
        self.state.mkdir(parents=True, mode=0o700)
        real = self.root / "real.json"
        real.write_text(_FOREIGN, encoding="utf-8", newline="\n")
        (self.state / "waiting.json").symlink_to(real)
        self.assertEqual(self.page(), 2)
        self.assertIn("not a regular file", self.err.getvalue())
        self.assertFalse((self.state / "sweep.html").exists())
        self.assertEqual(real.read_text("utf-8"), _FOREIGN)

    def test_the_waiting_list_is_checked_again_right_before_its_write(self) -> None:
        target = self.root / "late.html"
        waiting = self.root / "waiting.json"
        real_build = cs_page_build.build_page

        def build_then_plant(*args: object, **kwargs: object) -> BuiltPage:
            built = real_build(*args, **kwargs)  # type: ignore[arg-type]  # passes through
            waiting.write_text(_FOREIGN, encoding="utf-8", newline="\n")
            return built

        with mock.patch.object(cs_page_modes, "build_page", build_then_plant):
            self.assertEqual(self.page("--to", str(target)), 2)
        self.assertEqual(waiting.read_text("utf-8"), _FOREIGN)
        # The page goes first, so it was written before the list was refused.
        self.assertTrue(target.read_text("utf-8").startswith(PAGE_OPENING))

    def test_to_inside_a_work_tree_exits_2(self) -> None:
        tree = self.root / "tree"
        (tree / ".git").mkdir(parents=True)
        target = tree / "page.html"
        self.assertEqual(self.page("--to", str(target)), 2)
        self.assertIn("git work tree", self.err.getvalue())
        self.assertFalse(target.exists())

    def test_a_default_page_inside_a_work_tree_exits_2(self) -> None:
        tree = self.root / "tree"
        (tree / ".git").mkdir(parents=True)
        self.state = tree / "state"
        self.assertEqual(self.page(), 2)
        self.assertIn("git work tree", self.err.getvalue())
        # Refused before the state folder is made, so nothing lands in the tree.
        self.assertFalse(self.state.exists())

    def test_to_over_a_foreign_file_exits_2_and_leaves_it(self) -> None:
        target = self.root / "foreign.html"
        target.write_text(_FOREIGN, encoding="utf-8", newline="\n")
        self.assertEqual(self.page("--to", str(target)), 2)
        self.assertIn("sweep page's opening", self.err.getvalue())
        self.assertEqual(target.read_text("utf-8"), _FOREIGN)

    def test_to_in_a_missing_folder_exits_2(self) -> None:
        target = self.root / "absent" / "page.html"
        self.assertEqual(self.page("--to", str(target)), 2)
        self.assertFalse(target.parent.exists())

    def test_no_archive_exits_2(self) -> None:
        # No --path, and the case's environment names no crashkeep config.
        code = self.main("--mode", "page", "--state", str(self.state))
        self.assertEqual(code, 2)
        self.assertIn("page needs --path", self.err.getvalue())
        self.assertFalse((self.state / "sweep.html").exists())

    def test_a_missing_named_store_exits_2(self) -> None:
        absent = self.root / "absent.toml"
        self.assertEqual(self.page("--store", str(absent)), 2)
        self.assertIn(f"the store {absent} is missing", self.err.getvalue())
        self.assertFalse((self.state / "sweep.html").exists())

    def test_a_missing_archive_exits_2(self) -> None:
        absent = self.root / "absent-reports"
        code = self.main(
            "--mode", "page", "--path", str(absent), "--state", str(self.state)
        )
        self.assertEqual(code, 2)
        # A --path the person named is not an archive, so the line names only the path.
        self.assertIn(f"crashsieve: {absent} does not exist\n", self.err.getvalue())
        self.assertNotIn("archive", self.err.getvalue())
        self.assertFalse((self.state / "sweep.html").exists())

    def test_to_is_checked_before_the_store_is_read(self) -> None:
        target = self.root / "foreign.html"
        target.write_text(_FOREIGN, encoding="utf-8", newline="\n")
        self.store.write_text("not = [valid", encoding="utf-8", newline="\n")
        self.assertEqual(self.page("--store", str(self.store), "--to", str(target)), 2)
        self.assertIn("sweep page's opening", self.err.getvalue())

    def test_to_is_checked_again_right_before_the_write(self) -> None:
        target = self.root / "late.html"
        real_build = cs_page_build.build_page

        def build_then_plant(*args: object, **kwargs: object) -> BuiltPage:
            built = real_build(*args, **kwargs)  # type: ignore[arg-type]  # passes through
            target.write_text(_FOREIGN, encoding="utf-8", newline="\n")
            return built

        with mock.patch.object(cs_page_modes, "build_page", build_then_plant):
            self.assertEqual(self.page("--to", str(target)), 2)
        self.assertEqual(target.read_text("utf-8"), _FOREIGN)

    def test_to_over_its_own_earlier_page_rewrites_it(self) -> None:
        target = self.root / "again.html"
        self.assertEqual(self.page("--to", str(target)), 0, self.err.getvalue())
        target.chmod(0o644)
        self.assertEqual(self.page("--to", str(target)), 0, self.err.getvalue())
        if sys.platform != "win32":
            self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
        self.assertTrue(target.read_text("utf-8").startswith(PAGE_OPENING))


class IconModeGoneTest(CliCase):
    """--mode icon and --out are gone: the app's icon drawings live in menubar/icon/ now."""

    def test_icon_is_not_a_mode(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            with self.assertRaises(SystemExit) as stopped:
                self.main("--mode", "icon")
        self.assertEqual(stopped.exception.code, 2)
        self.assertIn("invalid choice: 'icon'", stderr.getvalue())

    def test_out_is_not_an_option(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            with self.assertRaises(SystemExit) as stopped:
                self.main("--mode", "page", "--out", str(self.root / "t.svg"))
        self.assertEqual(stopped.exception.code, 2)
        self.assertIn("unrecognized arguments: --out", stderr.getvalue())


if __name__ == "__main__":  # pragma: no cover - the suite is run by unittest discovery
    unittest.main()

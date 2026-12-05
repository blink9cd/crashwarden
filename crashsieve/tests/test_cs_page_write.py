"""Tests for cs_page_write: where the sweep page may land, and its atomic private write.

Every target is built in a temporary folder; no test writes anywhere else.
"""

from __future__ import annotations

import os
import stat
import sys
import tempfile
import threading
import unittest
from collections.abc import Callable
from pathlib import Path
from unittest import mock

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_page_write  # noqa: E402 - needs the library path installed above
from cs_page_render import PAGE_OPENING  # noqa: E402 - as above
from cs_page_write import PageTargetError  # noqa: E402 - as above

#: A page body after the fixed opening; any text will do.
_BODY = "<body>an invented page</body>\n"
#: The stable opening of a page written before the favicon: a later policy directive must
#: go after the style hash, so a page this build wrote is still one the next may replace.
_PRE_FAVICON_OPENING = (
    "<!doctype html>\n"
    '<html lang="en">\n'
    "<head>\n"
    '<meta charset="utf-8">\n'
    '<meta http-equiv="Content-Security-Policy" '
    "content=\"default-src 'none'; style-src 'sha256-"
)
#: How long a check may take before the test calls it hung; a prompt refusal takes
#: milliseconds, so this bounds a regression without slowing a pass.
_HANG_BOUND_SECONDS = 10.0


class TargetCase(unittest.TestCase):
    """A temporary folder outside any git work tree."""

    def setUp(self) -> None:
        """Make the folder, resolved so a symlinked temp root reads as itself."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.target = self.root / cs_page_write.PAGE_NAME

    def assert_refused(self, path: Path, reason: str) -> None:
        """`check_target(path)` refuses, naming `reason`."""
        with self.assertRaises(PageTargetError) as caught:
            cs_page_write.check_target(path)
        self.assertIn(reason, str(caught.exception))


class ConstantsTest(TargetCase):
    """The page's name, mode and default place."""

    def test_the_constants(self) -> None:
        self.assertEqual(cs_page_write.PAGE_NAME, "sweep.html")
        self.assertEqual(cs_page_write.PAGE_MODE, 0o600)

    def test_the_default_page_is_in_the_state_folder(self) -> None:
        self.assertEqual(cs_page_write.default_page(self.root), self.target)

    def test_a_target_error_is_an_os_error(self) -> None:
        self.assertTrue(issubclass(PageTargetError, OSError))


class WorkTreeTest(TargetCase):
    """`inside_work_tree`: a `.git` folder or file at the path or any ancestor."""

    def test_a_plain_folder_is_not_a_work_tree(self) -> None:
        self.assertFalse(cs_page_write.inside_work_tree(self.root))

    def test_a_git_folder_makes_a_work_tree(self) -> None:
        (self.root / ".git").mkdir()
        self.assertTrue(cs_page_write.inside_work_tree(self.root))

    def test_a_git_file_makes_a_work_tree(self) -> None:
        # A linked worktree's `.git` is a file naming its git dir.
        (self.root / ".git").write_text(
            "gitdir: elsewhere\n", encoding="utf-8", newline="\n"
        )
        self.assertTrue(cs_page_write.inside_work_tree(self.root))

    def test_an_ancestor_work_tree_counts(self) -> None:
        (self.root / ".git").mkdir()
        deep = self.root / "a" / "b"
        deep.mkdir(parents=True)
        self.assertTrue(cs_page_write.inside_work_tree(deep))

    def test_a_symlinked_folder_into_a_work_tree_counts(self) -> None:
        tree = self.root / "tree"
        (tree / ".git").mkdir(parents=True)
        (tree / "inner").mkdir()
        link = self.root / "link"
        link.symlink_to(tree / "inner")
        self.assertTrue(cs_page_write.inside_work_tree(link))


class CheckDefaultTest(TargetCase):
    """`check_default`: the default page refuses a state folder in a work tree too."""

    def test_a_state_folder_outside_a_work_tree_passes(self) -> None:
        cs_page_write.check_default(self.root / "state" / "sweep.html")

    def test_a_state_folder_inside_a_work_tree_is_refused(self) -> None:
        (self.root / ".git").mkdir()
        page = self.root / "state" / "sweep.html"
        with self.assertRaisesRegex(PageTargetError, "inside a git work tree"):
            cs_page_write.check_default(page)
        self.assertFalse(page.parent.exists())


class CheckTargetTest(TargetCase):
    """Each refusal of `--to`, and the two targets it allows."""

    def test_a_target_in_a_work_tree_is_refused(self) -> None:
        (self.root / ".git").mkdir()
        self.assert_refused(self.target, "git work tree")

    def test_a_target_in_a_linked_worktree_is_refused(self) -> None:
        (self.root / ".git").write_text(
            "gitdir: elsewhere\n", encoding="utf-8", newline="\n"
        )
        self.assert_refused(self.target, "git work tree")

    def test_a_missing_folder_is_refused_and_not_created(self) -> None:
        missing = self.root / "absent"
        self.assert_refused(missing / "page.html", "is not an existing folder")
        self.assertFalse(missing.exists())

    def test_a_parent_that_is_a_file_is_refused(self) -> None:
        parent = self.root / "plain"
        parent.write_text("x", encoding="utf-8", newline="\n")
        self.assert_refused(parent / "page.html", "is not an existing folder")

    def test_a_symlink_target_is_refused(self) -> None:
        real = self.root / "real.html"
        real.write_text(PAGE_OPENING + _BODY, encoding="utf-8", newline="\n")
        self.target.symlink_to(real)
        self.assert_refused(self.target, "not a regular file")

    def test_a_dangling_symlink_target_is_refused(self) -> None:
        self.target.symlink_to(self.root / "nowhere.html")
        self.assert_refused(self.target, "not a regular file")

    def test_a_folder_target_is_refused(self) -> None:
        self.target.mkdir()
        self.assert_refused(self.target, "not a regular file")

    def test_a_foreign_file_is_refused(self) -> None:
        self.target.write_text(
            "<!doctype html>\n<p>someone else's</p>\n", encoding="utf-8", newline="\n"
        )
        self.assert_refused(self.target, "does not begin with the sweep page's opening")

    def test_a_short_foreign_file_is_refused(self) -> None:
        self.target.write_bytes(b"")
        self.assert_refused(self.target, "does not begin with the sweep page's opening")

    def test_an_absent_target_passes(self) -> None:
        cs_page_write.check_target(self.target)

    def test_an_earlier_page_passes(self) -> None:
        self.target.write_text(PAGE_OPENING + _BODY, encoding="utf-8", newline="\n")
        cs_page_write.check_target(self.target)

    def test_the_stable_opening_ends_before_the_style_hash(self) -> None:
        stable = cs_page_write.STABLE_OPENING
        self.assertTrue(PAGE_OPENING.startswith(stable))
        self.assertTrue(stable.endswith("sha256-"))

    def test_a_page_from_a_build_with_another_style_passes(self) -> None:
        other = cs_page_write.STABLE_OPENING + "AnInventedOtherStyleHash=" + _BODY
        self.target.write_text(other, encoding="utf-8", newline="\n")
        cs_page_write.check_target(self.target)

    def test_a_page_from_the_build_before_the_favicon_passes(self) -> None:
        earlier = _PRE_FAVICON_OPENING + "AnInventedEarlierStyleHash=" + _BODY
        self.target.write_text(earlier, encoding="utf-8", newline="\n")
        cs_page_write.check_target(self.target)

    def test_a_file_whose_stable_opening_differs_is_refused(self) -> None:
        stable = cs_page_write.STABLE_OPENING
        # The policy sits ahead of the hash, so a changed directive changes the prefix.
        altered = stable.replace("default-src", "img-src", 1)
        self.assertNotEqual(altered, stable)
        self.target.write_text(altered + "x=" + _BODY, encoding="utf-8", newline="\n")
        self.assert_refused(self.target, "does not begin with the sweep page's opening")


class SwappedTargetTest(TargetCase):
    """A target swapped after its type checks pass is refused, promptly.

    The attack: someone who can write in the `--to` folder replaces the earlier page with a
    FIFO or a link just after `check_target` has seen a regular file. The swap is made from
    inside the last type check, so it lands exactly in that window.
    """

    def swap_after_type_check(self, plant: Callable[[], None]) -> None:
        """Make `self.target` an earlier page, then `plant` a swap once it is checked."""
        self.target.write_text(PAGE_OPENING + _BODY, encoding="utf-8", newline="\n")
        real_is_file = Path.is_file

        def is_file_then_swap(path: Path) -> bool:
            seen = real_is_file(path)
            if path == self.target:
                path.unlink()
                plant()
            return seen

        patcher = mock.patch.object(Path, "is_file", is_file_then_swap)
        patcher.start()
        self.addCleanup(patcher.stop)

    def check_within_bound(self) -> BaseException | None:
        """Run `check_target` on a thread, failing the test if it does not return in time."""
        outcome: list[BaseException | None] = []

        def run() -> None:
            try:
                cs_page_write.check_target(self.target)
            except PageTargetError as exc:
                outcome.append(exc)
            else:
                outcome.append(None)

        worker = threading.Thread(target=run, daemon=True)
        worker.start()
        worker.join(timeout=_HANG_BOUND_SECONDS)
        if worker.is_alive():
            self.release_reader()
            self.fail("check_target blocked on the swapped-in target")
        return outcome[0]

    def release_reader(self) -> None:
        """Open the FIFO for writing so a blocked reader wakes and the thread ends."""
        if sys.platform == "win32":
            return  # no named pipes there, so nothing can be blocked on one
        fd = os.open(self.target, os.O_WRONLY | os.O_NONBLOCK)
        os.close(fd)

    def test_a_fifo_swapped_in_is_refused_without_waiting(self) -> None:
        # Skipped in the body, not by decorator, so mypy narrows past the platform test.
        if sys.platform == "win32":
            self.skipTest("Windows has no named pipes in the file system")
        self.swap_after_type_check(lambda: os.mkfifo(self.target, 0o600))
        refusal = self.check_within_bound()
        self.assertIsInstance(refusal, PageTargetError)
        self.assertIn("does not begin with the sweep page's opening", str(refusal))

    @unittest.skipUnless(hasattr(os, "O_NOFOLLOW"), "needs O_NOFOLLOW")
    def test_a_link_to_a_page_swapped_in_is_refused_not_followed(self) -> None:
        elsewhere = self.root / "elsewhere.html"
        elsewhere.write_text(PAGE_OPENING + _BODY, encoding="utf-8", newline="\n")
        self.swap_after_type_check(lambda: self.target.symlink_to(elsewhere))
        refusal = self.check_within_bound()
        self.assertIsInstance(refusal, PageTargetError)
        self.assertIn("does not begin with the sweep page's opening", str(refusal))

    def test_a_read_error_during_opening_check_is_refused(self) -> None:
        self.target.write_text(PAGE_OPENING + _BODY, encoding="utf-8", newline="\n")
        with mock.patch.object(
            cs_page_write, "read_head", side_effect=OSError("invented")
        ):
            self.assert_refused(
                self.target, "does not begin with the sweep page's opening"
            )


class WritePageTest(TargetCase):
    """`write_page`: atomic, private, and never through a link."""

    def test_the_page_is_written_private(self) -> None:
        cs_page_write.write_page(self.target, PAGE_OPENING + _BODY)
        self.assertEqual(self.target.read_text("utf-8"), PAGE_OPENING + _BODY)
        if sys.platform != "win32":
            self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o600)

    def test_an_earlier_wider_page_becomes_private(self) -> None:
        self.target.write_text("old", encoding="utf-8", newline="\n")
        self.target.chmod(0o644)
        cs_page_write.write_page(self.target, PAGE_OPENING + _BODY)
        if sys.platform != "win32":
            self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o600)

    def test_a_symlink_is_replaced_not_followed(self) -> None:
        sibling = self.root / "sibling.txt"
        sibling.write_text("left alone", encoding="utf-8", newline="\n")
        self.target.symlink_to(sibling)
        cs_page_write.write_page(self.target, PAGE_OPENING + _BODY)
        self.assertEqual(sibling.read_text("utf-8"), "left alone")
        self.assertFalse(self.target.is_symlink())
        self.assertTrue(self.target.is_file())
        self.assertEqual(self.target.read_text("utf-8"), PAGE_OPENING + _BODY)

    def test_a_missing_parent_is_not_created(self) -> None:
        with self.assertRaises(OSError):
            cs_page_write.write_page(self.root / "absent" / "page.html", _BODY)
        self.assertFalse((self.root / "absent").exists())

    def test_a_recheck_refuses_a_target_that_turned_foreign(self) -> None:
        foreign = "<p>an invented file that appeared after the first check</p>\n"
        self.target.write_text(foreign, encoding="utf-8", newline="\n")
        with self.assertRaises(PageTargetError):
            cs_page_write.write_page(self.target, PAGE_OPENING + _BODY, recheck=True)
        self.assertEqual(self.target.read_text("utf-8"), foreign)
        self.assertEqual(
            sorted(p.name for p in self.root.iterdir()), [self.target.name]
        )

    def test_a_recheck_passes_an_earlier_page(self) -> None:
        self.target.write_text(PAGE_OPENING + "old", encoding="utf-8", newline="\n")
        cs_page_write.write_page(self.target, PAGE_OPENING + _BODY, recheck=True)
        self.assertEqual(self.target.read_text("utf-8"), PAGE_OPENING + _BODY)


if __name__ == "__main__":  # pragma: no cover - the suite is run by unittest discovery
    unittest.main()

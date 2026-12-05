"""mb_status: a file the settings run, judged for whether another user could change it.

The app runs the interpreter and each script the settings name every minute, as the user,
so `status` flags one whose file (through any link) or folder another user owns or the
group or others can write. Every check runs against `_mb_fixtures`' fakes on a temporary
home; an owner other than the test's user is reported by a faked `stat`, since a test
cannot give a file away.
"""

from __future__ import annotations

import os
import stat
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mb_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import mb_status  # noqa: E402 - on sys.path once _mb_fixtures is imported


class NamedFilesTest(unittest.TestCase):
    """Each named file and its folder: the user's or root's, and written by them alone."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)

    def rows(self) -> dict[str, str]:
        """The report's rows, by label."""
        report = mb_status.gather_status(self.kit.host, self.kit.layout)
        return dict(report.rows)

    def reasons(self) -> list[str]:
        """The report's reasons, as `kind: text`."""
        report = mb_status.gather_status(self.kit.host, self.kit.layout)
        return [f"{r.kind}: {r.text}" for r in report.reasons]

    def test_unsafe_files_report_needs_attention_cross_platform(self) -> None:
        self.kit.install_app()
        finding = f"python ({self.kit.python}: its file is writable by group or others)"
        with mock.patch.object(mb_status, "_unsafe_files", return_value=[finding]):
            self.assertEqual(self.rows()["settings"], "names a file others can change")
            self.assertIn(
                f"needs attention: the settings name a file others can change: {finding}",
                self.reasons(),
            )

    @unittest.skipIf(sys.platform == "win32", "POSIX file ownership and modes")
    def test_a_named_file_others_can_change_needs_attention(self) -> None:
        # The app runs each of them every minute, as the user.
        self.kit.install_app()
        for name, path in (
            ("python", self.kit.python),
            ("crashkeep", self.kit.crashkeep),
            ("crashsieve", self.kit.crashsieve),
            ("devicepull", self.kit.devicepull),
            ("menubar", self.kit.menubar),
        ):
            for target, what in ((path, "file"), (path.parent, "folder")):
                with self.subTest(name=name, what=what):
                    mode = stat.S_IMODE(target.stat().st_mode)
                    target.chmod(mode | stat.S_IWOTH)
                    self.assertEqual(
                        self.rows()["settings"], "names a file others can change"
                    )
                    self.assertIn(
                        "needs attention: the settings name a file others can change: "
                        f"{name} ({path}: its {what} is writable by group or others)",
                        self.reasons(),
                    )
                    target.chmod(mode)

    @unittest.skipIf(sys.platform == "win32", "POSIX file ownership and modes")
    def test_a_named_file_another_user_owns_needs_attention(self) -> None:
        self.kit.install_app()
        owner = self.kit.python.stat().st_uid
        real_stat = Path.stat

        def stat_as_other(path: Path, **kwargs: bool) -> object:
            found = real_stat(path, **kwargs)
            if path != self.kit.python:
                return found
            fields = list(found)
            fields[stat.ST_UID] = owner + 1
            return os.stat_result(fields)

        with mock.patch.object(Path, "stat", stat_as_other):
            reasons = self.reasons()
        self.assertIn(
            "needs attention: the settings name a file others can change: "
            f"python ({self.kit.python}: its file is not owned by you)",
            reasons,
        )

    @unittest.skipIf(sys.platform == "win32", "POSIX file ownership and modes")
    def test_a_sticky_folder_others_can_write_is_safe(self) -> None:
        # A sticky folder lets no one but a file's owner rename or replace it.
        self.kit.install_app()
        folder = self.kit.python.parent
        mode = stat.S_IMODE(folder.stat().st_mode)
        folder.chmod(0o1777)
        self.addCleanup(folder.chmod, mode)
        self.assertEqual(self.rows()["settings"], "ok")

    @unittest.skipIf(sys.platform == "win32", "POSIX file ownership and modes")
    def test_a_named_file_root_owns_is_safe(self) -> None:
        # root could change any file anyway: a system interpreter is root's.
        self.kit.install_app()
        real_stat = Path.stat

        def stat_as_root(path: Path, **kwargs: bool) -> object:
            found = real_stat(path, **kwargs)
            if path != self.kit.python:
                return found
            fields = list(found)
            fields[stat.ST_UID] = 0
            return os.stat_result(fields)

        with mock.patch.object(Path, "stat", stat_as_root):
            self.assertEqual(self.rows()["settings"], "ok")

    @unittest.skipIf(sys.platform == "win32", "POSIX file ownership and modes")
    def test_a_named_file_that_cannot_be_checked_needs_attention(self) -> None:
        self.kit.install_app()
        real_stat = Path.stat

        def failing(path: Path, **kwargs: bool) -> object:
            if path == self.kit.crashkeep.parent:
                raise PermissionError("invented")
            return real_stat(path, **kwargs)

        with mock.patch.object(Path, "stat", failing):
            reasons = self.reasons()
        self.assertIn(
            "needs attention: the settings name a file others can change: "
            f"crashkeep ({self.kit.crashkeep}: its folder cannot be checked)",
            reasons,
        )


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()

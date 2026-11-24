#!/usr/bin/env python3
"""Tests for cw_launcher: the exact-layout loader and its three answers.

Every case builds a throwaway checkout in a temporary folder, holding ``.git`` and a
``launcher_client`` at the source tree's layout, and points the module's location into it,
so no case reads the real tree's client or runs the real launcher CLI. The client is a stub
written here, so the suite runs where no real client exists (a published copy); one case
also copies the real client in, and skips where the tree holds none. Each case imports the
client inside a fresh ``sys.modules`` and ``sys.path``, so no case sees another's copy.

The suites in ``tests/`` reuse this file's checkout and are folded into its run by
``load_tests``, so a runner pointed at this file alone reaches them too.

Entry point assumptions: standalone, or discovered by the folder's gate. The insert below
reaches the subject beside this file, never the working directory.
"""

from __future__ import annotations

import importlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE))

import cw_launcher  # noqa: E402 - import follows the sys.path bootstrap above

#: Invented paths: the interpreter, the script and the launcher executable.
PYTHON = "/opt/example/venv/bin/python"
SCRIPT = Path("/opt/example/checkout/projects/crashwarden/crashkeep/crashkeep.py")
LAUNCHER = "/opt/example/data/Example Launcher.app/Contents/MacOS/launcher"
ARGS = ("--mode", "run")
#: The client's module name and its folder in a checkout, as the loader looks for it.
CLIENT = "launcher_client"
CLIENT_DIR = Path("utilities", "stable_launcher", "src")

#: The launcher profile crashwarden's agents start through, and its two files' folder.
PROFILE = "crashwarden"
PROFILE_DIR = Path("utilities", "stable_launcher", "profiles", PROFILE)
#: The tile the profile's app icon is drawn from, relative to the checkout's root.
TILE = "projects/crashwarden/crashsieve/icon/tile.svg"
#: The three commands crashwarden's profile may start, and the one its launch check runs.
PROFILE_SCRIPTS = [
    "projects/crashwarden/crashkeep/crashkeep.py",
    "projects/crashwarden/crashsieve/crashsieve.py",
    "projects/crashwarden/devicepull/devicepull.py",
]
PROBE = "crashkeep.py"

#: A stub client with the three names the loader's caller uses. Its ``launcher_program``
#: records the keywords it was given in ``CALLS``, asks ``run`` once and answers by the
#: exit code: 0 the launcher form, 3 no launcher, any other a refusal whose reason is
#: stderr.
STUB_SOURCE = '''"""A stub launcher_client for cw_launcher's tests."""


class LauncherRefused(Exception):
    def __init__(self, why):
        super().__init__(why)
        self.why = why

    def __str__(self):
        return "refused: " + self.why


def venv_python(executable, prefix, base_prefix):
    return executable if prefix == base_prefix else prefix + "/bin/python"


CALLS = []


def launcher_program(script, script_args, **keywords):
    CALLS.append(keywords)
    run, python = keywords["run"], keywords["python"]
    code, out, err = run(["locate", python, script, keywords["platform"]], 10.0)
    if code == 3:
        return None
    if code != 0:
        raise LauncherRefused(err)
    return [out, "--python", python, "--script", script, "--", *script_args]
'''


class FakeRun:
    """A ``launchd_agent``-shaped run seam: records each call, answers as told."""

    def __init__(self, code: int, stdout: str = "", stderr: str = "") -> None:
        self.answer = subprocess.CompletedProcess([], code, stdout, stderr)
        self.calls: list[tuple[list[str], float]] = []

    def __call__(
        self, argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """Record the call, then answer."""
        self.calls.append((list(argv), timeout))
        return self.answer


@contextmanager
def fresh_imports() -> Iterator[None]:
    """Run the body with no client imported, restoring ``sys.modules`` and ``sys.path``."""
    with mock.patch.dict(sys.modules), mock.patch.object(sys, "path", list(sys.path)):
        sys.modules.pop(CLIENT, None)
        yield


class CheckoutCase(unittest.TestCase):
    """A temporary checkout, the module pointed into it, and darwin as the platform."""

    def setUp(self) -> None:
        """Make the checkout's root with ``.git``; place the module at its layout."""
        box = tempfile.TemporaryDirectory()
        self.addCleanup(box.cleanup)
        self.root = Path(box.name) / "checkout"
        (self.root / ".git").mkdir(parents=True)
        self.location = self.root.joinpath(*cw_launcher._LAYOUT)
        for name, value in (("_LOCATION", self.location), ("_PLATFORM", "darwin")):
            patcher = mock.patch.object(cw_launcher, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        imports = fresh_imports()
        imports.__enter__()
        self.addCleanup(imports.__exit__, None, None, None)

    def plant(self, source: str = STUB_SOURCE) -> Path:
        """Write a client holding *source* into the checkout; return its folder."""
        folder = self.root / CLIENT_DIR
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"{CLIENT}.py").write_text(source, encoding="utf-8", newline="\n")
        return folder

    def program(self, run: FakeRun, **interpreter: str) -> list[str] | None:
        """``launcher_program`` for the invented script, as a consumer calls it."""
        given = {"executable": PYTHON, "prefix": "/p", "base_prefix": "/p"}
        given.update(interpreter)
        return cw_launcher.launcher_program(
            SCRIPT,
            ARGS,
            run=run,
            executable=given["executable"],
            prefix=given["prefix"],
            base_prefix=given["base_prefix"],
        )


class LayoutTest(unittest.TestCase):
    """The layout tuple is this file's own path in the source tree."""

    def test_the_layout_names_this_module(self) -> None:
        self.assertEqual(
            cw_launcher._LAYOUT,
            ("projects", "crashwarden", "cw_launcher", "cw_launcher.py"),
        )
        self.assertEqual(cw_launcher._LAYOUT[-1], Path(cw_launcher.__file__).name)


class LoaderTest(CheckoutCase):
    """``launcher_client``: the client of this checkout, or None, never a search upward."""

    def test_a_client_at_the_layout_under_git_is_loaded_from_that_folder(self) -> None:
        folder = self.plant()
        client = cw_launcher.launcher_client()
        assert client is not None
        self.assertEqual(Path(str(client.__file__)).parent, folder)

    def test_a_second_load_is_the_same_module_and_the_path_is_untouched(self) -> None:
        self.plant()
        before = list(sys.path)
        first = cw_launcher.launcher_client()
        self.assertIs(cw_launcher.launcher_client(), first)
        self.assertEqual(sys.path, before)

    def test_a_same_named_module_already_loaded_elsewhere_is_replaced(self) -> None:
        folder = self.plant()
        sys.modules[CLIENT] = mock.Mock(__file__="/opt/example/elsewhere.py")
        client = cw_launcher.launcher_client()
        assert client is not None
        self.assertEqual(Path(str(client.__file__)).parent, folder)

    def test_a_location_off_the_layout_is_none(self) -> None:
        self.plant()
        moved = (
            self.root / "elsewhere" / "crashwarden" / "cw_launcher" / "cw_launcher.py"
        )
        with mock.patch.object(cw_launcher, "_LOCATION", moved):
            self.assertIsNone(cw_launcher.launcher_client())

    def test_the_published_layout_is_none(self) -> None:
        # A published copy keeps the module at <root>/cw_launcher/, even beside a client.
        self.plant()
        published = self.root / "cw_launcher" / "cw_launcher.py"
        with mock.patch.object(cw_launcher, "_LOCATION", published):
            self.assertIsNone(cw_launcher.launcher_client())

    def test_a_location_shorter_than_the_layout_is_none(self) -> None:
        with mock.patch.object(cw_launcher, "_LOCATION", Path("/cw_launcher.py")):
            self.assertIsNone(cw_launcher.launcher_client())

    def test_a_root_without_git_is_none(self) -> None:
        self.plant()
        (self.root / ".git").rmdir()
        self.assertIsNone(cw_launcher.launcher_client())

    def test_a_git_file_marks_a_linked_worktree_s_root(self) -> None:
        self.plant()
        (self.root / ".git").rmdir()
        (self.root / ".git").write_text("gitdir: x\n", encoding="utf-8", newline="\n")
        self.assertIsNotNone(cw_launcher.launcher_client())

    def test_a_root_without_the_client_file_is_none(self) -> None:
        (self.root / CLIENT_DIR).mkdir(parents=True)
        self.assertIsNone(cw_launcher.launcher_client())

    def test_a_same_named_client_elsewhere_on_the_path_is_not_taken(self) -> None:
        other = self.root.parent / "planted"
        other.mkdir()
        (other / f"{CLIENT}.py").write_text(STUB_SOURCE, encoding="utf-8", newline="\n")
        sys.path.insert(0, str(other))
        self.assertIsNone(cw_launcher.launcher_client())

    def test_off_macos_nothing_is_loaded(self) -> None:
        self.plant()
        with mock.patch.object(cw_launcher, "_PLATFORM", "linux"):
            self.assertIsNone(cw_launcher.launcher_client())
        self.assertNotIn(CLIENT, sys.modules)


#: A client that must never run: importing it raises, so a case that loads it errors.
TRAP_SOURCE = 'raise RuntimeError("the untrusted client was imported")\n'
#: Permission bits that let a group or other users write.
GROUP_WRITE = 0o020
OTHER_WRITE = 0o002


class TrustTest(CheckoutCase):
    """A client another local account could have planted is never imported."""

    def assert_refused(self) -> None:
        """The loader answers None, and the client never reached ``sys.modules``."""
        self.assertIsNone(cw_launcher.launcher_client())
        self.assertNotIn(CLIENT, sys.modules)

    def test_a_trusted_tree_is_loaded(self) -> None:
        self.plant()
        self.assertIsNotNone(cw_launcher.launcher_client())

    def test_a_root_writable_by_others_is_refused(self) -> None:
        self.plant(TRAP_SOURCE)
        self.root.chmod(self.root.stat().st_mode | OTHER_WRITE)
        self.assert_refused()

    def test_each_folder_down_to_the_client_writable_by_the_group_is_refused(
        self,
    ) -> None:
        folder = self.plant(TRAP_SOURCE)
        for depth in range(len(CLIENT_DIR.parts)):
            place = self.root.joinpath(*CLIENT_DIR.parts[: depth + 1])
            with self.subTest(place=place.name):
                mode = place.stat().st_mode
                place.chmod(mode | GROUP_WRITE)
                try:
                    self.assert_refused()
                finally:
                    place.chmod(mode)
        self.assertTrue((folder / f"{CLIENT}.py").is_file())

    def test_a_client_file_writable_by_others_is_refused(self) -> None:
        client = self.plant(TRAP_SOURCE) / f"{CLIENT}.py"
        client.chmod(client.stat().st_mode | OTHER_WRITE)
        self.assert_refused()

    def test_a_foreign_owned_client_file_is_refused(self) -> None:
        client = self.plant(TRAP_SOURCE) / f"{CLIENT}.py"
        real_lstat = os.lstat

        def foreign(path: os.PathLike[str] | str) -> os.stat_result:
            """The real lstat, but the client file is owned by another account."""
            info = real_lstat(path)
            if Path(path) != client:
                return info
            fields = list(info)
            fields[stat.ST_UID] = info.st_uid + 1
            return os.stat_result(fields)

        with mock.patch.object(cw_launcher, "_lstat", foreign):
            self.assert_refused()

    def test_a_root_owned_by_another_account_is_refused(self) -> None:
        self.plant(TRAP_SOURCE)
        uid = self.root.stat().st_uid + 1
        with mock.patch.object(cw_launcher, "_uid", lambda: uid):
            self.assert_refused()

    def test_no_user_id_is_refused(self) -> None:
        self.plant(TRAP_SOURCE)
        with mock.patch.object(cw_launcher, "_uid", lambda: None):
            self.assert_refused()

    def test_windows_has_no_user_id(self) -> None:
        with mock.patch.object(sys, "platform", "win32"):
            self.assertIsNone(cw_launcher._uid())

    def test_a_symlinked_folder_is_refused(self) -> None:
        # The attacker's folder, linked into place: lstat sees the link, not its target.
        elsewhere = self.root.parent / "elsewhere"
        (elsewhere / "stable_launcher" / "src").mkdir(parents=True)
        source = elsewhere / "stable_launcher" / "src" / f"{CLIENT}.py"
        source.write_text(TRAP_SOURCE, encoding="utf-8", newline="\n")
        (self.root / CLIENT_DIR.parts[0]).symlink_to(elsewhere)
        self.assert_refused()

    def test_a_client_package_with_no_file_to_judge_is_refused(self) -> None:
        # The import system would take a package; the loader judges only the .py file.
        package = self.root / CLIENT_DIR / CLIENT
        package.mkdir(parents=True)
        (package / "__init__.py").write_text(
            TRAP_SOURCE, encoding="utf-8", newline="\n"
        )
        self.assert_refused()

    def test_a_symlinked_client_file_is_refused(self) -> None:
        folder = self.plant()
        target = self.root.parent / f"{CLIENT}.py"
        target.write_text(TRAP_SOURCE, encoding="utf-8", newline="\n")
        (folder / f"{CLIENT}.py").unlink()
        (folder / f"{CLIENT}.py").symlink_to(target)
        self.assert_refused()


class LauncherProgramTest(CheckoutCase):
    """The launcher form, None for the direct form, or a refusal."""

    def test_no_client_is_none_and_runs_nothing(self) -> None:
        run = FakeRun(0, LAUNCHER)
        self.assertIsNone(self.program(run))
        self.assertEqual(run.calls, [])

    def test_a_healthy_launcher_gives_its_form_asked_through_the_run_seam(self) -> None:
        self.plant()
        run = FakeRun(0, LAUNCHER)
        self.assertEqual(
            self.program(run),
            [LAUNCHER, "--python", PYTHON, "--script", str(SCRIPT), "--", *ARGS],
        )
        ((argv, timeout),) = run.calls
        # The seam's cache flags follow argv[0] (``tests/``); the rest is the client's.
        self.assertEqual(
            [argv[0], *argv[4:]], ["locate", PYTHON, str(SCRIPT), "darwin"]
        )
        self.assertEqual(timeout, 10.0)

    def test_the_launcher_is_asked_for_crashwarden_s_profile(self) -> None:
        self.plant()
        self.program(FakeRun(0, LAUNCHER))
        (keywords,) = sys.modules[CLIENT].CALLS
        self.assertEqual(keywords["profile"], PROFILE)

    def test_a_venv_registers_its_bin_python(self) -> None:
        self.plant()
        run = FakeRun(0, LAUNCHER)
        program = self.program(run, prefix="/opt/venv", base_prefix="/usr")
        assert program is not None
        self.assertEqual(program[2], "/opt/venv/bin/python")

    def test_a_client_answering_none_is_the_direct_form(self) -> None:
        self.plant()
        self.assertIsNone(self.program(FakeRun(3)))

    def test_an_unhealthy_launcher_is_refused_with_the_client_s_sentence(self) -> None:
        self.plant()
        with self.assertRaises(cw_launcher.LauncherRefused) as caught:
            self.program(FakeRun(1, stderr="not installed"))
        self.assertEqual(str(caught.exception), "refused: not installed")
        self.assertIsInstance(caught.exception.__cause__, Exception)


class RealClientTest(CheckoutCase):
    """The same three answers through a copy of this tree's own client, where it has one."""

    def setUp(self) -> None:
        """Copy the real client and a stand-in CLI into the checkout, or skip."""
        super().setUp()
        real_root = cw_launcher._launcher_root(Path(cw_launcher.__file__).resolve())
        source = None if real_root is None else real_root / CLIENT_DIR / f"{CLIENT}.py"
        if source is None or not source.is_file():
            self.skipTest("this tree holds no launcher_client (a published copy)")
        folder = self.plant("")
        shutil.copyfile(source, folder / f"{CLIENT}.py")
        # All the client checks before it asks the CLI; no case runs it.
        (folder.parent / "stable_launcher.py").write_text(
            "", encoding="utf-8", newline="\n"
        )

    def test_healthy_is_the_launcher_form(self) -> None:
        run = FakeRun(0, LAUNCHER + "\n")
        self.assertEqual(
            self.program(run),
            [LAUNCHER, "--python", PYTHON, "--script", str(SCRIPT), "--", *ARGS],
        )
        argv, _ = run.calls[0]
        self.assertEqual(argv[-4:], ["--python", PYTHON, "--script", str(SCRIPT)])
        at = argv.index("locate")
        self.assertEqual(argv[at - 2 : at], ["--profile", PROFILE])

    def test_unhealthy_is_refused_with_the_reinstall_line(self) -> None:
        with self.assertRaises(cw_launcher.LauncherRefused) as caught:
            self.program(FakeRun(1, stderr="ERROR: not installed\n"))
        client = sys.modules[CLIENT]
        why = "locate exited 1: not installed"
        # The client's own sentence, carried whole, ending with the profile's reinstall.
        self.assertEqual(str(caught.exception), client.refusal(why, profile=PROFILE))
        self.assertTrue(
            str(caught.exception).endswith(f"--profile {PROFILE} install"),
            str(caught.exception),
        )

    def test_an_absent_cli_is_the_direct_form(self) -> None:
        (self.root / CLIENT_DIR.parent / "stable_launcher.py").unlink()
        run = FakeRun(0, LAUNCHER)
        self.assertIsNone(self.program(run))
        self.assertEqual(run.calls, [])


class RealProfileTest(unittest.TestCase):
    """The tree's own crashwarden profile loads, and names a tile and probe it holds."""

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
        names = ("bundle_id", "check_label", "display_name", "app_name", "data_dir")
        self.assertEqual(
            {name: getattr(self.layout, name) for name in names},
            {
                "bundle_id": "local.crashwarden.launcher",
                "check_label": "local.crashwarden.launcher.check",
                "display_name": "Crashwarden Launcher",
                "app_name": "Crashwarden Launcher.app",
                "data_dir": "Library/Application Support/crashwarden/launcher",
            },
        )

    def test_the_icon_is_the_tile_in_this_tree(self) -> None:
        self.assertEqual(self.layout.icon, TILE)
        self.assertTrue((self.root / TILE).is_file())

    def test_the_allowlist_holds_the_three_commands_and_the_probe(self) -> None:
        text = (self.folder / "allowlist.json").read_text(encoding="utf-8")
        scripts = json.loads(text)["scripts"]
        self.assertEqual(scripts, PROFILE_SCRIPTS)
        self.assertEqual(self.layout.probe, PROBE)
        self.assertIn(PROBE, [Path(script).name for script in scripts])
        for script in scripts:
            with self.subTest(script=script):
                self.assertTrue((self.root / script).is_file())


def load_tests(
    loader: unittest.TestLoader, tests: unittest.TestSuite, _pattern: str | None
) -> unittest.TestSuite:
    """unittest's hook: fold every suite in tests/ in beside this file's own tests.

    The caller's loader, not a fresh one, so its name filter (``-k``) reaches them too;
    a runner that looks only at this file therefore still reaches every test.
    """
    suite_dir = _HERE / "tests"
    grouped = loader.discover(
        str(suite_dir), pattern="test_*.py", top_level_dir=str(suite_dir)
    )
    return unittest.TestSuite([tests, grouped])


if __name__ == "__main__":
    unittest.main()

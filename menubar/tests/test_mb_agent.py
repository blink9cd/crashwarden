"""mb_agent: install's refusals, its order of steps, its agent, and uninstall.

Every tool and launchd are fakes from `_mb_fixtures`, the home is a temporary folder,
and the order of steps is read from the one log the fakes share. Nothing here reaches
the real launchd, the real ~/Library, or a real signing identity. The settings install
writes are `test_mb_settings`'s.
"""

from __future__ import annotations

import contextlib
import dataclasses
import os
import plistlib
import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mb_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import atomic_write  # noqa: E402 - on sys.path once _mb_fixtures is imported
import launchd_agent  # noqa: E402 - on sys.path once _mb_fixtures is imported
import mb_agent  # noqa: E402 - on sys.path once _mb_fixtures is imported
import mb_bundle  # noqa: E402 - on sys.path once _mb_fixtures is imported

#: The bytes an earlier install left as the app's executable.
OLD_BYTES = b"the earlier install\n"
#: The swap itself, kept before each test logs it.
REAL_SWAP = mb_agent.swap_in


class AgentCase(unittest.TestCase):
    """A fresh kit per test, with a signing setting, and the swap logged."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.kit.write_identity()

        def logged_swap(staged: Path, final: Path) -> None:
            self.kit.log.append("swap")
            REAL_SWAP(staged, final)

        patcher = mock.patch.object(mb_agent, "swap_in", logged_swap)
        patcher.start()
        self.addCleanup(patcher.stop)

    def install(self, python: str | None = None, **env: str) -> int:
        """Run install against the kit, under the kit's interpreter by default."""
        chosen = str(self.kit.python) if python is None else python
        return mb_agent.install(self.kit.host, self.kit.layout, python=chosen, env=env)

    def failing_swap(self) -> contextlib.AbstractContextManager[object]:
        """The swap, made to fail."""

        def failing(_staged: Path, _final: Path) -> None:
            raise OSError("invented")

        return mock.patch.object(mb_agent, "swap_in", failing)


class InstallRefusalTest(AgentCase):
    """What install refuses, before anything is built."""

    def test_a_linked_worktree_is_refused(self) -> None:
        self.kit.tools.git_dir = ".git/worktrees/lane"
        with self.assertRaises(mb_bundle.Refused) as caught:
            self.install()
        self.assertIn("linked git worktree", str(caught.exception))
        self.assertEqual(self.kit.log, ["git"])
        self.assertFalse(self.kit.paths.settings_file.exists())

    def test_a_folder_outside_every_repository_may_install(self) -> None:
        self.kit.tools.repos.clear()
        self.assertEqual(self.install(), 0)

    def test_no_signing_setting_is_refused_before_building(self) -> None:
        self.kit.paths.signing_config.unlink()
        with self.assertRaises(mb_bundle.Refused) as caught:
            self.install()
        self.assertIn('identity = "<codesign identity>"', str(caught.exception))
        self.assertNotIn("build", self.kit.log)

    def test_a_relative_or_absent_interpreter_is_refused(self) -> None:
        for python in ("python3", "", str(self.kit.home / "absent-python")):
            with self.subTest(python=python):
                with self.assertRaises(mb_bundle.Refused) as caught:
                    self.install(python)
                self.assertIn("interpreter", str(caught.exception))
                self.assertIn(
                    "run install as <venv>/bin/python menubar/menubar.py --mode install",
                    str(caught.exception),
                )
        self.assertNotIn("build", self.kit.log)

    def test_a_missing_required_script_is_refused(self) -> None:
        for script in (self.kit.crashkeep, self.kit.crashsieve):
            with self.subTest(script=script.name):
                script.unlink()
                with self.assertRaises(mb_bundle.Refused) as caught:
                    self.install()
                self.assertIn(script.name, str(caught.exception))
                fx.touch(script)
        self.assertNotIn("build", self.kit.log)

    def test_a_relative_xdg_folder_is_refused(self) -> None:
        for name in ("XDG_STATE_HOME", "XDG_CONFIG_HOME"):
            with self.subTest(name=name):
                with self.assertRaises(mb_bundle.Refused) as caught:
                    self.install(**{name: "relative/folder"})
                self.assertEqual(
                    str(caught.exception),
                    f"{name} (relative/folder) is not an absolute path; "
                    "set it to one, or unset it",
                )
        self.assertNotIn("build", self.kit.log)

    def test_a_symlinked_settings_file_is_refused(self) -> None:
        # Writing through a planted link would replace a file outside the data folder.
        target = self.kit.home.parent / "outside.json"
        target.write_bytes(b"outside")
        link = self.kit.paths.settings_file
        link.parent.mkdir(parents=True)
        link.symlink_to(target)
        with self.assertRaises(mb_bundle.Refused) as caught:
            self.install()
        self.assertIn(str(link), str(caught.exception))
        self.assertNotIn("build", self.kit.log)
        self.assertNotIn("bootout", self.kit.log)
        self.assertTrue(link.is_symlink())
        self.assertEqual(link.readlink(), target)
        self.assertEqual(target.read_bytes(), b"outside")


class InstallOrderTest(AgentCase):
    """install builds, signs, verifies, writes the plist, stops, swaps, and loads."""

    def test_a_first_install_has_no_agent_to_stop(self) -> None:
        self.assertEqual(self.install(), 0)
        self.assertEqual(
            self.kit.log,
            [
                "git",
                "build",
                "sign",
                "verify",
                "display",
                "swap",
                "bootout",
                "bootstrap",
            ],
        )
        self.assertEqual(self.kit.executable().read_bytes(), fx.BUILT_BYTES)
        self.assertIn(self.kit.layout.launchd_label, self.kit.launchd.loaded)

    def test_an_upgrade_stops_the_old_agent_before_the_swap(self) -> None:
        self.kit.install_app()
        self.kit.executable().write_bytes(OLD_BYTES)
        self.assertEqual(self.install(), 0)
        self.assertEqual(
            self.kit.log,
            [
                "git",
                "build",
                "sign",
                "verify",
                "display",
                "bootout",
                "swap",
                "bootout",
                "bootstrap",
            ],
        )
        self.assertEqual(self.kit.executable().read_bytes(), fx.BUILT_BYTES)

    def test_the_plist_is_written_before_the_old_agent_stops(self) -> None:
        self.kit.install_app()
        seen: list[bytes] = []
        answer = self.kit.host.launchctl.run

        def watched(
            argv: Sequence[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            if argv[1] == "bootout" and not seen:
                seen.append(self.kit.paths.launch_agent_plist.read_bytes())
            return answer(argv, timeout)

        launchctl = dataclasses.replace(self.kit.host.launchctl, run=watched)
        self.kit.host = dataclasses.replace(self.kit.host, launchctl=launchctl)
        self.install()
        self.assertEqual(len(seen), 1)
        self.assertEqual(
            plistlib.loads(seen[0])["Label"], self.kit.layout.launchd_label
        )

    def test_the_verify_is_strict_and_on_the_staged_bundle(self) -> None:
        self.install()
        (verify,) = [call for call in self.kit.tools.calls if "--verify" in call]
        self.assertEqual(
            verify[:4], ["codesign", "--verify", "--strict", "--verbose=2"]
        )
        self.assertEqual(Path(verify[4]).parent.name, f".staging-{fx.PID}")

    def test_the_swap_leaves_no_staging_or_old_bundle_behind(self) -> None:
        self.kit.install_app()
        self.install()
        names = sorted(path.name for path in self.kit.paths.data_dir.iterdir())
        # The scratch folder stays: it is SwiftPM's incremental build cache.
        self.assertEqual(
            names, [".scratch", "Crashwarden.app", "logs", "settings.json"]
        )

    def test_the_report_names_the_app_and_login(self) -> None:
        self.install()
        said = self.kit.out.getvalue()
        self.assertIn(str(self.kit.paths.app_bundle), said)
        self.assertIn("login", said)

    def test_the_identity_never_reaches_any_output(self) -> None:
        self.install()
        for secret in (fx.FAKE_IDENTITY, fx.FAKE_NAME, fx.FAKE_TEAM):
            self.assertNotIn(secret, self.kit.output())


class AgentPlistTest(AgentCase):
    """The agent: the app at login, restarted after a crash, Quit staying quit."""

    def plist(self) -> dict[str, object]:
        """The installed agent's plist."""
        self.install()
        document: dict[str, object] = plistlib.loads(
            self.kit.paths.launch_agent_plist.read_bytes()
        )
        return document

    def test_it_runs_the_installed_apps_executable_alone(self) -> None:
        self.assertEqual(self.plist()["ProgramArguments"], [str(self.kit.executable())])

    def test_it_restarts_only_after_a_failure_with_the_throttle(self) -> None:
        plist = self.plist()
        self.assertEqual(plist["KeepAlive"], {"SuccessfulExit": False})
        self.assertEqual(plist["ThrottleInterval"], 10)
        self.assertIs(plist["RunAtLoad"], True)

    def test_it_runs_as_an_interactive_job(self) -> None:
        # A menu people click must not get launchd's background resource limits.
        self.assertEqual(self.plist()["ProcessType"], "Interactive")

    def test_its_label_folder_logs_and_path_are_the_layouts(self) -> None:
        plist = self.plist()
        paths = self.kit.paths
        self.assertEqual(plist["Label"], "local.crashwarden.menubar")
        self.assertEqual(plist["WorkingDirectory"], str(paths.data_dir))
        self.assertEqual(plist["StandardOutPath"], str(paths.out_log))
        self.assertEqual(plist["StandardErrorPath"], str(paths.err_log))
        self.assertEqual(plist["EnvironmentVariables"], {"PATH": "/usr/bin:/bin"})
        self.assertTrue(paths.logs_dir.is_dir())

    def test_launchctl_is_called_by_absolute_path(self) -> None:
        calls: list[str] = []
        answer = self.kit.host.launchctl.run

        def watched(
            argv: Sequence[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            calls.append(argv[0])
            return answer(argv, timeout)

        launchctl = dataclasses.replace(self.kit.host.launchctl, run=watched)
        self.kit.host = dataclasses.replace(self.kit.host, launchctl=launchctl)
        self.install()
        self.assertEqual(set(calls), {"/bin/launchctl"})


class InstallFailureTest(AgentCase):
    """A failure partway leaves the running app untouched, or is one clean error."""

    def test_an_unexpected_launchd_answer_stops_before_the_swap(self) -> None:
        self.kit.install_app()
        self.kit.executable().write_bytes(OLD_BYTES)
        self.kit.launchd.unknown.add(self.kit.layout.launchd_label)
        with self.assertRaises(launchd_agent.LaunchdError) as caught:
            self.install()
        self.assertIn("left untouched", str(caught.exception))
        self.assertNotIn("swap", self.kit.log)
        self.assertEqual(self.kit.executable().read_bytes(), OLD_BYTES)
        self.assertFalse((self.kit.paths.data_dir / f".staging-{fx.PID}").exists())

    def test_a_failed_build_leaves_the_old_app_and_no_staging_folder(self) -> None:
        self.kit.install_app()
        self.kit.executable().write_bytes(OLD_BYTES)
        self.kit.tools.build_rc = 1
        with self.assertRaises(mb_bundle.BuildFailed):
            self.install()
        self.assertEqual(self.kit.executable().read_bytes(), OLD_BYTES)
        self.assertNotIn("bootout", self.kit.log)
        self.assertFalse((self.kit.paths.data_dir / f".staging-{fx.PID}").exists())

    def test_a_staging_folder_this_pid_left_is_replaced(self) -> None:
        leftover = self.kit.paths.data_dir / f".staging-{fx.PID}" / "junk"
        leftover.mkdir(parents=True)
        self.assertEqual(self.install(), 0)
        self.assertFalse(leftover.exists())

    def test_a_dead_installs_staging_folder_is_swept(self) -> None:
        dead = self.kit.paths.data_dir / f".staging-{fx.DEAD_PID}"
        dead.mkdir(parents=True)
        self.install()
        self.assertFalse(dead.exists())

    def test_a_swap_that_fails_keeps_the_old_app(self) -> None:
        self.kit.install_app()
        self.kit.executable().write_bytes(OLD_BYTES)
        with self.failing_swap(), self.assertRaises(mb_bundle.BuildFailed) as caught:
            self.install()
        self.assertIn("could not swap", str(caught.exception))
        self.assertIn(mb_agent.STOPPED_NOTE, str(caught.exception))
        self.assertEqual(self.kit.executable().read_bytes(), OLD_BYTES)

    def test_a_first_install_that_fails_stopped_nothing(self) -> None:
        with self.failing_swap(), self.assertRaises(mb_bundle.BuildFailed) as caught:
            self.install()
        self.assertNotIn(mb_agent.STOPPED_NOTE, str(caught.exception))

    def test_an_old_app_that_cannot_be_removed_is_a_warning(self) -> None:
        self.kit.install_app()
        real_rmtree = mb_agent.shutil.rmtree
        calls: list[Path] = []

        def first_fails(path: str | os.PathLike[str], **kwargs: object) -> None:
            calls.append(Path(path))
            if len(calls) == 1 and not kwargs:
                raise OSError("invented")
            real_rmtree(path, ignore_errors=True)

        with mock.patch.object(mb_agent.shutil, "rmtree", first_fails):
            self.assertEqual(self.install(), 0)
        self.assertIn("WARNING", self.kit.err.getvalue())

    def test_a_settings_write_failure_after_a_stop_says_so(self) -> None:
        self.kit.install_app()
        real_replace = mb_agent.atomic_write.replace_bytes

        def settings_fail(path: Path, data: bytes, *, mode: int) -> None:
            if path == self.kit.paths.settings_file:
                raise OSError("invented")
            real_replace(path, data, mode=mode)

        with (
            mock.patch.object(mb_agent.atomic_write, "replace_bytes", settings_fail),
            self.assertRaises(mb_bundle.BuildFailed) as caught,
        ):
            self.install()
        self.assertIn("install failed: OSError", str(caught.exception))
        self.assertIn(mb_agent.STOPPED_NOTE, str(caught.exception))

    def test_a_plist_that_cannot_be_written_stops_nothing(self) -> None:
        self.kit.install_app()
        with (
            mock.patch.object(
                mb_agent.atomic_write, "replace_bytes", side_effect=OSError("invented")
            ),
            self.assertRaises(mb_bundle.BuildFailed) as caught,
        ):
            self.install()
        self.assertNotIn(mb_agent.STOPPED_NOTE, str(caught.exception))
        self.assertNotIn("bootout", self.kit.log)

    def test_a_load_failure_after_a_stop_says_so(self) -> None:
        self.kit.install_app()
        self.kit.launchd.on_bootstrap = lambda: self.kit.launchd.loaded.discard(
            self.kit.layout.launchd_label
        )
        with self.assertRaises(launchd_agent.LaunchdError) as caught:
            self.install()
        self.assertIn(mb_agent.STOPPED_NOTE, str(caught.exception))
        self.assertEqual(self.kit.executable().read_bytes(), fx.BUILT_BYTES)

    def test_a_file_system_failure_is_one_build_failure(self) -> None:
        self.kit.paths.data_dir.parent.mkdir(parents=True)
        atomic_write.replace_text(self.kit.paths.data_dir, "a file, not a folder")
        with self.assertRaises(mb_bundle.BuildFailed) as caught:
            self.install()
        self.assertIn("install failed", str(caught.exception))


class RunningConfirmTest(AgentCase):
    """install polls for a running app after the load, with escalating waits."""

    def test_a_running_app_is_confirmed_without_waiting(self) -> None:
        self.assertEqual(self.install(), 0)
        self.assertNotIn("not confirmed", self.kit.output())

    def test_an_app_that_starts_late_is_waited_for(self) -> None:
        self.kit.print_text = fx.PRINT_NOT_STARTED
        start = self.kit.clock.mono
        waits: list[float] = []

        def starts_after_two_seconds(seconds: float) -> None:
            waits.append(seconds)
            self.kit.clock.sleep(seconds)
            if self.kit.clock.mono - start >= 2:
                self.kit.print_text = fx.PRINT_RUNNING

        self.kit.host = dataclasses.replace(
            self.kit.host, sleep=starts_after_two_seconds
        )
        self.assertEqual(self.install(), 0)
        self.assertEqual(waits, [0.25, 0.5, 1.0, 2.0])

    def test_an_app_never_seen_running_is_exit_1(self) -> None:
        self.kit.print_text = fx.PRINT_FAILED
        self.assertEqual(self.install(), 1)
        said = self.kit.err.getvalue()
        self.assertIn("loaded; not confirmed running", said)
        self.assertIn(str(self.kit.paths.err_log), said)
        self.assertIn("last exited 1", said)

    def test_an_app_never_seen_with_no_exit_names_none(self) -> None:
        self.kit.print_text = fx.PRINT_NOT_STARTED
        self.assertEqual(self.install(), 1)
        self.assertNotIn("(", self.kit.err.getvalue().split("within")[1].split(";")[0])

    def test_the_waits_escalate_and_stop_at_the_deadline(self) -> None:
        self.kit.print_text = fx.PRINT_NOT_STARTED
        self.kit.clock.slept.clear()
        self.install()
        poll = self.kit.clock.slept
        self.assertEqual(poll[:4], [0.25, 0.5, 1.0, 2.0])
        self.assertLessEqual(sum(poll), mb_agent.RUNNING_DEADLINE_S)


class LaunchConstraintTest(AgentCase):
    """install reads the agent's launch constraint back, and warns on a cdhash one."""

    def test_a_cdhash_constraint_is_a_warning(self) -> None:
        # An ad-hoc signature's constraint names this build's cdhash, so the next
        # rebuild's app would not launch under it; a team identity's survives.
        self.kit.print_text = fx.PRINT_CDHASH
        self.assertEqual(self.install(), 0)
        self.assertIn("WARNING", self.kit.err.getvalue())
        self.assertIn("cdhash", self.kit.err.getvalue())

    def test_an_identity_constraint_or_none_is_quiet(self) -> None:
        for text in (fx.PRINT_IDENTITY, fx.PRINT_RUNNING):
            with self.subTest(text=text):
                self.kit.print_text = text
                self.kit.err.truncate(0)
                self.kit.err.seek(0)
                self.assertEqual(self.install(), 0)
                self.assertNotIn("WARNING", self.kit.err.getvalue())


class UninstallTest(AgentCase):
    """uninstall unloads the agent and removes its plist; the app and settings stay."""

    def test_uninstall_keeps_the_app_and_the_settings(self) -> None:
        self.kit.install_app()
        mb_agent.uninstall(self.kit.host, self.kit.layout)
        self.assertNotIn(self.kit.layout.launchd_label, self.kit.launchd.loaded)
        self.assertFalse(self.kit.paths.launch_agent_plist.exists())
        self.assertTrue(self.kit.executable().is_file())
        self.assertTrue(self.kit.paths.settings_file.is_file())
        self.assertIn("kept", self.kit.out.getvalue())

    def test_uninstall_without_an_install_is_quiet_success(self) -> None:
        mb_agent.uninstall(self.kit.host, self.kit.layout)
        self.assertFalse(self.kit.paths.launch_agent_plist.exists())


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()

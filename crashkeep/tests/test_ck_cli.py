"""Tests for crashkeep.py: modes, exit codes and messages, through a fake Host.

Every test names temporary sources only, in its config or by replacing the default list, so
no test reads the real report folders; launchd is replaced at `launchd_agent`'s own calls,
so none touches the real launchd.
"""

from __future__ import annotations

import dataclasses
import os
import plistlib
import sys
import subprocess
import unittest
from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path
from unittest import mock

import ck_agent
import ck_config
import ck_install_modes
import ck_run
import ck_state
import cw_launcher
import launchd_agent
import run_lock
from _ck_cli_case import LOADED, NOW, PYTHON, SCRIPT, CliCase, crashkeep, answers
from _ck_fixtures import (
    NEEDS_SYMLINKS,
    NO_SYMLINKS,
    assert_mode,
    at,
    crash_ips,
    write_file,
)

#: An invented launcher executable, as a healthy launcher reports it.
LAUNCHER = at("/opt/example/Example Launcher.app/Contents/MacOS/launcher")


class FakeClient:
    """A stand-in launcher client: answers ``launcher_program`` as told, asking ``run``.

    ``answer`` None is no launcher; a string is the launcher's path; an exception is raised
    as the client's refusal. Each call's arguments and what ``run`` answered are recorded.
    """

    class LauncherRefused(Exception):
        """The client's refusal; ``str()`` is the sentence a consumer prints."""

    def __init__(self, answer: str | Exception | None) -> None:
        self.answer = answer
        self.calls: list[tuple[str, list[str], str, str]] = []

    @staticmethod
    def venv_python(executable: str, prefix: str, base_prefix: str) -> str:
        """The real client's rule: a venv's bin/python, else the executable."""
        return executable if prefix == base_prefix else f"{prefix}/bin/python"

    def launcher_program(
        self,
        script: str,
        script_args: Sequence[str],
        *,
        run: cw_launcher.LocateRun,
        python: str,
        platform: str,
        profile: str,
    ) -> list[str] | None:
        """Ask ``run`` once, as the real client asks ``locate``, then answer."""
        code, out, _ = run(["locate"], 10.0)
        self.calls.append((script, list(script_args), python, f"{code}:{out}"))
        if isinstance(self.answer, Exception):
            raise self.answer
        if self.answer is None:
            return None
        return [self.answer, "--python", python, "--script", script, "--", *script_args]


def fake_launchctl() -> launchd_agent.Launchctl:
    """A Launchctl whose run answers every call exit 0 with the launcher's path."""
    return launchd_agent.Launchctl(
        run=lambda argv, timeout: subprocess.CompletedProcess(argv, 0, LAUNCHER, ""),
        uid=501,
        clock=lambda: 0.0,
        sleep=lambda _: None,
    )


class CliTest(CliCase):
    """main() against temporary folders, a fake Host and a replaced launchd."""

    # --- run ---------------------------------------------------------------------------

    def test_run_keeps_a_crash_and_prints_the_counts(self) -> None:
        self.write_config()
        write_file(self.src, "a.ips", crash_ips())
        self.assertEqual(self.main("--mode", "run"), 0)
        self.assertIn(
            "1 new, 0 already kept, 0 skipped, 0 pruned, 0 failed", self.out.getvalue()
        )
        self.assertEqual(self.err.getvalue(), "")

    def crashpad_dump(self) -> Path:
        """A `.dmp` in an app's Crashpad `completed` folder under this test's home."""
        folder = (
            self.home / "Library" / "Application Support" / "App" / "Crashpad"
        ) / "completed"
        write_file(folder, "a.dmp", b"invented minidump")
        return folder

    def test_run_keeps_a_dump_from_a_discovered_crashpad_folder(self) -> None:
        self.write_config()
        self.crashpad_dump()
        self.assertEqual(self.main("--mode", "run"), 0, self.err.getvalue())
        self.assertIn("1 new,", self.out.getvalue())
        self.assertEqual(len(list(self.archive.rglob("a.dmp"))), 1)

    def test_run_with_discovery_off_leaves_crashpad_folders_alone(self) -> None:
        self.write_config("discover_crashpad = false\n")
        self.crashpad_dump()
        self.assertEqual(self.main("--mode", "run"), 0, self.err.getvalue())
        self.assertIn("0 new,", self.out.getvalue())
        self.assertEqual(list(self.archive.rglob("a.dmp")), [])

    def test_run_without_a_config_names_the_install_step(self) -> None:
        self.assertEqual(self.main("--mode", "run"), 2)
        self.assertIn("--mode install", self.err.getvalue())

    def test_the_default_config_path_follows_xdg_config_home(self) -> None:
        env = {
            "XDG_CONFIG_HOME": str(self.root / "xdg"),
            "XDG_STATE_HOME": str(self.root / "xdg-state"),
        }
        code = crashkeep.main(
            ["--mode", "run"], dataclasses.replace(self.host, env=env)
        )
        self.assertEqual(code, 2)
        self.assertIn(str(self.root / "xdg" / "crashkeep"), self.err.getvalue())

    def test_archive_outside_install_is_a_usage_error(self) -> None:
        self.assertEqual(self.main("--mode", "run", "--archive", "/x"), 2)
        self.assertIn("only for --mode install", self.err.getvalue())

    def test_a_held_lock_steps_aside_with_exit_0(self) -> None:
        self.write_config()
        lock = run_lock.acquire(self.state / ck_state.LOCK_NAME, private=True)
        assert lock is not None
        with lock:
            self.assertEqual(self.main("--mode", "run"), 0)
        # The holder takes a report only when it lists after this trigger: say both.
        self.assertIn(
            "another run is in progress; it or the next trigger takes these reports",
            self.out.getvalue(),
        )

    def test_a_failed_item_exits_1_and_names_it_on_stderr(self) -> None:
        self.write_config()
        write_file(self.src, "a.ips", crash_ips())
        refused = PermissionError(13, "Permission denied")
        with mock.patch.object(ck_run, "_read_prefix", side_effect=refused):
            self.assertEqual(self.main("--mode", "run"), 1)
        self.assertIn("1 failed", self.out.getvalue())
        self.assertIn("a.ips: PermissionError", self.err.getvalue())

    def test_a_file_pruned_after_listing_exits_0_with_nothing_on_stderr(self) -> None:
        self.write_config()
        write_file(self.src, "a.ips", crash_ips())
        gone = FileNotFoundError(2, "No such file or directory")
        with mock.patch.object(ck_run, "_read_prefix", side_effect=gone):
            self.assertEqual(self.main("--mode", "run"), 0)
        self.assertIn("1 pruned, 0 failed", self.out.getvalue())
        self.assertEqual(self.err.getvalue(), "")

    def test_an_unwritable_state_folder_is_one_line_and_exit_2(self) -> None:
        self.write_config()
        write_file(self.root, self.state.name, b"not a folder")
        self.assertEqual(self.main("--mode", "run"), 2)
        lines = self.err.getvalue().splitlines()
        self.assertEqual(len(lines), 1)
        self.assertTrue(lines[0].startswith("crashkeep: "))

    # --- install -----------------------------------------------------------------------

    def test_install_writes_the_config_and_refuses_with_nothing_to_watch(self) -> None:
        with mock.patch.object(launchd_agent, "install_agent") as install:
            code = self.main("--mode", "install", "--archive", str(self.archive))
        # Neither replaced default source exists, so nothing is watched: refused.
        self.assertEqual(code, 2)
        install.assert_not_called()
        self.assertIn("nothing to watch", self.err.getvalue())
        self.assertTrue(self.config.is_file())
        assert_mode(self, self.config, 0o600)
        loaded = ck_config.load_config(self.config, home=self.home)
        self.assertEqual(loaded.archive, self.archive)

    def test_install_with_a_watchable_source_loads_the_agent(self) -> None:
        self.src.mkdir()
        with mock.patch.object(launchd_agent, "install_agent") as install:
            code = self.main("--mode", "install", "--archive", str(self.archive))
        self.assertEqual(code, 0, self.err.getvalue())
        kwargs = install.call_args.kwargs
        self.assertEqual(kwargs["label"], ck_agent.LABEL)
        plist = plistlib.loads(kwargs["plist"])
        # The interpreter running install is baked in, and only existing sources watched.
        self.assertEqual(plist["ProgramArguments"][0], PYTHON)
        self.assertEqual(plist["ProgramArguments"][1], str(SCRIPT))
        self.assertEqual(plist["WatchPaths"], [str(self.src), self.devices])
        # The injected fstab is absent, so nothing is routed.
        self.assertNotIn("EnvironmentVariables", plist)
        self.assertTrue(self.archive.is_dir())
        self.assertTrue(self.state.is_dir())
        self.assertIn("installed local.crashkeep", self.out.getvalue())

    def test_install_watches_a_discovered_crashpad_folder(self) -> None:
        self.src.mkdir()
        folder = self.crashpad_dump()
        with mock.patch.object(launchd_agent, "install_agent") as install:
            code = self.main("--mode", "install", "--archive", str(self.archive))
        self.assertEqual(code, 0, self.err.getvalue())
        plist = plistlib.loads(install.call_args.kwargs["plist"])
        self.assertEqual(
            plist["WatchPaths"], [str(self.src), str(folder), self.devices]
        )

    def test_install_routes_tmpdir_where_the_scratch_volume_is_configured(
        self,
    ) -> None:
        self.src.mkdir()
        root = self.home / "workspace_files" / "scratch"
        write_file(self.root, "fstab", f"UUID=0000-1111 {root} apfs rw\n".encode())
        with mock.patch.object(launchd_agent, "install_agent") as install:
            code = self.main("--mode", "install", "--archive", str(self.archive))
        self.assertEqual(code, 0, self.err.getvalue())
        plist = plistlib.loads(install.call_args.kwargs["plist"])
        self.assertEqual(plist["EnvironmentVariables"], {"TMPDIR": str(root / "tmp")})

    # --- install through the signed launcher -----------------------------------------

    def install_with(self, client: FakeClient) -> tuple[int, mock.MagicMock]:
        """Install against a watchable source with *client* as the tree's launcher client."""
        self.src.mkdir()
        self.host = dataclasses.replace(self.host, launchctl=fake_launchctl)
        with (
            mock.patch.object(cw_launcher, "launcher_client", return_value=client),
            mock.patch.object(cw_launcher, "_PLATFORM", "darwin"),
            mock.patch.object(launchd_agent, "install_agent") as install,
        ):
            code = self.main("--mode", "install", "--archive", str(self.archive))
        return code, install

    def test_a_healthy_launcher_installs_the_launcher_form(self) -> None:
        client = FakeClient(LAUNCHER)
        code, install = self.install_with(client)
        self.assertEqual(code, 0, self.err.getvalue())
        plist = plistlib.loads(install.call_args.kwargs["plist"])
        args = ck_agent.script_args(self.config, self.state)
        self.assertEqual(
            plist["ProgramArguments"],
            [LAUNCHER, "--python", PYTHON, "--script", str(SCRIPT), "--", *args],
        )
        # locate went through launchd_agent's run seam, shaped as the client's.
        self.assertEqual(client.calls, [(str(SCRIPT), args, PYTHON, f"0:{LAUNCHER}")])

    def test_a_venv_install_registers_its_bin_python(self) -> None:
        self.host = dataclasses.replace(self.host, prefix=at("/opt/venv"))
        code, install = self.install_with(FakeClient(LAUNCHER))
        self.assertEqual(code, 0, self.err.getvalue())
        plist = plistlib.loads(install.call_args.kwargs["plist"])
        self.assertEqual(plist["ProgramArguments"][2], f"{at('/opt/venv')}/bin/python")

    def test_no_launcher_answered_installs_the_direct_form(self) -> None:
        code, install = self.install_with(FakeClient(None))
        self.assertEqual(code, 0, self.err.getvalue())
        plist = plistlib.loads(install.call_args.kwargs["plist"])
        self.assertEqual(
            plist["ProgramArguments"],
            [PYTHON, str(SCRIPT), *ck_agent.script_args(self.config, self.state)],
        )

    def test_an_unhealthy_launcher_refuses_and_writes_nothing(self) -> None:
        refusal = FakeClient.LauncherRefused("The launcher is present but not healthy")
        code, install = self.install_with(FakeClient(refusal))
        self.assertEqual(code, 2)
        self.assertEqual(
            self.err.getvalue(), "ERROR: The launcher is present but not healthy\n"
        )
        install.assert_not_called()
        self.assertFalse(self.config.exists())
        self.assertFalse(self.archive.exists())
        self.assertFalse(self.state.exists())

    def test_the_real_host_hands_install_the_live_fstab(self) -> None:
        # Construction only: nothing is installed, so no fstab is read.
        self.assertEqual(crashkeep.real_host().fstab, ck_agent.LIVE_FSTAB)

    def test_the_real_host_hands_install_this_process_s_prefixes(self) -> None:
        host = crashkeep.real_host()
        self.assertEqual(host.prefix, sys.prefix)
        self.assertEqual(host.base_prefix, sys.base_prefix)

    def test_install_again_from_an_existing_config_needs_no_archive(self) -> None:
        self.write_config()
        self.src.mkdir()
        with mock.patch.object(launchd_agent, "install_agent") as install:
            self.assertEqual(self.main("--mode", "install"), 0)
            self.assertEqual(
                self.main("--mode", "install", "--archive", str(self.archive)), 0
            )
        self.assertEqual(install.call_count, 2)

    def test_install_without_a_config_or_an_archive_is_refused(self) -> None:
        self.assertEqual(self.main("--mode", "install"), 2)
        self.assertIn("--archive", self.err.getvalue())
        self.assertFalse(self.config.exists())

    def test_install_refuses_a_different_archive_than_the_config_names(self) -> None:
        self.write_config()
        other = self.root / "other"
        self.assertEqual(self.main("--mode", "install", "--archive", str(other)), 2)
        self.assertIn("already names the archive", self.err.getvalue())

    def test_a_refused_archive_writes_no_config_and_a_good_one_then_installs(
        self,
    ) -> None:
        self.src.mkdir()
        inside = self.src / "kept"
        with mock.patch.object(launchd_agent, "install_agent") as install:
            refused = self.main("--mode", "install", "--archive", str(inside))
            self.assertFalse(self.config.exists())
            self.assertIn("inside the source", self.err.getvalue())
            good = self.main("--mode", "install", "--archive", str(self.archive))
        self.assertEqual((refused, good), (2, 0))
        self.assertEqual(install.call_count, 1)
        self.assertTrue(self.config.is_file())

    def test_an_archive_with_a_control_character_writes_no_config(self) -> None:
        self.assertEqual(
            self.main("--mode", "install", "--archive", str(self.root / "a\x01b")), 2
        )
        self.assertIn("control character", self.err.getvalue())
        self.assertFalse(self.config.exists())

    def test_a_relative_config_with_relative_sources_installs(self) -> None:
        """A relative --config is made absolute once, so its relative paths are too."""
        text = 'archive = "../archive"\nsources = ["../src"]\n'
        write_file(self.config.parent, self.config.name, text.encode())
        self.src.mkdir()
        here = Path.cwd()
        os.chdir(self.root)
        self.addCleanup(os.chdir, here)
        relative = self.config.relative_to(self.root)
        with mock.patch.object(launchd_agent, "install_agent") as install:
            code = crashkeep.main(
                ["--config", str(relative), "--state", "state", "--mode", "install"],
                self.host,
            )
        self.assertEqual(code, 0, self.err.getvalue())
        plist = plistlib.loads(install.call_args.kwargs["plist"])
        watched = [Path(path).resolve() for path in plist["WatchPaths"]]
        self.assertEqual(watched, [self.src.resolve(), Path(self.devices).resolve()])
        args = plist["ProgramArguments"]
        self.assertEqual(Path(args[args.index("--state") + 1]), self.state.resolve())

    def test_launchd_not_settling_is_exit_2(self) -> None:
        self.write_config()
        self.src.mkdir()
        failure = launchd_agent.LaunchdError("launchd did not settle")
        with mock.patch.object(launchd_agent, "install_agent", side_effect=failure):
            self.assertEqual(self.main("--mode", "install"), 2)
        self.assertIn("launchd did not settle", self.err.getvalue())

    @unittest.skipIf(NO_SYMLINKS, NEEDS_SYMLINKS)
    def test_install_refuses_dangling_symlink_and_symlink_parent_config(self) -> None:
        self.config.parent.mkdir(parents=True, exist_ok=True)
        self.config.symlink_to(self.root / "missing.toml")
        code = self.main("--mode", "install", "--archive", str(self.archive))
        self.assertEqual(code, 2)
        self.assertIn("cannot read", self.err.getvalue())
        self.assertTrue(self.config.is_symlink())
        with self.assertRaisesRegex(ck_config.ConfigError, "refusing to overwrite"):
            ck_install_modes._write_new_config(self.config, self.archive, self.host)
        real_dir = self.root / "real-cfg"
        real_dir.mkdir()
        link_dir = self.root / "link-cfg"
        link_dir.symlink_to(real_dir, target_is_directory=True)
        self.config = link_dir / "config.toml"
        self.err.seek(0)
        self.err.truncate()
        code = self.main("--mode", "install", "--archive", str(self.archive))
        self.assertEqual(code, 2)
        self.assertIn("symlink directory", self.err.getvalue())

    # --- status ------------------------------------------------------------------------

    def status(self, agent: launchd_agent.AgentState = LOADED) -> int:
        """Run status with launchd answering `agent`."""
        with answers(agent):
            return self.main("--mode", "status")

    def test_status_of_a_fresh_install_is_unjudged(self) -> None:
        self.write_config()
        self.assertEqual(self.status(), 2)
        self.assertIn("no recorded run", self.out.getvalue())

    def test_status_without_a_config_is_not_set_up(self) -> None:
        self.assertEqual(self.status(), 2)
        self.assertIn("not set up", self.out.getvalue())

    def test_status_with_an_invalid_config_needs_attention(self) -> None:
        self.write_config(extra="surprise = 1\n")
        self.assertEqual(self.status(), 1)
        self.assertIn("unknown key", self.out.getvalue())

    @unittest.skipIf(NO_SYMLINKS, NEEDS_SYMLINKS)
    def test_status_with_a_dangling_symlink_config_needs_attention(self) -> None:
        self.config.parent.mkdir(parents=True, exist_ok=True)
        self.config.symlink_to(self.root / "missing.toml")
        self.assertEqual(self.status(), 1)
        self.assertIn("the config needs attention", self.out.getvalue())

    def test_status_after_a_good_run_is_healthy(self) -> None:
        self.write_config()
        self.write_record()
        self.assertEqual(self.status(), 0)
        self.assertIn("healthy", self.out.getvalue())

    def test_status_of_a_stale_record_needs_attention(self) -> None:
        """Runs failing before they record leave an old record: status says so."""
        self.write_config()
        self.write_record(finished=NOW - timedelta(days=4))
        self.assertEqual(self.status(), 1)
        self.assertIn("no run has recorded since", self.out.getvalue())

    def test_status_after_a_failed_run_needs_attention(self) -> None:
        self.write_config()
        self.write_record(failed=1)
        self.assertEqual(self.status(), 1)
        self.assertIn("/x: boom", self.out.getvalue())

    def test_status_uses_the_configured_size_warning(self) -> None:
        self.write_config(extra="warn_size_mb = 1\n")
        self.write_record()
        write_file(self.archive / "2021-03", "big.ips", b"x" * (1024 * 1024 + 1))
        self.assertEqual(self.status(), 1)
        self.assertIn("over the 1 MB warning", self.out.getvalue())

    def test_status_with_an_unreadable_record_needs_attention(self) -> None:
        self.write_config()
        (self.state / ck_state.LAST_RUN_NAME).mkdir(parents=True)
        self.assertEqual(self.status(), 1)
        self.assertIn("cannot be read", self.out.getvalue())
        self.assertEqual(self.err.getvalue(), "")

    def test_status_with_a_malformed_record_needs_attention(self) -> None:
        self.write_config()
        self.state.mkdir(parents=True, exist_ok=True)
        (self.state / ck_state.LAST_RUN_NAME).write_bytes(b"not json")
        self.assertEqual(self.status(), 1)
        self.assertIn("malformed", self.out.getvalue())

    # --- uninstall and help ------------------------------------------------------------

    def test_uninstall_keeps_config_and_archive(self) -> None:
        self.write_config()
        self.archive.mkdir()
        with mock.patch.object(launchd_agent, "uninstall_agent") as uninstall:
            self.assertEqual(self.main("--mode", "uninstall"), 0)
        self.assertEqual(uninstall.call_args.kwargs["label"], ck_agent.LABEL)
        self.assertTrue(self.config.is_file())
        self.assertTrue(self.archive.is_dir())
        self.assertIn(
            "the config, the state, and every archived copy are kept",
            self.out.getvalue(),
        )

    def test_help_shows_the_prerequisites(self) -> None:
        self.assertIn("Prerequisites", crashkeep.build_parser().format_help())


if __name__ == "__main__":
    unittest.main()

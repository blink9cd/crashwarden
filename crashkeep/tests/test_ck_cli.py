"""Tests for crashkeep.py: modes, exit codes and messages, through a fake Host.

Every test names temporary sources only, in its config or by replacing the default list, so
no test reads the real report folders; launchd is replaced at `launchd_agent`'s own calls,
so none touches the real launchd.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import io
import os
import plistlib
import stat
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import ck_agent
import ck_config
import ck_run
import ck_state
import launchd_agent
import run_lock
from _ck_fixtures import crash_ips, write_file

_SCRIPT = Path(__file__).resolve().parents[1] / "crashkeep.py"
_SPEC = importlib.util.spec_from_file_location("crashkeep_cli", _SCRIPT)
assert _SPEC is not None and _SPEC.loader is not None
crashkeep = importlib.util.module_from_spec(_SPEC)
# Registered before it runs: dataclasses resolve a class's annotations through sys.modules.
sys.modules[_SPEC.name] = crashkeep
_SPEC.loader.exec_module(crashkeep)

NOW = datetime(2021, 3, 4, 5, 6, 7, tzinfo=timezone.utc)
PYTHON = "/opt/py/bin/python3"
LOADED = launchd_agent.AgentState.LOADED


class CliTest(unittest.TestCase):
    """main() against temporary folders, a fake Host and a replaced launchd."""

    def setUp(self) -> None:
        """A temporary home, source, archive, state and config path, and a fake Host."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.home = self.root / "home"
        self.src = self.root / "src"
        self.archive = self.root / "archive"
        self.state = self.root / "state"
        self.config = self.root / "conf" / "config.toml"
        self.out, self.err = io.StringIO(), io.StringIO()
        self.host = crashkeep.Host(
            env={},
            home=self.home,
            launchctl=lambda: mock.sentinel.ctl,
            now=lambda: NOW,
            python=PYTHON,
            script=_SCRIPT,
            out=self.out,
            err=self.err,
        )
        # The default sources include absolute system folders that exist on a Mac; every
        # test replaces them with temporary ones, a present and a missing one.
        defaults = mock.patch.object(
            ck_config, "DEFAULT_SOURCES", (str(self.src), str(self.root / "missing"))
        )
        defaults.start()
        self.addCleanup(defaults.stop)

    def main(self, *argv: str) -> int:
        """Run main with this test's config and state, and the given arguments."""
        return crashkeep.main(
            ["--config", str(self.config), "--state", str(self.state), *argv],
            self.host,
        )

    def write_config(self, extra: str = "") -> None:
        """Write a config naming this test's archive and its one temporary source."""
        text = f'archive = "{self.archive}"\nsources = ["{self.src}"]\n{extra}'
        write_file(self.config.parent, self.config.name, text.encode())

    def write_record(self, *, failed: int = 0, finished: datetime = NOW) -> None:
        """Record a last run, failed or not, finished at `finished`."""
        failures = ("/x: boom",) if failed else ()
        record = ck_state.RunRecord(
            finished.isoformat(timespec="seconds"), 1, 0, 0, failed, (), failures
        )
        ck_state.write_last_run(self.state, record)

    # --- run ---------------------------------------------------------------------------

    def test_run_keeps_a_crash_and_prints_the_counts(self) -> None:
        self.write_config()
        write_file(self.src, "a.ips", crash_ips())
        self.assertEqual(self.main("--mode", "run"), 0)
        self.assertIn("1 new, 0 already kept, 0 skipped, 0 failed", self.out.getvalue())
        self.assertEqual(self.err.getvalue(), "")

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
        self.assertIn("another run is in progress", self.out.getvalue())

    def test_a_failed_item_exits_1_and_names_it_on_stderr(self) -> None:
        self.write_config()
        write_file(self.src, "a.ips", crash_ips())
        refused = PermissionError(13, "Permission denied")
        with mock.patch.object(ck_run, "_read_prefix", side_effect=refused):
            self.assertEqual(self.main("--mode", "run"), 1)
        self.assertIn("1 failed", self.out.getvalue())
        self.assertIn("a.ips: PermissionError", self.err.getvalue())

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
        self.assertEqual(stat.S_IMODE(self.config.stat().st_mode), 0o600)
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
        self.assertEqual(plist["ProgramArguments"][1], str(_SCRIPT))
        self.assertEqual(plist["WatchPaths"], [str(self.src)])
        self.assertTrue(self.archive.is_dir())
        self.assertTrue(self.state.is_dir())
        self.assertIn("installed local.crashkeep", self.out.getvalue())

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
        self.assertEqual(watched, [self.src.resolve()])
        args = plist["ProgramArguments"]
        self.assertEqual(Path(args[args.index("--state") + 1]), self.state.resolve())

    def test_launchd_not_settling_is_exit_2(self) -> None:
        self.write_config()
        self.src.mkdir()
        failure = launchd_agent.LaunchdError("launchd did not settle")
        with mock.patch.object(launchd_agent, "install_agent", side_effect=failure):
            self.assertEqual(self.main("--mode", "install"), 2)
        self.assertIn("launchd did not settle", self.err.getvalue())

    # --- status ------------------------------------------------------------------------

    def status(self, agent: launchd_agent.AgentState = LOADED) -> int:
        """Run status with launchd answering `agent`."""
        with mock.patch.object(launchd_agent, "agent_state", return_value=agent):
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

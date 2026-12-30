"""Tests for ck_agent: the plist crashkeep builds and what it hands launchd_agent.

The library's own install and uninstall sequence is tested in launchd_agent's own suite; these
tests check only what crashkeep hands it, by patching the library's functions, so nothing here
reaches the real launchd or the real home folder.
"""

from __future__ import annotations

import dataclasses
import json
import plistlib
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import ck_agent
import ck_config
import launchd_agent
import scratch_layout
from _ck_fixtures import NEEDS_SYMLINKS, NO_SYMLINKS, at

HOME = Path("/nonexistent-home")
# The tray this agent belongs to, found from this file and read as text, never imported.
APP_LAYOUT = Path(__file__).resolve().parents[2] / "menubar" / "layout.json"
_BASE = ck_agent.AgentSpec(
    home=HOME,
    python=at("/opt/py/bin/python3"),
    script=Path(at("/opt/ck/crashkeep.py")),
    config_path=Path(at("/cfg/config.toml")),
    state_dir=Path(at("/state")),
    watch=(Path(at("/r1")), Path(at("/r2"))),
)


def _spec(**changes: Any) -> ck_agent.AgentSpec:
    """The base spec with `changes` applied.

    `Any` because the cases deliberately mix field types (a relative path, an empty watch
    tuple) through one table; mypy's dataclass plugin checks each keyword against every field.
    """
    return dataclasses.replace(_BASE, **changes)


class PlistTest(unittest.TestCase):
    """render_plist, plist_path and watched_sources."""

    def test_the_app_bundle_id_is_the_apps_layouts(self) -> None:
        layout = json.loads(APP_LAYOUT.read_text(encoding="utf-8"))
        self.assertEqual(ck_agent.APP_BUNDLE_ID, layout["bundle_id"])

    def test_the_agent_names_its_app(self) -> None:
        plist = plistlib.loads(ck_agent.render_plist(_spec()))
        self.assertEqual(plist["AssociatedBundleIdentifiers"], [ck_agent.APP_BUNDLE_ID])

    def test_the_plist_runs_the_tool_on_change_at_load_and_daily(self) -> None:
        plist = plistlib.loads(ck_agent.render_plist(_spec()))
        self.assertEqual(plist["Label"], ck_agent.LABEL)
        self.assertEqual(
            plist["ProgramArguments"],
            [
                at("/opt/py/bin/python3"),
                at("/opt/ck/crashkeep.py"),
                "--mode",
                "run",
                "--config",
                at("/cfg/config.toml"),
                "--state",
                at("/state"),
            ],
        )
        self.assertEqual(plist["WatchPaths"], [at("/r1"), at("/r2")])
        self.assertIs(plist["RunAtLoad"], True)
        self.assertEqual(plist["StartCalendarInterval"], ck_agent.DEFAULT_DAILY_AT)
        self.assertEqual(plist["ThrottleInterval"], ck_agent.THROTTLE_S)
        self.assertEqual(plist["ProcessType"], launchd_agent.PROCESS_TYPE_STANDARD)
        self.assertEqual(plist["StandardOutPath"], at("/state/" + ck_agent.LOG_NAME))
        self.assertEqual(plist["StandardErrorPath"], at("/state/" + ck_agent.LOG_NAME))
        # Unrouted, the job inherits launchd's own environment unchanged.
        self.assertNotIn("EnvironmentVariables", plist)

    def test_the_direct_form_is_byte_for_byte_the_plist_before_the_launcher_plus_its_app(
        self,
    ) -> None:
        # Pinned whole, so a launcher change cannot move a key in the direct form.
        expected = {
            "Label": ck_agent.LABEL,
            "ProgramArguments": [
                at("/opt/py/bin/python3"),
                at("/opt/ck/crashkeep.py"),
                *ck_agent.script_args(Path(at("/cfg/config.toml")), Path(at("/state"))),
            ],
            "WatchPaths": [at("/r1"), at("/r2")],
            "RunAtLoad": True,
            "StartCalendarInterval": dict(ck_agent.DEFAULT_DAILY_AT),
            "ThrottleInterval": ck_agent.THROTTLE_S,
            "ProcessType": launchd_agent.PROCESS_TYPE_STANDARD,
            "StandardOutPath": at("/state/" + ck_agent.LOG_NAME),
            "StandardErrorPath": at("/state/" + ck_agent.LOG_NAME),
            "AssociatedBundleIdentifiers": [ck_agent.APP_BUNDLE_ID],
        }
        self.assertEqual(ck_agent.render_plist(_spec()), plistlib.dumps(expected))

    def test_the_script_args_run_the_tool_on_its_config_and_state(self) -> None:
        self.assertEqual(
            ck_agent.script_args(Path(at("/cfg/config.toml")), Path(at("/state"))),
            [
                "--mode",
                "run",
                "--config",
                at("/cfg/config.toml"),
                "--state",
                at("/state"),
            ],
        )

    def test_a_given_program_replaces_only_the_program_arguments(self) -> None:
        program = (
            at("/opt/launcher"),
            "--python",
            at("/opt/py/bin/python"),
            "--",
            "--mode",
        )
        direct = plistlib.loads(ck_agent.render_plist(_spec()))
        through = plistlib.loads(ck_agent.render_plist(_spec(program=program)))
        self.assertEqual(through["ProgramArguments"], list(program))
        del direct["ProgramArguments"], through["ProgramArguments"]
        self.assertEqual(through, direct)

    def test_the_plist_carries_the_scratch_environment_it_is_given(self) -> None:
        scratch = {"TMPDIR": at("/opt/fake/scratch/tmp")}
        plist = plistlib.loads(ck_agent.render_plist(_spec(scratch=scratch)))
        self.assertEqual(plist["EnvironmentVariables"], scratch)

    def test_the_plist_runs_daily_at_the_specs_time(self) -> None:
        spec = _spec(daily_at={"Hour": 6, "Minute": 30})
        plist = plistlib.loads(ck_agent.render_plist(spec))
        self.assertEqual(plist["StartCalendarInterval"], {"Hour": 6, "Minute": 30})

    def test_the_default_daily_time_is_the_configs(self) -> None:
        self.assertEqual(ck_agent.DEFAULT_DAILY_AT, ck_config.DEFAULT_DAILY_AT)
        self.assertEqual(_BASE.daily_at, {"Hour": 12, "Minute": 0})

    def test_the_plist_carries_the_specs_label(self) -> None:
        plist = plistlib.loads(
            ck_agent.render_plist(_spec(label="local.crashkeep.selftest"))
        )
        self.assertEqual(plist["Label"], "local.crashkeep.selftest")

    def test_each_unsafe_spec_is_refused(self) -> None:
        for change in (
            {"python": "python3"},
            {"script": Path("rel.py")},
            {"state_dir": Path("state")},
            {"watch": (Path(at("/r1")), Path("rel"))},
            {"config_path": Path(at("/a\nb"))},
            {"config_path": Path(at("/a\x1fb"))},
            {"config_path": Path(at("/a\x7fb"))},
            {"watch": ()},
            {"scratch": {"TMPDIR": "tmp"}},
            {"scratch": {"TMPDIR": at("/a\nb")}},
            {"program": ()},
            {"program": ("launcher", "--python")},
            {"program": (at("/a\nb"), "--python")},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                ck_agent.render_plist(_spec(**change))

    def test_the_plist_path_is_the_users_launch_agents_folder(self) -> None:
        self.assertEqual(
            ck_agent.plist_path(HOME),
            HOME / "Library" / "LaunchAgents" / "local.crashkeep.plist",
        )

    def test_the_selftest_label_is_a_valid_plist_name(self) -> None:
        self.assertEqual(
            ck_agent.plist_path(HOME, "local.crashkeep.selftest").name,
            "local.crashkeep.selftest.plist",
        )

    def test_a_bad_label_is_refused(self) -> None:
        with self.assertRaises(ValueError):
            ck_agent.plist_path(HOME, "../escape")

    def test_only_existing_folders_are_watched(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            here = Path(tmp)
            a_file = here / "file"
            a_file.write_text("", encoding="utf-8", newline="\n")
            self.assertEqual(
                ck_agent.watched_sources((here, here / "missing", a_file)), (here,)
            )


class ScratchEnvironmentTest(unittest.TestCase):
    """scratch_environment, against an invented home and fstab, never the real ones."""

    def setUp(self) -> None:
        """A temporary home and the path of an fstab beside it."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "home"
        self.fstab = Path(tmp.name) / "fstab"

    def test_a_configured_scratch_volume_routes_tmpdir(self) -> None:
        root = self.home / "workspace_files" / "scratch"
        self.fstab.write_text(
            f"UUID=0000-1111 {root} apfs rw\n", encoding="utf-8", newline="\n"
        )
        self.assertEqual(
            ck_agent.scratch_environment(self.home, self.fstab),
            {"TMPDIR": str(root / "tmp")},
        )

    def test_no_fstab_named_reads_nothing_and_routes_nothing(self) -> None:
        # The library's reader fails if touched, so None must never reach it.
        with mock.patch.object(
            scratch_layout, "launchd_environment", side_effect=AssertionError("read")
        ):
            self.assertEqual(ck_agent.scratch_environment(self.home, None), {})

    def test_the_live_fstab_is_the_systems(self) -> None:
        self.assertEqual(ck_agent.LIVE_FSTAB, scratch_layout.DEFAULT_FSTAB)

    def test_no_scratch_volume_routes_nothing(self) -> None:
        self.assertEqual(ck_agent.scratch_environment(self.home, self.fstab), {})
        self.fstab.write_text(
            "UUID=0000-1111 /elsewhere apfs rw\n", encoding="utf-8", newline="\n"
        )
        self.assertEqual(ck_agent.scratch_environment(self.home, self.fstab), {})


class InstallTest(unittest.TestCase):
    """install, uninstall and state hand the library the right arguments."""

    @unittest.skipIf(NO_SYMLINKS, NEEDS_SYMLINKS)
    def test_a_homebrew_install_stores_the_paths_an_upgrade_keeps(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            prefix = Path(tmp).resolve()
            keg = prefix / "Cellar" / "crashwarden" / "1.0.0"
            keg.mkdir(parents=True)
            opt = prefix / "opt" / "crashwarden"
            opt.parent.mkdir()
            opt.symlink_to(keg, target_is_directory=True)
            spec = _spec(
                python=str(keg / "libexec" / "venv" / "bin" / "python"),
                script=keg / "libexec" / "crashkeep.py",
            )
            with mock.patch.object(launchd_agent, "install_agent") as install:
                ck_agent.install(spec, mock.sentinel.ctl)
        program = plistlib.loads(install.call_args.kwargs["plist"])["ProgramArguments"]
        self.assertEqual(
            program[:2],
            [
                str(opt / "libexec" / "venv" / "bin" / "python"),
                str(opt / "libexec" / "crashkeep.py"),
            ],
        )

    def test_install_hands_the_rendered_plist_to_the_library(self) -> None:
        ctl = mock.sentinel.ctl
        with mock.patch.object(launchd_agent, "install_agent") as install:
            target = ck_agent.install(_spec(), ctl)
        install.assert_called_once_with(
            ctl,
            label=ck_agent.LABEL,
            plist_path=target,
            plist=ck_agent.render_plist(_spec()),
        )
        self.assertEqual(target, ck_agent.plist_path(HOME))

    def test_install_writes_to_an_explicit_plist_path(self) -> None:
        ctl = mock.sentinel.ctl
        with tempfile.TemporaryDirectory() as tmp:
            plist_at = Path(tmp) / "agent.plist"
            with mock.patch.object(launchd_agent, "install_agent") as install:
                target = ck_agent.install(_spec(), ctl, plist_at=plist_at)
        self.assertEqual(target, plist_at)
        self.assertEqual(install.call_args.kwargs["plist_path"], plist_at)

    def test_an_unsafe_spec_is_refused_before_the_library_runs(self) -> None:
        with mock.patch.object(launchd_agent, "install_agent") as install:
            with self.assertRaises(ValueError):
                ck_agent.install(_spec(watch=()), mock.sentinel.ctl)
        install.assert_not_called()

    def test_uninstall_passes_through(self) -> None:
        ctl = mock.sentinel.ctl
        with mock.patch.object(launchd_agent, "uninstall_agent") as uninstall:
            ck_agent.uninstall(HOME, ctl)
        uninstall.assert_called_once_with(
            ctl, label=ck_agent.LABEL, plist_path=ck_agent.plist_path(HOME)
        )

    def test_uninstall_uses_an_explicit_label_and_plist_path(self) -> None:
        ctl = mock.sentinel.ctl
        plist_at = Path(at("/elsewhere/agent.plist"))
        with mock.patch.object(launchd_agent, "uninstall_agent") as uninstall:
            ck_agent.uninstall(
                HOME, ctl, label="local.crashkeep.selftest", plist_at=plist_at
            )
        uninstall.assert_called_once_with(
            ctl, label="local.crashkeep.selftest", plist_path=plist_at
        )


class WatchListTest(unittest.TestCase):
    """watch_list: existing sources, then each recorded discovered folder, unchecked."""

    def setUp(self) -> None:
        """A temporary home."""
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def make_dir(self, relative: str) -> Path:
        """Create `relative` under the home and return it."""
        folder = self.home / relative
        folder.mkdir(parents=True)
        return folder

    def test_recorded_folders_join_the_watch_list_without_an_existence_check(
        self,
    ) -> None:
        source = self.make_dir("src")
        got = ck_agent.watch_list(
            (source,), ("discord/Crashpad/completed",), home=self.home
        )
        self.assertEqual(
            (
                source,
                self.home / "Library/Application Support/discord/Crashpad/completed",
            ),
            got,
        )

    def test_a_recorded_folder_already_watched_is_not_repeated(self) -> None:
        folder = self.make_dir("Library/Application Support/A/Crashpad/completed")
        twice = ("A/Crashpad/completed", "A/Crashpad/completed")
        self.assertEqual(
            (folder,), ck_agent.watch_list((folder,), twice, home=self.home)
        )

    def test_a_recorded_folder_named_twice_is_watched_once(self) -> None:
        twice = ("B/Crashpad/pending", "B/Crashpad/pending")
        got = ck_agent.watch_list((), twice, home=self.home)
        self.assertEqual(
            (self.home / "Library/Application Support/B/Crashpad/pending",), got
        )

    def test_a_missing_source_is_still_left_out(self) -> None:
        self.assertEqual(
            (), ck_agent.watch_list((self.home / "missing",), (), home=self.home)
        )

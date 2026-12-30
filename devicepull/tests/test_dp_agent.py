"""Tests for dp_agent: the plist devicepull builds and what it hands launchd_agent.

The library's own install and uninstall sequence is tested in launchd_agent's own suite; these
tests check only what devicepull hands it, by patching the library's functions, so nothing
here reaches the real launchd or the real home folder.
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

import dp_agent
import dp_config
import launchd_agent
import scratch_layout

HOME = Path("/nonexistent-home")
# The tray this agent belongs to, found from this file and read as text, never imported.
APP_LAYOUT = Path(__file__).resolve().parents[2] / "menubar" / "layout.json"
_BASE = dp_agent.AgentSpec(
    home=HOME,
    python="/opt/py/bin/python3",
    script=Path("/opt/dp/devicepull.py"),
    config_path=Path("/cfg/devicepull.toml"),
    state_dir=Path("/state"),
)


def _spec(**changes: Any) -> dp_agent.AgentSpec:
    """The base spec with `changes` applied.

    `Any` because the cases deliberately mix field types through one table; mypy's
    dataclass plugin checks each keyword against every field.
    """
    return dataclasses.replace(_BASE, **changes)


class PlistTest(unittest.TestCase):
    """render_plist, script_args and plist_path."""

    def test_the_app_bundle_id_is_the_apps_layouts(self) -> None:
        layout = json.loads(APP_LAYOUT.read_text(encoding="utf-8"))
        self.assertEqual(dp_agent.APP_BUNDLE_ID, layout["bundle_id"])

    def test_the_agent_names_its_app(self) -> None:
        plist = plistlib.loads(dp_agent.render_plist(_spec()))
        self.assertEqual(plist["AssociatedBundleIdentifiers"], [dp_agent.APP_BUNDLE_ID])

    def test_the_direct_form_runs_daily_and_at_load(self) -> None:
        expected = {
            "Label": "local.devicepull",
            "ProgramArguments": [
                "/opt/py/bin/python3",
                "/opt/dp/devicepull.py",
                "--mode",
                "run",
                "--config",
                "/cfg/devicepull.toml",
                "--state",
                "/state",
            ],
            "RunAtLoad": True,
            "StartCalendarInterval": {"Hour": 12, "Minute": 40},
            "ProcessType": launchd_agent.PROCESS_TYPE_STANDARD,
            "StandardOutPath": "/state/agent.log",
            "StandardErrorPath": "/state/agent.log",
            "AssociatedBundleIdentifiers": [dp_agent.APP_BUNDLE_ID],
        }
        self.assertEqual(dp_agent.render_plist(_spec()), plistlib.dumps(expected))

    def test_a_given_program_replaces_only_the_program_arguments(self) -> None:
        program = ("/opt/launcher", "--python", "/opt/py/bin/python", "--", "--mode")
        direct = plistlib.loads(dp_agent.render_plist(_spec()))
        through = plistlib.loads(dp_agent.render_plist(_spec(program=program)))
        self.assertEqual(through["ProgramArguments"], list(program))
        del direct["ProgramArguments"], through["ProgramArguments"]
        self.assertEqual(through, direct)

    def test_the_plist_carries_the_scratch_environment_it_is_given(self) -> None:
        scratch = {"TMPDIR": "/opt/fake/scratch/tmp"}
        plist = plistlib.loads(dp_agent.render_plist(_spec(scratch=scratch)))
        self.assertEqual(plist["EnvironmentVariables"], scratch)

    def test_each_unsafe_spec_is_refused(self) -> None:
        for change in (
            {"python": "python3"},
            {"script": Path("rel.py")},
            {"state_dir": Path("state")},
            {"config_path": Path("/a\nb")},
            {"config_path": Path("/a\x7fb")},
            {"scratch": {"TMPDIR": "tmp"}},
            {"program": ()},
            {"program": ("launcher", "--python")},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                dp_agent.render_plist(_spec(**change))

    def test_the_plist_runs_at_the_spec_s_daily_time(self) -> None:
        spec = _spec(daily_at={"Hour": 6, "Minute": 30})
        plist = plistlib.loads(dp_agent.render_plist(spec))
        self.assertEqual(plist["StartCalendarInterval"], {"Hour": 6, "Minute": 30})
        self.assertEqual(_BASE.daily_at, dp_config.DEFAULT_DAILY_AT)

    def test_the_plist_path_is_the_users_launch_agents_folder(self) -> None:
        self.assertEqual(
            dp_agent.plist_path(HOME),
            HOME / "Library" / "LaunchAgents" / "local.devicepull.plist",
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
            dp_agent.scratch_environment(self.home, self.fstab),
            {"TMPDIR": str(root / "tmp")},
        )

    def test_no_fstab_named_reads_nothing_and_routes_nothing(self) -> None:
        with mock.patch.object(
            scratch_layout, "launchd_environment", side_effect=AssertionError("read")
        ):
            self.assertEqual(dp_agent.scratch_environment(self.home, None), {})

    def test_the_live_fstab_is_the_systems(self) -> None:
        self.assertEqual(dp_agent.LIVE_FSTAB, scratch_layout.DEFAULT_FSTAB)


def _config(daily_at: dict[str, int] | None = None) -> dp_config.Config:
    """An invented one-device config, at `daily_at` or the default time."""
    config = dp_config.Config(
        devices=(dp_config.Device("device-one", Path("/in")),),
        stale_days=7,
        timeout_seconds=90,
    )
    if daily_at is None:
        return config
    return dataclasses.replace(config, daily_at=daily_at)


class DriftTest(unittest.TestCase):
    """drift: the installed plist's calendar against the config's daily time."""

    def test_drift_names_a_changed_time(self) -> None:
        installed = {"StartCalendarInterval": {"Hour": 12, "Minute": 40}}
        self.assertEqual(
            (
                "the installed agent runs daily at 12:40, the config says 06:30; "
                "reinstall it",
            ),
            dp_agent.drift(_config({"Hour": 6, "Minute": 30}), installed),
        )

    def test_no_drift_when_they_agree_or_nothing_is_installed(self) -> None:
        installed: dict[str, object] = {
            "StartCalendarInterval": {"Hour": 12, "Minute": 40}
        }
        self.assertEqual((), dp_agent.drift(_config(), installed))
        self.assertEqual((), dp_agent.drift(_config(), None))

    def test_an_unreadable_installed_calendar_is_drift(self) -> None:
        for calendar in (None, "12:40", {"Hour": 12}, {"Hour": "12", "Minute": 40}):
            with self.subTest(calendar=calendar):
                installed = {"StartCalendarInterval": calendar}
                self.assertEqual(
                    (
                        "the installed agent runs daily at an unreadable time, the "
                        "config says 12:40; reinstall it",
                    ),
                    dp_agent.drift(_config(), installed),
                )


class InstallTest(unittest.TestCase):
    """install, uninstall and state hand the library the right arguments."""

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
                script=keg / "libexec" / "devicepull.py",
            )
            with mock.patch.object(launchd_agent, "install_agent") as install:
                dp_agent.install(spec, mock.sentinel.ctl)
        program = plistlib.loads(install.call_args.kwargs["plist"])["ProgramArguments"]
        self.assertEqual(
            program[:2],
            [
                str(opt / "libexec" / "venv" / "bin" / "python"),
                str(opt / "libexec" / "devicepull.py"),
            ],
        )

    def test_install_hands_the_rendered_plist_to_the_library(self) -> None:
        ctl = mock.sentinel.ctl
        with mock.patch.object(launchd_agent, "install_agent") as install:
            target = dp_agent.install(_spec(), ctl)
        install.assert_called_once_with(
            ctl,
            label=dp_agent.LABEL,
            plist_path=target,
            plist=dp_agent.render_plist(_spec()),
        )
        self.assertEqual(target, dp_agent.plist_path(HOME))

    def test_an_unsafe_spec_is_refused_before_the_library_runs(self) -> None:
        with mock.patch.object(launchd_agent, "install_agent") as install:
            with self.assertRaises(ValueError):
                dp_agent.install(_spec(python="python3"), mock.sentinel.ctl)
        install.assert_not_called()

    def test_uninstall_and_state_pass_through(self) -> None:
        ctl = mock.sentinel.ctl
        with mock.patch.object(launchd_agent, "uninstall_agent") as uninstall:
            dp_agent.uninstall(HOME, ctl)
        uninstall.assert_called_once_with(
            ctl, label=dp_agent.LABEL, plist_path=dp_agent.plist_path(HOME)
        )
        with mock.patch.object(
            launchd_agent, "agent_state", return_value=launchd_agent.AgentState.ABSENT
        ) as agent_state:
            self.assertIs(dp_agent.state(ctl), launchd_agent.AgentState.ABSENT)
        agent_state.assert_called_once_with(ctl, dp_agent.LABEL)

    def test_disabled_reads_launchd_s_switch_for_the_label(self) -> None:
        ctl = mock.sentinel.ctl
        with mock.patch.object(
            launchd_agent, "is_disabled", return_value=True
        ) as is_disabled:
            self.assertTrue(dp_agent.disabled(ctl))
        is_disabled.assert_called_once_with(ctl, dp_agent.LABEL)


if __name__ == "__main__":
    unittest.main()

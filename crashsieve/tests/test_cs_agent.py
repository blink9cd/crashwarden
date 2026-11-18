"""Tests for cs_agent: the alert agent's plist and what it hands launchd_agent.

The library's own install and uninstall sequence is tested in launchd_agent's own suite;
these tests check only what crashsieve hands it, by patching the library's functions, so
nothing here reaches the real launchd or the real home folder.
"""

from __future__ import annotations

import dataclasses
import plistlib
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import cs_libs

# cs_agent imports launchd_agent and os_schedule_gen, which only cs_libs puts on sys.path.
cs_libs.install(Path(cs_libs.__file__))

import cs_agent  # noqa: E402 - needs the library path installed above
import launchd_agent  # noqa: E402 - as above

HOME = Path("/nonexistent-home")
_BASE = cs_agent.AgentSpec(
    home=HOME,
    python="/opt/py/bin/python3",
    script=Path("/opt/cw/crashsieve.py"),
    store=Path("/opt/checkout/signatures.toml"),
    state_dir=Path("/state/crashwarden"),
    watch=Path("/state/crashkeep/last.json"),
)


def _spec(**changes: Any) -> cs_agent.AgentSpec:
    """The base spec with `changes` applied.

    `Any` because the cases deliberately mix field types (a relative path among them)
    through one table; mypy's dataclass plugin checks each keyword against every field.
    """
    return dataclasses.replace(_BASE, **changes)


class PlistTest(unittest.TestCase):
    """render_plist and plist_path."""

    def test_the_plist_runs_alert_on_crashkeeps_record_at_load_and_daily(self) -> None:
        plist = plistlib.loads(cs_agent.render_plist(_spec()))
        self.assertEqual(plist["Label"], "local.crashsieve.alert")
        self.assertEqual(
            plist["ProgramArguments"],
            [
                "/opt/py/bin/python3",
                "/opt/cw/crashsieve.py",
                "--mode",
                "alert",
                "--store",
                "/opt/checkout/signatures.toml",
                "--state",
                "/state/crashwarden",
            ],
        )
        self.assertEqual(plist["WatchPaths"], ["/state/crashkeep/last.json"])
        self.assertIs(plist["RunAtLoad"], True)
        self.assertEqual(plist["StartCalendarInterval"], {"Hour": 12, "Minute": 15})
        self.assertEqual(plist["ThrottleInterval"], cs_agent.THROTTLE_S)
        self.assertEqual(plist["ProcessType"], "Background")
        log = "/state/crashwarden/" + cs_agent.LOG_NAME
        self.assertEqual(
            (plist["StandardOutPath"], plist["StandardErrorPath"]), (log, log)
        )
        self.assertNotIn("EnvironmentVariables", plist)

    def test_the_install_time_xdg_homes_are_baked_into_the_environment(self) -> None:
        plist = plistlib.loads(
            cs_agent.render_plist(
                _spec(config_home=Path("/cfg"), state_home=Path("/st"))
            )
        )
        self.assertEqual(
            plist["EnvironmentVariables"],
            {"XDG_CONFIG_HOME": "/cfg", "XDG_STATE_HOME": "/st"},
        )

    def test_one_xdg_home_alone_is_baked_alone(self) -> None:
        plist = plistlib.loads(cs_agent.render_plist(_spec(state_home=Path("/st"))))
        self.assertEqual(plist["EnvironmentVariables"], {"XDG_STATE_HOME": "/st"})

    def test_the_plist_carries_the_specs_label(self) -> None:
        plist = plistlib.loads(
            cs_agent.render_plist(_spec(label="local.crashsieve.selftest"))
        )
        self.assertEqual(plist["Label"], "local.crashsieve.selftest")

    def test_each_unsafe_spec_is_refused(self) -> None:
        for change in (
            {"python": "python3"},
            {"script": Path("rel.py")},
            {"store": Path("signatures.toml")},
            {"state_dir": Path("state")},
            {"watch": Path("last.json")},
            {"store": Path("/a\nb")},
            {"store": Path("/a\x1fb")},
            {"store": Path("/a\x7fb")},
            {"config_home": Path("cfg")},
            {"state_home": Path("/a\nb")},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                cs_agent.render_plist(_spec(**change))

    def test_the_plist_path_is_the_users_launch_agents_folder(self) -> None:
        self.assertEqual(
            cs_agent.plist_path(HOME),
            HOME / "Library" / "LaunchAgents" / "local.crashsieve.alert.plist",
        )


class InstallTest(unittest.TestCase):
    """install, uninstall and state hand the library the right arguments."""

    def test_install_hands_the_rendered_plist_to_the_library(self) -> None:
        ctl = mock.sentinel.ctl
        with mock.patch.object(launchd_agent, "install_agent") as install:
            target = cs_agent.install(_spec(), ctl)
        install.assert_called_once_with(
            ctl,
            label=cs_agent.LABEL,
            plist_path=target,
            plist=cs_agent.render_plist(_spec()),
        )
        self.assertEqual(target, cs_agent.plist_path(HOME))

    def test_install_writes_to_an_explicit_plist_path(self) -> None:
        at = Path("/nonexistent-plists/agent.plist")
        with mock.patch.object(launchd_agent, "install_agent") as install:
            self.assertEqual(
                cs_agent.install(_spec(), mock.sentinel.ctl, plist_at=at), at
            )
        self.assertEqual(install.call_args.kwargs["plist_path"], at)

    def test_an_unsafe_spec_is_refused_before_the_library_runs(self) -> None:
        with mock.patch.object(launchd_agent, "install_agent") as install:
            with self.assertRaises(ValueError):
                cs_agent.install(_spec(store=Path("rel")), mock.sentinel.ctl)
        install.assert_not_called()

    def test_uninstall_names_the_label_and_its_plist(self) -> None:
        with mock.patch.object(launchd_agent, "uninstall_agent") as uninstall:
            cs_agent.uninstall(HOME, mock.sentinel.ctl)
        uninstall.assert_called_once_with(
            mock.sentinel.ctl,
            label=cs_agent.LABEL,
            plist_path=cs_agent.plist_path(HOME),
        )

    def test_state_asks_the_library_about_the_label(self) -> None:
        loaded = launchd_agent.AgentState.LOADED
        with mock.patch.object(
            launchd_agent, "agent_state", return_value=loaded
        ) as ask:
            self.assertIs(cs_agent.state(mock.sentinel.ctl), loaded)
        ask.assert_called_once_with(mock.sentinel.ctl, cs_agent.LABEL)


if __name__ == "__main__":
    unittest.main()

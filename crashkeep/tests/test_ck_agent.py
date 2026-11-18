"""Tests for ck_agent: the plist crashkeep builds and what it hands launchd_agent.

The library's own install and uninstall sequence is tested in launchd_agent's own suite; these
tests check only what crashkeep hands it, by patching the library's functions, so nothing here
reaches the real launchd or the real home folder.
"""

from __future__ import annotations

import dataclasses
import plistlib
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

import ck_agent
import launchd_agent

HOME = Path("/nonexistent-home")
_BASE = ck_agent.AgentSpec(
    home=HOME,
    python="/opt/py/bin/python3",
    script=Path("/opt/ck/crashkeep.py"),
    config_path=Path("/cfg/config.toml"),
    state_dir=Path("/state"),
    watch=(Path("/r1"), Path("/r2")),
)


def _spec(**changes: Any) -> ck_agent.AgentSpec:
    """The base spec with `changes` applied.

    `Any` because the cases deliberately mix field types (a relative path, an empty watch
    tuple) through one table; mypy's dataclass plugin checks each keyword against every field.
    """
    return dataclasses.replace(_BASE, **changes)


class PlistTest(unittest.TestCase):
    """render_plist, plist_path and watched_sources."""

    def test_the_plist_runs_the_tool_on_change_at_load_and_daily(self) -> None:
        plist = plistlib.loads(ck_agent.render_plist(_spec()))
        self.assertEqual(plist["Label"], ck_agent.LABEL)
        self.assertEqual(
            plist["ProgramArguments"],
            [
                "/opt/py/bin/python3",
                "/opt/ck/crashkeep.py",
                "--mode",
                "run",
                "--config",
                "/cfg/config.toml",
                "--state",
                "/state",
            ],
        )
        self.assertEqual(plist["WatchPaths"], ["/r1", "/r2"])
        self.assertIs(plist["RunAtLoad"], True)
        self.assertEqual(plist["StartCalendarInterval"], ck_agent.DAILY_AT)
        self.assertEqual(plist["ThrottleInterval"], ck_agent.THROTTLE_S)
        self.assertEqual(plist["ProcessType"], launchd_agent.PROCESS_TYPE_BACKGROUND)
        self.assertEqual(plist["StandardOutPath"], "/state/" + ck_agent.LOG_NAME)
        self.assertEqual(plist["StandardErrorPath"], "/state/" + ck_agent.LOG_NAME)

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
            {"watch": (Path("/r1"), Path("rel"))},
            {"config_path": Path("/a\nb")},
            {"config_path": Path("/a\x1fb")},
            {"config_path": Path("/a\x7fb")},
            {"watch": ()},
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


class InstallTest(unittest.TestCase):
    """install, uninstall and state hand the library the right arguments."""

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
            at = Path(tmp) / "agent.plist"
            with mock.patch.object(launchd_agent, "install_agent") as install:
                self.assertEqual(ck_agent.install(_spec(), ctl, plist_at=at), at)
        self.assertEqual(install.call_args.kwargs["plist_path"], at)

    def test_an_unsafe_spec_is_refused_before_the_library_runs(self) -> None:
        with mock.patch.object(launchd_agent, "install_agent") as install:
            with self.assertRaises(ValueError):
                ck_agent.install(_spec(watch=()), mock.sentinel.ctl)
        install.assert_not_called()

    def test_uninstall_and_state_pass_through(self) -> None:
        ctl = mock.sentinel.ctl
        with mock.patch.object(launchd_agent, "uninstall_agent") as uninstall:
            ck_agent.uninstall(HOME, ctl)
        uninstall.assert_called_once_with(
            ctl, label=ck_agent.LABEL, plist_path=ck_agent.plist_path(HOME)
        )
        with mock.patch.object(
            launchd_agent, "agent_state", return_value=launchd_agent.AgentState.ABSENT
        ) as agent_state:
            self.assertIs(ck_agent.state(ctl), launchd_agent.AgentState.ABSENT)
        agent_state.assert_called_once_with(ctl, ck_agent.LABEL)

    def test_uninstall_uses_an_explicit_label_and_plist_path(self) -> None:
        ctl = mock.sentinel.ctl
        at = Path("/elsewhere/agent.plist")
        with mock.patch.object(launchd_agent, "uninstall_agent") as uninstall:
            ck_agent.uninstall(HOME, ctl, label="local.crashkeep.selftest", plist_at=at)
        uninstall.assert_called_once_with(
            ctl, label="local.crashkeep.selftest", plist_path=at
        )

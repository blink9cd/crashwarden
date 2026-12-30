"""Tests for cs_agent: the alert agent's plist and what it hands launchd_agent.

The library's own install and uninstall sequence is tested in launchd_agent's own suite;
these tests check only what crashsieve hands it, by patching the library's functions, so
nothing here reaches the real launchd or the real home folder.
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

import cs_libs

# cs_agent imports launchd_agent and os_schedule_gen, which only cs_libs puts on sys.path.
cs_libs.install(Path(cs_libs.__file__))

import cs_agent  # noqa: E402 - needs the library path installed above
import cs_config  # noqa: E402 - as above
import launchd_agent  # noqa: E402 - as above
import scratch_layout  # noqa: E402 - as above

_ABS = Path("/").resolve()
HOME = _ABS / "nonexistent-home"
# The tray this agent belongs to, found from this file and read as text, never imported.
APP_LAYOUT = Path(__file__).resolve().parents[2] / "menubar" / "layout.json"
#: The plist an ordinary install writes, its machine's paths left as named fields.
PINNED_PLIST = Path(__file__).resolve().parent / "golden" / "alert-agent.plist.txt"
_BASE = cs_agent.AgentSpec(
    home=HOME,
    python=str(_ABS / "opt" / "py" / "bin" / "python3"),
    script=_ABS / "opt" / "cw" / "crashsieve.py",
    store=_ABS / "opt" / "checkout" / "signatures.toml",
    state_dir=_ABS / "state" / "crashwarden",
    watch=_ABS / "state" / "crashkeep" / "last.json",
)


def _spec(**changes: Any) -> cs_agent.AgentSpec:
    """The base spec with `changes` applied.

    `Any` because the cases deliberately mix field types (a relative path among them)
    through one table; mypy's dataclass plugin checks each keyword against every field.
    """
    return dataclasses.replace(_BASE, **changes)


class PlistTest(unittest.TestCase):
    """render_plist and plist_path."""

    def test_the_app_bundle_id_is_the_apps_layouts(self) -> None:
        layout = json.loads(APP_LAYOUT.read_text(encoding="utf-8"))
        self.assertEqual(cs_agent.APP_BUNDLE_ID, layout["bundle_id"])

    def test_the_agent_names_its_app(self) -> None:
        plist = plistlib.loads(cs_agent.render_plist(_spec()))
        self.assertEqual(plist["AssociatedBundleIdentifiers"], [cs_agent.APP_BUNDLE_ID])

    def test_the_plist_runs_alert_on_crashkeeps_record_at_load_and_daily(self) -> None:
        plist = plistlib.loads(cs_agent.render_plist(_spec()))
        self.assertEqual(plist["Label"], "local.crashsieve.alert")
        self.assertEqual(
            plist["ProgramArguments"],
            [
                _BASE.python,
                str(_BASE.script),
                "--mode",
                "alert",
                "--store",
                str(_BASE.store),
                "--state",
                str(_BASE.state_dir),
            ],
        )
        self.assertEqual(plist["WatchPaths"], [str(_BASE.watch)])
        self.assertIs(plist["RunAtLoad"], True)
        self.assertEqual(plist["StartCalendarInterval"], {"Hour": 12, "Minute": 15})
        self.assertEqual(plist["ThrottleInterval"], cs_agent.THROTTLE_S)
        self.assertEqual(plist["ProcessType"], "Background")
        log = str(_BASE.state_dir / cs_agent.LOG_NAME)
        self.assertEqual(
            (plist["StandardOutPath"], plist["StandardErrorPath"]), (log, log)
        )
        self.assertNotIn("EnvironmentVariables", plist)

    def test_the_direct_form_is_byte_for_byte_the_plist_before_the_launcher_plus_its_app(
        self,
    ) -> None:
        # Pinned whole, so a launcher change cannot move a key in the direct form.
        log = str(_BASE.state_dir / cs_agent.LOG_NAME)
        state_home = _ABS / "st"
        expected = {
            "Label": cs_agent.LABEL,
            "ProgramArguments": [
                _BASE.python,
                str(_BASE.script),
                *cs_agent.script_args(_BASE.store, _BASE.state_dir),
            ],
            "WatchPaths": [str(_BASE.watch)],
            "RunAtLoad": True,
            "StartCalendarInterval": dict(cs_agent.DAILY_AT),
            "ThrottleInterval": cs_agent.THROTTLE_S,
            "ProcessType": launchd_agent.PROCESS_TYPE_BACKGROUND,
            "StandardOutPath": log,
            "StandardErrorPath": log,
            "EnvironmentVariables": {"XDG_STATE_HOME": str(state_home)},
            "AssociatedBundleIdentifiers": [cs_agent.APP_BUNDLE_ID],
        }
        rendered = cs_agent.render_plist(_spec(state_home=state_home))
        self.assertEqual(rendered, plistlib.dumps(expected))

    def test_the_plist_bytes_are_pinned(self) -> None:
        # Literal, so no change to the Windows task, or to plistlib's input, moves a byte.
        paths = {
            "python": _BASE.python,
            "script": _BASE.script,
            "state": _BASE.state_dir,
            "store": _BASE.store,
            "watch": _BASE.watch,
            "log": _BASE.state_dir / "alert-agent.log",
        }
        pinned = PINNED_PLIST.read_bytes().decode("utf-8").format(**paths)
        self.assertEqual(cs_agent.render_plist(_BASE), pinned.encode())

    def test_the_script_args_run_alert_on_the_store_and_state(self) -> None:
        store = _ABS / "s.toml"
        state = _ABS / "state"
        self.assertEqual(
            cs_agent.script_args(store, state),
            ["--mode", "alert", "--store", str(store), "--state", str(state)],
        )

    def test_a_given_program_replaces_only_the_program_arguments(self) -> None:
        program = (
            str(_ABS / "opt" / "launcher"),
            "--python",
            str(_ABS / "opt" / "py" / "bin" / "python"),
            "--",
            "--mode",
        )
        spec = _spec(config_home=_ABS / "cfg")
        direct = plistlib.loads(cs_agent.render_plist(spec))
        through = plistlib.loads(
            cs_agent.render_plist(dataclasses.replace(spec, program=program))
        )
        self.assertEqual(through["ProgramArguments"], list(program))
        del direct["ProgramArguments"], through["ProgramArguments"]
        # The XDG homes and every other key are the direct form's.
        self.assertEqual(through, direct)

    def test_the_install_time_xdg_homes_are_baked_into_the_environment(self) -> None:
        cfg = _ABS / "cfg"
        st = _ABS / "st"
        plist = plistlib.loads(
            cs_agent.render_plist(_spec(config_home=cfg, state_home=st))
        )
        self.assertEqual(
            plist["EnvironmentVariables"],
            {"XDG_CONFIG_HOME": str(cfg), "XDG_STATE_HOME": str(st)},
        )

    def test_one_xdg_home_alone_is_baked_alone(self) -> None:
        st = _ABS / "st"
        plist = plistlib.loads(cs_agent.render_plist(_spec(state_home=st)))
        self.assertEqual(plist["EnvironmentVariables"], {"XDG_STATE_HOME": str(st)})

    def test_the_scratch_environment_joins_the_xdg_homes(self) -> None:
        scratch = {"TMPDIR": str(_ABS / "opt" / "fake" / "scratch" / "tmp")}
        st = _ABS / "st"
        alone = plistlib.loads(cs_agent.render_plist(_spec(scratch=scratch)))
        self.assertEqual(alone["EnvironmentVariables"], scratch)
        both = plistlib.loads(
            cs_agent.render_plist(_spec(state_home=st, scratch=scratch))
        )
        self.assertEqual(
            both["EnvironmentVariables"], {"XDG_STATE_HOME": str(st), **scratch}
        )

    def test_the_plist_runs_daily_at_the_specs_time(self) -> None:
        plist = plistlib.loads(
            cs_agent.render_plist(_spec(daily_at={"Hour": 6, "Minute": 30}))
        )
        self.assertEqual(plist["StartCalendarInterval"], {"Hour": 6, "Minute": 30})

    def test_a_spec_without_a_time_runs_at_the_config_default(self) -> None:
        self.assertEqual(_BASE.daily_at, cs_config.DEFAULT_DAILY_AT)
        self.assertEqual(cs_agent.DAILY_AT, cs_config.DEFAULT_DAILY_AT)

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
            {"store": _ABS / "a\nb"},
            {"store": _ABS / "a\x1fb"},
            {"store": _ABS / "a\x7fb"},
            {"config_home": Path("cfg")},
            {"state_home": _ABS / "a\nb"},
            {"scratch": {"TMPDIR": "tmp"}},
            {"scratch": {"TMPDIR": str(_ABS / "a\nb")}},
            {"program": ()},
            {"program": ("launcher", "--python")},
            {"program": (str(_ABS / "a\nb"), "--python")},
        ):
            with self.subTest(change=change), self.assertRaises(ValueError):
                cs_agent.render_plist(_spec(**change))

    def test_the_plist_path_is_the_users_launch_agents_folder(self) -> None:
        self.assertEqual(
            cs_agent.plist_path(HOME),
            HOME / "Library" / "LaunchAgents" / "local.crashsieve.alert.plist",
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
            cs_agent.scratch_environment(self.home, self.fstab),
            {"TMPDIR": str(root / "tmp")},
        )

    def test_no_fstab_named_reads_nothing_and_routes_nothing(self) -> None:
        # The library's reader fails if touched, so None must never reach it.
        with mock.patch.object(
            scratch_layout, "launchd_environment", side_effect=AssertionError("read")
        ):
            self.assertEqual(cs_agent.scratch_environment(self.home, None), {})

    def test_the_live_fstab_is_the_systems(self) -> None:
        self.assertEqual(cs_agent.LIVE_FSTAB, scratch_layout.DEFAULT_FSTAB)

    def test_no_scratch_volume_routes_nothing(self) -> None:
        self.assertEqual(cs_agent.scratch_environment(self.home, self.fstab), {})
        self.fstab.write_text(
            "UUID=0000-1111 /elsewhere apfs rw\n", encoding="utf-8", newline="\n"
        )
        self.assertEqual(cs_agent.scratch_environment(self.home, self.fstab), {})


def _config(hour: int = 12, minute: int = 15) -> cs_config.SieveConfig:
    """A config with no paths, whose daily time is `hour`:`minute`."""
    return cs_config.SieveConfig(None, None, None, {"Hour": hour, "Minute": minute})


class DriftTest(unittest.TestCase):
    """drift: the installed agent's daily time against the config's."""

    def test_drift_names_a_changed_time(self) -> None:
        installed: dict[str, object] = {
            "StartCalendarInterval": {"Hour": 12, "Minute": 15}
        }
        self.assertEqual(
            (
                "the installed agent runs daily at 12:15, the config says 06:30; "
                "reinstall it",
            ),
            cs_agent.drift(_config(6, 30), installed),
        )

    def test_no_drift_when_they_agree_or_nothing_is_installed(self) -> None:
        installed: dict[str, object] = {
            "StartCalendarInterval": {"Hour": 6, "Minute": 30}
        }
        self.assertEqual((), cs_agent.drift(_config(6, 30), installed))
        self.assertEqual((), cs_agent.drift(_config(), None))

    def test_the_watch_path_is_not_compared(self) -> None:
        # The agent watches crashkeep's record, which no config key names.
        installed: dict[str, object] = {
            "StartCalendarInterval": {"Hour": 12, "Minute": 15},
            "WatchPaths": ["/elsewhere/last.json"],
        }
        self.assertEqual((), cs_agent.drift(_config(), installed))

    def test_an_unreadable_installed_time_is_drift_too(self) -> None:
        for calendar in (None, "12:15", {"Hour": "12", "Minute": 15}, {"Hour": 12}):
            with self.subTest(calendar=calendar):
                installed: dict[str, object] = {"StartCalendarInterval": calendar}
                self.assertEqual(
                    (
                        "the installed agent's daily time cannot be read, the config "
                        "says 12:15; reinstall it",
                    ),
                    cs_agent.drift(_config(), installed),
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
                script=keg / "libexec" / "crashsieve.py",
            )
            with mock.patch.object(launchd_agent, "install_agent") as install:
                cs_agent.install(spec, mock.sentinel.ctl)
        program = plistlib.loads(install.call_args.kwargs["plist"])["ProgramArguments"]
        self.assertEqual(
            program[:2],
            [
                str(opt / "libexec" / "venv" / "bin" / "python"),
                str(opt / "libexec" / "crashsieve.py"),
            ],
        )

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
        at = _ABS / "nonexistent-plists" / "agent.plist"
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


if __name__ == "__main__":
    unittest.main()

"""Tests for crashwarden's Windows tray CLI (`tray.py`).

Uses `tray_kit`'s scripted `TrayHost` and `FakeScheduler` fakes against temporary
directories so no test touches Task Scheduler, dotnet, or %LOCALAPPDATA%.
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

_TRAY_DIR = Path(__file__).resolve().parent
_REPO_ROOT = _TRAY_DIR.parent
_TRAY_KIT_TESTS = _REPO_ROOT / "tray_kit" / "tests"
for _entry in (str(_TRAY_DIR), str(_TRAY_KIT_TESTS)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

import _tk_fixtures  # noqa: E402 - after sys.path bootstrap
import agent_scheduler  # noqa: E402 - on sys.path via _tk_fixtures -> tray_kit
import atomic_write  # noqa: E402 - on sys.path via _tk_fixtures -> tray_kit
import tray  # noqa: E402 - module under test
import tray_kit  # noqa: E402 - on sys.path via _tk_fixtures


def _reading(
    state: agent_scheduler.JobState,
    running: bool | None = None,
    detail: str = "",
) -> agent_scheduler.JobReading:
    """Short constructor for `JobReading` fixtures."""
    return agent_scheduler.JobReading(state, running, detail)


def _installed_host(
    tmp_path: Path,
    *,
    reading: agent_scheduler.JobReading,
    write_files: bool = True,
) -> tuple[tray_kit.TrayHost, _tk_fixtures.FakeScheduler, io.StringIO, io.StringIO]:
    """Build a fake TrayHost with an optional installed executable and valid settings."""
    sched = _tk_fixtures.FakeScheduler(default_reading=reading)
    host, sched, _log, out, err = _tk_fixtures.make_host(tmp_path, scheduler=sched)
    if write_files:
        layout = tray_kit.load_layout(tray.LAYOUT_FILE)
        paths = layout.paths(host.local_app_data)
        paths.install_dir.mkdir(parents=True, exist_ok=True)
        paths.executable.write_bytes(b"fake-exe")
        paths.data_dir.mkdir(parents=True, exist_ok=True)
        state_dir = tmp_path / "state"
        settings = tray.build_settings(
            layout,
            state_dir,
            page_app_file=paths.data_dir / tray.PAGE_APP_NAME,
            interpreter=str(tmp_path / "pythonw.exe"),
        )
        atomic_write.replace_text(
            paths.settings_file,
            json.dumps(settings, indent=2) + "\n",
        )
    return host, sched, out, err


class TestTray(unittest.TestCase):
    """Behavior tests for crashwarden's Windows tray CLI."""

    def setUp(self) -> None:
        """Create an isolated temp directory for each test."""
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_layout_loads_via_tray_kit(self) -> None:
        """layout.json validates through tray_kit.load_layout with pinned values."""
        layout = tray_kit.load_layout(tray.LAYOUT_FILE)
        self.assertEqual(layout.display_name, "Crashwarden")
        self.assertEqual(layout.job_name, "local.crashwarden.tray")
        self.assertEqual(layout.exe_name, "Crashwarden.exe")
        self.assertEqual(layout.data_dir, "crashwarden/tray")
        self.assertEqual(layout.install_dir, "crashwarden/tray-app")
        self.assertEqual(layout.version, "0.5.1")

    def test_shell_project_path_exists(self) -> None:
        """Derived TrayKit.Shell.csproj path resolves to an existing file."""
        csproj = tray.shell_project_path()
        self.assertEqual(csproj.name, "TrayKit.Shell.csproj")
        self.assertTrue(csproj.is_file())

    def test_build_settings_matches_contract(self) -> None:
        """build_settings produces a format-1 document pointing at state files and icons."""
        layout = tray_kit.load_layout(tray.LAYOUT_FILE)
        state_dir = self.tmp / "cw-state"
        page_app_file = self.tmp / "page-app.json"
        interpreter = str(self.tmp / "venv" / "Scripts" / "pythonw.exe")
        settings = tray.build_settings(
            layout, state_dir, page_app_file=page_app_file, interpreter=interpreter
        )
        tray_kit.validate_settings(settings, expected_job=layout.job_name)
        self.assertEqual(settings["format"], 1)
        self.assertEqual(settings["display_name"], "Crashwarden")
        self.assertEqual(settings["version"], layout.version)
        self.assertEqual(settings["python"], interpreter)
        self.assertEqual(settings["command"], str(tray.ENTRY_SCRIPT))
        self.assertEqual(settings["tray_file"], str(state_dir / "tray.json"))
        self.assertEqual(settings["attention_key"], "attention")
        self.assertEqual(settings["stale_after_minutes"], 1500)
        self.assertEqual(
            settings["pages"],
            [{"name": "Open status page", "path": str(state_dir / "sweep.html")}],
        )
        self.assertEqual(
            settings["actions"],
            [
                {
                    "name": "Open triage\u2026",
                    "kind": "page_app",
                    "settings_path": str(page_app_file),
                    "web_root": str(tray.WEB_ROOT),
                },
                {
                    "name": "Check for new crashes now",
                    "kind": "command",
                    "command": str(tray.ENTRY_SCRIPT),
                    "args": ["--mode", "check-now", "--state", str(state_dir)],
                    "timeout_seconds": 300,
                    "busy_label": "Checking\u2026",
                },
            ],
        )
        self.assertEqual(settings["login_job"], "local.crashwarden.tray")
        icon_dir = tray.ENTRY_SCRIPT.parents[1] / "menubar" / "icon"
        expected_small = str((icon_dir / "app-icon-small.svg").resolve())
        expected_large = str((icon_dir / "app-icon.svg").resolve())
        self.assertEqual(settings["icon_small"], expected_small)
        self.assertEqual(settings["icon_large"], expected_large)
        self.assertTrue(Path(expected_small).is_file())
        self.assertTrue(Path(expected_large).is_file())

    def test_install_explicit_state_writes_settings_and_delegates(self) -> None:
        """--mode install builds settings.json for --state and installs via tray_kit."""
        sched = _tk_fixtures.FakeScheduler(
            readings=[
                _reading(agent_scheduler.JobState.ABSENT),
                _reading(agent_scheduler.JobState.INSTALLED, True),
            ]
        )
        host, sched, _log, out, err = _tk_fixtures.make_host(self.tmp, scheduler=sched)
        state_dir = self.tmp / "custom-state"

        code = tray.main(["--mode", "install", "--state", str(state_dir)], host=host)

        self.assertEqual(code, 0)
        self.assertEqual(err.getvalue(), "")
        self.assertIn("Crashwarden: installed and running", out.getvalue())
        self.assertEqual(len(sched.installed_specs), 1)
        self.assertEqual(sched.installed_specs[0].name, "local.crashwarden.tray")

        layout = tray_kit.load_layout(tray.LAYOUT_FILE)
        written = json.loads(
            layout.paths(host.local_app_data).settings_file.read_text(encoding="utf-8")
        )
        tray_kit.validate_settings(written, expected_job=layout.job_name)
        self.assertEqual(written["tray_file"], str(state_dir / "tray.json"))
        self.assertEqual(written["attention_key"], "attention")
        self.assertEqual(written["stale_after_minutes"], 1500)
        self.assertEqual(
            written["pages"],
            [{"name": "Open status page", "path": str(state_dir / "sweep.html")}],
        )

    def test_install_default_state_expands_home(self) -> None:
        """--mode install without --state defaults to crashwarden's state under home."""
        sched = _tk_fixtures.FakeScheduler(
            readings=[
                _reading(agent_scheduler.JobState.ABSENT),
                _reading(agent_scheduler.JobState.INSTALLED, True),
            ]
        )
        host, _sched, _log, _out, err = _tk_fixtures.make_host(
            self.tmp, scheduler=sched
        )
        fake_home = self.tmp / "home"
        expected_state = fake_home / ".local" / "state" / "crashwarden"

        code = tray.main(["--mode", "install"], host=host, home=fake_home)

        self.assertEqual(code, 0)
        self.assertEqual(err.getvalue(), "")
        layout = tray_kit.load_layout(tray.LAYOUT_FILE)
        written = json.loads(
            layout.paths(host.local_app_data).settings_file.read_text(encoding="utf-8")
        )
        self.assertEqual(written["tray_file"], str(expected_state / "tray.json"))
        self.assertEqual(
            written["pages"],
            [{"name": "Open status page", "path": str(expected_state / "sweep.html")}],
        )

    def test_resolve_state_handles_bare_home_and_rejects_relative(self) -> None:
        """resolve_state expands $HOME and rejects relative paths with exit 2."""
        fake_home = self.tmp / "home"
        self.assertEqual(tray.resolve_state("$HOME", home=fake_home), fake_home)
        self.assertEqual(
            tray.resolve_state("$HOME/custom", home=fake_home), fake_home / "custom"
        )
        host, _sched, _log, _out, err = _tk_fixtures.make_host(self.tmp)
        code = tray.main(["--mode", "install", "--state", "relative/state"], host=host)
        self.assertEqual(code, 2)
        self.assertIn("ERROR:", err.getvalue())

    def test_default_state_ignores_posix_xdg_on_windows(self) -> None:
        """POSIX-style XDG_STATE_HOME on Windows falls back instead of raising."""
        fake_home = self.tmp / "home"
        got = tray.default_state(home=fake_home, env={"XDG_STATE_HOME": "/posix/state"})
        if Path("/posix/state").is_absolute():  # pragma: no cover - POSIX only
            self.assertEqual(got, Path("/posix/state/crashwarden"))
        else:
            self.assertEqual(got, fake_home / ".local" / "state" / "crashwarden")

    def test_status_healthy_text_and_json(self) -> None:
        """--mode status exits 0 for a healthy tray in both text and JSON forms."""
        reading = _reading(agent_scheduler.JobState.INSTALLED, True)
        host, _sched, out, err = _installed_host(self.tmp / "t1", reading=reading)
        self.assertEqual(tray.main(["--mode", "status"], host=host), 0)
        self.assertEqual(err.getvalue(), "")
        self.assertIn("Crashwarden: healthy (exit 0)", out.getvalue())

        host_j, _s2, out_j, err_j = _installed_host(self.tmp / "t2", reading=reading)
        self.assertEqual(tray.main(["--mode", "status", "--json"], host=host_j), 0)
        self.assertEqual(err_j.getvalue(), "")
        payload = json.loads(out_j.getvalue())
        self.assertEqual(payload["format"], 1)
        self.assertEqual(payload["tool"], "Crashwarden")
        self.assertEqual(payload["exit_code"], 0)
        self.assertEqual(payload["verdict"], "healthy")

    def test_status_off_exits_0(self) -> None:
        """--mode status exits 0 with verdict 'off' when the login task is disabled."""
        reading = _reading(agent_scheduler.JobState.DISABLED, False)
        host, _s, out, err = _installed_host(
            self.tmp, reading=reading, write_files=False
        )
        self.assertEqual(tray.main(["--mode", "status", "--json"], host=host), 0)
        self.assertEqual(err.getvalue(), "")
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["exit_code"], 0)
        self.assertEqual(payload["verdict"], "off")

    def test_status_absent_exits_2(self) -> None:
        """--mode status exits 2 when the tray task is absent."""
        reading = _reading(agent_scheduler.JobState.ABSENT)
        host, _s, out, err = _installed_host(
            self.tmp / "t1", reading=reading, write_files=False
        )
        self.assertEqual(tray.main(["--mode", "status"], host=host), 2)
        self.assertEqual(err.getvalue(), "")
        self.assertIn("cannot judge (exit 2)", out.getvalue())

        host_j, _s2, out_j, _e2 = _installed_host(
            self.tmp / "t2", reading=reading, write_files=False
        )
        self.assertEqual(tray.main(["--mode", "status", "--json"], host=host_j), 2)
        payload = json.loads(out_j.getvalue())
        self.assertEqual(payload["exit_code"], 2)
        self.assertEqual(payload["verdict"], "cannot judge")

    def test_status_unknown_exits_2(self) -> None:
        """--mode status exits 2 when the scheduler cannot judge."""
        reading = _reading(agent_scheduler.JobState.UNKNOWN, None, "schtasks failed")
        host, _s, out, err = _installed_host(self.tmp, reading=reading)
        self.assertEqual(tray.main(["--mode", "status", "--json"], host=host), 2)
        self.assertEqual(err.getvalue(), "")
        payload = json.loads(out.getvalue())
        self.assertEqual(payload["exit_code"], 2)
        self.assertEqual(payload["verdict"], "cannot judge")

    def test_enable_delegates_to_switch_login(self) -> None:
        """--mode enable enables and starts the login task via switch_login."""
        sched = _tk_fixtures.FakeScheduler(
            readings=[
                _reading(agent_scheduler.JobState.DISABLED, False),
                _reading(agent_scheduler.JobState.INSTALLED, False),
            ]
        )
        host, sched, _log, out, err = _tk_fixtures.make_host(self.tmp, scheduler=sched)
        self.assertEqual(tray.main(["--mode", "enable"], host=host), 0)
        self.assertEqual(err.getvalue(), "")
        self.assertIn("Crashwarden: switched on", out.getvalue())
        self.assertIn(("set_enabled", ("local.crashwarden.tray", True)), sched.events)
        self.assertIn(("start", "local.crashwarden.tray"), sched.events)

    def test_disable_delegates_to_switch_login(self) -> None:
        """--mode disable disables the login task via switch_login without stopping it."""
        sched = _tk_fixtures.FakeScheduler(
            default_reading=_reading(agent_scheduler.JobState.INSTALLED, True)
        )
        host, sched, log, out, err = _tk_fixtures.make_host(self.tmp, scheduler=sched)
        self.assertEqual(tray.main(["--mode", "disable"], host=host), 0)
        self.assertEqual(err.getvalue(), "")
        self.assertIn("Crashwarden: switched off", out.getvalue())
        self.assertIn(("set_enabled", ("local.crashwarden.tray", False)), sched.events)
        self.assertTrue(all(event[0] != "stop" for event in log))

    def test_enable_absent_exits_2(self) -> None:
        """--mode enable returns 2 when the task is not installed."""
        host, _sched, _log, out, err = _tk_fixtures.make_host(self.tmp)
        self.assertEqual(tray.main(["--mode", "enable"], host=host), 2)
        self.assertIn("could not switch on", out.getvalue())
        self.assertIn("ERROR:", err.getvalue())

    def test_uninstall_delegates_to_uninstall_tray(self) -> None:
        """--mode uninstall stops a running tray, removes the task and shortcut."""
        sched = _tk_fixtures.FakeScheduler(
            default_reading=_reading(agent_scheduler.JobState.INSTALLED, True)
        )
        host, sched, log, out, err = _tk_fixtures.make_host(self.tmp, scheduler=sched)
        self.assertEqual(tray.main(["--mode", "uninstall"], host=host), 0)
        self.assertEqual(err.getvalue(), "")
        self.assertIn("Crashwarden: uninstalled", out.getvalue())
        self.assertIn(("stop", "local.crashwarden.tray"), log)
        self.assertIn(("uninstall", "local.crashwarden.tray"), sched.events)
        self.assertTrue(any(event[0] == "remove_shortcut" for event in log))

    def test_option_pairing_refusals(self) -> None:
        """--json with non-status and --state with non-install/check-now exit 2."""
        host, _sched, _log, _out, err = _tk_fixtures.make_host(self.tmp)
        self.assertEqual(tray.main(["--mode", "uninstall", "--json"], host=host), 2)
        self.assertIn("--json is for --mode status only", err.getvalue())

        for mode in ("uninstall", "status", "enable", "disable"):
            host2, _s2, _l2, _o2, err2 = _tk_fixtures.make_host(self.tmp / mode)
            self.assertEqual(
                tray.main(["--mode", mode, "--state", str(self.tmp)], host=host2), 2
            )
            self.assertIn(
                "--state is for --mode install, --mode check-now, or --mode triage-action only",
                err2.getvalue(),
            )

    def test_missing_layout_file_exits_2(self) -> None:
        """A missing layout file prints ERROR to host.err (or sys.stderr) and exits 2."""
        missing = self.tmp / "missing-layout.json"
        host, _sched, _log, _out, err = _tk_fixtures.make_host(self.tmp)
        self.assertEqual(
            tray.main(["--mode", "status"], host=host, layout_file=missing), 2
        )
        self.assertIn("ERROR:", err.getvalue())

        captured_err = io.StringIO()
        with contextlib.redirect_stderr(captured_err):
            code = tray.main(["--mode", "status"], host=None, layout_file=missing)
        self.assertEqual(code, 2)
        self.assertIn("ERROR:", captured_err.getvalue())

    def test_help_shows_defaults_and_prerequisites(self) -> None:
        """--help renders options, live state default, prerequisites, and no '(default: None)'."""
        captured = io.StringIO()
        with contextlib.redirect_stdout(captured), self.assertRaises(SystemExit) as ctx:
            tray.main(["--help"])
        self.assertEqual(ctx.exception.code, 0)
        help_text = captured.getvalue()
        for token in (
            "--mode",
            "--state",
            "--request",
            "--json",
            "triage-action",
            tray.DEFAULT_STATE,
            "Prerequisites:",
            "Run order:",
        ):
            self.assertIn(token, help_text)
        self.assertNotIn("(default: None)", help_text)

    def test_bootstrap_raises_on_missing_library(self) -> None:
        """Bounded library search raises ImportError when a library is not found."""
        fake_file = self.tmp / "a" / "b" / "tray.py"
        with self.assertRaisesRegex(ImportError, "nonexistent_lib"):
            tray._find_library("nonexistent_lib", fake_file)
        before = list(sys.path)
        tray._put_first(_TRAY_DIR)
        self.assertEqual(sys.path, before)

    def test_main_uses_host_factory_when_host_is_none(self) -> None:
        """main() calls host_factory when host is omitted."""
        reading = _reading(agent_scheduler.JobState.DISABLED, False)
        host, _s, out, err = _installed_host(
            self.tmp, reading=reading, write_files=False
        )
        code = tray.main(["--mode", "status", "--json"], host_factory=lambda: host)
        self.assertEqual(code, 0)
        self.assertEqual(err.getvalue(), "")
        self.assertEqual(json.loads(out.getvalue())["verdict"], "off")


def load_tests(
    loader: unittest.TestLoader, tests: unittest.TestSuite, pattern: str | None
) -> unittest.TestSuite:
    """Include grouped test suites under `tests/` alongside `test_tray.py`."""
    del pattern
    tests.addTests(loader.discover(str(_TRAY_DIR / "tests"), pattern="test_*.py"))
    return tests


if __name__ == "__main__":  # pragma: no cover - direct test invocation
    unittest.main()

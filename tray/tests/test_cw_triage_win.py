"""Tests for `cw_triage_win`: Windows triage backend host and action runner."""

from __future__ import annotations

import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

_TESTS_DIR = Path(__file__).resolve().parent
_TRAY_SRC = _TESTS_DIR.parent / "src"
if str(_TRAY_SRC) not in sys.path:
    sys.path.insert(0, str(_TRAY_SRC))

import cw_triage_win  # noqa: E402 - after sys.path bootstrap
import launchd_agent  # noqa: E402 - on sys.path once cw_triage_win is imported
import mb_triage  # noqa: E402 - as above


def _cp(
    argv: Sequence[str], returncode: int = 0, stdout: str = "", stderr: str = ""
) -> subprocess.CompletedProcess[str]:
    """Return a `CompletedProcess` for fake host runners."""
    return subprocess.CompletedProcess(list(argv), returncode, stdout, stderr)


def _write_json(path: Path, payload: object) -> Path:
    """Write `payload` as UTF-8 JSON via `write_bytes` and return `path`."""
    path.write_bytes(json.dumps(payload).encode("utf-8"))
    return path


class ReexportsTest(unittest.TestCase):
    """`cw_triage_win` re-exports `mb_triage`'s authoritative action lists and budgets."""

    def test_reexports_match_mb_triage(self) -> None:
        self.assertEqual(cw_triage_win.ALLOWED_ACTIONS, mb_triage.ALLOWED_ACTIONS)
        self.assertEqual(cw_triage_win.ACTION_BUDGETS_S, mb_triage.ACTION_BUDGETS_S)
        # Re-running _bootstrap when MENUBAR_SRC is already on sys.path is idempotent.
        before = list(sys.path)
        cw_triage_win._bootstrap()
        self.assertEqual(sys.path, before)


class WindowsHostAndSettingsTest(unittest.TestCase):
    """Host and settings builders avoid POSIX-only calls and derive sibling paths."""

    def test_default_state_dir_respects_xdg_and_falls_back_to_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            xdg = Path(tmp) / "xdg_state"
            self.assertEqual(
                cw_triage_win.default_state_dir({}, home),
                home / ".local" / "state" / "crashwarden",
            )
            self.assertEqual(
                cw_triage_win.default_state_dir({"XDG_STATE_HOME": str(xdg)}, home),
                xdg / "crashwarden",
            )
            fallback = home / ".local" / "state" / "crashwarden"
            for bad in ("", "relative/state"):
                with self.subTest(xdg=bad):
                    self.assertEqual(
                        cw_triage_win.default_state_dir({"XDG_STATE_HOME": bad}, home),
                        fallback,
                    )
            driveless = "/driveless/state"
            expected = (
                Path(driveless) / "crashwarden"
                if Path(driveless).is_absolute()
                else fallback
            )
            self.assertEqual(
                cw_triage_win.default_state_dir({"XDG_STATE_HOME": driveless}, home),
                expected,
            )

    def test_windows_host_has_safe_defaults_and_refuses_launchctl(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            out = io.StringIO()
            err = io.StringIO()
            host = cw_triage_win.windows_host(home=home, out=out, err=err)
            self.assertEqual(host.home, home)
            self.assertEqual(host.uid, 0)
            self.assertEqual(host.script, cw_triage_win.TRAY_SCRIPT)
            self.assertIsNone(host.fstab)
            self.assertIs(host.out, out)
            self.assertIs(host.err, err)
            with self.assertRaises(launchd_agent.LaunchdError):
                host.launchctl.run(["launchctl", "list"], 5.0)

    def test_windows_settings_resolves_suite_scripts_and_state_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            named = cw_triage_win.windows_settings(
                state_dir=state_dir, interpreter="C:/Python312/python.exe"
            )
            self.assertEqual(named.python, Path("C:/Python312/python.exe"))
            self.assertEqual(
                named.crashkeep,
                cw_triage_win.SUITE_DIR / "crashkeep" / "crashkeep.py",
            )
            self.assertEqual(
                named.crashsieve,
                cw_triage_win.SUITE_DIR / "crashsieve" / "crashsieve.py",
            )
            self.assertIsNone(named.devicepull)
            self.assertEqual(named.waiting_file, state_dir / "waiting.json")
            self.assertEqual(named.page_file, state_dir / "sweep.html")
            self.assertEqual(named.menubar, cw_triage_win.TRAY_SCRIPT)


class RunTriageRequestTest(unittest.TestCase):
    """`run_triage_request` handles missing files, load, devices, and setup-state."""

    def test_missing_request_file_returns_exit_2(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = io.StringIO()
            err = io.StringIO()
            host = cw_triage_win.windows_host(home=root / "home", out=out, err=err)
            rc = cw_triage_win.run_triage_request(
                root / "missing.json", state_dir=root / "state", host=host
            )
            self.assertEqual(rc, cw_triage_win.EXIT_CANNOT)
            self.assertIn("not found", err.getvalue().lower())
            self.assertEqual(out.getvalue(), "")

    def test_load_action_reads_waiting_and_skips_devicepull(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            home = root / "home"
            state_dir = root / "state"
            state_dir.mkdir(parents=True)
            _write_json(
                state_dir / "waiting.json",
                {
                    "built": "2026-01-01T00:00:00Z",
                    "groups": {"app": 2},
                    "waiting": ["sig-a"],
                },
            )
            (state_dir / "sweep.html").write_bytes(b"<html></html>")
            req = _write_json(root / "req.json", {"action": "load"})

            calls: list[list[str]] = []

            def fake_run(
                argv: Sequence[str], *, cwd: Path, timeout: float
            ) -> subprocess.CompletedProcess[str]:
                del cwd, timeout
                args = list(argv)
                calls.append(args)
                return _cp(args, stdout=json.dumps({"reasons": []}))

            out = io.StringIO()
            err = io.StringIO()
            host = cw_triage_win.windows_host(home=home, out=out, err=err, run=fake_run)
            rc = cw_triage_win.run_triage_request(req, state_dir=state_dir, host=host)
            self.assertEqual(rc, 0)
            reply = json.loads(out.getvalue().strip())
            self.assertEqual(reply["schema"], 1)
            self.assertTrue(reply["ok"])
            self.assertTrue(reply["configured"])
            self.assertEqual(reply["waiting"], ["sig-a"])
            self.assertEqual(reply["page_file"], str(state_dir / "sweep.html"))
            stems = [Path(c[1]).stem for c in calls]
            self.assertIn("crashkeep", stems)
            self.assertIn("crashsieve", stems)
            self.assertNotIn("devicepull", stems)

    def test_devices_and_default_host_and_state_dir(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            req = _write_json(root / "req.json", {"action": "devices"})
            out = io.StringIO()
            err = io.StringIO()
            fake_host = cw_triage_win.windows_host(home=root / "home", out=out, err=err)
            with mock.patch.object(
                cw_triage_win, "windows_host", return_value=fake_host
            ):
                rc = cw_triage_win.run_triage_request(req, env={})
            self.assertEqual(rc, 0)
            reply = json.loads(out.getvalue().strip())
            self.assertEqual(reply["schema"], 1)
            self.assertTrue(reply["ok"])
            self.assertTrue(reply["unsupported"])
            self.assertEqual(reply["devices"], [])


class PageAppSettingsTest(unittest.TestCase):
    """`build_page_app_settings` and `write_page_app_settings` match PageAppSettingsReader."""

    _NATIVE_ACTIONS = frozenset(
        (
            "choose-folder",
            "choose-file",
            "save-file",
            "reveal",
            "open-recent",
            "cancel",
            "confirm",
            "open-file",
            "open-settings",
            "sync-window",
            "open-secret-sheet",
            "secret-status",
        )
    )

    def test_build_page_app_settings_matches_reader_contract(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / "state"
            interpreter = str(Path(tmp) / "venv" / "Scripts" / "pythonw.exe")
            payload = cw_triage_win.build_page_app_settings(
                state_dir, interpreter=interpreter
            )
            self.assertEqual(payload["name"], "crashwarden")
            self.assertRegex(str(payload["name"]), r"^[a-z][a-z0-9-]{1,40}$")
            self.assertEqual(payload["display_name"], "Crashwarden Triage")
            self.assertEqual(payload["python"], interpreter)
            self.assertEqual(payload["open_file_extensions"], [".html"])

            actions = payload["actions"]
            assert isinstance(actions, dict)
            self.assertEqual(set(actions.keys()), set(cw_triage_win.ALLOWED_ACTIONS))
            self.assertTrue(len(actions) > 0)
            for action, spec in actions.items():
                self.assertTrue(re.fullmatch(r"[a-z][a-z0-9-]{0,40}", action))
                self.assertNotIn(action, self._NATIVE_ACTIONS)
                expected_cmd = [
                    "{python}",
                    str(cw_triage_win.TRAY_SCRIPT),
                    "--mode",
                    "triage-action",
                    "--state",
                    str(state_dir),
                    "--request",
                    "{request}",
                ]
                self.assertEqual(spec["command"], expected_cmd)
                self.assertEqual(spec["command"].count("{python}"), 1)
                self.assertEqual(spec["command"].count("{request}"), 1)
                timeout = spec["timeout_seconds"]
                self.assertIsInstance(timeout, int)
                self.assertNotIsInstance(timeout, bool)
                expected_timeout = (
                    int(cw_triage_win.ACTION_BUDGETS_S.get(action, 60.0)) + 10
                )
                self.assertEqual(timeout, expected_timeout)
                self.assertGreaterEqual(timeout, 1)
                self.assertLessEqual(timeout, 3600)
                self.assertIs(spec["cancelable"], False)

    def test_write_page_app_settings_creates_dir_and_writes_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "nested" / "data" / "page-app.json"
            state_dir = root / "state"
            interpreter = str(root / "pythonw.exe")
            written_path = cw_triage_win.write_page_app_settings(
                target, state_dir, interpreter=interpreter
            )
            self.assertEqual(written_path, target)
            self.assertTrue(target.is_file())
            parsed = json.loads(target.read_text(encoding="utf-8"))
            self.assertEqual(
                parsed,
                cw_triage_win.build_page_app_settings(
                    state_dir, interpreter=interpreter
                ),
            )

    def test_write_page_app_settings_refuses_symlinks_and_rename_race(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "nested" / "page-app.json"
            state_dir = root / "state"
            for linked in (target, target.parent):
                with (
                    self.subTest(linked=linked.name),
                    mock.patch.object(
                        Path,
                        "is_symlink",
                        autospec=True,
                        side_effect=lambda p, linked=linked: p == linked,
                    ),
                    self.assertRaisesRegex(ValueError, "symlink"),
                ):
                    cw_triage_win.write_page_app_settings(target, state_dir)

            calls = 0

            def swapped(path: Path) -> bool:
                nonlocal calls
                calls += 1
                return calls > 2 and path == target

            with (
                mock.patch.object(
                    Path, "is_symlink", autospec=True, side_effect=swapped
                ),
                self.assertRaisesRegex(ValueError, "symlink"),
            ):
                cw_triage_win.write_page_app_settings(target, state_dir)
            self.assertFalse(target.exists())


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()

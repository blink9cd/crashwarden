"""Tests for the Windows (`platform="win32"`) paths in `mb_triage`, `mb_triage_agents`, `mb_triage_devices`, and `mb_triage_setup`."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_mb_triage import (  # noqa: E402 - puts src/ on sys.path too
    TriageCase,
    _cp,
    _write_json,
)

import mb_layout  # noqa: E402 - on sys.path once _mb_fixtures is imported
import mb_triage  # noqa: E402 - as above
import mb_triage_devices  # noqa: E402 - as above


def _status_json(tool: str, *, reasons: object = None) -> str:
    """Return a minimal `cw_status` JSON string for `tool`."""
    return json.dumps(
        {
            "format": 1,
            "tool": tool,
            "exit_code": 0,
            "verdict": "healthy",
            "summary": "healthy",
            "rows": [],
            "reasons": [] if reasons is None else reasons,
        }
    )


class Win32TriageTest(TriageCase):
    """Windows settings injection and platform='win32' guards across mb_triage*."""

    def _win_settings(self) -> mb_layout.NamedFiles:
        return mb_layout.NamedFiles(
            python=self.kit.python,
            crashkeep=self.kit.crashkeep,
            crashsieve=self.kit.crashsieve,
            devicepull=None,
            waiting_file=self.kit.state_dir / "waiting.json",
            page_file=self.kit.state_dir / "sweep.html",
            menubar=self.kit.host.script,
        )

    def run_win_action(
        self,
        payload: object,
        *,
        settings: mb_layout.NamedFiles | None = None,
    ) -> tuple[int, dict[str, object]]:
        """Run `run_triage_action` with `platform="win32"` and optional injected settings."""
        self.kit.out.seek(0)
        self.kit.out.truncate(0)
        req = _write_json(self.req_dir / "req.json", payload)
        rc = mb_triage.run_triage_action(
            self.kit.host,
            self.kit.layout,
            req,
            settings=settings,
            platform="win32",
        )
        return rc, json.loads(self.kit.out.getvalue().strip())

    def test_load_uses_injected_settings_and_skips_devicepull(self) -> None:
        _write_json(
            self.kit.state_dir / "waiting.json",
            {"built": "2026-01-01T00:00:00Z", "groups": {"a": 1}, "waiting": ["sig1"]},
        )
        self.set_runner(lambda argv: _cp(argv, stdout=_status_json(Path(argv[1]).stem)))
        rc, reply = self.run_win_action(
            {"action": "load"}, settings=self._win_settings()
        )
        self.assertEqual(rc, 0)
        self.assertTrue(reply["ok"])
        self.assertTrue(reply["configured"])
        self.assertEqual(reply["waiting"], ["sig1"])
        called_stems = [Path(call[1]).stem for call in self.calls]
        self.assertIn("crashkeep", called_stems)
        self.assertIn("crashsieve", called_stems)
        self.assertNotIn("devicepull", called_stems)

    def test_devices_action_returns_unsupported_empty_payload_on_win32(self) -> None:
        self.set_runner(lambda argv: _cp(argv, stdout="{}"))
        rc, reply = self.run_win_action(
            {"action": "devices"}, settings=self._win_settings()
        )
        self.assertEqual(rc, 0)
        self.assertTrue(reply["ok"])
        self.assertTrue(reply["unsupported"])
        self.assertFalse(reply["running"])
        self.assertEqual(reply["agent"], "off")
        self.assertFalse(reply["archiving"])
        self.assertEqual(reply["devices"], [])
        self.assertEqual(self.calls, [])

    def test_mutating_device_actions_refused_on_win32(self) -> None:
        for action in mb_triage_devices.ACTIONS:
            if action == "devices":
                continue
            with self.subTest(action=action):
                self.calls.clear()
                rc, reply = self.run_win_action({"action": action})
                self.assertEqual(rc, 0)
                self.assertFalse(reply["ok"])
                self.assertIn("Windows", str(reply["error"]))
                self.assertEqual(self.calls, [])

    def test_setup_state_queries_schtasks_and_marks_devicepull_unavailable(
        self,
    ) -> None:
        def handler(argv: list[str]) -> subprocess.CompletedProcess[str]:
            if argv[0] == "schtasks.exe":
                return _cp(
                    argv, returncode=0 if argv[-1].endswith("local.crashkeep") else 1
                )
            mode = argv[argv.index("--mode") + 1]
            if mode == "show-config":
                return _cp(argv, stdout=json.dumps({"configured": True}))
            return _cp(argv, stdout=_status_json(Path(argv[1]).stem))

        self.set_runner(handler)
        rc, reply = self.run_win_action(
            {"action": "setup-state"}, settings=self._win_settings()
        )
        self.assertEqual(rc, 0)
        self.assertTrue(reply["ok"])
        agents = reply["agents"]
        assert isinstance(agents, dict)
        self.assertTrue(agents["crashkeep"]["available"])
        self.assertTrue(agents["crashkeep"]["installed"])
        self.assertTrue(agents["crashsieve"]["available"])
        self.assertFalse(agents["crashsieve"]["installed"])
        self.assertFalse(agents["devicepull"]["available"])
        self.assertFalse(agents["devicepull"]["installed"])
        schtasks_calls = [c for c in self.calls if c[0] == "schtasks.exe"]
        self.assertEqual(
            schtasks_calls,
            [
                ["schtasks.exe", "/Query", "/TN", r"\LocalAgents\local.crashkeep"],
                [
                    "schtasks.exe",
                    "/Query",
                    "/TN",
                    r"\LocalAgents\local.crashsieve.alert",
                ],
            ],
        )
        called_stems = [
            Path(call[1]).stem for call in self.calls if call[0] != "schtasks.exe"
        ]
        self.assertNotIn("devicepull", called_stems)

    def test_schtasks_error_or_timeout_reports_not_installed_on_win32(self) -> None:
        for exc in (
            OSError("schtasks missing"),
            subprocess.TimeoutExpired(["schtasks.exe"], 15.0),
        ):
            with self.subTest(exc=type(exc).__name__):
                self.calls.clear()

                def handler(
                    argv: list[str], err: Exception = exc
                ) -> subprocess.CompletedProcess[str]:
                    if argv[0] == "schtasks.exe":
                        raise err
                    mode = argv[argv.index("--mode") + 1]
                    if mode == "show-config":
                        return _cp(argv, stdout=json.dumps({"configured": True}))
                    return _cp(argv, stdout=_status_json(Path(argv[1]).stem))

                self.set_runner(handler)
                rc, reply = self.run_win_action(
                    {"action": "setup-state"}, settings=self._win_settings()
                )
                self.assertEqual(rc, 0)
                self.assertTrue(reply["ok"])
                agents = reply["agents"]
                assert isinstance(agents, dict)
                self.assertFalse(agents["crashkeep"]["installed"])
                self.assertFalse(agents["crashsieve"]["installed"])

    def test_crashkeep_install_and_save_config_strip_daily_at_on_win32(self) -> None:
        def handler(argv: list[str]) -> subprocess.CompletedProcess[str]:
            if argv[0] == "schtasks.exe":
                return _cp(argv, returncode=0)
            mode = argv[argv.index("--mode") + 1]
            if mode == "show-config":
                return _cp(argv, stdout=json.dumps({"configured": True}))
            if mode == "status":
                return _cp(argv, stdout=_status_json(Path(argv[1]).stem))
            return _cp(argv, stdout="{}")

        self.set_runner(handler)
        rc, reply = self.run_win_action(
            {
                "action": "save-config",
                "agent": "crashkeep",
                "archive": str(self.kit.home / "archive"),
                "daily_at": "09:00",
            },
            settings=self._win_settings(),
        )
        self.assertEqual(rc, 0)
        self.assertTrue(reply["ok"])
        self.assertTrue(reply["reinstalled"])
        set_calls = [c for c in self.calls if "set-config" in c]
        self.assertEqual(len(set_calls), 1)
        self.assertFalse(any(arg.startswith("--daily-at") for arg in set_calls[0]))

        self.calls.clear()
        rc2, reply2 = self.run_win_action(
            {
                "action": "install-agent",
                "agent": "crashkeep",
                "archive": str(self.kit.home / "archive"),
                "daily_at": "09:00",
                "inbox": str(self.kit.home / "inbox"),
            },
            settings=self._win_settings(),
        )
        self.assertEqual(rc2, 0)
        self.assertTrue(reply2["ok"])
        install_set_calls = [c for c in self.calls if "set-config" in c]
        self.assertEqual(len(install_set_calls), 1)
        self.assertFalse(
            any(arg.startswith("--daily-at") for arg in install_set_calls[0])
        )
        self.assertTrue(any(arg.startswith("--inbox=") for arg in install_set_calls[0]))

    def test_devicepull_agent_actions_refused_on_win32(self) -> None:
        for action in (
            "install-agent",
            "reinstall-agent",
            "uninstall-agent",
            "save-config",
        ):
            with self.subTest(action=action):
                self.calls.clear()
                rc, reply = self.run_win_action(
                    {"action": action, "agent": "devicepull"},
                    settings=self._win_settings(),
                )
                self.assertEqual(rc, 0)
                self.assertFalse(reply["ok"])
                self.assertIn("Windows", str(reply["error"]))
                self.assertEqual(self.calls, [])

    def test_doctor_skips_devicepull_on_win32_even_when_script_exists(self) -> None:
        dp = self.kit.checkout / "crashwarden" / "devicepull" / "devicepull.py"
        dp.parent.mkdir(parents=True, exist_ok=True)
        dp.write_text("# stub\n", encoding="utf-8", newline="\n")
        self.assertTrue(dp.is_file())
        self.set_runner(
            lambda argv: _cp(
                argv,
                stdout=json.dumps(
                    {
                        "ok": True,
                        "checks": [{"name": "python", "status": "ok", "detail": "ok"}],
                    }
                ),
            )
        )
        for label, settings in (
            ("configured", self._win_settings()),
            ("unconfigured", None),
        ):
            with self.subTest(state=label):
                self.calls.clear()
                rc, reply = self.run_win_action({"action": "doctor"}, settings=settings)
                self.assertEqual(rc, 0)
                self.assertTrue(reply["ok"])
                cs = reply["crashsieve"]
                assert isinstance(cs, dict)
                self.assertTrue(cs["ok"])
                self.assertIsNone(reply["devicepull"])
                called_stems = [Path(call[1]).stem for call in self.calls]
                self.assertEqual(called_stems, ["crashsieve"])


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()

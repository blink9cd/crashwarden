"""Tests for mb_triage_agents: setup-state, install/reinstall/uninstall, and save-config."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_mb_triage import TriageCase, _cp  # noqa: E402 - puts src/ on sys.path too

import mb_bundle  # noqa: E402 - on sys.path once _mb_fixtures is imported
import mb_layout  # noqa: E402 - as above
import mb_triage  # noqa: E402 - as above
import mb_triage_agents  # noqa: E402 - as above


def _status_json(tool: str, *, verdict: str = "healthy", reasons: object = None) -> str:
    """Return a JSON string matching `cw_status` output for `tool`."""
    return json.dumps(
        {
            "format": 1,
            "tool": tool,
            "exit_code": 0 if verdict == "healthy" else 1,
            "verdict": verdict,
            "summary": verdict,
            "rows": [],
            "reasons": [] if reasons is None else reasons,
        }
    )


def _cfg_json(configured: bool = True, **extra: object) -> str:
    """Return a JSON string matching `--mode show-config --format json`."""
    return json.dumps({"configured": configured, "config_path": "/cfg", **extra})


class SetupStateTest(TriageCase):
    """`setup-state` aggregates show-config, status, and reinstall notices across all 3 agents."""

    def _stub_all(
        self,
        *,
        ck_cfg: str | None = None,
        cs_cfg: str | None = None,
        dp_cfg: str | None = None,
        ck_st: str | None = None,
        cs_st: str | None = None,
        dp_st: str | None = None,
    ) -> None:
        def handler(argv: list[str]) -> subprocess.CompletedProcess[str]:
            script = Path(argv[1]).stem
            mode = argv[argv.index("--mode") + 1]
            if mode == "show-config":
                table = {
                    "crashkeep": ck_cfg
                    or _cfg_json(False, defaults={"daily_at": "09:00"}),
                    "crashsieve": cs_cfg
                    or _cfg_json(False, defaults={"daily_at": "09:15"}),
                    "devicepull": dp_cfg
                    or _cfg_json(False, defaults={"daily_at": "09:30"}),
                }
                return _cp(argv, stdout=table[script])
            if mode == "status":
                table = {
                    "crashkeep": ck_st or _status_json("crashkeep"),
                    "crashsieve": cs_st or _status_json("crashsieve"),
                    "devicepull": dp_st or _status_json("devicepull"),
                }
                return _cp(argv, stdout=table[script])
            return _cp(argv, stdout="{}")

        self.set_runner(handler)

    def test_setup_state_works_without_settings_and_reports_reinstall_notices(
        self,
    ) -> None:
        agents_dir = self.kit.home / "Library" / "LaunchAgents"
        agents_dir.mkdir(parents=True, exist_ok=True)
        (agents_dir / "local.crashkeep.plist").write_bytes(b"x")
        (agents_dir / "local.devicepull.plist").write_bytes(b"x")
        self._stub_all(
            ck_cfg=_cfg_json(True, archive="/archive", daily_at="08:00"),
            cs_st=_status_json(
                "crashsieve",
                verdict="needs attention",
                reasons=[
                    {"kind": "needs attention", "text": "config drifted; reinstall it"}
                ],
            ),
            dp_st=_status_json(
                "devicepull",
                verdict="needs attention",
                reasons=[
                    "ignored",
                    {"kind": "needs attention", "text": "Reinstall devicepull"},
                ],
            ),
        )
        rc, reply = self.run_action({"action": "setup-state"})
        self.assertEqual(rc, 0)
        self.assertTrue(reply["ok"])
        agents = reply["agents"]
        assert isinstance(agents, dict)
        self.assertTrue(agents["crashkeep"]["installed"])
        self.assertTrue(agents["crashkeep"]["configured"])
        self.assertFalse(agents["crashsieve"]["installed"])
        self.assertTrue(agents["crashsieve"]["needs_reinstall"])
        self.assertTrue(agents["devicepull"]["installed"])
        self.assertTrue(agents["devicepull"]["needs_reinstall"])
        notices = reply["reinstall_notices"]
        self.assertEqual(
            notices,
            [
                {"agent": "crashsieve", "note": "config drifted; reinstall it"},
                {"agent": "devicepull", "note": "Reinstall devicepull"},
            ],
        )

    def test_setup_state_handles_missing_script_and_bad_json_or_errors(self) -> None:
        self.kit.devicepull.unlink()

        def bad_handler(argv: list[str]) -> subprocess.CompletedProcess[str]:
            script = Path(argv[1]).stem
            mode = argv[argv.index("--mode") + 1]
            if script == "crashkeep" and mode == "show-config":
                return _cp(argv, stdout="not json")
            if script == "crashkeep" and mode == "status":
                raise OSError("boom")
            if script == "crashsieve" and mode == "show-config":
                return _cp(argv, stdout="[]")
            return _cp(argv, stdout=json.dumps({"reasons": "not-a-list"}))

        self.set_runner(bad_handler)
        rc, reply = self.run_action({"action": "setup-state"})
        self.assertEqual(rc, 0)
        self.assertTrue(reply["ok"])
        agents = reply["agents"]
        assert isinstance(agents, dict)
        self.assertFalse(agents["devicepull"]["available"])
        self.assertFalse(agents["crashkeep"]["configured"])
        self.assertIsNone(agents["crashkeep"]["status"])
        self.assertFalse(agents["crashsieve"]["configured"])
        self.assertEqual(reply["reinstall_notices"], [])

    def test_load_collects_reinstall_notices_across_all_three_agents(self) -> None:
        self.kit.write_settings()
        self.kit.devicepull.unlink()

        def handler(argv: list[str]) -> subprocess.CompletedProcess[str]:
            script = Path(argv[1]).stem
            if script == "crashsieve":
                return _cp(
                    argv,
                    stdout=_status_json(
                        "crashsieve",
                        verdict="needs attention",
                        reasons=[{"text": "alert plist drifted; reinstall"}],
                    ),
                )
            return _cp(argv, stdout=_status_json(script))

        self.set_runner(handler)
        rc, reply = self.run_action({"action": "load"})
        self.assertEqual(rc, 0)
        self.assertTrue(reply["ok"])
        self.assertFalse(reply["crashkeep_needs_reinstall"])
        self.assertEqual(
            reply["reinstall_notices"],
            [{"agent": "crashsieve", "note": "alert plist drifted; reinstall"}],
        )

    def test_unconfigured_require_settings_points_to_setup_not_claude(self) -> None:
        rc, reply = self.run_action({"action": "detail", "signature": "a1b2c3d4e5f6"})
        self.assertEqual(rc, 0)
        self.assertFalse(reply["ok"])
        self.assertNotIn("claude", str(reply["error"]).lower())
        self.assertIn("setup", str(reply["error"]).lower())


class AgentLifecycleActionsTest(TriageCase):
    """`install-agent`, `reinstall-agent`, `uninstall-agent`, and `save-config`."""

    def _ok_handler(self) -> None:
        def handler(argv: list[str]) -> subprocess.CompletedProcess[str]:
            mode = argv[argv.index("--mode") + 1]
            if mode == "show-config":
                return _cp(argv, stdout=_cfg_json(True))
            if mode == "status":
                return _cp(argv, stdout=_status_json(Path(argv[1]).stem))
            return _cp(argv, stdout=json.dumps({"ok": True}))

        self.set_runner(handler)

    def test_install_crashkeep_basic_and_with_extra_options(self) -> None:
        self._ok_handler()
        rc, reply = self.run_action(
            {"action": "install-agent", "agent": "crashkeep", "archive": "/tmp/archive"}
        )
        self.assertEqual(rc, 0)
        self.assertTrue(reply["ok"])
        self.assertEqual(
            self.calls[0][2:], ["--mode", "install", "--archive=/tmp/archive"]
        )

        self.calls.clear()
        rc2, reply2 = self.run_action(
            {
                "action": "install-agent",
                "agent": "crashkeep",
                "archive": "/tmp/archive",
                "daily_at": "07:30",
                "inbox": "/tmp/inbox",
                "sources": ["~/Library/Logs/DiagnosticReports"],
                "extra_sources": ["/tmp/extra"],
            }
        )
        self.assertEqual(rc2, 0)
        self.assertTrue(reply2["ok"])
        modes = [c[c.index("--mode") + 1] for c in self.calls[:3]]
        self.assertEqual(modes, ["install", "set-config", "install"])
        self.assertIn("--daily-at=07:30", self.calls[1])
        self.assertIn("--inbox=/tmp/inbox", self.calls[1])

    def test_install_crashsieve_runs_crashkeep_when_last_json_missing(self) -> None:
        self._ok_handler()
        rc, reply = self.run_action(
            {
                "action": "install-agent",
                "agent": "crashsieve",
                "store": "/tmp/signatures.toml",
                "daily_at": "09:15",
                "ledger": "/tmp/ledger.md",
                "evidence_root": "/tmp/evidence",
            }
        )
        self.assertEqual(rc, 0)
        self.assertTrue(reply["ok"])
        first_three = [
            (Path(c[1]).stem, c[c.index("--mode") + 1]) for c in self.calls[:3]
        ]
        self.assertEqual(
            first_three,
            [
                ("crashsieve", "set-config"),
                ("crashkeep", "run"),
                ("crashsieve", "install"),
            ],
        )
        self.assertNotIn("--create-store", self.calls[0])
        self.assertIn("--store=/tmp/signatures.toml", self.calls[0])
        self.assertIn("--store=/tmp/signatures.toml", self.calls[2])

        # When last.json exists, crashkeep run is skipped; create_store=True passes --create-store.
        last_json = self.kit.home / ".local" / "state" / "crashkeep" / "last.json"
        last_json.parent.mkdir(parents=True, exist_ok=True)
        last_json.write_bytes(b"{}")
        self.calls.clear()
        rc2, reply2 = self.run_action(
            {
                "action": "install-agent",
                "agent": "crashsieve",
                "store": "/tmp/signatures.toml",
                "create_store": True,
            }
        )
        self.assertTrue(rc2 == 0 and reply2["ok"])
        self.assertIn("--create-store", self.calls[0])
        first_two = [
            (Path(c[1]).stem, c[c.index("--mode") + 1]) for c in self.calls[:2]
        ]
        self.assertEqual(
            first_two, [("crashsieve", "set-config"), ("crashsieve", "install")]
        )

    def test_install_devicepull_with_and_without_daily_at(self) -> None:
        self._ok_handler()
        rc, reply = self.run_action(
            {"action": "install-agent", "agent": "devicepull", "daily_at": "10:00"}
        )
        self.assertEqual(rc, 0)
        self.assertTrue(reply["ok"])
        self.assertEqual(
            self.calls[0][2:],
            ["--mode", "set-config", "--daily-at=10:00", "--format=json"],
        )
        self.assertEqual(self.calls[1][2:], ["--mode", "install"])

        self.calls.clear()
        rc2, reply2 = self.run_action(
            {"action": "install-agent", "agent": "devicepull"}
        )
        self.assertEqual(rc2, 0)
        self.assertTrue(reply2["ok"])
        self.assertEqual(self.calls[0][2:], ["--mode", "install"])

    def test_reinstall_and_uninstall_agent(self) -> None:
        self._ok_handler()
        for agent in mb_triage_agents.AGENTS:
            self.calls.clear()
            rc, reply = self.run_action({"action": "reinstall-agent", "agent": agent})
            self.assertEqual(rc, 0)
            self.assertTrue(reply["ok"])
            self.assertEqual(self.calls[0][2:], ["--mode", "install"])

            self.calls.clear()
            rc2, reply2 = self.run_action({"action": "uninstall-agent", "agent": agent})
            self.assertEqual(rc2, 0)
            self.assertTrue(reply2["ok"])
            self.assertEqual(self.calls[0][2:], ["--mode", "uninstall"])

    def test_save_config_reinstalls_only_when_agent_is_installed(self) -> None:
        self._ok_handler()
        rc, reply = self.run_action(
            {
                "action": "save-config",
                "agent": "devicepull",
                "daily_at": "11:45",
            }
        )
        self.assertEqual(rc, 0)
        self.assertTrue(reply["ok"])
        self.assertFalse(reply["reinstalled"])
        self.assertEqual(
            self.calls[0][2:],
            ["--mode", "set-config", "--daily-at=11:45", "--format=json"],
        )
        self.assertNotIn("install", [c[c.index("--mode") + 1] for c in self.calls])

        plist = self.kit.home / "Library" / "LaunchAgents" / "local.devicepull.plist"
        plist.parent.mkdir(parents=True, exist_ok=True)
        plist.write_bytes(b"plist")
        self.calls.clear()
        rc2, reply2 = self.run_action(
            {
                "action": "save-config",
                "agent": "devicepull",
                "daily_at": "12:00",
            }
        )
        self.assertEqual(rc2, 0)
        self.assertTrue(reply2["ok"])
        self.assertTrue(reply2["reinstalled"])
        self.assertEqual(self.calls[1][2:], ["--mode", "install"])

    def test_save_config_crashkeep_and_crashsieve_fields(self) -> None:
        self._ok_handler()
        rc, reply = self.run_action(
            {
                "action": "save-config",
                "agent": "crashkeep",
                "archive": "/tmp/a",
                "inbox": "",
                "sources": ["~/Library/Logs/DiagnosticReports"],
                "extra_sources": [],
            }
        )
        self.assertEqual(rc, 0)
        self.assertTrue(reply["ok"])
        self.assertIn("--archive=/tmp/a", self.calls[0])
        self.assertIn("--inbox=", self.calls[0])
        self.assertIn("--extra-sources-json=[]", self.calls[0])

        self.calls.clear()
        rc2, reply2 = self.run_action(
            {
                "action": "save-config",
                "agent": "crashsieve",
                "store": "/tmp/store.toml",
                "create_store": True,
                "daily_at": "08:30",
                "ledger": "",
                "evidence_root": "",
            }
        )
        self.assertEqual(rc2, 0)
        self.assertTrue(reply2["ok"])
        self.assertIn("--create-store", self.calls[0])
        self.assertIn("--ledger=", self.calls[0])
        self.assertIn("--evidence-root=", self.calls[0])

    def test_validation_and_subprocess_failures(self) -> None:
        ck = {"action": "install-agent", "agent": "crashkeep", "archive": "/a"}
        bad_requests: list[dict[str, object]] = [
            {"action": "reinstall-agent", "agent": "unknown"},
            {"action": "uninstall-agent", "agent": 42},
            {"action": "install-agent", "agent": "crashkeep", "archive": ""},
            {"action": "install-agent", "agent": "crashkeep", "archive": "bad\x00path"},
            {"action": "install-agent", "agent": "crashkeep", "archive": "a\nb"},
            {**ck, "daily_at": "25:00"},
            {**ck, "daily_at": "9:00"},
            {**ck, "sources": []},
            {**ck, "sources": "nope"},
            {"action": "install-agent", "agent": "crashsieve", "store": "   "},
            {"action": "save-config", "agent": "crashkeep"},
            {"action": "save-config", "agent": "crashsieve"},
            {
                "action": "save-config",
                "agent": "crashsieve",
                "create_store": "yes",
                "store": "/s",
            },
            {"action": "save-config", "agent": "devicepull"},
        ]
        for req in bad_requests:
            with self.subTest(req=req):
                self.calls.clear()
                rc, reply = self.run_action(req)
                self.assertEqual(rc, 0)
                self.assertFalse(reply["ok"])
                self.assertEqual(self.calls, [])

        # Missing script error.
        self.kit.devicepull.unlink()
        rc, reply = self.run_action({"action": "install-agent", "agent": "devicepull"})
        self.assertEqual(rc, 0)
        self.assertFalse(reply["ok"])
        self.assertIn("devicepull.py", str(reply["error"]))

        # Subprocess non-zero exit error.
        self.set_runner(lambda argv: _cp(argv, returncode=1, stderr="launchctl failed"))
        rc2, reply2 = self.run_action(
            {"action": "reinstall-agent", "agent": "crashkeep"}
        )
        self.assertEqual(rc2, 0)
        self.assertFalse(reply2["ok"])
        self.assertIn("launchctl failed", str(reply2["error"]))

    def test_bundle_action_budgets_cover_all_agent_actions(self) -> None:
        baked = mb_bundle.page_app_settings(self.kit.host)["actions"]
        assert isinstance(baked, dict)
        for action in mb_triage_agents.ACTIONS:
            with self.subTest(action=action):
                self.assertIn(action, baked)
                self.assertGreater(
                    baked[action]["timeout_seconds"],
                    mb_triage_agents.BUDGETS_S[action],
                )

    def test_custom_state_dir_propagates_to_crashsieve_commands(self) -> None:
        def fake_win(argv: list[str]) -> subprocess.CompletedProcess[str]:
            if argv[0] == "schtasks.exe":
                return _cp(argv, returncode=1)
            if "show-config" in argv:
                return _cp(
                    argv, stdout=json.dumps({"configured": False, "defaults": {}})
                )
            return _cp(argv, stdout=_status_json("tool"))

        self.set_runner(fake_win)
        custom = self.kit.home / "custom-state"
        named = mb_layout.NamedFiles(
            python=self.kit.python,
            crashkeep=self.kit.crashkeep,
            crashsieve=self.kit.crashsieve,
            devicepull=None,
            waiting_file=custom / "waiting.json",
            page_file=custom / "sweep.html",
            menubar=self.kit.host.script,
            state_dir=custom,
        )
        req = self.req_dir / "req.json"
        req.write_bytes(json.dumps({"action": "setup-state"}).encode("utf-8"))
        mb_triage.run_triage_action(
            self.kit.host, self.kit.layout, req, settings=named, platform="win32"
        )
        reply = json.loads(self.kit.out.getvalue().strip().splitlines()[-1])
        self.assertEqual(reply["platform"], "win32")
        self.assertTrue(reply["agents"]["devicepull"]["unsupported"])
        cs_status = [
            c for c in self.calls if str(self.kit.crashsieve) in c and "status" in c
        ]
        self.assertTrue(any(f"--state={custom}" in c for c in cs_status))

    def test_crashkeep_last_json_ignores_relative_or_driveless_xdg(self) -> None:
        fallback = self.kit.home / ".local" / "state" / "crashkeep" / "last.json"
        for bad in ("", "relative/state"):
            with mock.patch.dict(os.environ, {"XDG_STATE_HOME": bad}):
                self.assertEqual(
                    mb_triage_agents._crashkeep_last_json(self.kit.host), fallback
                )
        driveless = "/driveless/state"
        expected = (
            Path(driveless) / "crashkeep" / "last.json"
            if Path(driveless).is_absolute()
            else fallback
        )
        with mock.patch.dict(os.environ, {"XDG_STATE_HOME": driveless}):
            self.assertEqual(
                mb_triage_agents._crashkeep_last_json(self.kit.host), expected
            )


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()

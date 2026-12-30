"""Tests for `--mode triage-action`, `page-app.json` generation, and Open triage wiring."""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_TESTS_DIR = Path(__file__).resolve().parent
_TRAY_DIR = _TESTS_DIR.parent
_REPO_ROOT = _TRAY_DIR.parent
_TRAY_KIT_TESTS = _REPO_ROOT / "tray_kit" / "tests"
for _entry in (str(_TRAY_DIR), str(_TRAY_DIR / "src"), str(_TRAY_KIT_TESTS)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

import _tk_fixtures  # noqa: E402 - after sys.path bootstrap
import agent_scheduler  # noqa: E402 - on sys.path via _tk_fixtures -> tray_kit
import cw_triage_win  # noqa: E402 - after sys.path bootstrap
import tray  # noqa: E402 - module under test
import tray_kit  # noqa: E402 - on sys.path via _tk_fixtures


def _reading(
    state: agent_scheduler.JobState,
    running: bool | None = None,
    detail: str = "",
) -> agent_scheduler.JobReading:
    """Short constructor for `JobReading` fixtures."""
    return agent_scheduler.JobReading(state, running, detail)


class TestTrayTriage(unittest.TestCase):
    """Behavior tests for triage-action mode and page-app installation."""

    def setUp(self) -> None:
        """Create an isolated temp directory for each test."""
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_triage_action_delegates_with_and_without_state(self) -> None:
        """--mode triage-action forwards --request and optional --state to cw_triage_win."""
        req_file = self.tmp / "request.json"
        state_dir = self.tmp / "cw-state"
        with mock.patch.object(
            cw_triage_win, "run_triage_request", return_value=0
        ) as run_mock:
            code = tray.main(
                [
                    "--mode",
                    "triage-action",
                    "--request",
                    str(req_file),
                    "--state",
                    str(state_dir),
                ]
            )
        self.assertEqual(code, 0)
        run_mock.assert_called_once_with(
            req_file, state_dir=state_dir, interpreter=tray.INTERPRETER, env=None
        )

        with mock.patch.object(
            cw_triage_win, "run_triage_request", return_value=2
        ) as run_mock:
            code_no_state = tray.main(
                ["--mode", "triage-action", "--request", str(req_file)]
            )
        self.assertEqual(code_no_state, 2)
        run_mock.assert_called_once_with(
            req_file, state_dir=None, interpreter=tray.INTERPRETER, env=None
        )

    def test_triage_action_rejects_relative_state(self) -> None:
        """--mode triage-action with a relative --state exits 2 before delegating."""
        req_file = self.tmp / "request.json"
        host, _s, _l, _o, err = _tk_fixtures.make_host(self.tmp)
        with mock.patch.object(cw_triage_win, "run_triage_request") as run_mock:
            code = tray.main(
                [
                    "--mode",
                    "triage-action",
                    "--request",
                    str(req_file),
                    "--state",
                    "relative/state",
                ],
                host=host,
            )
        self.assertEqual(code, 2)
        self.assertIn("ERROR:", err.getvalue())
        run_mock.assert_not_called()

    def test_request_option_pairing_refusals(self) -> None:
        """--mode triage-action requires --request; other modes refuse --request."""
        host, _s, _l, _o, err = _tk_fixtures.make_host(self.tmp / "missing-req")
        self.assertEqual(tray.main(["--mode", "triage-action"], host=host), 2)
        self.assertIn("--mode triage-action requires --request", err.getvalue())

        req_file = str(self.tmp / "req.json")
        for mode in (
            "install",
            "uninstall",
            "status",
            "enable",
            "disable",
            "check-now",
        ):
            host2, _s2, _l2, _o2, err2 = _tk_fixtures.make_host(self.tmp / mode)
            self.assertEqual(
                tray.main(["--mode", mode, "--request", req_file], host=host2), 2
            )
            self.assertIn("--request is for --mode triage-action only", err2.getvalue())

    def test_install_writes_page_app_json_and_open_triage_action(self) -> None:
        """--mode install writes page-app.json atomically and wires Open triage first."""
        sched = _tk_fixtures.FakeScheduler(
            readings=[
                _reading(agent_scheduler.JobState.ABSENT),
                _reading(agent_scheduler.JobState.INSTALLED, True),
            ]
        )
        host, _sched, _log, _out, err = _tk_fixtures.make_host(
            self.tmp, scheduler=sched
        )
        state_dir = self.tmp / "custom-state"

        code = tray.main(["--mode", "install", "--state", str(state_dir)], host=host)

        self.assertEqual(code, 0)
        self.assertEqual(err.getvalue(), "")

        layout = tray_kit.load_layout(tray.LAYOUT_FILE)
        paths = layout.paths(host.local_app_data)
        page_app_file = paths.data_dir / tray.PAGE_APP_NAME
        self.assertTrue(page_app_file.is_file())
        written_page_app = json.loads(page_app_file.read_text(encoding="utf-8"))
        self.assertEqual(
            written_page_app,
            tray.build_page_app_settings(state_dir, interpreter=tray.INTERPRETER),
        )

        written_settings = json.loads(paths.settings_file.read_text(encoding="utf-8"))
        tray_kit.validate_settings(written_settings, expected_job=layout.job_name)
        actions = written_settings["actions"]
        self.assertEqual(len(actions), 2)
        self.assertEqual(
            actions[0],
            {
                "name": "Open triage\u2026",
                "kind": "page_app",
                "settings_path": str(page_app_file),
                "web_root": str(tray.WEB_ROOT),
            },
        )
        self.assertEqual(actions[1]["name"], "Check for new crashes now")
        self.assertTrue(tray.WEB_ROOT.is_dir())

    def test_triage_action_end_to_end_devices(self) -> None:
        """--mode triage-action executes a real devices request through cw_triage_win."""
        req_file = self.tmp / "devices.json"
        req_file.write_bytes(json.dumps({"action": "devices"}).encode("utf-8"))
        state_dir = self.tmp / "state"
        captured_out = io.StringIO()
        with contextlib.redirect_stdout(captured_out):
            code = tray.main(
                [
                    "--mode",
                    "triage-action",
                    "--request",
                    str(req_file),
                    "--state",
                    str(state_dir),
                ]
            )
        self.assertEqual(code, 0)
        reply = json.loads(captured_out.getvalue().strip())
        self.assertEqual(reply["schema"], 1)
        self.assertTrue(reply["ok"])
        self.assertTrue(reply["unsupported"])
        self.assertEqual(reply["devices"], [])

    def test_resolve_state_backslashes_xdg_and_install_preflight(self) -> None:
        """resolve_state handles $HOME\\, default_state honors XDG_STATE_HOME, install guards."""
        self.assertEqual(
            tray.resolve_state(r"$HOME\foo\bar", home=self.tmp),
            self.tmp / "foo" / "bar",
        )
        self.assertEqual(tray.resolve_state("$HOME\\", home=self.tmp), self.tmp)
        self.assertEqual(tray.resolve_state("$HOME", home=self.tmp), self.tmp)
        xdg = self.tmp / "xdg"
        self.assertEqual(
            tray.default_state(home=self.tmp, env={"XDG_STATE_HOME": str(xdg)}),
            xdg / "crashwarden",
        )
        # Install refuses missing shell project and symlinked page-app.json before writing.
        host, _s, _l, _o, err = _tk_fixtures.make_host(self.tmp)
        host.shell_project.unlink()
        code = tray.main(
            ["--mode", "install", "--state", str(self.tmp / "st")],
            host=host,
            home=self.tmp,
        )
        self.assertEqual(code, tray.EXIT_CANNOT)
        self.assertIn("shell project", err.getvalue())
        self.assertFalse((self.tmp / "st" / tray.PAGE_APP_NAME).exists())

        if hasattr(Path, "symlink_to"):
            target = self.tmp / "real.json"
            target.write_bytes(b"{}")
            link = self.tmp / "link.json"
            link.symlink_to(target)
            with self.assertRaisesRegex(ValueError, "symlink"):
                cw_triage_win.write_page_app_settings(link, self.tmp / "st")

        # OSError in main() returns EXIT_CANNOT cleanly.
        with mock.patch.object(
            cw_triage_win, "run_triage_request", side_effect=OSError("disk full")
        ):
            code_os = tray.main(
                ["--mode", "triage-action", "--request", str(self.tmp / "r.json")],
                host=host,
                home=self.tmp,
            )
        self.assertEqual(code_os, tray.EXIT_CANNOT)
        self.assertIn("disk full", err.getvalue())


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()

"""Tests for cs_notify app hand-off hint stripping and Windows tray AUMID lookup."""

from __future__ import annotations

import json
import tempfile
import unittest
from unittest import mock
from collections.abc import Mapping, Sequence
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_notify  # noqa: E402 - needs the library path installed above


class _FakeRun:
    """Recorded notification runner seam."""

    def __init__(self, code: int = 0) -> None:
        self.code = code
        self.calls: list[list[str]] = []
        self.envs: list[Mapping[str, str] | None] = []

    def __call__(
        self,
        argv: Sequence[str],
        _timeout: float,
        env: Mapping[str, str] | None = None,
    ) -> int:
        self.calls.append(list(argv))
        self.envs.append(env)
        return self.code


class NotifyHandoffAndWindowsTest(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)

    def test_handoff_strips_cli_command_hints(self) -> None:
        (self.state / cs_notify.NOTIFICATIONS_FILE).write_bytes(b'{"allowed": true}\n')
        cases = (
            (
                "new: App SEGV (a1b2c3d4e5f6). Look: crashsieve.py --mode sweep",
                "new: App SEGV (a1b2c3d4e5f6)",
            ),
            (
                "Alerts are not working: store missing. Run crashsieve.py --mode status.",
                "Alerts are not working: store missing",
            ),
        )
        for raw, expected in cases:
            run = _FakeRun(code=0)
            self.assertTrue(
                cs_notify.notify(
                    "t", raw, run=run, state=self.state, platform="darwin", environ={}
                )
            )
            notice = json.loads(
                (self.state / cs_notify.ALERT_NOTICE_FILE).read_text(encoding="utf-8")
            )
            self.assertEqual(notice["message"], expected)

    def test_handoff_passes_allowlisted_darwin_env_only(self) -> None:
        (self.state / cs_notify.NOTIFICATIONS_FILE).write_bytes(b'{"allowed": true}\n')
        run = _FakeRun(code=0)
        dirty_env = {
            "HOME": "/var/empty",
            "PATH": "/usr/bin:/bin",
            "SECRET_TOKEN": "should-not-leak",
            "DYLD_INSERT_LIBRARIES": "/tmp/evil.dylib",
        }
        self.assertTrue(
            cs_notify.notify(
                "t",
                "m",
                run=run,
                state=self.state,
                platform="darwin",
                environ=dirty_env,
            )
        )
        self.assertEqual(
            run.envs,
            [{"HOME": "/var/empty", "PATH": "/usr/bin:/bin"}],
        )

    def test_windows_tray_app_id_used_when_shortcut_exists(self) -> None:
        self.assertIsNone(cs_notify.tray_app_id("darwin", {"APPDATA": str(self.state)}))
        self.assertIsNone(cs_notify.tray_app_id("win32", {}))
        self.assertIsNone(cs_notify.tray_app_id("win32", {"APPDATA": str(self.state)}))
        lnk = (
            self.state
            / "Microsoft"
            / "Windows"
            / "Start Menu"
            / "Programs"
            / "Crashwarden.lnk"
        )
        lnk.parent.mkdir(parents=True, exist_ok=True)
        lnk.write_bytes(b"lnk")
        self.assertEqual(
            cs_notify.tray_app_id("win32", {"APPDATA": str(self.state)}),
            cs_notify.TRAY_APP_ID,
        )

    def test_windows_toast_strips_cli_hint_only_when_app_id_is_set(self) -> None:
        raw = "new: App SEGV (a1b2c3d4e5f6). Look: crashsieve.py --mode sweep"
        expected_stripped = "new: App SEGV (a1b2c3d4e5f6)"
        captured: list[tuple[str, str | None]] = []

        def fake_notify(
            _title: str,
            message: str,
            *,
            platform: str,
            run: object,
            environ: Mapping[str, str],
            app_id: str | None = None,
        ) -> cs_notify.desktop_notify.NotifyResult:
            del platform, run, environ
            captured.append((message, app_id))
            return cs_notify.desktop_notify.NotifyResult.SHOWN

        run = _FakeRun(code=0)
        with mock.patch.object(
            cs_notify.desktop_notify, "notify", side_effect=fake_notify
        ):
            self.assertTrue(
                cs_notify.notify(
                    "t", raw, run=run, state=self.state, platform="win32", environ={}
                )
            )
            lnk = (
                self.state
                / "Microsoft"
                / "Windows"
                / "Start Menu"
                / "Programs"
                / "Crashwarden.lnk"
            )
            lnk.parent.mkdir(parents=True, exist_ok=True)
            lnk.write_bytes(b"lnk")
            self.assertTrue(
                cs_notify.notify(
                    "t",
                    raw,
                    run=run,
                    state=self.state,
                    platform="win32",
                    environ={"APPDATA": str(self.state)},
                )
            )
        self.assertEqual(
            captured,
            [
                (raw, None),
                (expected_stripped, cs_notify.TRAY_APP_ID),
            ],
        )


if __name__ == "__main__":
    unittest.main()

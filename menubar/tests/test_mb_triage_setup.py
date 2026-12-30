"""Tests for mb_triage_setup: in-app `doctor`, `init-setup`, and `scrub-excerpt` actions."""

from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_mb_triage import TriageCase, _cp  # noqa: E402


class TriageSetupActionTest(TriageCase):
    """In-app `doctor` and `init-setup` work both before and after install."""

    def test_doctor_works_unconfigured_and_configured(self) -> None:
        def fake_doctor(argv: list[str]) -> subprocess.CompletedProcess[str]:
            if "crashsieve.py" in argv[1]:
                return _cp(
                    argv,
                    stdout=json.dumps(
                        {
                            "ok": True,
                            "checks": [
                                {"name": "python", "status": "ok", "detail": "ok"}
                            ],
                        }
                    ),
                )
            return _cp(
                argv,
                stdout=json.dumps(
                    {
                        "ok": True,
                        "checks": [
                            {"name": "devicectl", "status": "ok", "detail": "ok"}
                        ],
                        "discovered": [
                            {"udid": "00008110-0011223344556677", "route": "devicectl"}
                        ],
                    }
                ),
            )

        self.set_runner(fake_doctor)
        rc, reply = self.run_action({"action": "doctor"})
        self.assertEqual(rc, 0)
        self.assertTrue(reply["ok"])
        self.assertIsNotNone(reply["crashsieve"])
        self.assertIsNotNone(reply["devicepull"])

        # Handles non-JSON and non-object JSON tool output gracefully.
        self.set_runner(lambda argv: _cp(argv, returncode=2, stderr="broken"))
        rc2, reply2 = self.run_action({"action": "doctor"})
        self.assertEqual(rc2, 0)
        self.assertTrue(reply2["ok"])
        cs_err = reply2["crashsieve"]
        assert isinstance(cs_err, dict)
        self.assertFalse(cs_err["ok"])

        self.set_runner(lambda argv: _cp(argv, stdout="[]"))
        rc3, reply3 = self.run_action({"action": "doctor"})
        self.assertEqual(rc3, 0)
        cs_list = reply3["crashsieve"]
        assert isinstance(cs_list, dict)
        self.assertFalse(cs_list["ok"])

        # Works when devicepull script is absent.
        dp = self.kit.checkout / "crashwarden" / "devicepull" / "devicepull.py"
        if dp.exists():
            dp.unlink()
        self.set_runner(lambda argv: _cp(argv, stdout=json.dumps({"ok": True})))
        rc4, reply4 = self.run_action({"action": "doctor"})
        self.assertEqual(rc4, 0)
        self.assertIsNone(reply4["devicepull"])

    def test_init_setup_writes_crashsieves_files(self) -> None:
        self.setup_configured()
        self.set_runner(
            lambda argv: _cp(
                argv,
                stdout=json.dumps({"ok": True, "created": ["/tmp/x"], "kept": []}),
            )
        )
        requests: list[tuple[dict[str, object], list[str]]] = [
            ({"action": "init-setup"}, []),
            ({"action": "init-setup", "target": "crashsieve"}, []),
            (
                {"action": "init-setup", "target": "crashsieve", "force": True},
                ["--force-buckets"],
            ),
        ]
        for request, extra in requests:
            with self.subTest(request):
                self.calls.clear()
                rc, reply = self.run_action(request)
                self.assertEqual(rc, 0)
                self.assertTrue(reply["ok"])
                self.assertEqual(
                    [argv[1:] for argv in self.calls],
                    [
                        [
                            str(self.kit.crashsieve),
                            *("--mode", "init", "--format", "json"),
                            *extra,
                        ]
                    ],
                )

        # Sub-tool failure propagates to top-level ok=False with error message.
        self.set_runner(lambda argv: _cp(argv, returncode=2, stderr="symlink refused"))
        _, sub_fail = self.run_action({"action": "init-setup", "target": "crashsieve"})
        self.assertFalse(sub_fail["ok"])
        self.assertIn("symlink refused", str(sub_fail["error"]))

    def test_init_setup_never_reaches_the_device_list(self) -> None:
        # devicepull's init replaces the device list, so no window action may run it.
        self.setup_configured()
        self.set_runner(lambda argv: _cp(argv, stdout=json.dumps({"ok": True})))
        for target in ("devicepull", "all", "other", 7):
            for force in (False, True):
                with self.subTest(target=target, force=force):
                    _, reply = self.run_action(
                        {"action": "init-setup", "target": target, "force": force}
                    )
                    self.assertFalse(reply["ok"])
                    self.assertIn("target must be", str(reply["error"]))
        _, bad_force = self.run_action({"action": "init-setup", "force": "yes"})
        self.assertFalse(bad_force["ok"])
        self.assertEqual(self.calls, [])


class ScrubExcerptValidationTest(TriageCase):
    """In-app `scrub-excerpt` rejects relative paths and unreadable excerpt output."""

    def test_scrub_excerpt_rejects_relative_path_and_unreadable_output(self) -> None:
        self.setup_configured()

        def missing_excerpt(argv: list[str]) -> subprocess.CompletedProcess[str]:
            if "scrub" in argv:
                out_arg = next(a for a in argv if a.startswith("--out="))
                Path(out_arg.removeprefix("--out=")).write_bytes(b"{}\n")
            return _cp(argv)

        self.set_runner(missing_excerpt)
        rc, reply = self.run_action(
            {"action": "scrub-excerpt", "path": "relative/crash.ips"}
        )
        self.assertEqual(rc, 0)
        self.assertFalse(reply["ok"])
        self.assertIn("absolute", str(reply["error"]))
        self.assertEqual(self.calls, [])

        ips = self.req_dir / "crash.ips"
        ips.write_bytes(b"{}")
        rc2, reply2 = self.run_action({"action": "scrub-excerpt", "path": str(ips)})
        self.assertEqual(rc2, 0)
        self.assertFalse(reply2["ok"])
        self.assertIn("could not read excerpt", str(reply2["error"]))
        self.assertEqual(len(self.calls), 2)


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()

"""mb_triage: allowlisted JSON triage bridge for the interactive Crashwarden window."""

from __future__ import annotations

import dataclasses
import json
import subprocess
import sys
import unittest
from collections.abc import Callable, Sequence
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mb_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import mb_triage  # noqa: E402 - on sys.path once _mb_fixtures is imported


def _cp(
    argv: list[str], returncode: int = 0, stdout: str = "", stderr: str = ""
) -> subprocess.CompletedProcess[str]:
    """Return a `CompletedProcess` for fake runner handlers."""
    return subprocess.CompletedProcess(argv, returncode, stdout, stderr)


def _write_str(path: Path, text: str) -> Path:
    """Write UTF-8 `text` to `path` via `write_bytes` and return `path`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))
    return path


def _write_json(path: Path, payload: object) -> Path:
    """Write `payload` as UTF-8 JSON to `path` and return `path`."""
    return _write_str(path, json.dumps(payload))


class TriageCase(unittest.TestCase):
    """A fresh fake host per test with helpers for request files and responses."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.req_dir = self.kit.home.parent / "req"
        self.req_dir.mkdir()
        self.ips_scrub = self.kit.checkout / "crashwarden/ips_scrub/ips_scrub.py"
        fx.touch(self.ips_scrub)
        self.calls: list[list[str]] = []

    def set_runner(
        self, handler: Callable[[list[str]], subprocess.CompletedProcess[str]]
    ) -> None:
        """Install `handler` as the host's subprocess runner, recording every argv."""

        def fake_run(
            argv: Sequence[str], *, cwd: Path, timeout: float
        ) -> subprocess.CompletedProcess[str]:
            del cwd, timeout
            args = list(argv)
            self.calls.append(args)
            return handler(args)

        self.kit.host = dataclasses.replace(self.kit.host, run=fake_run)

    def run_action(self, payload: object) -> tuple[int, dict[str, object]]:
        """Write `payload` as a request file, run `run_triage_action`, return (rc, json)."""
        self.kit.out.seek(0)
        self.kit.out.truncate(0)
        req = _write_json(self.req_dir / "req.json", payload)
        rc = mb_triage.run_triage_action(self.kit.host, self.kit.layout, req)
        return rc, json.loads(self.kit.out.getvalue().strip())

    def setup_configured(
        self,
        *,
        waiting_payload: object | None = None,
        crashkeep_status: object | None = None,
    ) -> None:
        """Write valid settings.json, optional waiting.json, and stub crashkeep status."""
        self.kit.write_settings()
        if waiting_payload is not None:
            _write_json(self.kit.state_dir / "waiting.json", waiting_payload)
        if crashkeep_status is not None:
            status_json = json.dumps(crashkeep_status)
            self.set_runner(
                lambda argv: (
                    _cp(argv, stdout=status_json)
                    if "--mode" in argv and "status" in argv
                    else _cp(argv)
                )
            )


class RequestValidationTest(TriageCase):
    """Malformed, missing, oversized, symlinked, or unknown-action requests fail cleanly."""

    def test_missing_request_file_returns_error_envelope(self) -> None:
        rc = mb_triage.run_triage_action(
            self.kit.host, self.kit.layout, self.req_dir / "missing.json"
        )
        self.assertEqual(rc, 0)
        reply = json.loads(self.kit.out.getvalue())
        self.assertEqual(reply["schema"], 1)
        self.assertFalse(reply["ok"])
        self.assertIn("request", str(reply["error"]).lower())

    @unittest.skipIf(sys.platform == "win32", "symlinks require POSIX")
    def test_symlink_request_file_is_refused(self) -> None:
        real = _write_json(self.req_dir / "real.json", {"action": "load"})
        link = self.req_dir / "link.json"
        link.symlink_to(real)
        rc = mb_triage.run_triage_action(self.kit.host, self.kit.layout, link)
        self.assertEqual(rc, 0)
        self.assertFalse(json.loads(self.kit.out.getvalue())["ok"])

    def test_invalid_json_request_returns_error(self) -> None:
        bad = _write_str(self.req_dir / "bad.json", "{not json")
        rc = mb_triage.run_triage_action(self.kit.host, self.kit.layout, bad)
        self.assertEqual(rc, 0)
        reply = json.loads(self.kit.out.getvalue())
        self.assertFalse(reply["ok"])
        self.assertIn("JSON", str(reply["error"]))

    def test_non_object_json_request_returns_error(self) -> None:
        rc, reply = self.run_action(["load"])
        self.assertEqual(rc, 0)
        self.assertFalse(reply["ok"])
        self.assertIn("object", str(reply["error"]).lower())

    def test_unknown_action_returns_error(self) -> None:
        rc, reply = self.run_action({"action": "delete-everything"})
        self.assertEqual(rc, 0)
        self.assertFalse(reply["ok"])
        self.assertIn("unsupported action", str(reply["error"]).lower())

    def test_non_string_action_returns_error(self) -> None:
        rc, reply = self.run_action({"action": 123})
        self.assertEqual(rc, 0)
        self.assertFalse(reply["ok"])


class LoadActionTest(TriageCase):
    """`load` reads waiting.json and crashkeep status, handling unconfigured/missing states."""

    def test_unconfigured_settings_returns_configured_false(self) -> None:
        rc, reply = self.run_action({"action": "load"})
        self.assertEqual(rc, 0)
        self.assertEqual(reply["schema"], 1)
        self.assertTrue(reply["ok"])
        self.assertFalse(reply["configured"])
        self.assertEqual(reply["waiting"], [])
        self.assertFalse(reply["crashkeep_needs_reinstall"])

    def test_invalid_settings_returns_configured_false(self) -> None:
        _write_str(self.kit.layout.paths(self.kit.home).settings_file, "{bad")
        rc, reply = self.run_action({"action": "load"})
        self.assertEqual(rc, 0)
        self.assertFalse(reply["ok"])
        self.assertIn("settings file cannot be used", str(reply["error"]))

    def test_load_returns_waiting_and_crashkeep_reinstall_flag(self) -> None:
        waiting = {
            "format": 1,
            "built": "2026-12-19T01:00:00Z",
            "groups": {"waiting": 2, "known": 5},
            "waiting": [
                {
                    "signature": "a1b2c3d4e5f6",
                    "process": "WidgetApp",
                    "reports": 3,
                    "grew_from": 1,
                    "last": "2026-12-19T00:50:00Z",
                    "size": "large",
                    "error": "EXC_BAD_ACCESS",
                }
            ],
        }
        note = (
            "a run discovered 1 crash folder(s) the installed agent does not "
            "watch: Foo; reinstall it"
        )
        ck_status = {
            "format": 1,
            "tool": "crashkeep",
            "exit_code": 1,
            "verdict": "needs attention",
            "summary": note,
            "rows": [["discovery", "discovered 2 crash folders"]],
            "reasons": [
                "non-dict-ignored",
                {"kind": "needs attention", "text": "unrelated"},
                {"kind": "needs attention", "text": note},
            ],
        }
        self.setup_configured(waiting_payload=waiting, crashkeep_status=ck_status)
        rc, reply = self.run_action({"action": "load"})
        self.assertEqual(rc, 0)
        self.assertTrue(reply["ok"] and reply["configured"])
        self.assertEqual(reply["built"], "2026-12-19T01:00:00Z")
        self.assertEqual(reply["groups"], {"waiting": 2, "known": 5})
        self.assertEqual(len(reply["waiting"]), 1)  # type: ignore[arg-type]
        self.assertIsNone(reply["page_file"])
        self.assertTrue(reply["crashkeep_needs_reinstall"])
        self.assertIn("Foo", str(reply["crashkeep_note"]))
        page = _write_str(self.kit.state_dir / "sweep.html", "<html></html>")
        _, reply2 = self.run_action({"action": "load"})
        self.assertEqual(reply2["page_file"], str(page))

    def test_load_handles_missing_waiting_and_bad_crashkeep_json(self) -> None:
        self.kit.write_settings()
        self.set_runner(lambda argv: _cp(argv, stdout="not json"))
        rc, reply = self.run_action({"action": "load"})
        self.assertEqual(rc, 0)
        self.assertTrue(reply["ok"])
        self.assertIsNone(reply["built"])
        self.assertEqual(reply["waiting"], [])
        self.assertFalse(reply["crashkeep_needs_reinstall"])
        self.assertIsNone(reply["crashkeep_note"])
        self.set_runner(lambda argv: _cp(argv, stdout="[]"))
        _, reply2 = self.run_action({"action": "load"})
        self.assertFalse(reply2["crashkeep_needs_reinstall"])

    def test_load_handles_malformed_waiting_json_and_non_list_reasons(self) -> None:
        self.kit.write_settings()
        _write_str(self.kit.state_dir / "waiting.json", "{broken")
        self.set_runner(lambda argv: _cp(argv, stdout=json.dumps({"reasons": "none"})))
        rc, reply = self.run_action({"action": "load"})
        self.assertEqual(rc, 0)
        self.assertTrue(reply["ok"])
        self.assertIsNone(reply["built"])
        self.assertEqual(reply["waiting"], [])
        self.assertFalse(reply["crashkeep_needs_reinstall"])

    def test_load_handles_non_dict_waiting_and_crashkeep_oserror(self) -> None:
        self.kit.write_settings()
        _write_json(self.kit.state_dir / "waiting.json", [1, 2, 3])
        self.set_runner(lambda _argv: (_ for _ in ()).throw(OSError("boom")))
        rc, reply = self.run_action({"action": "load"})
        self.assertEqual(rc, 0)
        self.assertTrue(reply["ok"])
        self.assertEqual(reply["waiting"], [])
        self.assertFalse(reply["crashkeep_needs_reinstall"])


class DetailActionTest(TriageCase):
    """`detail` validates signature and returns parsed crashsieve sweep JSON."""

    def test_unconfigured_detail_fails(self) -> None:
        rc, reply = self.run_action({"action": "detail", "signature": "a1b2c3d4e5f6"})
        self.assertEqual(rc, 0)
        self.assertFalse(reply["ok"])

    def test_invalid_signature_is_refused(self) -> None:
        self.setup_configured()
        for bad_sig in ("", "short", "A1B2C3D4E5F6", "g1b2c3d4e5f6", 123):
            with self.subTest(sig=bad_sig):
                rc, reply = self.run_action({"action": "detail", "signature": bad_sig})
                self.assertEqual(rc, 0)
                self.assertFalse(reply["ok"])
                self.assertIn("signature", str(reply["error"]).lower())

    def test_detail_success(self) -> None:
        self.setup_configured()
        sweep = {"rows": [{"file": "/tmp/a.ips", "frames": ["main"]}], "signatures": []}
        self.set_runner(lambda argv: _cp(argv, stdout=json.dumps(sweep)))
        rc, reply = self.run_action({"action": "detail", "signature": "a1b2c3d4e5f6"})
        self.assertEqual(rc, 0)
        self.assertTrue(reply["ok"])
        self.assertEqual(reply["signature"], "a1b2c3d4e5f6")
        self.assertEqual(reply["detail"], sweep)
        self.assertIn("--signature=a1b2c3d4e5f6", self.calls[0])

    def test_detail_handles_nonzero_exit_and_bad_json(self) -> None:
        self.setup_configured()
        self.set_runner(lambda argv: _cp(argv, returncode=2, stderr="no reports"))
        rc, reply = self.run_action({"action": "detail", "signature": "a1b2c3d4e5f6"})
        self.assertEqual(rc, 0)
        self.assertFalse(reply["ok"])
        self.assertIn("no reports", str(reply["error"]))

        self.set_runner(lambda argv: _cp(argv, stdout="{bad"))
        rc2, reply2 = self.run_action({"action": "detail", "signature": "a1b2c3d4e5f6"})
        self.assertEqual(rc2, 0)
        self.assertFalse(reply2["ok"])
        self.assertIn("JSON", str(reply2["error"]))


class RecordActionTest(TriageCase):
    """`record` validates fields, invokes crashsieve --mode record, and returns load state."""

    def _valid_record(self, **overrides: object) -> dict[str, object]:
        base: dict[str, object] = {
            "action": "record",
            "signature": "a1b2c3d4e5f6",
            "entry": "widget-null-deref",
            "verdict": "open-lead",
            "label": "WidgetApp null deref",
            "summary": "Crashes in layout pass on empty input.",
            "link": "https://example.com/issues/1",
        }
        base.update(overrides)
        return base

    def test_record_validation_rejects_bad_fields(self) -> None:
        self.setup_configured()
        cases: list[dict[str, object]] = [
            {"signature": "bad"},
            {"verdict": "invalid-verdict"},
            {"entry": "Bad_Slug"},
            {"entry": ""},
            {"entry": "a" * 129},
            {"label": 123},
            {"label": "   "},
            {"label": "x" * 201},
            {"label": "has\x00nul"},
            {"label": "has\nnewline"},
            {"summary": ""},
            {"summary": "y" * 1001},
            {"link": "javascript:alert(1)"},
            {"link": "https://example.com/" + "a" * 500},
            {"link": "https://example.com/\nfoo"},
            {"link": 42},
        ]
        for bad in cases:
            with self.subTest(bad=bad):
                rc, reply = self.run_action(self._valid_record(**bad))
                self.assertEqual(rc, 0)
                self.assertFalse(reply["ok"])

    def test_record_success_with_and_without_link(self) -> None:
        self.setup_configured(
            waiting_payload={
                "format": 1,
                "built": "2026-12-19T02:00:00Z",
                "groups": {},
                "waiting": [],
            },
            crashkeep_status={"reasons": []},
        )

        def fake_py(argv: list[str]) -> subprocess.CompletedProcess[str]:
            if "status" in argv:
                return _cp(argv, stdout=json.dumps({"reasons": []}))
            return _cp(argv, stdout="recorded\n")

        self.set_runner(fake_py)
        rc, reply = self.run_action(self._valid_record())
        self.assertEqual((rc, reply["ok"]), (0, True))
        self.assertIn("--link=https://example.com/issues/1", self.calls[0])

        for link_val in ("", None):
            self.calls.clear()
            rc2, reply2 = self.run_action(self._valid_record(link=link_val))
            self.assertEqual((rc2, reply2["ok"]), (0, True))
            self.assertFalse(any(a.startswith("--link=") for a in self.calls[0]))

        # Leading-dash label/summary must stay bound via --flag=<value>.
        self.calls.clear()
        rc3, reply3 = self.run_action(
            self._valid_record(label="-dash-label", summary="--dash-summary")
        )
        self.assertEqual((rc3, reply3["ok"]), (0, True))
        self.assertIn("--label=-dash-label", self.calls[0])
        self.assertIn("--summary=--dash-summary", self.calls[0])

    def test_record_subprocess_failure_returns_error(self) -> None:
        self.setup_configured()
        self.set_runner(lambda argv: _cp(argv, returncode=2, stderr="duplicate slug"))
        rc, reply = self.run_action(self._valid_record())
        self.assertEqual(rc, 0)
        self.assertFalse(reply["ok"])
        self.assertIn("duplicate slug", str(reply["error"]))


class ScrubExcerptActionTest(TriageCase):
    """`scrub-excerpt` validates the .ips path and runs ips_scrub scrub + excerpt."""

    def test_invalid_paths_are_refused(self) -> None:
        self.setup_configured()
        not_ips = _write_str(self.req_dir / "note.txt", "hi")
        folder_ips = self.req_dir / "dir.ips"
        folder_ips.mkdir()
        for bad_path in (
            "",
            123,
            "a\x00.ips",
            str(not_ips),
            str(self.req_dir / "missing.ips"),
            str(folder_ips),
        ):
            with self.subTest(path=bad_path):
                rc, reply = self.run_action(
                    {"action": "scrub-excerpt", "path": bad_path}
                )
                self.assertEqual(rc, 0)
                self.assertFalse(reply["ok"])

    @unittest.skipIf(sys.platform == "win32", "symlinks require POSIX")
    def test_symlink_ips_is_refused(self) -> None:
        self.setup_configured()
        real = _write_str(self.req_dir / "real.ips", "{}")
        link = self.req_dir / "link.ips"
        link.symlink_to(real)
        rc, reply = self.run_action({"action": "scrub-excerpt", "path": str(link)})
        self.assertEqual(rc, 0)
        self.assertFalse(reply["ok"])
        self.assertIn("regular", str(reply["error"]).lower())

    def test_missing_ips_scrub_script_returns_error(self) -> None:
        self.setup_configured()
        self.ips_scrub.unlink()
        ips = _write_str(self.req_dir / "crash.ips", "{}")
        rc, reply = self.run_action({"action": "scrub-excerpt", "path": str(ips)})
        self.assertEqual(rc, 0)
        self.assertFalse(reply["ok"])
        self.assertIn("ips_scrub", str(reply["error"]))

    def test_scrub_excerpt_success_and_failures(self) -> None:
        self.setup_configured()
        ips = _write_str(self.req_dir / "crash.ips", "{}")

        def _out_path(argv: list[str]) -> Path:
            arg = next(a for a in argv if a.startswith("--out="))
            return Path(arg.removeprefix("--out="))

        def fake_scrub_ok(argv: list[str]) -> subprocess.CompletedProcess[str]:
            text = (
                "{}\n{}\n" if "scrub" in argv else "Process: WidgetApp\nFrame 0: main\n"
            )
            _write_str(_out_path(argv), text)
            return _cp(argv)

        self.set_runner(fake_scrub_ok)
        rc, reply = self.run_action({"action": "scrub-excerpt", "path": str(ips)})
        self.assertEqual(rc, 0)
        self.assertTrue(reply["ok"])
        self.assertIn("Process: WidgetApp", str(reply["excerpt"]))

        self.set_runner(lambda argv: _cp(argv, returncode=1, stderr="leftover PII"))
        rc2, reply2 = self.run_action({"action": "scrub-excerpt", "path": str(ips)})
        self.assertEqual(rc2, 0)
        self.assertFalse(reply2["ok"])
        self.assertIn("leftover PII", str(reply2["error"]))

        def fail_excerpt(argv: list[str]) -> subprocess.CompletedProcess[str]:
            if "scrub" in argv:
                _write_str(_out_path(argv), "{}\n")
                return _cp(argv)
            return _cp(argv, returncode=1, stderr="excerpt failed")

        self.set_runner(fail_excerpt)
        rc3, reply3 = self.run_action({"action": "scrub-excerpt", "path": str(ips)})
        self.assertEqual(rc3, 0)
        self.assertFalse(reply3["ok"])
        self.assertIn("excerpt failed", str(reply3["error"]))


class ReinstallCrashkeepActionTest(TriageCase):
    """`reinstall-crashkeep` runs crashkeep --mode install and returns refreshed load state."""

    def test_reinstall_success_and_failure(self) -> None:
        self.setup_configured(
            waiting_payload={
                "format": 1,
                "built": "2026-12-19T03:00:00Z",
                "groups": {},
                "waiting": [],
            },
            crashkeep_status={"reasons": []},
        )

        def fake_ok(argv: list[str]) -> subprocess.CompletedProcess[str]:
            if "status" in argv:
                return _cp(argv, stdout=json.dumps({"reasons": []}))
            return _cp(argv, stdout="installed\n")

        self.set_runner(fake_ok)
        rc, reply = self.run_action({"action": "reinstall-crashkeep"})
        self.assertEqual(rc, 0)
        self.assertTrue(reply["ok"])
        self.assertFalse(reply["crashkeep_needs_reinstall"])

        self.set_runner(lambda argv: _cp(argv, returncode=1, stderr=""))
        rc2, reply2 = self.run_action({"action": "reinstall-crashkeep"})
        self.assertEqual(rc2, 0)
        self.assertFalse(reply2["ok"])
        self.assertIn("exit 1", str(reply2["error"]))

    def test_timeout_returns_error(self) -> None:
        self.setup_configured()
        self.set_runner(
            lambda argv: (_ for _ in ()).throw(subprocess.TimeoutExpired(argv, 30.0))
        )
        rc, reply = self.run_action({"action": "reinstall-crashkeep"})
        self.assertEqual(rc, 0)
        self.assertFalse(reply["ok"])
        self.assertIn("timed out", str(reply["error"]).lower())


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()

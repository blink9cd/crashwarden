"""Tests for mb_triage_ops: capture, bulk-record bucket, ledger, and Sourcewarden confirm."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_mb_triage import TriageCase, _cp, _write_json, _write_str  # noqa: E402


class CaptureActionTest(TriageCase):
    """`capture` freezes a signature's reports via crashsieve --mode capture."""

    def test_capture_with_entry_and_to_and_conflict(self) -> None:
        self.setup_configured()
        self.set_runner(lambda argv: _cp(argv, stdout="2 copied, 0 already present\n"))
        rc, reply = self.run_action(
            {"action": "capture", "signature": "a1b2c3d4e5f6", "entry": "widget-bug"}
        )
        self.assertEqual(rc, 0)
        self.assertTrue(reply["ok"])
        self.assertFalse(reply["conflicts"])
        self.assertIn("--signature=a1b2c3d4e5f6", self.calls[0])
        self.assertIn("--entry=widget-bug", self.calls[0])

        # Exit 1 means conflicts reported, still ok=True with conflicts=True.
        self.set_runner(
            lambda argv: _cp(
                argv, returncode=1, stdout="1 in conflict", stderr="conflict: a.ips"
            )
        )
        rc2, reply2 = self.run_action(
            {"action": "capture", "signature": "a1b2c3d4e5f6", "to": str(self.req_dir)}
        )
        self.assertEqual(rc2, 0)
        self.assertTrue(reply2["ok"])
        self.assertTrue(reply2["conflicts"])
        self.assertIn(f"--to={self.req_dir}", self.calls[-1])

    def test_capture_validation_and_error(self) -> None:
        self.setup_configured()
        for bad in (
            {"action": "capture", "signature": "bad", "entry": "ok-slug"},
            {"action": "capture", "signature": "a1b2c3d4e5f6"},
            {"action": "capture", "signature": "a1b2c3d4e5f6", "entry": "Bad_Slug"},
            {"action": "capture", "signature": "a1b2c3d4e5f6", "to": "relative/dir"},
            {"action": "capture", "signature": "a1b2c3d4e5f6", "to": "/tmp/has\x00nul"},
            {"action": "capture", "signature": "a1b2c3d4e5f6", "to": "/tmp/bad\nline"},
            {"action": "capture", "signature": "a1b2c3d4e5f6", "to": 123},
        ):
            with self.subTest(bad=bad):
                rc, reply = self.run_action(bad)
                self.assertEqual(rc, 0)
                self.assertFalse(reply["ok"])

        self.set_runner(
            lambda argv: _cp(argv, returncode=2, stderr="evidence_root missing")
        )
        rc2, reply2 = self.run_action(
            {"action": "capture", "signature": "a1b2c3d4e5f6", "entry": "widget-bug"}
        )
        self.assertEqual(rc2, 0)
        self.assertFalse(reply2["ok"])
        self.assertIn("evidence_root missing", str(reply2["error"]))


class RecordBucketActionTest(TriageCase):
    """`record-bucket` bulk-records every unrecorded signature in a bucket."""

    def _valid_bucket_req(self, **overrides: object) -> dict[str, object]:
        req: dict[str, object] = {
            "action": "record-bucket",
            "bucket": "lab",
            "entry": "lab-harnesses",
            "verdict": "ours",
            "label": "Lab harness crashes",
            "summary": "Expected test harness crashes.",
            "link": "https://example.com/lab",
        }
        req.update(overrides)
        return req

    def test_record_bucket_success_and_validation(self) -> None:
        self.setup_configured(crashkeep_status={"reasons": []})
        self.set_runner(
            lambda argv: (
                _cp(argv, stdout=json.dumps({"reasons": []}))
                if "status" in argv
                else _cp(argv, stdout="recorded 3 signatures\n")
            )
        )
        rc, reply = self.run_action(self._valid_bucket_req())
        self.assertEqual(rc, 0)
        self.assertTrue(reply["ok"])
        self.assertIn("--bucket=lab", self.calls[0])
        self.assertIn("--link=https://example.com/lab", self.calls[0])

        # Without optional link.
        self.calls.clear()
        rc2, reply2 = self.run_action(self._valid_bucket_req(link=""))
        self.assertEqual(rc2, 0)
        self.assertTrue(reply2["ok"])
        self.assertFalse(any(a.startswith("--link") for a in self.calls[0]))

        # Invalid bucket names, invalid verdict, and failure exit code.
        for bad_bucket in ("", "Bad Bucket", "-dash", 123, "a" * 65):
            with self.subTest(bucket=bad_bucket):
                _, bad_reply = self.run_action(
                    self._valid_bucket_req(bucket=bad_bucket)
                )
                self.assertFalse(bad_reply["ok"])

        _, bad_verdict = self.run_action(self._valid_bucket_req(verdict="invalid"))
        self.assertFalse(bad_verdict["ok"])

        self.set_runner(lambda argv: _cp(argv, returncode=2, stderr="unknown bucket"))
        _, fail_reply = self.run_action(self._valid_bucket_req())
        self.assertFalse(fail_reply["ok"])
        self.assertIn("unknown bucket", str(fail_reply["error"]))


class LedgerActionTest(TriageCase):
    """`ledger-view` reads the configured ledger and `ledger-sync` regenerates it."""

    def test_ledger_view_unconfigured_and_configured_and_sync(self) -> None:
        self.setup_configured()
        rc, reply = self.run_action({"action": "ledger-view"})
        self.assertEqual(rc, 0)
        self.assertTrue(reply["ok"])
        self.assertFalse(reply["configured"])

        ledger = self.kit.home / "triage-ledger.md"
        _write_str(ledger, "# Ledger\n\n| Sig | First | Verdict |\n")
        cfg = self.kit.home / ".config" / "crashwarden" / "crashsieve.toml"
        _write_str(cfg, f'ledger = "{ledger}"\nstore = "{self.kit.home / "s.toml"}"\n')

        rc2, reply2 = self.run_action({"action": "ledger-view"})
        self.assertEqual(rc2, 0)
        self.assertTrue(reply2["ok"])
        self.assertTrue(reply2["configured"])
        self.assertTrue(reply2["exists"])
        self.assertIn("# Ledger", str(reply2["content"]))

        self.set_runner(lambda argv: _cp(argv, stdout="wrote 2 entries\n"))
        rc3, reply3 = self.run_action({"action": "ledger-sync"})
        self.assertEqual(rc3, 0)
        self.assertTrue(reply3["ok"])
        self.assertIn("wrote 2 entries", str(reply3["message"]))

        self.set_runner(lambda argv: _cp(argv, returncode=2, stderr="markers missing"))
        rc4, reply4 = self.run_action({"action": "ledger-sync"})
        self.assertEqual(rc4, 0)
        self.assertFalse(reply4["ok"])
        self.assertIn("markers missing", str(reply4["error"]))

    def test_ledger_view_missing_file_returns_exists_false(self) -> None:
        self.setup_configured()
        cfg = self.kit.home / ".config" / "crashwarden" / "crashsieve.toml"
        _write_str(cfg, f'ledger = "{self.kit.home / "absent.md"}"\n')
        rc, reply = self.run_action({"action": "ledger-view"})
        self.assertEqual(rc, 0)
        self.assertTrue(reply["ok"])
        self.assertTrue(reply["configured"])
        self.assertFalse(reply["exists"])

        if sys.platform != "win32":
            real = _write_str(self.kit.home / "real-ledger.md", "# Real\n")
            sym = self.kit.home / "sym-ledger.md"
            sym.symlink_to(real)
            _write_str(cfg, f'ledger = "{sym}"\n')
            _, sym_reply = self.run_action({"action": "ledger-view"})
            self.assertFalse(sym_reply["ok"])
            self.assertIn("could not read ledger", str(sym_reply["error"]))


class ConfirmSourcewardenActionTest(TriageCase):
    """`confirm-sourcewarden` validates IDs and runs sourcewarden.py --mode confirm."""

    def test_confirm_sourcewarden_success_missing_and_validation(self) -> None:
        self.setup_configured()
        sw_script = self.kit.checkout / "sourcewarden" / "sourcewarden.py"
        _write_str(sw_script, "# stub\n")

        self.set_runner(lambda argv: _cp(argv, stdout="confirmed lead\n"))
        rc, reply = self.run_action(
            {
                "action": "confirm-sourcewarden",
                "lead": "0123456789abcdef",
                "signature": "a1b2c3d4e5f6",
            }
        )
        self.assertEqual(rc, 0)
        self.assertTrue(reply["ok"])
        self.assertIn("--lead=0123456789abcdef", self.calls[0])
        self.assertIn("--crash-id=a1b2c3d4e5f6", self.calls[0])

        # Invalid lead ID.
        _, bad = self.run_action(
            {
                "action": "confirm-sourcewarden",
                "lead": "not-hex",
                "signature": "a1b2c3d4e5f6",
            }
        )
        self.assertFalse(bad["ok"])

        # Subprocess failure.
        self.set_runner(lambda argv: _cp(argv, returncode=2, stderr="lead not found"))
        _, err_reply = self.run_action(
            {
                "action": "confirm-sourcewarden",
                "lead": "0123456789abcdef",
                "signature": "a1b2c3d4e5f6",
            }
        )
        self.assertFalse(err_reply["ok"])
        self.assertIn("lead not found", str(err_reply["error"]))

        # Missing sourcewarden.py.
        sw_script.unlink()
        _, missing = self.run_action(
            {
                "action": "confirm-sourcewarden",
                "lead": "0123456789abcdef",
                "signature": "a1b2c3d4e5f6",
            }
        )
        self.assertFalse(missing["ok"])
        self.assertIn("sourcewarden", str(missing["error"]).lower())

    def test_detail_surfaces_matching_sourcewarden_leads_and_load_lists_buckets(
        self,
    ) -> None:
        self.setup_configured(crashkeep_status={"reasons": []})
        buckets = self.kit.home / ".config" / "crashwarden" / "buckets.toml"
        _write_str(
            buckets,
            '[[rule]]\nbucket = "lab"\ndisplay = "quiet"\nprocess = "lab_*"\n'
            '[[rule]]\nbucket = "fuzz"\ndisplay = "headline"\nproducer = ["libfuzzer"]\n',
        )
        leads = self.kit.home / "leads.json"
        _write_json(
            leads,
            {
                "format": 2,
                "kind": "sourcewarden.leads",
                "leads": [
                    {
                        "id": "0123456789abcdef",
                        "function": "Widget::layout(int) const",
                        "state": "believed",
                    },
                    {
                        "id": "fedcba9876543210",
                        "function": "closed_fn",
                        "state": "refuted",
                    },
                ],
            },
        )
        cfg = self.kit.home / ".config" / "crashwarden" / "crashsieve.toml"
        _write_str(cfg, f'buckets = "{buckets}"\nleads = "{leads}"\n')

        _, load_reply = self.run_action({"action": "load"})
        self.assertTrue(load_reply["ok"])
        self.assertEqual(load_reply["buckets"], ["lab", "fuzz", "wild"])

        sweep = {
            "rows": [
                {
                    "file": "/tmp/a.ips",
                    "symbols": ["Widget::layout(int) const", "main"],
                    "frames": ["App:Widget::layout(int) const"],
                }
            ],
            "signatures": [],
        }
        self.set_runner(lambda argv: _cp(argv, stdout=json.dumps(sweep)))
        _, detail_reply = self.run_action(
            {"action": "detail", "signature": "a1b2c3d4e5f6"}
        )
        self.assertTrue(detail_reply["ok"])
        self.assertEqual(
            detail_reply["sourcewarden_leads"],
            [{"id": "0123456789abcdef", "function": "Widget::layout"}],
        )

    def test_buckets_and_leads_edge_cases(self) -> None:
        import mb_triage_ops

        # Tilde path resolution + cs_leads-compatible _normalize_fn edge cases.
        self.assertEqual(
            mb_triage_ops._resolve_config_path(
                "~/x.toml", home=self.kit.home, base=self.req_dir
            ),
            self.kit.home / "x.toml",
        )
        self.assertEqual(mb_triage_ops._normalize_fn("unbalanced)"), "unbalanced)")
        self.assertEqual(mb_triage_ops._normalize_fn("make_const"), "make_const")
        self.assertEqual(mb_triage_ops._normalize_fn("is_volatile"), "is_volatile")
        self.assertEqual(mb_triage_ops._normalize_fn("X::operator&&"), "X::operator&&")
        self.assertEqual(
            mb_triage_ops._normalize_fn("S::operator()(int) const"), "S::operator()"
        )

        # Malformed buckets.toml and non-list/non-dict/duplicate/wild bucket entries.
        cfg = self.kit.home / ".config" / "crashwarden" / "crashsieve.toml"
        bad_buckets = self.kit.home / "bad-buckets.toml"
        _write_str(bad_buckets, "not = toml =\n")
        _write_str(cfg, f'buckets = "{bad_buckets}"\n')
        self.assertEqual(mb_triage_ops.configured_buckets(self.kit.host), ["wild"])

        _write_str(
            bad_buckets,
            'rule = ["not-a-table"]\n',
        )
        self.assertEqual(mb_triage_ops.configured_buckets(self.kit.host), ["wild"])

        _write_str(
            bad_buckets,
            '[[rule]]\nbucket = "wild"\ndisplay = "headline"\nprocess = "a"\n'
            '[[rule]]\ndisplay = "quiet"\nprocess = "b"\n',
        )
        self.assertEqual(mb_triage_ops.configured_buckets(self.kit.host), ["wild"])

        _write_str(bad_buckets, "other = 1\n")
        self.assertEqual(mb_triage_ops.configured_buckets(self.kit.host), ["wild"])

        # Malformed leads.json, wrong schema, non-dict items, empty normalized name, no matches.
        leads = self.kit.home / "leads.json"
        _write_str(cfg, f'leads = "{leads}"\n')
        _write_str(leads, "{broken")
        self.assertEqual(
            mb_triage_ops.matching_sourcewarden_leads(self.kit.host, {"rows": []}), []
        )

        _write_json(leads, {"format": 1, "kind": "wrong", "leads": []})
        self.assertEqual(
            mb_triage_ops.matching_sourcewarden_leads(self.kit.host, {"rows": []}), []
        )
        # Float format (2.0) and explicit null state must be rejected like cs_leads.
        _write_json(leads, {"format": 2.0, "kind": "sourcewarden.leads", "leads": []})
        self.assertEqual(
            mb_triage_ops.matching_sourcewarden_leads(self.kit.host, {"rows": []}), []
        )
        _write_json(
            leads,
            {
                "format": 2,
                "kind": "sourcewarden.leads",
                "leads": [
                    {"id": "0123456789abcdef", "function": "foo", "state": None},
                    {"id": "bad-id", "function": "foo", "state": "waiting"},
                ],
            },
        )
        self.assertEqual(
            mb_triage_ops.matching_sourcewarden_leads(
                self.kit.host, {"rows": [{"symbols": ["foo"]}]}
            ),
            [],
        )

        _write_json(
            leads,
            {
                "format": 2,
                "kind": "sourcewarden.leads",
                "leads": [
                    "not-a-dict",
                    {"id": "0123456789abcdef", "function": "   ", "state": "waiting"},
                ],
            },
        )
        self.assertEqual(
            mb_triage_ops.matching_sourcewarden_leads(self.kit.host, {"rows": []}), []
        )

        _write_json(
            leads,
            {
                "format": 2,
                "kind": "sourcewarden.leads",
                "leads": [
                    {"id": "0123456789abcdef", "function": "foo", "state": "waiting"},
                    {"id": "0123456789abcdef", "function": "foo", "state": "waiting"},
                ],
            },
        )
        res = mb_triage_ops.matching_sourcewarden_leads(
            self.kit.host,
            {"rows": ["bad-row", {"symbols": ["foo", "foo", "bar", ""]}]},
        )
        self.assertEqual(res, [{"id": "0123456789abcdef", "function": "foo"}])

    def test_triage_fields_reject_del_control_character(self) -> None:
        import mb_triage_fields

        with self.assertRaises(mb_triage_fields.TriageError):
            mb_triage_fields.validate_bounded_text(
                "has\x7fdel", field="label", max_len=200
            )
        with self.assertRaises(mb_triage_fields.TriageError):
            mb_triage_fields.validate_link("https://example.com/\x7ffoo")

    def test_configured_buckets_catches_recursion_error(self) -> None:
        import mb_triage_ops
        from unittest import mock

        cfg_dir = self.kit.home / ".config" / "crashwarden"
        buckets = _write_str(cfg_dir / "buckets.toml", "")
        _write_str(cfg_dir / "crashsieve.toml", f'buckets = "{buckets.as_posix()}"\n')
        with mock.patch.object(
            mb_triage_ops.tomllib, "loads", side_effect=RecursionError("deep")
        ):
            self.assertEqual(mb_triage_ops.configured_buckets(self.kit.host), ["wild"])

    def test_crashsieve_config_path_ignores_relative_or_driveless_xdg(self) -> None:
        import os
        from unittest import mock

        import mb_triage_ops

        fallback = self.kit.home / ".config" / "crashwarden" / "crashsieve.toml"
        for bad in ("", "relative/cfg"):
            with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": bad}):
                self.assertEqual(
                    mb_triage_ops._crashsieve_config_path(self.kit.host), fallback
                )
        driveless = "/driveless/cfg"
        expected = (
            Path(driveless) / "crashwarden" / "crashsieve.toml"
            if Path(driveless).is_absolute()
            else fallback
        )
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": driveless}):
            self.assertEqual(
                mb_triage_ops._crashsieve_config_path(self.kit.host), expected
            )


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()

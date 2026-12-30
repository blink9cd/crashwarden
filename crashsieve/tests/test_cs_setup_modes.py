"""Tests for crashsieve's `--mode init` and `--mode doctor` setup diagnostics."""

from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

import cs_libs

cs_libs.install(Path(cs_libs.__file__).resolve())

import atomic_write  # noqa: E402 - import follows cs_libs.install
import cs_buckets  # noqa: E402 - import follows cs_libs.install
import cs_config  # noqa: E402 - import follows cs_libs.install
from _cs_cli_harness import CliCase  # noqa: E402 - import follows cs_libs.install


def _toml(path: Path) -> str:
    """`path` as a TOML string; a JSON one is valid TOML and escapes a backslash."""
    return json.dumps(str(path))


class InitModeTest(CliCase):
    """`--mode init` writes a valid starter buckets.toml and crashsieve.toml."""

    def test_init_creates_starter_config_and_buckets_in_table_and_json(self) -> None:
        config_path = self.root / "cfg" / "crashsieve.toml"
        code = self.main("--mode", "init", "--config", str(config_path))
        self.assertEqual(code, 0, self.err.getvalue())
        self.assertTrue(config_path.is_file())
        buckets_path = config_path.parent / "buckets.toml"
        self.assertTrue(buckets_path.is_file())
        if sys.platform != "win32":
            self.assertEqual(config_path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(buckets_path.stat().st_mode & 0o777, 0o600)
        # Starter files must parse cleanly with crashsieve's own loaders.
        cfg = cs_config.load_sieve_config(config_path, home=self.home, required=True)
        self.assertEqual(cfg.buckets, buckets_path)
        rules = cs_buckets.load_buckets(buckets_path)
        self.assertGreaterEqual(len(rules.rules), 3)
        self.assertIn("buckets.toml", self.out.getvalue())

        # Re-running without --force keeps both existing files untouched.
        atomic_write.replace_text(buckets_path, "# custom\n")
        self.out.seek(0)
        self.out.truncate()
        code2 = self.main(
            "--mode", "init", "--config", str(config_path), "--format", "json"
        )
        self.assertEqual(code2, 0, self.err.getvalue())
        doc = json.loads(self.out.getvalue())
        self.assertTrue(doc["ok"])
        self.assertEqual(doc["created"], [])
        self.assertEqual(len(doc["kept"]), 2)
        self.assertEqual(buckets_path.read_text(encoding="utf-8"), "# custom\n")

        # --force overwrites existing starter files.
        self.out.seek(0)
        self.out.truncate()
        code3 = self.main(
            "--mode",
            "init",
            "--config",
            str(config_path),
            "--force",
            "--format",
            "json",
        )
        self.assertEqual(code3, 0, self.err.getvalue())
        doc3 = json.loads(self.out.getvalue())
        self.assertEqual(len(doc3["created"]), 2)
        self.assertGreaterEqual(len(cs_buckets.load_buckets(buckets_path).rules), 3)

    @unittest.skipIf(sys.platform == "win32", "symlinks require POSIX")
    def test_init_refuses_symlink_target_or_parent(self) -> None:
        cfg_dir = self.root / "symcfg"
        cfg_dir.mkdir()
        real = self.root / "real.toml"
        atomic_write.replace_text(real, "")
        link = cfg_dir / "crashsieve.toml"
        link.symlink_to(real)
        code = self.main("--mode", "init", "--config", str(link), "--force")
        self.assertEqual(code, 2)
        self.assertIn("symlink", self.err.getvalue().lower())
        # Refusing config_path symlink must not partially write buckets.toml.
        self.assertFalse((cfg_dir / "buckets.toml").exists())

        real_dir = self.root / "real_dir"
        real_dir.mkdir()
        sym_dir = self.root / "sym_dir"
        sym_dir.symlink_to(real_dir)
        code2 = self.main(
            "--mode", "init", "--config", str(sym_dir / "crashsieve.toml")
        )
        self.assertEqual(code2, 2)
        self.assertIn("symlink", self.err.getvalue().lower())

    def test_init_refuses_a_linked_target_or_parent_on_any_host(self) -> None:
        # Making a link needs a privilege on Windows, so what `is_symlink` says is faked.
        config = self.root / "cfg" / "crashsieve.toml"
        for linked, words in (
            (config, "refusing to overwrite symlink"),
            (config.parent, "refusing to write through symlink directory"),
        ):
            with (
                self.subTest(linked=linked.name),
                mock.patch.object(
                    Path,
                    "is_symlink",
                    autospec=True,
                    side_effect=lambda path, linked=linked: path == linked,
                ),
            ):
                code = self.main("--mode", "init", "--config", str(config))
                self.assertEqual(code, 2)
                self.assertIn(words, self.err.getvalue())
                self.assertFalse(config.parent.exists())

    def test_force_flag_is_refused_outside_init_mode(self) -> None:
        code = self.main("--mode", "doctor", "--force")
        self.assertEqual(code, 2)
        self.assertIn("--force", self.err.getvalue())


class DoctorModeTest(CliCase):
    """`--mode doctor` reports prerequisite, config, buckets, store, and ledger health."""

    def test_doctor_reports_warnings_when_unconfigured(self) -> None:
        code = self.main("--mode", "doctor", "--format", "json")
        self.assertEqual(code, 0, self.err.getvalue())
        doc = json.loads(self.out.getvalue())
        self.assertTrue(doc["ok"])
        names = {check["name"]: check["status"] for check in doc["checks"]}
        self.assertEqual(names["python"], "ok")
        self.assertEqual(names["config"], "warn")
        self.assertEqual(names["buckets"], "warn")
        self.assertEqual(names["crashkeep_archive"], "warn")

    def test_doctor_table_output_and_configured_healthy_checks(self) -> None:
        cfg_dir = cs_config.default_config_path(self.host.env, self.home).parent
        cfg_dir.mkdir(parents=True, exist_ok=True)
        buckets = cfg_dir / "buckets.toml"
        atomic_write.replace_text(
            buckets, '[[rule]]\nbucket = "lab"\ndisplay = "quiet"\nprocess = "lab_*"\n'
        )
        store = self.root / "signatures.toml"
        atomic_write.replace_text(store, "")
        ledger = self.root / "ledger.md"
        atomic_write.replace_text(
            ledger,
            "# Ledger\n\n"
            "<!-- crashsieve:ledger:begin (generated by crashsieve --mode ledger; "
            "edit signatures.toml instead) -->\n"
            "<!-- crashsieve:ledger:end -->\n",
        )
        evidence = self.root / "evidence"
        evidence.mkdir()
        leads = self.root / "leads.json"
        atomic_write.replace_text(
            leads,
            json.dumps({"format": 2, "kind": "sourcewarden.leads", "leads": []}),
        )
        archive = self.root / "archive"
        archive.mkdir()
        xdg_cfg = Path(self.host.env["XDG_CONFIG_HOME"])
        ck_cfg = xdg_cfg / "crashkeep" / "config.toml"
        ck_cfg.parent.mkdir(parents=True, exist_ok=True)
        atomic_write.replace_text(ck_cfg, f"archive = {_toml(archive)}\n")

        config_path = cfg_dir / "crashsieve.toml"
        atomic_write.replace_text(
            config_path,
            f"store = {_toml(store)}\n"
            f"ledger = {_toml(ledger)}\n"
            f"evidence_root = {_toml(evidence)}\n"
            f"buckets = {_toml(buckets)}\n"
            f"leads = {_toml(leads)}\n",
        )
        code = self.main("--mode", "doctor", "--format", "json")
        self.assertEqual(code, 0, self.err.getvalue())
        doc = json.loads(self.out.getvalue())
        self.assertTrue(doc["ok"])
        for check in doc["checks"]:
            self.assertEqual(check["status"], "ok", f"unexpected status for {check}")

        self.out.seek(0)
        self.out.truncate()
        code_table = self.main("--mode", "doctor")
        self.assertEqual(code_table, 0)
        self.assertIn("[ok] python:", self.out.getvalue())

        # Table mode init when files already exist reports "kept existing".
        self.out.seek(0)
        self.out.truncate()
        self.assertEqual(self.main("--mode", "init"), 0)
        self.assertIn("kept existing", self.out.getvalue())

        # Missing crashkeep archive directory warns instead of failing.
        archive.rmdir()
        self.out.seek(0)
        self.out.truncate()
        self.assertEqual(self.main("--mode", "doctor", "--format", "json"), 0)
        doc_no_arch = json.loads(self.out.getvalue())
        by_name_arch = {c["name"]: c["status"] for c in doc_no_arch["checks"]}
        self.assertEqual(by_name_arch["crashkeep_archive"], "warn")

    def test_doctor_exits_1_on_invalid_config_or_broken_files(self) -> None:
        bad_cfg = self.root / "bad.toml"
        atomic_write.replace_text(bad_cfg, "not valid toml =\n")
        code = self.main(
            "--mode", "doctor", "--config", str(bad_cfg), "--format", "json"
        )
        self.assertEqual(code, 1)
        doc = json.loads(self.out.getvalue())
        self.assertFalse(doc["ok"])
        by_name = {c["name"]: c["status"] for c in doc["checks"]}
        self.assertEqual(by_name["config"], "fail")

        # Valid config pointing to invalid buckets, bad store, bad ledger, missing evidence, bad leads.
        bad_buckets = self.root / "bad-buckets.toml"
        atomic_write.replace_text(bad_buckets, "not = toml =\n")
        bad_store = self.root / "bad-store.toml"
        atomic_write.replace_text(bad_store, "not = toml =\n")
        bad_ledger = self.root / "bad-ledger.md"
        atomic_write.replace_text(bad_ledger, "# No markers here\n")
        bad_leads = self.root / "bad-leads.json"
        atomic_write.replace_text(bad_leads, "{bad")
        cfg = self.root / "broken-refs.toml"
        atomic_write.replace_text(
            cfg,
            f"store = {_toml(bad_store)}\n"
            f"ledger = {_toml(bad_ledger)}\n"
            f"evidence_root = {_toml(self.root / 'missing-evidence')}\n"
            f"buckets = {_toml(bad_buckets)}\n"
            f"leads = {_toml(bad_leads)}\n",
        )
        self.out.seek(0)
        self.out.truncate()
        code2 = self.main("--mode", "doctor", "--config", str(cfg), "--format", "json")
        self.assertEqual(code2, 1)
        doc2 = json.loads(self.out.getvalue())
        by_name2 = {c["name"]: c["status"] for c in doc2["checks"]}
        self.assertEqual(by_name2["buckets"], "fail")
        self.assertEqual(by_name2["store"], "fail")
        self.assertEqual(by_name2["ledger"], "fail")
        self.assertEqual(by_name2["evidence_root"], "warn")
        self.assertEqual(by_name2["leads"], "fail")

        if sys.platform != "win32":
            sym_ledger = self.root / "sym-ledger.md"
            sym_ledger.symlink_to(bad_ledger)
            sym_cfg = self.root / "sym-ledger-cfg.toml"
            atomic_write.replace_text(sym_cfg, f"ledger = {_toml(sym_ledger)}\n")
            self.out.seek(0)
            self.out.truncate()
            self.assertEqual(
                self.main(
                    "--mode", "doctor", "--config", str(sym_cfg), "--format", "json"
                ),
                1,
            )
            doc_sym = json.loads(self.out.getvalue())
            by_sym = {c["name"]: c["status"] for c in doc_sym["checks"]}
            self.assertEqual(by_sym["ledger"], "fail")

    def test_force_buckets_overwrites_buckets_without_wiping_config(self) -> None:
        self.assertEqual(self.main("--mode", "doctor", "--force-buckets"), 2)
        self.assertIn("--force-buckets is for --mode init only", self.err.getvalue())

        cfg_dir = self.xdg / "crashwarden"
        cfg_dir.mkdir(parents=True, exist_ok=True)
        cfg_file = cfg_dir / "crashsieve.toml"
        buckets_file = cfg_dir / "buckets.toml"
        atomic_write.replace_text(cfg_file, 'store = "my-store.toml"\n')
        atomic_write.replace_text(buckets_file, "# old buckets\n")
        self.out.seek(0)
        self.out.truncate()
        code = self.main("--mode", "init", "--force-buckets", "--format", "json")
        self.assertEqual(code, 0)
        doc = json.loads(self.out.getvalue())
        self.assertEqual(doc["created"], [str(buckets_file)])
        self.assertEqual(doc["kept"], [str(cfg_file)])
        self.assertEqual(
            cfg_file.read_text(encoding="utf-8"), 'store = "my-store.toml"\n'
        )
        self.assertIn("[[rule]]", buckets_file.read_text(encoding="utf-8"))


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()

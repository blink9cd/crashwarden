"""Tests for cs_edit: show-config, set-config, comment-preserving TOML editor, and fuzzing."""

from __future__ import annotations

import json
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

import _cs_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import cs_libs

cs_libs.install(Path(cs_libs.__file__).resolve())

import atomic_write  # noqa: E402 - import follows cs_libs.install
import cs_config  # noqa: E402 - as above
import cs_edit  # noqa: E402 - as above
import cs_store  # noqa: E402 - as above
import run_lock  # noqa: E402 - as above
from _cs_cli_harness import CliCase  # noqa: E402 - as above

HOME = Path("/nonexistent-home")
BASE = Path("/nonexistent-config")

_SAFE_TEXT = st.text(
    alphabet=st.characters(codec="utf-8", blacklist_characters=("\x00",)),
    min_size=1,
    max_size=40,
)
_OPT_PATH_VALUE = st.one_of(st.none(), st.just(""), _SAFE_TEXT)
_DAILY_AT_VALUE = st.one_of(
    st.none(),
    st.tuples(st.integers(0, 23), st.integers(0, 59)).map(
        lambda hm: f"{hm[0]:02d}:{hm[1]:02d}"
    ),
)


class ShowConfigPayloadTest(unittest.TestCase):
    """`show_config_payload` reports unconfigured defaults or parsed config values."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.config_path = self.folder / "crashsieve.toml"

    def test_missing_config_returns_unconfigured_defaults(self) -> None:
        payload = cs_edit.show_config_payload(self.config_path, home=HOME)
        self.assertEqual(
            payload,
            {
                "configured": False,
                "config_path": str(self.config_path),
                "defaults": {
                    "daily_at": cs_edit.DEFAULT_DAILY_AT,
                    "store": "",
                    "ledger": "",
                    "evidence_root": "",
                    "buckets": "",
                    "leads": "",
                },
            },
        )
        self.assertEqual(cs_edit.DEFAULT_DAILY_AT, "12:15")

    def test_existing_config_returns_resolved_values_and_empty_for_unset(self) -> None:
        self.config_path.write_text(
            'store = "signatures.toml"\ndaily_at = "08:05"\nbuckets = "buckets.toml"\n',
            encoding="utf-8",
            newline="\n",
        )
        payload = cs_edit.show_config_payload(self.config_path, home=HOME)
        self.assertEqual(
            payload,
            {
                "configured": True,
                "config_path": str(self.config_path),
                "store": str(self.folder / "signatures.toml"),
                "daily_at": "08:05",
                "ledger": "",
                "evidence_root": "",
                "buckets": str(self.folder / "buckets.toml"),
                "leads": "",
            },
        )


class EditConfigTextTest(unittest.TestCase):
    """`edit_config_text` edits keys in place, preserves comments, and verifies parse."""

    def test_updates_existing_key_preserving_comments_and_inline_comment(self) -> None:
        original = (
            "# Top comment\n"
            'buckets = "buckets.toml"\n'
            'store = "old.toml"  # keep this note\n'
            '# ledger = "commented.md"\n'
            'daily_at = "09:00"\n'
        )
        edited = cs_edit.edit_config_text(
            original,
            store="new.toml",
            daily_at="06:30",
            ledger="~/triage.md",
            evidence_root="evidence",
        )
        self.assertIn("# Top comment\n", edited)
        self.assertIn('buckets = "buckets.toml"\n', edited)
        self.assertIn('store = "new.toml"  # keep this note\n', edited)
        self.assertIn('# ledger = "commented.md"\n', edited)
        self.assertIn('daily_at = "06:30"\n', edited)
        self.assertIn('ledger = "~/triage.md"\n', edited)
        self.assertIn('evidence_root = "evidence"\n', edited)
        parsed = cs_config.parse_sieve_config(edited, home=HOME, base=BASE)
        self.assertEqual(parsed.store, BASE / "new.toml")
        self.assertEqual(parsed.daily_at, {"Hour": 6, "Minute": 30})
        self.assertEqual(parsed.ledger, HOME / "triage.md")
        self.assertEqual(parsed.evidence_root, BASE / "evidence")
        self.assertEqual(parsed.buckets, BASE / "buckets.toml")

    def test_empty_string_removes_optional_path_keys_and_noop_when_absent(self) -> None:
        original = (
            "# Keep me\n"
            'store = "s.toml"\n'
            'ledger = "l.md"\n'
            'evidence_root = "ev"\n'
            'daily_at = "11:00"\n'
        )
        edited = cs_edit.edit_config_text(
            original, store="", ledger="", evidence_root=""
        )
        self.assertIn("# Keep me\n", edited)
        self.assertNotIn("store =", edited)
        self.assertNotIn("ledger =", edited)
        self.assertNotIn("evidence_root =", edited)
        parsed = cs_config.parse_sieve_config(edited, home=HOME, base=BASE)
        self.assertIsNone(parsed.store)
        self.assertIsNone(parsed.ledger)
        self.assertIsNone(parsed.evidence_root)
        self.assertEqual(parsed.daily_at, {"Hour": 11, "Minute": 0})
        # Removing an already-absent key is a clean no-op.
        again = cs_edit.edit_config_text(edited, store="", ledger="", evidence_root="")
        self.assertEqual(again, edited)

    def test_appends_cleanly_when_file_has_no_trailing_newline_or_uses_crlf(
        self,
    ) -> None:
        no_nl = 'buckets = "buckets.toml"'
        edited = cs_edit.edit_config_text(no_nl, store="s.toml")
        self.assertEqual(edited, 'buckets = "buckets.toml"\nstore = "s.toml"\n')

        crlf = 'buckets = "buckets.toml"\r\n'
        edited_crlf = cs_edit.edit_config_text(crlf, store="s.toml")
        self.assertEqual(
            edited_crlf, 'buckets = "buckets.toml"\r\nstore = "s.toml"\r\n'
        )

    def test_quotes_special_characters_and_non_bmp_cleanly(self) -> None:
        path_val = 'dir\\with"quote\t\x01\x7f\U0001f4a5/s.toml'
        edited = cs_edit.edit_config_text("", store=path_val)
        parsed = cs_config.parse_sieve_config(edited, home=HOME, base=BASE)
        self.assertEqual(parsed.store, BASE / path_val)

    def test_refuses_invalid_daily_at_nul_surrogate_and_multiline_key(self) -> None:
        with self.assertRaises(cs_edit.EditError):
            cs_edit.edit_config_text("", daily_at="25:00")
        with self.assertRaises(cs_edit.EditError):
            cs_edit.edit_config_text("", daily_at="")
        with self.assertRaises(cs_edit.EditError):
            cs_edit.edit_config_text("", store="a\x00b")
        with self.assertRaises(cs_edit.EditError):
            cs_edit.edit_config_text("", store="bad\ud800surrogate")
        multiline = 'store = """\ns.toml"""\n'
        with self.assertRaisesRegex(cs_edit.EditError, "single-line"):
            cs_edit.edit_config_text(multiline, store="other.toml")
        with self.assertRaisesRegex(cs_edit.EditError, "single-line"):
            cs_edit.edit_config_text(multiline, store="")
        with self.assertRaises(cs_edit.EditError):
            cs_edit.edit_config_text("not = [valid\n", store="s.toml")

    def test_refuses_when_reparse_mismatches_expected(self) -> None:
        # Simulate a defensive mismatch on verification before write.
        with mock.patch.object(
            cs_config,
            "parse_sieve_config",
            side_effect=[
                cs_config.SieveConfig(None, None, None),
                cs_config.SieveConfig(Path("/wrong"), None, None),
            ],
        ):
            with self.assertRaisesRegex(cs_edit.EditError, "does not read back"):
                cs_edit.edit_config_text("", store="s.toml")

    @given(
        text=st.text(max_size=120),
        store=_OPT_PATH_VALUE,
        daily_at=_DAILY_AT_VALUE,
        ledger=_OPT_PATH_VALUE,
        evidence_root=_OPT_PATH_VALUE,
    )
    def test_fuzz_edit_config_text(
        self,
        text: str,
        store: str | None,
        daily_at: str | None,
        ledger: str | None,
        evidence_root: str | None,
    ) -> None:
        """Any arbitrary input either edits to a valid matching config or raises EditError."""
        try:
            edited = cs_edit.edit_config_text(
                text,
                store=store,
                daily_at=daily_at,
                ledger=ledger,
                evidence_root=evidence_root,
            )
        except cs_edit.EditError:
            return
        parsed = cs_config.parse_sieve_config(edited, home=HOME, base=BASE)
        if store is not None:
            expected_store = (
                None if store == "" else cs_config.resolve(store, home=HOME, base=BASE)
            )
            self.assertEqual(parsed.store, expected_store)
        if ledger is not None:
            expected_ledger = (
                None
                if ledger == ""
                else cs_config.resolve(ledger, home=HOME, base=BASE)
            )
            self.assertEqual(parsed.ledger, expected_ledger)
        if evidence_root is not None:
            expected_ev = (
                None
                if evidence_root == ""
                else cs_config.resolve(evidence_root, home=HOME, base=BASE)
            )
            self.assertEqual(parsed.evidence_root, expected_ev)


class ConfigCliModesTest(CliCase):
    """CLI `--mode show-config` and `--mode set-config` end-to-end tests."""

    def test_show_config_missing_in_json_and_text(self) -> None:
        code = self.main("--mode", "show-config", "--format", "json")
        self.assertEqual(code, 0, self.err.getvalue())
        doc = json.loads(self.out.getvalue())
        self.assertFalse(doc["configured"])
        self.assertEqual(doc["defaults"]["daily_at"], "12:15")
        self.assertEqual(doc["defaults"]["store"], "")

        self.out.seek(0)
        self.out.truncate()
        code2 = self.main("--mode", "show-config", "--format", "text")
        self.assertEqual(code2, 0, self.err.getvalue())
        self.assertIn("not configured", self.out.getvalue())
        self.assertIn("12:15", self.out.getvalue())

    def test_set_config_creates_new_config_and_store_atomically_at_0600(self) -> None:
        new_store = self.root / "stores" / "signatures.toml"
        code = self.main(
            "--mode",
            "set-config",
            "--store",
            str(new_store),
            "--create-store",
            "--daily-at",
            "07:45",
            "--ledger",
            str(self.root / "ledger.md"),
            "--evidence-root",
            str(self.root / "evidence"),
            "--format",
            "json",
        )
        self.assertEqual(code, 0, self.err.getvalue())
        doc = json.loads(self.out.getvalue())
        self.assertTrue(doc["configured"])
        self.assertTrue(doc["store_created"])
        self.assertEqual(doc["store"], str(new_store))
        self.assertEqual(doc["daily_at"], "07:45")
        self.assertEqual(doc["ledger"], str(self.root / "ledger.md"))
        self.assertEqual(doc["evidence_root"], str(self.root / "evidence"))

        config_path = self.xdg / "crashwarden" / "crashsieve.toml"
        self.assertTrue(config_path.is_file())
        self.assertTrue(new_store.is_file())
        self.assertEqual(
            new_store.read_text(encoding="utf-8"), "# Crashwarden signature store\n"
        )
        self.assertEqual(cs_store.load_store(new_store), cs_store.Store(()))
        if sys.platform != "win32":
            self.assertEqual(stat.S_IMODE(config_path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(new_store.stat().st_mode), 0o600)

        # show-config text reflects the saved config.
        self.out.seek(0)
        self.out.truncate()
        self.assertEqual(self.main("--mode", "show-config"), 0)
        out = self.out.getvalue()
        self.assertIn(str(new_store), out)
        self.assertIn("07:45", out)

    def test_set_config_create_store_does_not_overwrite_existing_store(self) -> None:
        existing = self.root / "existing.toml"
        existing.write_text("# custom existing store\n", encoding="utf-8", newline="\n")
        code = self.main(
            "--mode",
            "set-config",
            "--store",
            str(existing),
            "--create-store",
            "--format",
            "text",
        )
        self.assertEqual(code, 0, self.err.getvalue())
        self.assertEqual(
            existing.read_text(encoding="utf-8"), "# custom existing store\n"
        )
        self.assertIn("updated", self.out.getvalue())
        self.assertNotIn("created store", self.out.getvalue())

    def test_set_config_empty_string_removes_optional_keys(self) -> None:
        self.write_config(
            "# User note\n"
            f'store = "{self.store.as_posix()}"\n'
            'ledger = "l.md"\n'
            'evidence_root = "ev"\n'
        )
        code = self.main(
            "--mode",
            "set-config",
            "--store",
            "",
            "--ledger",
            "",
            "--evidence-root",
            "",
            "--format",
            "json",
        )
        self.assertEqual(code, 0, self.err.getvalue())
        doc = json.loads(self.out.getvalue())
        self.assertEqual(doc["store"], "")
        self.assertEqual(doc["ledger"], "")
        self.assertEqual(doc["evidence_root"], "")
        raw = (self.xdg / "crashwarden" / "crashsieve.toml").read_text(encoding="utf-8")
        self.assertIn("# User note\n", raw)

    def test_set_config_option_validations_and_errors(self) -> None:
        # No setting options given to set-config.
        self.assertEqual(self.main("--mode", "set-config"), 2)
        self.assertIn("set-config", self.err.getvalue())

        # --create-store without --store or with empty --store.
        self.err.seek(0)
        self.err.truncate()
        self.assertEqual(
            self.main("--mode", "set-config", "--create-store", "--daily-at", "08:00"),
            2,
        )
        self.assertIn("--create-store", self.err.getvalue())

        self.err.seek(0)
        self.err.truncate()
        self.assertEqual(
            self.main("--mode", "set-config", "--create-store", "--store", ""), 2
        )
        self.assertIn("--create-store", self.err.getvalue())

        # set-config-only flags refused outside set-config.
        for extra in (
            ("--create-store",),
            ("--daily-at", "09:00"),
            ("--evidence-root", "ev"),
        ):
            self.err.seek(0)
            self.err.truncate()
            self.assertEqual(self.main("--mode", "show-config", *extra), 2)
            self.assertIn("set-config", self.err.getvalue())

    def test_set_config_lock_busy_and_symlink_refusals(self) -> None:
        # Lock held through every retry refuses cleanly without touching the config.
        with (
            mock.patch.object(run_lock, "acquire", return_value=None),
            mock.patch.object(cs_edit, "_sleep", lambda _s: None),
        ):
            code = self.main("--mode", "set-config", "--daily-at", "08:00")
        self.assertEqual(code, 2)
        self.assertIn("changing the config", self.err.getvalue())

        # Symlink config target or parent refused.
        config = self.root / "sym" / "crashsieve.toml"
        for linked in (config, config.parent):
            self.err.seek(0)
            self.err.truncate()
            with mock.patch.object(
                Path,
                "is_symlink",
                autospec=True,
                side_effect=lambda path, linked=linked: path == linked,
            ):
                code2 = self.main(
                    "--mode",
                    "set-config",
                    "--config",
                    str(config),
                    "--daily-at",
                    "08:00",
                )
            self.assertEqual(code2, 2)
            self.assertIn("symlink", self.err.getvalue().lower())

        # Symlink store target refused with --create-store.
        store_path = self.root / "symstore" / "s.toml"
        self.err.seek(0)
        self.err.truncate()
        with mock.patch.object(
            Path,
            "is_symlink",
            autospec=True,
            side_effect=lambda path: path == store_path,
        ):
            code3 = self.main(
                "--mode",
                "set-config",
                "--store",
                str(store_path),
                "--create-store",
            )
        self.assertEqual(code3, 2)
        self.assertIn("symlink", self.err.getvalue().lower())

    def test_set_config_text_prints_created_store_and_handles_race(self) -> None:
        new_store = self.root / "new_store.toml"
        code = self.main(
            "--mode",
            "set-config",
            "--store",
            str(new_store),
            "--create-store",
            "--format",
            "text",
        )
        self.assertEqual(code, 0, self.err.getvalue())
        self.assertIn("created store", self.out.getvalue())

        # Concurrent create_bytes FileExistsError is treated as already existing.
        raced = self.root / "raced_store.toml"
        with mock.patch.object(
            atomic_write, "create_bytes", side_effect=FileExistsError
        ):
            created = cs_edit.ensure_store(raced)
        self.assertFalse(created)

    def test_set_config_refuses_unreadable_existing_config(self) -> None:
        cfg = self.root / "bad_utf8.toml"
        cfg.write_bytes(b"\xff\xfe")
        code = self.main(
            "--mode", "set-config", "--config", str(cfg), "--daily-at", "08:00"
        )
        self.assertEqual(code, 2)
        self.assertIn("cannot read", self.err.getvalue())


if __name__ == "__main__":
    unittest.main()

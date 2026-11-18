"""Grouped suite: the three modes end to end, through ``main()``, on invented reports."""

from __future__ import annotations

import contextlib
import io
import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

import _ips_fixture as fx
import ips_scrub


class CliTest(unittest.TestCase):
    """Each mode's output, exit code and ``file: reason`` lines."""

    def setUp(self) -> None:
        self._tmp = TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.raw = fx.write_ips(self.base / "raw.ips")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _main(self, *argv: str, user: str = fx.FAKE_USER) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = ips_scrub.main(list(argv), user_names=(user,))
        return code, out.getvalue(), err.getvalue()

    def _scrub(self) -> Path:
        target = self.base / "clean.ips"
        code, _, err = self._main(
            "--mode", "scrub", "--ips", str(self.raw), "--out", str(target)
        )
        self.assertEqual(code, 0, err)
        return target

    def test_scrub_writes_a_report_that_passes_the_check(self) -> None:
        target = self._scrub()
        code, _, err = self._main("--mode", "check", "--ips", str(target))
        self.assertEqual((code, err), (0, ""))

    def test_scrub_reports_unknown_keys_on_stderr(self) -> None:
        body = fx.raw_body()
        body["rollout"] = 1
        fx.write_ips(self.raw, fx.ips_text(body=body))
        target = self.base / "clean.ips"
        code, _, err = self._main(
            "--mode", "scrub", "--ips", str(self.raw), "--out", str(target)
        )
        self.assertEqual(code, 0)
        self.assertIn(f"{self.raw}: unknown key body.rollout redacted", err)
        self.assertEqual(
            json.loads(target.read_text().partition("\n")[2])["rollout"], "<redacted>"
        )

    def test_scrub_refuses_when_the_check_fails_and_writes_nothing(self) -> None:
        body = fx.raw_body()
        body["ktriageinfo"] = "owned by fakeperson"
        fx.write_ips(self.raw, fx.ips_text(body=body))
        target = self.base / "clean.ips"
        code, _, err = self._main(
            "--mode", "scrub", "--ips", str(self.raw), "--out", str(target)
        )
        self.assertEqual(code, 1)
        self.assertIn(
            f"{target}: body.ktriageinfo: the current user name survives", err
        )
        self.assertFalse(target.exists())

    def test_scrub_refuses_to_overwrite_its_input(self) -> None:
        code, _, err = self._main(
            "--mode", "scrub", "--ips", str(self.raw), "--out", str(self.raw)
        )
        self.assertEqual(code, 2)
        self.assertIn("would overwrite the input", err)

    def test_scrub_refuses_an_out_naming_the_input_in_another_case(self) -> None:
        other = self.base / "RAW.IPS"
        before = self.raw.read_bytes()
        code, _, err = self._main(
            "--mode", "scrub", "--ips", str(self.raw), "--out", str(other)
        )
        # On a case-insensitive volume (macOS's default) the two names are one file.
        same = other.exists() and os.path.samefile(other, self.raw)
        self.assertEqual(code, 2 if same else 0, err)
        self.assertEqual(self.raw.read_bytes(), before)

    def test_scrub_refuses_an_out_that_is_a_hard_link_to_the_input(self) -> None:
        link = self.base / "link.ips"
        os.link(self.raw, link)
        before = self.raw.read_bytes()
        code, _, err = self._main(
            "--mode", "scrub", "--ips", str(self.raw), "--out", str(link)
        )
        self.assertEqual(code, 2)
        self.assertIn("would overwrite the input", err)
        self.assertEqual(self.raw.read_bytes(), before)

    def test_excerpt_refuses_to_overwrite_its_input(self) -> None:
        target = self._scrub()
        before = target.read_bytes()
        code, _, err = self._main(
            "--mode", "excerpt", "--ips", str(target), "--out", str(target)
        )
        self.assertEqual(code, 2)
        self.assertIn("would overwrite the input", err)
        self.assertEqual(target.read_bytes(), before)

    def test_scrub_refuses_a_redacted_value_copied_into_a_kept_field(self) -> None:
        body = fx.raw_body()
        body["ktriageinfo"] = "launched by fakeparentshell"
        fx.write_ips(self.raw, fx.ips_text(body=body))
        target = self.base / "clean.ips"
        code, _, err = self._main(
            "--mode", "scrub", "--ips", str(self.raw), "--out", str(target)
        )
        self.assertEqual(code, 1)
        self.assertIn(f"{target}: body.ktriageinfo: a redacted value survives", err)
        self.assertFalse(target.exists())

    def test_a_refused_scrub_leaves_an_earlier_output_untouched(self) -> None:
        target = self.base / "clean.ips"
        target.write_text("earlier", encoding="utf-8", newline="\n")
        body = fx.raw_body()
        body["ktriageinfo"] = "owned by fakeperson"
        fx.write_ips(self.raw, fx.ips_text(body=body))
        code, _, _ = self._main(
            "--mode", "scrub", "--ips", str(self.raw), "--out", str(target)
        )
        self.assertEqual(code, 1)
        self.assertEqual(target.read_text(encoding="utf-8"), "earlier")

    def test_scrub_names_an_unknown_nested_key_on_stderr(self) -> None:
        body = fx.raw_body()
        body["osVersion"]["newThing"] = "x"
        fx.write_ips(self.raw, fx.ips_text(body=body))
        code, _, err = self._main(
            "--mode", "scrub", "--ips", str(self.raw), "--out", str(self.base / "o")
        )
        self.assertEqual(code, 0, err)
        self.assertIn(f"{self.raw}: unknown key body.osVersion.newThing redacted", err)

    def test_scrub_hides_an_identifying_unknown_key_name(self) -> None:
        body = fx.raw_body()
        body["seen-by-" + fx.FAKE_USER] = 1
        fx.write_ips(self.raw, fx.ips_text(body=body))
        target = self.base / "clean.ips"
        code, _, err = self._main(
            "--mode", "scrub", "--ips", str(self.raw), "--out", str(target)
        )
        self.assertEqual(code, 0, err)
        self.assertIn("unknown key body.<unknown-key-1> redacted", err)
        self.assertNotIn(fx.FAKE_USER, err + target.read_text(encoding="utf-8"))

    def test_a_scrubbed_report_scrubs_again_unchanged(self) -> None:
        target = self._scrub()
        again = self.base / "again.ips"
        code, _, err = self._main(
            "--mode", "scrub", "--ips", str(target), "--out", str(again)
        )
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(again.read_text(), target.read_text())

    def test_rescrubbing_redacted_unknown_keys_reports_nothing(self) -> None:
        body = fx.raw_body()
        body["rollout"] = 1
        body["seen by"] = 2
        body["osVersion"]["newThing"] = "x"
        fx.write_ips(self.raw, fx.ips_text(body=body))
        target = self._scrub()
        again = self.base / "again.ips"
        code, _, err = self._main(
            "--mode", "scrub", "--ips", str(target), "--out", str(again)
        )
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(again.read_text(), target.read_text())

    def test_check_on_a_raw_report_lists_each_problem(self) -> None:
        code, _, err = self._main("--mode", "check", "--ips", str(self.raw))
        self.assertEqual(code, 1)
        self.assertIn(
            f"{self.raw}: body.userID: outside the keep-list and not redacted", err
        )
        self.assertIn(f"{self.raw}: body.procPath: home path survives", err)

    def test_check_rejects_an_out_option(self) -> None:
        code, _, err = self._main(
            "--mode", "check", "--ips", str(self.raw), "--out", "x"
        )
        self.assertEqual(code, 2)
        self.assertIn("--out", err)

    def test_excerpt_from_a_scrubbed_report(self) -> None:
        target = self._scrub()
        text_out = self.base / "excerpt.txt"
        code, _, err = self._main(
            "--mode", "excerpt", "--ips", str(target), "--out", str(text_out)
        )
        self.assertEqual(code, 0, err)
        self.assertTrue(
            text_out.read_text().startswith("Original crash: <home>/*/demo_tool")
        )

    def test_excerpt_refuses_an_unscrubbed_report(self) -> None:
        text_out = self.base / "excerpt.txt"
        code, _, err = self._main(
            "--mode", "excerpt", "--ips", str(self.raw), "--out", str(text_out)
        )
        self.assertEqual(code, 1)
        self.assertIn("fails the leftover check", err)
        self.assertFalse(text_out.exists())

    def test_excerpt_refuses_a_report_missing_a_field(self) -> None:
        target = self._scrub()
        head, _, body = target.read_text().partition("\n")
        data = json.loads(body)
        del data["threads"]
        target.write_text(
            head + "\n" + json.dumps(data), encoding="utf-8", newline="\n"
        )
        code, _, err = self._main(
            "--mode", "excerpt", "--ips", str(target), "--out", str(self.base / "e.txt")
        )
        self.assertEqual(code, 1)
        self.assertIn(f"{target}: ", err)
        self.assertIn("threads", err)

    def test_modes_needing_out_say_so(self) -> None:
        for mode in ("scrub", "excerpt"):
            code, _, err = self._main("--mode", mode, "--ips", str(self.raw))
            self.assertEqual(code, 2)
            self.assertIn("--out", err)

    def test_missing_input_is_could_not_run(self) -> None:
        code, _, err = self._main(
            "--mode", "check", "--ips", str(self.base / "none.ips")
        )
        self.assertEqual(code, 2)
        self.assertIn("none.ips", err)

    def test_malformed_input_is_a_refusal(self) -> None:
        self.raw.write_text("not json\n{}", encoding="utf-8", newline="\n")
        code, _, err = self._main("--mode", "check", "--ips", str(self.raw))
        self.assertEqual(code, 1)
        self.assertIn(f"{self.raw}: not a crash report", err)

    def test_unwritable_output_is_could_not_run(self) -> None:
        target = self.base / "no-such-dir" / "out.ips"
        code, _, err = self._main(
            "--mode", "scrub", "--ips", str(self.raw), "--out", str(target)
        )
        self.assertEqual(code, 2)
        self.assertIn("could not write", err)

    def test_names_default_to_the_accounts_own_names(self) -> None:
        body = fx.raw_body()
        body["ktriageinfo"] = "owned by someoneelse"
        fx.write_ips(self.raw, fx.ips_text(body=body))
        target = self.base / "clean.ips"
        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(
                ips_scrub.ips_account,
                "current_account_names",
                return_value=("nobodyhere", "someoneelse"),
            ),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            code = ips_scrub.main(
                ["--mode", "scrub", "--ips", str(self.raw), "--out", str(target)]
            )
        self.assertEqual(code, 1)
        self.assertIn("the current user name survives", err.getvalue())

    def test_help_names_every_mode_and_the_exit_codes(self) -> None:
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            ips_scrub.main(["--help"])
        for word in ("scrub", "check", "excerpt", "Exit codes"):
            self.assertIn(word, out.getvalue())
        self.assertIn("Prerequisites: Python 3.12 or later", out.getvalue())
        self.assertIn("Scrub a report, check one", out.getvalue())

    def test_help_shows_no_unset_default_and_no_markup(self) -> None:
        # --out has no default a person could type, and the description is read as plain
        # text, so neither argparse's None note nor a docstring's RST backticks belong there.
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            ips_scrub.main(["--help"])
        self.assertNotIn("(default: None)", out.getvalue())
        self.assertNotIn("``", out.getvalue())
        self.assertIn("crash report (.ips)", out.getvalue())

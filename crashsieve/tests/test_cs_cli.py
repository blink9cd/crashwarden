"""Tests for crashsieve.py's sweep mode, its options and its real entry point."""

from __future__ import annotations

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import cs_libs

# The CLI's modules import the shared libraries, so a suite imported alone installs them
# first, through the same bounded lookup the tool runs.
cs_libs.install(Path(cs_libs.__file__))

from _cs_cli_harness import (  # noqa: E402 - import follows the library install above
    LATER,
    T0,
    SCRIPT,
    CliCase,
)
from _cs_fixtures import BUILD_B, report_bytes, write_report  # noqa: E402 - as above


THREE_MINUTES_LATER = "2021-03-04 05:09:07.0000 +0000"


class SweepModeTest(CliCase):
    """--mode sweep: its inputs, its store, and its two formats."""

    def test_sweep_prints_the_table(self) -> None:
        self.assertEqual(self.main("--mode", "sweep", "--path", str(self.reports)), 0)
        table = self.out.getvalue()
        self.assertTrue(table.startswith("3 report(s), 2 signature(s): 2 new, 0 known"))
        self.assertIn("possible memory corruption", table)
        self.assertEqual(self.err.getvalue(), "")

    def test_sweep_json_parses(self) -> None:
        code = self.main(
            "--mode", "sweep", "--path", str(self.reports), "--format", "json"
        )
        self.assertEqual(code, 0)
        data = json.loads(self.out.getvalue())
        self.assertIsInstance(data, dict)
        self.assertEqual(len(data["rows"]), 3)

    def test_paths_are_repeatable(self) -> None:
        other = write_report(self.root / "more", "d.ips", report_bytes("othertool"))
        code = self.main(
            "--mode", "sweep", "--path", str(self.reports), "--path", str(other)
        )
        self.assertEqual(code, 0)
        self.assertTrue(self.out.getvalue().startswith("4 report(s), 3 signature(s)"))

    def test_sweep_without_path_or_crashkeep_names_crashkeep(self) -> None:
        self.assertEqual(self.main("--mode", "sweep"), 2)
        self.assertIn("install crashkeep", self.err.getvalue())
        self.assertTrue(self.err.getvalue().startswith("crashsieve: "))

    def test_sweep_reads_crashkeeps_archive(self) -> None:
        config = self.xdg / "crashkeep" / "config.toml"
        write_report(
            config.parent, config.name, f'archive = "{self.reports}"\n'.encode()
        )
        self.assertEqual(self.main("--mode", "sweep"), 0)
        self.assertTrue(self.out.getvalue().startswith("3 report(s)"))

    def test_store_marks_a_signature_known(self) -> None:
        self.write_store((self.first,))
        code = self.main(
            "--mode", "sweep", "--path", str(self.reports), "--store", str(self.store)
        )
        self.assertEqual(code, 0)
        self.assertIn(
            f"KNOWN  {self.first}  sample-overflow (fixed-upstream)",
            self.out.getvalue(),
        )

    def test_the_configs_store_is_used_without_store(self) -> None:
        self.write_store((self.first,))
        self.write_config(f'store = "{self.store}"\n')
        self.assertEqual(self.main("--mode", "sweep", "--path", str(self.reports)), 0)
        self.assertIn("1 new, 1 known", self.out.getvalue())

    def test_a_named_config_that_is_missing_is_an_error(self) -> None:
        missing = self.root / "nowhere.toml"
        code = self.main(
            "--mode", "sweep", "--path", str(self.reports), "--config", str(missing)
        )
        self.assertEqual(code, 2)
        self.assertIn("no config at", self.err.getvalue())

    def test_an_invalid_config_is_an_error(self) -> None:
        self.write_config("color = 1\n")
        self.assertEqual(self.main("--mode", "sweep", "--path", str(self.reports)), 2)
        self.assertIn("unknown key", self.err.getvalue())

    def test_a_config_nested_too_deeply_or_holding_a_nul_is_one_line(self) -> None:
        for text in ("store = " + "[" * 5000 + "]" * 5000, 'store = "/a\\u0000"\n'):
            with self.subTest(text=text[:12]):
                self.out.seek(0)
                self.out.truncate()
                self.err.seek(0)
                self.err.truncate()
                self.write_config(text)
                code = self.main("--mode", "sweep", "--path", str(self.reports))
                self.assertEqual(code, 2)
                lines = self.err.getvalue().splitlines()
                self.assertEqual(len(lines), 1)
                self.assertTrue(lines[0].startswith("crashsieve: "))

    def test_a_store_nested_too_deeply_is_one_line(self) -> None:
        deep = "entry = " + "[" * 5000 + "]" * 5000
        self.store.write_text(deep, encoding="utf-8", newline="\n")
        code = self.main(
            "--mode", "sweep", "--path", str(self.reports), "--store", str(self.store)
        )
        self.assertEqual(code, 2)
        self.assertEqual(len(self.err.getvalue().splitlines()), 1)
        self.assertIn("nested too deeply", self.err.getvalue())

    def test_an_invalid_store_is_an_error(self) -> None:
        self.store.write_text("not = [toml\n", encoding="utf-8", newline="\n")
        code = self.main(
            "--mode", "sweep", "--path", str(self.reports), "--store", str(self.store)
        )
        self.assertEqual(code, 2)
        self.assertIn("not valid TOML", self.err.getvalue())

    def test_since_drops_older_reports(self) -> None:
        write_report(self.reports, "d.ips", report_bytes("othertool", time=LATER))
        code = self.main(
            "--mode", "sweep", "--path", str(self.reports), "--since", "2021-03-09"
        )
        self.assertEqual(code, 0)
        self.assertTrue(self.out.getvalue().startswith("1 report(s)"))

    def test_a_since_that_is_not_a_date_exits_2(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            with self.assertRaises(SystemExit) as raised:
                self.main("--mode", "sweep", "--since", "last week")
        self.assertEqual(raised.exception.code, 2)
        self.assertIn("YYYY-MM-DD", stderr.getvalue())

    def test_the_window_must_be_a_positive_integer(self) -> None:
        for bad in ("0", "-3", "ten"):
            with self.subTest(bad=bad):
                with contextlib.redirect_stderr(io.StringIO()) as stderr:
                    with self.assertRaises(SystemExit) as raised:
                        self.main("--mode", "sweep", "--window-minutes", bad)
                self.assertEqual(raised.exception.code, 2)
                self.assertIn("positive integer", stderr.getvalue())

    def test_the_window_decides_what_is_a_burst(self) -> None:
        apart = self.root / "apart"
        write_report(apart, "a.ips", report_bytes(time=T0))
        write_report(apart, "b.ips", report_bytes(time=THREE_MINUTES_LATER))
        self.assertEqual(self.main("--mode", "sweep", "--path", str(apart)), 0)
        self.assertIn("BURST", self.out.getvalue())
        self.out.seek(0)
        self.out.truncate()
        code = self.main(
            "--mode", "sweep", "--path", str(apart), "--window-minutes", "2"
        )
        self.assertEqual(code, 0)
        self.assertNotIn("BURST", self.out.getvalue())

    def test_a_lone_surrogate_sweeps_in_both_formats(self) -> None:
        odd = self.root / "odd"
        write_report(odd, "a.ips", report_bytes("\ud800"))
        for form in ("table", "json"):
            with self.subTest(form=form):
                self.out.seek(0)
                self.out.truncate()
                code = self.main(
                    "--mode", "sweep", "--path", str(odd), "--format", form
                )
                self.assertEqual(code, 0)
                text = self.out.getvalue()
                text.encode("utf-8")
                self.assertIn("\\ud800", text)

    def test_help_names_the_prerequisites(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()) as stdout:
            with self.assertRaises(SystemExit) as raised:
                self.main("--help")
        self.assertEqual(raised.exception.code, 0)
        self.assertIn("Prerequisites", stdout.getvalue())
        self.assertIn("(default: 10)", stdout.getvalue())

    def test_store_help_names_every_mode_that_reads_it(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()) as stdout:
            with self.assertRaises(SystemExit):
                self.main("--help")
        help_text = " ".join(stdout.getvalue().split())
        self.assertIn("session-check, page, install: the store file", help_text)
        self.assertIn(
            "--mode sweep, capture, alert, session-check, and page read", help_text
        )

    def test_help_says_what_exit_1_and_the_icon_mean(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()) as stdout:
            with self.assertRaises(SystemExit):
                self.main("--help")
        help_text = " ".join(stdout.getvalue().split())
        self.assertIn(
            "1 when capture found a conflict, or when alert needs attention (its "
            "line on stderr says why)",
            help_text,
        )
        self.assertIn(
            "--mode icon writes crashsieve's icon (the mark on a rounded teal square), "
            "one SVG file, to --out",
            help_text,
        )


class EntryPointTest(unittest.TestCase):
    """The real script, run as a child process with its real streams."""

    def setUp(self) -> None:
        """A temporary home holding one invented report whose process is a lone surrogate."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        write_report(self.root / "reports", "a.ips", report_bytes("\ud800"))
        write_report(self.root / "reports", "b.ips", report_bytes(build=BUILD_B))

    def run_script(self, *argv: str) -> subprocess.CompletedProcess[str]:
        """Run crashsieve.py with a temporary home and config home, capturing its output."""
        env = {**os.environ, "HOME": str(self.root), "XDG_CONFIG_HOME": str(self.root)}
        # reliability: ignore[RL005] leaf: the child reads temporary files and spawns nothing
        return subprocess.run(
            [sys.executable, str(SCRIPT), *argv],
            capture_output=True,
            encoding="utf-8",
            cwd=str(self.root),
            env=env,
            timeout=60,
            check=False,
        )

    def test_a_lone_surrogate_prints_through_real_streams(self) -> None:
        for form in ("table", "json"):
            with self.subTest(form=form):
                done = self.run_script(
                    "--mode",
                    "sweep",
                    "--path",
                    str(self.root / "reports"),
                    "--format",
                    form,
                )
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertIn("\\ud800", done.stdout)

    def test_a_lone_surrogate_argument_reaches_stderr_escaped(self) -> None:
        # The child decodes the 0xff byte this argument becomes as U+DCFF, as Python
        # decodes any argument that is not UTF-8.
        done = self.run_script(
            "--mode",
            "capture",
            "--path",
            str(self.root / "reports"),
            "--to",
            str(self.root / "evidence"),
            "--signature",
            "x\udcff",
        )
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertNotIn("Traceback", done.stderr)
        self.assertIn("no reports for x\\udcff", done.stderr)

    def test_help_runs_from_another_folder(self) -> None:
        done = self.run_script("--help")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("Prerequisites", done.stdout)


if __name__ == "__main__":
    unittest.main()

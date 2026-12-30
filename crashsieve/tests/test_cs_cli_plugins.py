"""End-to-end CLI `--mode plugins` and `--mode sweep --plugin-dir` integration tests."""

from __future__ import annotations

import argparse
import json
import unittest
from pathlib import Path
from unittest import mock

import cs_libs

cs_libs.install(Path(cs_libs.__file__).resolve())

import atomic_write  # noqa: E402 - import follows cs_libs.install
import cs_cli_plugins  # noqa: E402 - import follows cs_libs.install
import cs_collect  # noqa: E402 - import follows cs_libs.install
import cs_sweep  # noqa: E402 - import follows cs_libs.install
from _cs_cli_harness import CliCase  # noqa: E402 - import follows cs_libs.install
from _cs_fixtures import report_bytes, write_report  # noqa: E402 - as above

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_EXAMPLE_PLUGIN_DIR = _PROJECT_ROOT / "samples" / "example_plugin"


class SweepPluginIntegrationTest(CliCase):
    """End-to-end CLI `--mode plugins` and `--mode sweep --plugin-dir` integration."""

    def test_cli_plugins_mode_text_table_json_and_error(self) -> None:
        self.assertEqual(
            self.main("--mode", "plugins", "--plugin-dir", str(_EXAMPLE_PLUGIN_DIR)), 0
        )
        self.assertIn("example-plugin", self.out.getvalue())
        self.assertEqual(self.err.getvalue(), "")

        self.out.seek(0)
        self.out.truncate()
        self.assertEqual(
            self.main(
                "--mode",
                "plugins",
                "--plugin-dir",
                str(_EXAMPLE_PLUGIN_DIR),
                "--format",
                "text",
            ),
            0,
        )
        self.assertIn("example-crash", self.out.getvalue())

        self.out.seek(0)
        self.out.truncate()
        self.assertEqual(
            self.main(
                "--mode",
                "plugins",
                "--plugin-dir",
                str(_EXAMPLE_PLUGIN_DIR),
                "--format",
                "json",
            ),
            0,
        )
        parsed = json.loads(self.out.getvalue())
        self.assertIn("example-plugin", parsed["plugins"])

        self.out.seek(0)
        self.out.truncate()
        self.assertEqual(
            self.main("--mode", "plugins", "--plugin-dir", str(self.root / "missing")),
            2,
        )
        self.assertIn("crashsieve:", self.err.getvalue())

    def test_cli_text_format_refused_for_non_plugins_mode(self) -> None:
        code = self.main(
            "--mode", "sweep", "--path", str(self.reports), "--format", "text"
        )
        self.assertEqual(code, 2)
        self.assertIn("--format text", self.err.getvalue())

    def test_sweep_uses_custom_parser_by_extension_and_sniff(self) -> None:
        folder = self.root / "mixed"
        folder.mkdir()
        write_report(folder, "a.ips", report_bytes("builtinapp"))
        custom = folder / "b.example-crash"
        atomic_write.replace_text(
            custom,
            "EXAMPLE-CRASH-V1\n"
            "process=plugapp\n"
            "time=2026-01-15 10:00:00.0000 +0000\n"
            "exception=EXC_BAD_ACCESS\n"
            "signal=SIGSEGV\n"
            "frame=plugapp:boom\n",
        )
        code = self.main(
            "--mode",
            "sweep",
            "--path",
            str(folder),
            "--plugin-dir",
            str(_EXAMPLE_PLUGIN_DIR),
            "--format",
            "json",
        )
        self.assertEqual(code, 0)
        data = json.loads(self.out.getvalue())
        processes = {row["process"] for row in data["rows"]}
        self.assertEqual(processes, {"builtinapp", "plugapp"})

        # Direct file with unknown suffix is sniffed by custom parser.
        sniffed = self.root / "direct.log"
        atomic_write.replace_text(
            sniffed,
            "EXAMPLE-CRASH-V1\n"
            "process=sniffedapp\n"
            "time=2026-01-15 10:05:00.0000 +0000\n"
            "exception=EXC_CRASH\n"
            "signal=SIGABRT\n"
            "frame=sniffedapp:run\n",
        )
        self.out.seek(0)
        self.out.truncate()
        code2 = self.main(
            "--mode",
            "sweep",
            "--path",
            str(sniffed),
            "--plugin-dir",
            str(_EXAMPLE_PLUGIN_DIR),
            "--format",
            "json",
        )
        self.assertEqual(code2, 0)
        data2 = json.loads(self.out.getvalue())
        self.assertEqual([row["process"] for row in data2["rows"]], ["sniffedapp"])

    def test_sweep_custom_parsers_skip_missing_non_matching_and_non_regular(
        self,
    ) -> None:
        parsers = cs_cli_plugins.custom_parsers(
            argparse.Namespace(plugin_dir=[_EXAMPLE_PLUGIN_DIR]),
            entry_points_fn=lambda *, group: (),
        )
        missing = self.root / "missing.log"
        plain = self.root / "plain.log"
        atomic_write.replace_text(plain, "not a crash report\n")
        result = cs_sweep.sweep((missing, plain), since=None, parsers=parsers)
        self.assertEqual(len(result.rows), 0)
        self.assertEqual(len(result.unreadable), 2)

        # Portable check for read_head returning None (e.g. non-regular file).
        with mock.patch.object(cs_collect, "read_head", return_value=None):
            result_none = cs_sweep.sweep((plain,), since=None, parsers=parsers)
        self.assertEqual(len(result_none.rows), 0)
        self.assertEqual(len(result_none.unreadable), 1)

    def test_sweep_refuses_bad_plugin_dir_cleanly(self) -> None:
        code = self.main(
            "--mode",
            "sweep",
            "--path",
            str(self.reports),
            "--plugin-dir",
            str(self.root / "missing-plugs"),
        )
        self.assertEqual(code, 2)
        self.assertIn("crashsieve:", self.err.getvalue())


if __name__ == "__main__":  # pragma: no cover - direct test invocation
    unittest.main()

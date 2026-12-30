"""Tests for the bundled `cw_example_plugin` sample plugin."""

from __future__ import annotations

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from types import ModuleType

_SAMPLE_DIR = Path(__file__).resolve().parent
_CRASHSIEVE_ROOT = _SAMPLE_DIR.parent.parent
if str(_CRASHSIEVE_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(_CRASHSIEVE_ROOT / "src"))

import cs_libs  # noqa: E402 - import follows sys.path setup

cs_libs.install(Path(cs_libs.__file__).resolve())

import atomic_write  # noqa: E402 - import follows cs_libs.install
from cs_row import Row, Unreadable  # noqa: E402 - import follows cs_libs.install


def _load_example_plugin() -> ModuleType:
    """Load `cw_example_plugin.py` by file path so static import checks stay clean."""
    plugin_path = _SAMPLE_DIR / "cw_example_plugin.py"
    spec = importlib.util.spec_from_file_location("cw_example_plugin", plugin_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["cw_example_plugin"] = module
    spec.loader.exec_module(module)
    return module


class ExamplePluginTest(unittest.TestCase):
    """Exercise every hook and refusal path in `cw_example_plugin`."""

    def test_register_sniff_and_parse(self) -> None:
        mod = _load_example_plugin()
        plugin = mod.register()
        self.assertIs(plugin, mod.PLUGIN)
        self.assertEqual(plugin.name, "example-plugin")

        parser = plugin.parsers[0]
        self.assertTrue(parser.sniff(b"EXAMPLE-CRASH-V1\nprocess=demo\n"))
        self.assertFalse(parser.sniff(b"OTHER-HEADER\n"))

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            good = root / "ok.example-crash"
            atomic_write.replace_text(
                good,
                "EXAMPLE-CRASH-V1\n"
                "process=demo\n"
                "time=2026-01-15 10:00:00.0000 +0000\n"
                "exception=EXC_BAD_ACCESS\n"
                "signal=SIGSEGV\n"
                "frame=demo:boom\n"
                "ignored-line-without-equals\n",
            )
            row = parser.parse(good)
            self.assertIsInstance(row, Row)
            assert isinstance(row, Row)
            self.assertEqual(row.process, "demo")
            self.assertEqual(row.exception, "EXC_BAD_ACCESS")
            self.assertEqual(row.signal, "SIGSEGV")
            self.assertEqual(row.frames, ("demo:boom",))

            bad_header = root / "bad.example-crash"
            atomic_write.replace_text(bad_header, "WRONG\nprocess=demo\n")
            self.assertIsInstance(parser.parse(bad_header), Unreadable)

            no_proc = root / "noproc.example-crash"
            atomic_write.replace_text(no_proc, "EXAMPLE-CRASH-V1\nexception=EXC\n")
            self.assertIsInstance(parser.parse(no_proc), Unreadable)

            self.assertIsInstance(
                parser.parse(root / "missing.example-crash"), Unreadable
            )

            huge = root / "huge.example-crash"
            atomic_write.replace_bytes(huge, b"A" * (mod.MAX_REPORT_BYTES + 1))
            self.assertIsInstance(parser.parse(huge), Unreadable)


if __name__ == "__main__":  # pragma: no cover - direct test invocation
    unittest.main()

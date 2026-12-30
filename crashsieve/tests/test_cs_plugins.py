"""Tests for cs_plugins, cs_plugin_macos, and samples/example_plugin."""

from __future__ import annotations

import argparse
import io
import json
import os
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import cs_libs

cs_libs.install(Path(cs_libs.__file__).resolve())

import atomic_write  # noqa: E402 - import follows cs_libs.install
import cs_dump_row  # noqa: E402 - import follows cs_libs.install
import cs_plugin_macos  # noqa: E402 - import follows cs_libs.install
import cs_plugins  # noqa: E402 - import follows cs_libs.install
import cs_row  # noqa: E402 - import follows cs_libs.install
import cs_sanitizer  # noqa: E402 - import follows cs_libs.install
from _cs_fixtures import report_bytes, write_report  # noqa: E402 - as above

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_EXAMPLE_PLUGIN_DIR = _PROJECT_ROOT / "samples" / "example_plugin"


def _sample_row(file_path: Path, process: str = "demo") -> cs_row.Row:
    """Build a valid `Row` for custom parser tests."""
    return cs_row.Row(
        file=str(file_path),
        time="2026-01-15 10:00:00.0000 +0000",
        process=process,
        path=f"/usr/local/bin/{process}",
        parent="",
        responsible="",
        exception="EXC_EXAMPLE",
        signal="SIGABRT",
        subtype="",
        termination="",
        abort=(),
        thread="0",
        frames=(f"{process}:main",),
        build="1.0",
        os_version="macOS 15.0",
        symbols=("main",),
    )


@dataclass(frozen=True)
class _MinimalPlugin:
    """Plugin omitting optional parsers/classifiers/collectors attributes."""

    name: str
    platform: str = "any"
    version: str = "0.1.0"
    description: str = "minimal plugin"


@dataclass(frozen=True)
class _DummyParser:
    name: str
    platform: str = "any"
    extensions: tuple[str, ...] = (".custom",)
    description: str = "dummy parser"

    def sniff(self, head: bytes) -> bool:
        return head.startswith(b"CUSTOM:")

    def parse(self, path: Path) -> cs_row.Row | cs_row.Unreadable:
        return _sample_row(path, process=self.name)


@dataclass(frozen=True)
class _DummyClassifier:
    name: str
    platform: str = "any"
    description: str = "dummy classifier"

    def classify(self, name: str, prefix: bytes) -> tuple[str, str] | None:
        if name.endswith(".custom") or prefix.startswith(b"CUSTOM:"):
            return ("custom", "dummy")
        return None


@dataclass(frozen=True)
class _DummyCollector:
    name: str
    platform: str = "any"
    description: str = "dummy collector"

    def discover_dirs(self, home: Path) -> tuple[Path, ...]:
        return (home / "CustomCrashes",)


@dataclass(frozen=True)
class _FullPlugin:
    name: str
    platform: str = "darwin"
    version: str = "1.0.0"
    description: str = "full plugin"
    parsers: tuple[object, ...] = ()
    classifiers: tuple[object, ...] = ()
    collectors: tuple[object, ...] = ()


class _FakeEntryPoint:
    """Minimal importlib.metadata.EntryPoint stand-in."""

    def __init__(self, name: str, loader: object) -> None:
        self.name = name
        self._loader = loader

    def load(self) -> object:
        if isinstance(self._loader, Exception):
            raise self._loader
        return self._loader


class MacOSBuiltinPluginTest(unittest.TestCase):
    """Built-in MacOSCrashPlugin registers four parsers and one collector."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_builtin_plugin_conforms_and_delegates(self) -> None:
        plugin = cs_plugin_macos.MacOSCrashPlugin()
        self.assertIsInstance(plugin, cs_plugins.CrashwardenPlugin)
        self.assertEqual(plugin.name, "macos-crash")
        self.assertEqual(plugin.platform, "darwin")
        self.assertEqual(plugin.version, "1.0.0")

        registry = cs_plugins.build_registry(include_entry_points=False)
        self.assertIn("macos-crash", registry.plugins)
        self.assertEqual(
            set(registry.parsers),
            {"ips", "hang", "minidump", "sanitizer"},
        )
        self.assertIn("macos-diagnostic-reports", registry.collectors)

        dirs = registry.collectors["macos-diagnostic-reports"].discover_dirs(self.root)
        self.assertEqual(dirs[0], self.root / "Library" / "Logs" / "DiagnosticReports")
        self.assertEqual(len(dirs), 4)

        # Sniff checks
        self.assertTrue(registry.parsers["ips"].sniff(b'{"app_name": "a"}\n{}'))
        self.assertFalse(registry.parsers["ips"].sniff(b"not json"))
        self.assertTrue(
            registry.parsers["hang"].sniff(
                b"Date/Time: 2026-01-01 00:00:00 +0000\nCommand: app\n"
            )
        )
        self.assertFalse(registry.parsers["hang"].sniff(b"plain text"))
        self.assertTrue(registry.parsers["minidump"].sniff(b"MDMP\x93\xa7\x00\x00"))
        self.assertFalse(registry.parsers["minidump"].sniff(b"NOTD"))
        self.assertTrue(
            registry.parsers["sanitizer"].sniff(
                b"==123==ERROR: AddressSanitizer: heap-use-after-free\n"
            )
        )
        self.assertFalse(registry.parsers["sanitizer"].sniff(b"hello world"))

        # Delegation checks
        ips_path = write_report(self.root, "a.ips", report_bytes("demo"))
        self.assertEqual(
            registry.parsers["ips"].parse(ips_path), cs_row.read_row(ips_path)
        )
        hang_path = self.root / "demo_2026-01-01-000000_host.hang"
        atomic_write.replace_text(
            hang_path, "Date/Time: 2026-01-01 00:00:00.000 +0000\nCommand: demo\n"
        )
        self.assertEqual(
            registry.parsers["hang"].parse(hang_path), cs_row.hang_row(hang_path)
        )
        missing_hang = self.root / "missing.hang"
        hang_err = registry.parsers["hang"].parse(missing_hang)
        self.assertIsInstance(hang_err, cs_row.Unreadable)

        dmp_path = self.root / "bad.dmp"
        atomic_write.replace_bytes(dmp_path, b"not a dump")
        self.assertEqual(
            registry.parsers["minidump"].parse(dmp_path),
            cs_dump_row.dump_row(dmp_path),
        )
        san_path = self.root / "bad.sanitizer"
        atomic_write.replace_text(san_path, "not a sanitizer report\n")
        self.assertEqual(
            registry.parsers["sanitizer"].parse(san_path),
            cs_sanitizer.sanitizer_row(san_path),
        )


class PluginRegistryValidationTest(unittest.TestCase):
    """PluginRegistry validates protocol conformance and refuses duplicates atomically."""

    def test_minimal_plugin_without_optional_collections_registers(self) -> None:
        reg = cs_plugins.PluginRegistry()
        reg.register(_MinimalPlugin("mini"))
        self.assertIn("mini", reg.plugins)
        self.assertEqual(reg.parsers, {})
        self.assertEqual(reg.classifiers, {})
        self.assertEqual(reg.collectors, {})

    def test_rejects_non_plugin_and_empty_name(self) -> None:
        reg = cs_plugins.PluginRegistry()
        with self.assertRaises(cs_plugins.PluginError):
            reg.register(object())
        with self.assertRaises(cs_plugins.PluginError):
            reg.register(_MinimalPlugin("   "))

    def test_rejects_duplicate_plugin_name(self) -> None:
        reg = cs_plugins.PluginRegistry()
        reg.register(_MinimalPlugin("dup"))
        with self.assertRaisesRegex(cs_plugins.PluginError, "duplicate plugin"):
            reg.register(_MinimalPlugin("dup"))

    def test_rejects_bad_collection_types_and_duplicates_atomically(self) -> None:
        reg = cs_plugins.PluginRegistry()
        reg.register(
            _FullPlugin(
                "base",
                parsers=(_DummyParser("par-a"),),
                classifiers=(_DummyClassifier("cls-a"),),
                collectors=(_DummyCollector("col-a"),),
            )
        )
        bad_cases = [
            _FullPlugin("bad-par-type", parsers=("not-a-parser",)),
            _FullPlugin("bad-cls-type", classifiers=("not-a-classifier",)),
            _FullPlugin("bad-col-type", collectors=("not-a-collector",)),
            _FullPlugin("bad-coll", parsers=cast(tuple[object, ...], "string")),
            _FullPlugin("dup-par", parsers=(_DummyParser("par-a"),)),
            _FullPlugin("dup-cls", classifiers=(_DummyClassifier("cls-a"),)),
            _FullPlugin("dup-col", collectors=(_DummyCollector("col-a"),)),
            _FullPlugin("empty-par", parsers=(_DummyParser("  "),)),
            _FullPlugin(
                "intra-dup",
                parsers=(_DummyParser("x"), _DummyParser("x")),
            ),
        ]
        for bad in bad_cases:
            with self.subTest(plugin=bad.name):
                with self.assertRaises(cs_plugins.PluginError):
                    reg.register(bad)
                self.assertNotIn(bad.name, reg.plugins)

    def test_to_dict_and_text_include_classifiers(self) -> None:
        reg = cs_plugins.PluginRegistry()
        reg.register(
            _FullPlugin(
                "full",
                parsers=(_DummyParser("par-a"),),
                classifiers=(_DummyClassifier("cls-a"),),
                collectors=(_DummyCollector("col-a"),),
            )
        )
        summary = reg.to_dict()
        self.assertIn("cls-a", cast(dict[str, object], summary["classifiers"]))
        text = cs_plugins.format_plugins_text(reg)
        self.assertIn("Classifiers:", text)
        self.assertIn("cls-a", text)


class LoadPluginDirTest(unittest.TestCase):
    """load_plugin_dir enforces symlink/size safety and loads register()/PLUGIN."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_loads_shipped_example_plugin(self) -> None:
        reg = cs_plugins.build_registry(
            plugin_dirs=(_EXAMPLE_PLUGIN_DIR,), include_entry_points=False
        )
        self.assertIn("example-plugin", reg.plugins)
        self.assertIn("example-crash", reg.parsers)
        parser = reg.parsers["example-crash"]
        self.assertTrue(parser.sniff(b"EXAMPLE-CRASH-V1\nprocess=demo\n"))
        sample = self.root / "demo.example-crash"
        atomic_write.replace_text(
            sample,
            "EXAMPLE-CRASH-V1\n"
            "process=demo\n"
            "time=2026-01-15 10:00:00.0000 +0000\n"
            "exception=EXC_BAD_ACCESS\n"
            "signal=SIGSEGV\n"
            "frame=demo:crash_here\n",
        )
        row = parser.parse(sample)
        self.assertIsInstance(row, cs_row.Row)
        assert isinstance(row, cs_row.Row)
        self.assertEqual(row.process, "demo")
        self.assertEqual(row.frames, ("demo:crash_here",))

    def test_loads_plugin_attribute_and_skips_private_tests_and_non_py(self) -> None:
        atomic_write.replace_text(self.root / "_helper.py", "X = 1\n")
        atomic_write.replace_text(self.root / "test_helper.py", "X = 1\n")
        atomic_write.replace_text(self.root / "notes.txt", "ignore\n")
        atomic_write.replace_text(
            self.root / "attr_plugin.py",
            "class P:\n"
            "    name = 'attr-plug'\n"
            "    platform = 'any'\n"
            "    version = '0.2.0'\n"
            "    description = 'via PLUGIN'\n"
            "PLUGIN = P()\n",
        )
        loaded = cs_plugins.load_plugin_dir(self.root)
        self.assertEqual([item.name for item in loaded], ["attr-plug"])

    def test_refuses_missing_non_dir_and_symlink_dir(self) -> None:
        with self.assertRaises(cs_plugins.PluginError):
            cs_plugins.load_plugin_dir(self.root / "missing")
        file_path = self.root / "not_a_dir"
        atomic_write.replace_text(file_path, "x")
        with self.assertRaises(cs_plugins.PluginError):
            cs_plugins.load_plugin_dir(file_path)
        real_dir = self.root / "real"
        real_dir.mkdir()
        link_dir = self.root / "link"
        os.symlink(real_dir, link_dir)
        with self.assertRaisesRegex(cs_plugins.PluginError, "symlink"):
            cs_plugins.load_plugin_dir(link_dir)

    def test_refuses_symlink_file_and_oversized_file(self) -> None:
        target = self.root / "outside.py"
        atomic_write.replace_text(target, "PLUGIN = None\n")
        sub = self.root / "plugins"
        sub.mkdir()
        os.symlink(target, sub / "linked.py")
        with self.assertRaisesRegex(cs_plugins.PluginError, "symbolic link"):
            cs_plugins.load_plugin_dir(sub)

        big_dir = self.root / "big"
        big_dir.mkdir()
        atomic_write.replace_bytes(
            big_dir / "huge.py", b"#" * (cs_plugins.MAX_PLUGIN_BYTES + 1)
        )
        with self.assertRaises(cs_plugins.PluginError):
            cs_plugins.load_plugin_dir(big_dir)

    def test_refuses_missing_entrypoint_bad_return_and_exec_error(self) -> None:
        for name, source in (
            ("empty.py", "X = 1\n"),
            ("bad_ret.py", "def register():\n    return 42\n"),
            ("raises.py", "def register():\n    raise RuntimeError('boom')\n"),
            ("syntax.py", "def broken(:\n"),
        ):
            sub = self.root / name.replace(".", "_")
            sub.mkdir()
            atomic_write.replace_text(sub / name, source)
            with self.subTest(case=name):
                with self.assertRaises(cs_plugins.PluginError):
                    cs_plugins.load_plugin_dir(sub)


class EntryPointsAndCliTest(unittest.TestCase):
    """load_entry_points, build_registry, and run_plugins_cli."""

    def test_load_entry_points_direct_callable_and_errors(self) -> None:
        direct = _MinimalPlugin("ep-direct")
        from_fn = _MinimalPlugin("ep-fn")
        eps = [
            _FakeEntryPoint("a", direct),
            _FakeEntryPoint("b", lambda: from_fn),
        ]
        loaded = cs_plugins.load_entry_points(entry_points_fn=lambda *, group: eps)
        self.assertEqual([item.name for item in loaded], ["ep-direct", "ep-fn"])

        reg = cs_plugins.build_registry(entry_points_fn=lambda *, group: eps)
        self.assertIn("ep-direct", reg.plugins)
        self.assertIn("ep-fn", reg.plugins)

        with self.assertRaises(cs_plugins.PluginError):
            cs_plugins.load_entry_points(
                entry_points_fn=lambda *, group: [_FakeEntryPoint("bad", "nope")]
            )
        with self.assertRaises(cs_plugins.PluginError):
            cs_plugins.load_entry_points(
                entry_points_fn=lambda *, group: [
                    _FakeEntryPoint("err", RuntimeError("load failed"))
                ]
            )
        # Default entry_points_fn path (no installed crashwarden.plugins in venv).
        self.assertIsInstance(cs_plugins.load_entry_points(), tuple)

    def test_run_plugins_cli_text_json_and_error(self) -> None:
        out_default, err_default = io.StringIO(), io.StringIO()
        args_default = argparse.Namespace(plugin_dir=None, format="text")
        rc_default = cs_plugins.run_plugins_cli(
            args_default,
            out=out_default,
            err=err_default,
            entry_points_fn=lambda *, group: (),
        )
        self.assertEqual((rc_default, err_default.getvalue()), (0, ""))
        self.assertIn("macos-crash", out_default.getvalue())
        self.assertNotIn("Classifiers:", out_default.getvalue())

        out, err = io.StringIO(), io.StringIO()
        args = argparse.Namespace(plugin_dir=[_EXAMPLE_PLUGIN_DIR], format="text")
        rc = cs_plugins.run_plugins_cli(
            args, out=out, err=err, entry_points_fn=lambda *, group: ()
        )
        self.assertEqual((rc, err.getvalue()), (0, ""))
        self.assertIn("macos-crash", out.getvalue())
        self.assertIn("example-plugin", out.getvalue())

        out_json, err_json = io.StringIO(), io.StringIO()
        args_json = argparse.Namespace(plugin_dir=_EXAMPLE_PLUGIN_DIR, format="json")
        rc_json = cs_plugins.run_plugins_cli(
            args_json, out=out_json, err=err_json, entry_points_fn=lambda *, group: ()
        )
        self.assertEqual((rc_json, err_json.getvalue()), (0, ""))
        parsed = json.loads(out_json.getvalue())
        self.assertIn("macos-crash", parsed["plugins"])
        self.assertIn("example-crash", parsed["parsers"])

        out_bad, err_bad = io.StringIO(), io.StringIO()
        args_bad = argparse.Namespace(
            plugin_dir=Path("/nonexistent/cw/dir"), format="text"
        )
        rc_bad = cs_plugins.run_plugins_cli(
            args_bad, out=out_bad, err=err_bad, entry_points_fn=lambda *, group: ()
        )
        self.assertEqual(rc_bad, 2)
        self.assertIn("crashsieve:", err_bad.getvalue())


if __name__ == "__main__":  # pragma: no cover - direct test invocation
    unittest.main()

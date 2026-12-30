"""Security regression tests for crashwarden plugin loading, validation, and sweep."""

from __future__ import annotations

import argparse
import io
import os
import stat
import sys
import tempfile
import unittest
from dataclasses import dataclass
from pathlib import Path
from typing import cast
from unittest import mock

import cs_libs

cs_libs.install(Path(cs_libs.__file__).resolve())

import atomic_write  # noqa: E402 - import follows cs_libs.install
import cs_cli_plugins  # noqa: E402 - import follows cs_libs.install
import cs_collect  # noqa: E402 - import follows cs_libs.install
import cs_group  # noqa: E402 - import follows cs_libs.install
import cs_plugins  # noqa: E402 - import follows cs_libs.install
import cs_row  # noqa: E402 - import follows cs_libs.install
import cs_sweep  # noqa: E402 - import follows cs_libs.install
from _cs_cli_harness import CliCase  # noqa: E402 - import follows cs_libs.install
from _cs_fixtures import report_bytes, write_report  # noqa: E402 - as above


@dataclass(frozen=True)
class _Plugin:
    name: str
    platform: object = "any"
    version: object = "1.0.0"
    description: object = "desc"
    parsers: tuple[object, ...] = ()
    classifiers: tuple[object, ...] = ()
    collectors: tuple[object, ...] = ()


@dataclass(frozen=True)
class _Parser:
    name: str
    platform: object = "any"
    extensions: object = (".custom",)
    description: object = "desc"
    sniff_error: Exception | None = None
    parse_error: Exception | None = None
    calls: list[Path] | None = None

    def sniff(self, head: bytes) -> bool:
        if self.sniff_error is not None:
            raise self.sniff_error
        return head.startswith(b"CUSTOM:")

    def parse(self, path: Path) -> cs_row.Row | cs_row.Unreadable:
        if self.calls is not None:
            self.calls.append(path)
        if self.parse_error is not None:
            raise self.parse_error
        return cs_row.Unreadable(str(path), "stub")


@dataclass(frozen=True)
class _Classifier:
    name: str
    platform: object = "any"
    description: object = "desc"

    def classify(self, name: str, prefix: bytes) -> tuple[str, str] | None:
        return None


@dataclass(frozen=True)
class _Collector:
    name: str
    platform: object = "any"
    description: object = "desc"

    def discover_dirs(self, home: Path) -> tuple[Path, ...]:
        return ()


class _EntryPoint:
    def __init__(self, name: str, target: object) -> None:
        self.name = name
        self._target = target

    def load(self) -> object:
        return self._target


class PluginLoaderSecurityTest(unittest.TestCase):
    """Findings 1, 2, 3, and 7 (entry-point sorting) in cs_plugins."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_executes_verified_bytes_without_reopening_path_or_pycache(self) -> None:
        plug_path = self.root / "verified.py"
        # On-disk file would raise if re-opened by an import loader.
        atomic_write.replace_text(plug_path, "raise RuntimeError('reopened!')\n")
        verified_source = (
            b"class P:\n"
            b"    name = 'from-verified-bytes'\n"
            b"    platform = 'any'\n"
            b"    version = '1.0.0'\n"
            b"    description = 'loaded from verified bytes'\n"
            b"PLUGIN = P()\n"
        )
        fake_read = atomic_write.NofollowRead(verified_source, plug_path.lstat())
        with mock.patch.object(
            atomic_write, "read_bytes_nofollow", return_value=fake_read
        ):
            loaded = cs_plugins.load_plugin_dir(self.root)
        self.assertEqual([p.name for p in loaded], ["from-verified-bytes"])

    def test_load_plugin_dir_allows_ancestor_symlink_and_refuses_reparse_or_open_err(
        self,
    ) -> None:
        real_parent = self.root / "real_parent"
        plug_dir = real_parent / "plugs"
        plug_dir.mkdir(parents=True)
        atomic_write.replace_text(
            plug_dir / "ok.py",
            "class P:\n"
            "    name = 'ancestor-ok'\n"
            "    platform = 'any'\n"
            "    version = '1.0.0'\n"
            "    description = 'ok'\n"
            "PLUGIN = P()\n",
        )
        parent_link = self.root / "parent_link"
        os.symlink(real_parent, parent_link)
        loaded = cs_plugins.load_plugin_dir(parent_link / "plugs")
        self.assertEqual([p.name for p in loaded], ["ancestor-ok"])

        # Fallback path when O_NOFOLLOW/O_DIRECTORY are unavailable (e.g. Windows).
        with mock.patch.object(cs_plugins, "_DIR_NOFOLLOW_FLAGS", 0):
            loaded_fb = cs_plugins.load_plugin_dir(plug_dir)
        self.assertEqual([p.name for p in loaded_fb], ["ancestor-ok"])

        # Simulated Windows reparse-point directory refused via is_link_like.
        fake_stat = mock.MagicMock()
        fake_stat.st_mode = stat.S_IFDIR | 0o755
        fake_stat.st_file_attributes = atomic_write.REPARSE_POINT
        with mock.patch.object(Path, "lstat", return_value=fake_stat):
            with self.assertRaisesRegex(cs_plugins.PluginError, "symlink"):
                cs_plugins.load_plugin_dir(plug_dir)

        # POSIX os.open failure (e.g. ELOOP race or permission error) -> PluginError. The
        # platform and flags are pinned, so the POSIX branch runs on a Windows host too.
        with (
            mock.patch.object(sys, "platform", "darwin"),
            mock.patch.object(cs_plugins, "_DIR_NOFOLLOW_FLAGS", 1),
            mock.patch.object(os, "open", side_effect=OSError("ELOOP")),
        ):
            with self.assertRaisesRegex(cs_plugins.PluginError, "cannot open"):
                cs_plugins.load_plugin_dir(plug_dir)

    def test_a_posix_plugin_folder_is_listed_through_its_descriptor(self) -> None:
        # Windows can neither open a folder nor list a descriptor, so the calls are faked.
        with (
            mock.patch.object(sys, "platform", "darwin"),
            mock.patch.object(cs_plugins, "_DIR_NOFOLLOW_FLAGS", 1),
            mock.patch.object(os, "open", return_value=99),
            mock.patch.object(os, "listdir", return_value=["b.txt", "a.txt"]) as listed,
            mock.patch.object(os, "close") as closed,
        ):
            names = cs_plugins._open_plugin_dir_names(self.root)
        self.assertEqual(names, ["a.txt", "b.txt"])
        listed.assert_called_once_with(99)
        closed.assert_called_once_with(99)

    def test_sys_modules_cleaned_on_all_failures_and_module_name_sanitized(
        self,
    ) -> None:
        for case_name, source, exc_type in (
            (
                "exec_err.py",
                "raise RuntimeError('exec boom')\n",
                cs_plugins.PluginError,
            ),
            ("base_exc.py", "raise SystemExit(9)\n", SystemExit),
            (
                "reg_err.py",
                "def register():\n    raise ValueError('bad')\n",
                cs_plugins.PluginError,
            ),
            (
                "bad_ret.py",
                "def register():\n    return object()\n",
                cs_plugins.PluginError,
            ),
            ("no_entry.py", "X = 1\n", cs_plugins.PluginError),
        ):
            sub = self.root / case_name.replace(".", "_")
            sub.mkdir()
            atomic_write.replace_text(sub / case_name, source)
            before = {k for k in sys.modules if k.startswith("_cw_plugin_")}
            with self.subTest(case=case_name):
                with self.assertRaises(exc_type):
                    cs_plugins.load_plugin_dir(sub)
                after = {k for k in sys.modules if k.startswith("_cw_plugin_")}
                self.assertEqual(after, before)

        san_dir = self.root / "sanitized"
        san_dir.mkdir()
        atomic_write.replace_text(
            san_dir / "my-plug.v1+beta.py",
            "class P:\n"
            "    name = 'san-plug'\n"
            "    platform = 'any'\n"
            "    version = '1.0.0'\n"
            "    description = __name__\n"
            "PLUGIN = P()\n",
        )
        loaded = cs_plugins.load_plugin_dir(san_dir)
        mod_name = loaded[0].description
        self.assertTrue(mod_name.isidentifier())
        self.assertTrue(mod_name.endswith("_my_plug_v1_beta"))

    def test_load_entry_points_is_sorted_by_name(self) -> None:
        eps = [
            _EntryPoint("zeta", _Plugin("p-zeta")),
            _EntryPoint("alpha", _Plugin("p-alpha")),
            _EntryPoint("mid", _Plugin("p-mid")),
        ]
        loaded = cs_plugins.load_entry_points(entry_points_fn=lambda *, group: eps)
        self.assertEqual([p.name for p in loaded], ["p-alpha", "p-mid", "p-zeta"])


class PluginValidationAndEscapingTest(unittest.TestCase):
    """Findings 4 and 6: extension/metadata validation and terminal escaping."""

    def test_rejects_invalid_and_reserved_extensions_atomically(self) -> None:
        reg = cs_plugins.PluginRegistry()
        bad_extensions: list[object] = [
            (),
            ".custom",
            b".custom",
            bytearray(b".custom"),
            123,
            (123,),
            ("",),
            (".",),
            ("custom",),
            ("./bad",),
            (".\\bad",),
            (".bad ext",),
            (".bad\x1b",),
            (".ips",),
            (".IPS",),
            (".hang",),
            (".dmp",),
            (".sanitizer",),
            (".json",),
            (".JSON",),
        ]
        for idx, ext_val in enumerate(bad_extensions):
            plug = _Plugin(
                f"bad-ext-{idx}", parsers=(_Parser(f"p-{idx}", extensions=ext_val),)
            )
            with self.subTest(extensions=ext_val):
                with self.assertRaises(cs_plugins.PluginError):
                    reg.register(plug)
                self.assertNotIn(plug.name, reg.plugins)
                self.assertEqual(reg.parsers, {})

        # Built-in flag allows built-in suffixes, but still rejects .json.
        reg.register(
            _Plugin("builtin-ok", parsers=(_Parser("ok-ips", extensions=(".ips",)),)),
            allow_builtin_extensions=True,
        )
        self.assertIn("ok-ips", reg.parsers)
        with self.assertRaises(cs_plugins.PluginError):
            reg.register(
                _Plugin(
                    "builtin-json",
                    parsers=(_Parser("bad-json", extensions=(".json",)),),
                ),
                allow_builtin_extensions=True,
            )

    def test_rejects_non_string_metadata_atomically(self) -> None:
        reg = cs_plugins.PluginRegistry()
        bad_plugins = [
            _Plugin("p1", platform=123),
            _Plugin("p2", version=None),
            _Plugin("p3", description=["bad"]),
            _Plugin("p4", parsers=(_Parser("par", platform=1),)),
            _Plugin("p5", parsers=(_Parser("par", description=2),)),
            _Plugin("p6", classifiers=(_Classifier("cls", platform=3),)),
            _Plugin("p7", collectors=(_Collector("col", description=4),)),
        ]
        for plug in bad_plugins:
            with self.subTest(plugin=plug.name):
                with self.assertRaises(cs_plugins.PluginError):
                    reg.register(plug)
                self.assertNotIn(plug.name, reg.plugins)

    def test_escapes_control_sequences_and_surrogates_in_text_and_errors(self) -> None:
        reg = cs_plugins.PluginRegistry()
        reg.register(
            _Plugin(
                "evil\x1b[31m\nplug",
                platform="any\u202e",
                version="1.0\ud800",
                description="line1\n\x1b[2Jdesc",
                parsers=(_Parser("par\x07", description="p\x1bdesc"),),
                classifiers=(_Classifier("cls\x1b", description="c\ndesc"),),
                collectors=(_Collector("col\r", description="d\x1bdesc"),),
            )
        )
        rendered = cs_plugins.format_plugins_text(reg)
        self.assertNotIn("\x1b", rendered)
        self.assertNotIn("\u202e", rendered)
        self.assertNotIn("\ud800", rendered)
        self.assertIn("\\x1b[31m", rendered)
        self.assertIn("\\u202e", rendered)
        self.assertIn("\\ud800", rendered)

        out, err = io.StringIO(), io.StringIO()
        args = argparse.Namespace(plugin_dir=None, format="text")
        bad_ep = _EntryPoint(
            "bad\x1b[31m\ud800ep",
            mock.MagicMock(side_effect=RuntimeError("boom\x1b[2J\ud800")),
        )
        rc = cs_plugins.run_plugins_cli(
            args, out=out, err=err, entry_points_fn=lambda *, group: [bad_ep]
        )
        self.assertEqual(rc, 2)
        self.assertNotIn("\x1b", err.getvalue())
        self.assertNotIn("\ud800", err.getvalue())
        self.assertIn("\\x1b[31m", err.getvalue())
        self.assertIn("\\ud800", err.getvalue())


class CaptureAndSweepSecurityTest(CliCase):
    """Findings 5 and 7: capture skips plugins; sweep guards symlinks and exceptions."""

    def test_capture_mode_never_loads_plugins(self) -> None:
        report = write_report(self.reports, "app.ips", report_bytes("capapp"))
        row = cs_row.read_row(report)
        assert isinstance(row, cs_row.Row)
        sig = cs_group.signature_id(row)
        dest = self.root / "evidence"
        with mock.patch.object(
            cs_cli_plugins,
            "custom_parsers",
            side_effect=AssertionError("capture must not load plugins"),
        ):
            code = self.main(
                "--mode",
                "capture",
                "--path",
                str(self.reports),
                "--signature",
                sig,
                "--to",
                str(dest),
                "--plugin-dir",
                str(self.root / "nonexistent-plugin-dir"),
            )
        self.assertEqual(code, 0)
        self.assertTrue((dest / "app.ips").is_file())

    def test_sweep_guards_symlinks_non_regular_missing_and_parser_exceptions(
        self,
    ) -> None:
        calls: list[Path] = []
        target = self.root / "secret.txt"
        atomic_write.replace_text(target, "CUSTOM:secret\n")
        link_file = self.root / "link.custom"
        os.symlink(target, link_file)
        dir_as_report = self.root / "dir.custom"
        dir_as_report.mkdir()
        missing = self.root / "missing.custom"

        safe_parser = _Parser("safe", calls=calls)
        res_guard = cs_sweep.sweep(
            (link_file, missing),
            since=None,
            parsers=(cast(cs_plugins.ReportParserPlugin, safe_parser),),
        )
        self.assertEqual(len(res_guard.rows), 0)
        self.assertEqual(len(res_guard.unreadable), 2)
        self.assertEqual(calls, [])

        # Direct call on a non-regular path (directory) via read_report also refused.
        non_reg = cs_collect.read_report(
            dir_as_report,
            (cast(cs_plugins.ReportParserPlugin, safe_parser),),
        )
        self.assertIsInstance(non_reg, cs_row.Unreadable)
        self.assertEqual(calls, [])

        # Buggy parse() and sniff() convert to Unreadable without aborting sweep.
        good_ips = write_report(self.root, "ok.ips", report_bytes("survivor"))
        bad_custom = self.root / "boom.custom"
        atomic_write.replace_text(bad_custom, "CUSTOM:boom\n")
        bad_sniff = self.root / "sniff.log"
        atomic_write.replace_text(bad_sniff, "CUSTOM:sniff\n")

        parse_boom = _Parser("parse-boom", parse_error=RuntimeError("parse crash"))
        res_parse = cs_sweep.sweep(
            (bad_custom, good_ips),
            since=None,
            parsers=(cast(cs_plugins.ReportParserPlugin, parse_boom),),
        )
        self.assertEqual([r.process for r in res_parse.rows], ["survivor"])
        self.assertEqual(len(res_parse.unreadable), 1)
        self.assertIn("parse crash", res_parse.unreadable[0].reason)

        sniff_boom = _Parser("sniff-boom", sniff_error=RuntimeError("sniff crash"))
        res_sniff = cs_sweep.sweep(
            (bad_sniff, good_ips),
            since=None,
            parsers=(cast(cs_plugins.ReportParserPlugin, sniff_boom),),
        )
        self.assertEqual([r.process for r in res_sniff.rows], ["survivor"])
        self.assertEqual(len(res_sniff.unreadable), 1)
        self.assertIn("sniff crash", res_sniff.unreadable[0].reason)


if __name__ == "__main__":  # pragma: no cover - direct test invocation
    unittest.main()

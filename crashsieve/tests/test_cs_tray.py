"""Tests for cs_tray: format-1 tray.json rendering, target checks, and atomic writes.

All tests operate on invented PageModel/Health values and temporary directories; no test
reads real crash reports or writes outside its temporary directory.
"""

from __future__ import annotations

import json
import stat
import sys
import tempfile
import unittest
from unittest import mock
from datetime import datetime, timezone
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_tray  # noqa: E402 - needs the library path installed above
from cs_page_health import Health  # noqa: E402 - as above
from cs_page_model import (  # noqa: E402 - as above
    UNREADABLE,
    WAITING,
    BurstView,
    Group,
    PageModel,
    SignatureView,
)
from cs_page_write import PageTargetError  # noqa: E402 - as above
from cs_row import Unreadable  # noqa: E402 - as above

NOW = datetime(2026, 3, 6, 7, 8, 9, tzinfo=timezone.utc)


def _sig(name: str, process: str = "App") -> SignatureView:
    """Build a minimal SignatureView for waiting-count tests."""
    return SignatureView(
        signature=name,
        process=process,
        path="/usr/bin/App",
        exception="EXC_BAD_ACCESS",
        signal="SIGSEGV",
        count=1,
        first_seen="",
        last_seen="",
        entry=None,
        reports=(),
        earlier=0,
    )


def _burst(burst_id: str, process: str = "App") -> BurstView:
    """Build a minimal BurstView for waiting-count tests."""
    return BurstView(
        burst_id=burst_id,
        process=process,
        build="1.0",
        start="",
        end="",
        signatures=("sig-1",),
    )


def _model(
    *,
    signatures: int = 0,
    sig_processes: tuple[str, ...] | None = None,
    hidden_signatures: int = 0,
    bursts: int = 0,
    burst_processes: tuple[str, ...] | None = None,
    hidden_bursts: int = 0,
    unreadable: int = 0,
    unreadable_hidden: int = 0,
) -> PageModel:
    """Build a minimal PageModel with the requested waiting and unreadable counts."""
    sig_names = (
        sig_processes
        if sig_processes is not None
        else tuple("App" for _ in range(signatures))
    )
    burst_names = (
        burst_processes
        if burst_processes is not None
        else tuple("App" for _ in range(bursts))
    )
    waiting = Group(
        WAITING,
        "Needs triage",
        signatures=tuple(_sig(f"sig-{i}", proc) for i, proc in enumerate(sig_names)),
        bursts=tuple(_burst(f"burst-{i}", proc) for i, proc in enumerate(burst_names)),
        rows_hidden=hidden_signatures + hidden_bursts,
        hidden_signatures=tuple(
            (f"hsig-{i}", 1, None) for i in range(hidden_signatures)
        ),
        hidden_bursts=tuple(f"hburst-{i}" for i in range(hidden_bursts)),
    )
    unreadable_group = Group(
        UNREADABLE,
        "Unreadable",
        unreadable=tuple(
            Unreadable(f"bad-{i}.ips", "corrupt") for i in range(unreadable)
        ),
        unreadable_hidden=unreadable_hidden,
    )
    other = Group("ignored", "Ignored")
    return PageModel("2026-03-06 07:08 +0000", (), (waiting, other, unreadable_group))


class TrayPathTest(unittest.TestCase):
    """`tray_path` places `tray.json` beside the page."""

    def test_tray_path_sits_beside_page(self) -> None:
        page = Path("/tmp/state/sweep.html")
        self.assertEqual(cs_tray.TRAY_NAME, "tray.json")
        self.assertEqual(cs_tray.tray_path(page), Path("/tmp/state/tray.json"))


class TrayDocumentTest(unittest.TestCase):
    """`tray_document` maps health, waiting crashes, and unreadable files."""

    def test_healthy_empty_model_has_empty_attention(self) -> None:
        health = (
            Health("crashkeep", 0, "crashkeep: healthy"),
            Health("crashsieve alerts", 0, "healthy: last run 1m ago"),
        )
        text = cs_tray.tray_document(_model(), health, built=NOW)
        self.assertTrue(text.startswith(cs_tray.TRAY_OPENING))
        self.assertTrue(text.endswith("\n"))
        doc = json.loads(text)
        self.assertEqual(doc["format"], 1)
        self.assertEqual(doc["built"], NOW.isoformat())
        self.assertEqual(doc["attention"], [])

    def test_health_severities_map_every_status(self) -> None:
        health = (
            Health("crashkeep", 0, "off (switched off)", off=True),
            Health("healthy-agent", 0, "ok"),
            Health("crashsieve alerts", 1, "last run was 3 days ago"),
            Health("devicepull", 2, "agent not installed"),
            Health("slow-agent", 75, "status did not answer in time"),
        )
        doc = json.loads(cs_tray.tray_document(_model(), health, built=NOW))
        self.assertEqual(
            doc["attention"],
            [
                {"severity": "info", "text": "crashkeep: off (switched off)"},
                {
                    "severity": "attention",
                    "text": "crashsieve alerts: last run was 3 days ago",
                },
                {"severity": "failed", "text": "devicepull: agent not installed"},
                {
                    "severity": "unknown",
                    "text": "slow-agent: status did not answer in time",
                },
            ],
        )

    def test_waiting_signatures_and_bursts_emit_finding_row(self) -> None:
        cases = [
            (_model(signatures=1), "1 waiting signature (App)", 1),
            (
                _model(signatures=1, hidden_signatures=2),
                "3 waiting signatures (App)",
                3,
            ),
            (
                _model(signatures=1, bursts=1),
                "1 waiting signature, 1 burst (App)",
                2,
            ),
            (
                _model(signatures=2, bursts=1, hidden_bursts=1),
                "2 waiting signatures, 2 bursts (App)",
                4,
            ),
            (_model(bursts=1), "1 waiting burst (App)", 1),
            (_model(bursts=1, hidden_bursts=2), "3 waiting bursts (App)", 3),
        ]
        for model, expected, expected_count in cases:
            with self.subTest(expected=expected):
                doc = json.loads(cs_tray.tray_document(model, (), built=NOW))
                self.assertEqual(
                    doc["attention"],
                    [
                        {
                            "severity": "finding",
                            "text": expected,
                            "count": expected_count,
                        }
                    ],
                )

    def test_waiting_finding_includes_top_process_names_and_falls_back(self) -> None:
        cases = [
            (
                _model(sig_processes=("AppA",)),
                "1 waiting signature (AppA)",
                1,
            ),
            (
                _model(sig_processes=("AppA", "AppB", "AppA", "AppC")),
                "4 waiting signatures (AppA, AppB, AppC)",
                4,
            ),
            (
                _model(sig_processes=("AppA", "AppB", "AppC", "AppD", "AppE")),
                "5 waiting signatures (AppA, AppB, AppC, +2 more)",
                5,
            ),
            (
                _model(sig_processes=("AppA",), burst_processes=("AppB",)),
                "1 waiting signature, 1 burst (AppA, AppB)",
                2,
            ),
            (
                _model(sig_processes=("", "   ")),
                "2 waiting signatures",
                2,
            ),
            (
                _model(hidden_signatures=2),
                "2 waiting signatures",
                2,
            ),
        ]
        for model, expected_text, expected_count in cases:
            with self.subTest(expected_text=expected_text):
                doc = json.loads(cs_tray.tray_document(model, (), built=NOW))
                self.assertEqual(
                    doc["attention"],
                    [
                        {
                            "severity": "finding",
                            "text": expected_text,
                            "count": expected_count,
                        }
                    ],
                )

    def test_waiting_names_are_sanitized_and_document_capped_to_max_bytes(self) -> None:
        long_name = "A\x1b" + "x" * 400
        model = _model(sig_processes=(long_name, "AppB", "AppC"))
        rendered = cs_tray.tray_document(model, (), built=NOW)
        self.assertNotIn("\\u001b", rendered)
        self.assertIn("\\x1b", rendered)
        # Dropping trailing names fits a tighter cap, and an even tighter cap drops rows.
        tight = len(rendered.encode("ascii")) - 10
        with mock.patch.object(cs_tray, "TRAY_MAX_BYTES", tight):
            smaller = cs_tray.tray_document(model, (), built=NOW)
        self.assertLessEqual(len(smaller.encode("ascii")), tight)
        with mock.patch.object(cs_tray, "TRAY_MAX_BYTES", 80):
            tiny = cs_tray.tray_document(model, (), built=NOW)
        self.assertEqual(json.loads(tiny)["attention"], [])

    def test_unreadable_files_emit_attention_row(self) -> None:
        doc_one = json.loads(cs_tray.tray_document(_model(unreadable=1), (), built=NOW))
        self.assertEqual(
            doc_one["attention"],
            [{"severity": "attention", "text": "1 unreadable file", "count": 1}],
        )
        doc_many = json.loads(
            cs_tray.tray_document(
                _model(unreadable=2, unreadable_hidden=3), (), built=NOW
            )
        )
        self.assertEqual(
            doc_many["attention"],
            [{"severity": "attention", "text": "5 unreadable files", "count": 5}],
        )


class TrayWriteTest(unittest.TestCase):
    """`check_tray_target` and `write_tray` guard targets and write atomically."""

    def test_check_allows_missing_and_valid_existing(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            target = Path(raw) / "tray.json"
            cs_tray.check_tray_target(target)
            text = cs_tray.tray_document(_model(), (), built=NOW)
            cs_tray.write_tray(target, text)
            cs_tray.check_tray_target(target)
            self.assertEqual(target.read_text(encoding="ascii"), text)
            if sys.platform != "win32":
                self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)

    def test_check_refuses_symlink_directory_foreign_and_oversized(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            real = root / "real.json"
            real.write_text(
                cs_tray.TRAY_OPENING + "}\n", encoding="ascii", newline="\n"
            )
            link = root / "link.json"
            link.symlink_to(real)
            with self.assertRaisesRegex(PageTargetError, "not a regular file"):
                cs_tray.check_tray_target(link)

            folder = root / "dir.json"
            folder.mkdir()
            with self.assertRaisesRegex(PageTargetError, "not a regular file"):
                cs_tray.check_tray_target(folder)

            foreign = root / "foreign.json"
            foreign.write_text('{"other": true}\n', encoding="utf-8", newline="\n")
            with self.assertRaisesRegex(PageTargetError, "tray file's opening"):
                cs_tray.check_tray_target(foreign)

            oversized = root / "huge.json"
            oversized.write_bytes(b"{" + b" " * (cs_tray.TRAY_MAX_BYTES + 10) + b"}")
            with self.assertRaisesRegex(PageTargetError, "refusing"):
                cs_tray.check_tray_target(oversized)

    def test_write_tray_recheck_refuses_foreign_and_allows_valid(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            text = cs_tray.tray_document(_model(), (), built=NOW)
            target = root / "tray.json"
            cs_tray.write_tray(target, text, recheck=True)
            self.assertEqual(target.read_text(encoding="ascii"), text)

            foreign = root / "foreign.json"
            foreign.write_text("not a tray file\n", encoding="utf-8", newline="\n")
            with self.assertRaisesRegex(PageTargetError, "tray file's opening"):
                cs_tray.write_tray(foreign, text, recheck=True)
            self.assertEqual(foreign.read_text(encoding="utf-8"), "not a tray file\n")


if __name__ == "__main__":  # pragma: no cover - direct test invocation
    unittest.main()

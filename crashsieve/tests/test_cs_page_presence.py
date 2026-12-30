"""Tests for pruned-report presence in the sweep page model, builder, and HTML renderer."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_page_build  # noqa: E402 - needs the library path installed above
import cs_page_cap  # noqa: E402 - as above
import cs_page_model  # noqa: E402 - as above
import cs_page_rows  # noqa: E402 - as above
import cs_page_style  # noqa: E402 - as above
import cs_presence  # noqa: E402 - as above
import cs_store  # noqa: E402 - as above
import cs_sweep  # noqa: E402 - as above
from _cs_alert_fixtures import sweep_folder  # noqa: E402 - as above
from _cs_fixtures import report_bytes, write_report  # noqa: E402 - as above
from cs_alert_record import READ_MISSING, AlertRecord, RecordRead  # noqa: E402 - as above
from cs_config import SieveConfig  # noqa: E402 - as above
from cs_host import Host  # noqa: E402 - as above
from cs_page_health import Health  # noqa: E402 - as above
from cs_row import Row  # noqa: E402 - as above

BUILT = datetime(2026, 12, 4, 22, 0, tzinfo=timezone.utc)
HEALTH = (
    Health(
        "crashkeep", 0, "healthy: last run 2026-12-04 (3 deleted, 1 retired of 5)", ""
    ),
)


def _row(file: Path, *, time: str = "2026-12-04 10:00:00.0000 +0000") -> Row:
    """An invented Row for a single crash signature."""
    return Row(
        file=str(file),
        time=time,
        process="SampleApp",
        path="/opt/sample/SampleApp",
        parent="",
        responsible="",
        exception="EXC_BAD_ACCESS",
        signal="SIGSEGV",
        subtype="",
        termination="",
        abort=(),
        thread="0",
        frames=("SampleApp+0x1",),
        build="1",
        os_version="macOS 15.0 (24A000)",
        symbols=("",),
    )


class PageModelPresenceTests(unittest.TestCase):
    """cs_page_model.build_model populates archive_presence and per-signature/report states."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.archive = self.root / "archive"
        self.archive.mkdir()
        self.other = self.root / "other"
        self.other.mkdir()

    def test_counts_cover_all_25_reports_past_reports_cap(self) -> None:
        """Signature counts include all 25 rows even when reports_cap slices to 20."""
        rows = tuple(
            _row(
                self.archive / f"2026-12/App-{i:02d}.ips",
                time=f"2026-12-04 10:{i:02d}:00.0000 +0000",
            )
            for i in range(25)
        )
        # 2 active (indices 23, 24), 3 retired (indices 20, 21, 22), 20 deleted (indices 0..19).
        presence = cs_presence.Presence(
            archive=self.archive,
            complete=True,
            active=frozenset({f"2026-12/App-{i:02d}.ips" for i in (23, 24)}),
            retired=frozenset({f"2026-12/App-{i:02d}.ips" for i in (20, 21, 22)}),
        )
        result = cs_sweep.Sweep(rows, (), ())
        model = cs_page_model.build_model(
            result,
            cs_store.Store(()),
            AlertRecord(),
            built=BUILT,
            archive=(str(self.archive),),
            reports_cap=20,
            presence=presence,
        )
        self.assertEqual(
            model.archive_presence,
            cs_presence.ArchivePresence(total=25, retired=3, deleted=20),
        )
        (waiting,) = [g for g in model.groups if g.key == cs_page_model.WAITING]
        (sig,) = waiting.signatures
        self.assertEqual(sig.count, 25)
        self.assertEqual(len(sig.reports), 20)
        self.assertEqual(sig.deleted_count, 20)
        self.assertEqual(sig.retired_count, 3)
        # Newest first: 24, 23 active (""), 22, 21, 20 retired, 19..5 deleted.
        self.assertEqual(
            [r.source_state for r in sig.reports[:6]],
            [
                "",
                "",
                "retired",
                "retired",
                "retired",
                "deleted",
            ],
        )

    def test_none_or_different_archive_omits_presence(self) -> None:
        rows = (_row(self.archive / "2026-12/App.ips"),)
        result = cs_sweep.Sweep(rows, (), ())
        other_presence = cs_presence.Presence(
            archive=self.other,
            complete=True,
            active=frozenset(),
            retired=frozenset(),
        )
        for presence in (None, other_presence):
            with self.subTest(presence=presence):
                model = cs_page_model.build_model(
                    result,
                    cs_store.Store(()),
                    AlertRecord(),
                    built=BUILT,
                    archive=(str(self.archive),),
                    presence=presence,
                )
                self.assertIsNone(model.archive_presence)
                (waiting,) = [g for g in model.groups if g.key == cs_page_model.WAITING]
                (sig,) = waiting.signatures
                self.assertEqual(sig.deleted_count, 0)
                self.assertEqual(sig.retired_count, 0)
                self.assertEqual(sig.reports[0].source_state, "")


class PageRenderPresenceTests(unittest.TestCase):
    """Header summary line, signature pills, per-report pills, and CSP hash."""

    def _signature(
        self,
        *,
        count: int,
        deleted_count: int = 0,
        retired_count: int = 0,
        reports: tuple[cs_page_model.ReportView, ...] = (),
    ) -> cs_page_model.SignatureView:
        return cs_page_model.SignatureView(
            signature="sig-1",
            process="SampleApp",
            path="/opt/sample/SampleApp",
            exception="EXC_BAD_ACCESS",
            signal="SIGSEGV",
            count=count,
            first_seen="2026-12-04 10:00 +0000",
            last_seen="2026-12-04 10:05 +0000",
            entry=None,
            reports=reports,
            earlier=count - len(reports),
            deleted_count=deleted_count,
            retired_count=retired_count,
        )

    def _model(
        self,
        archive_presence: cs_presence.ArchivePresence | None,
        sigs: tuple[cs_page_model.SignatureView, ...] = (),
    ) -> cs_page_model.PageModel:
        groups = tuple(
            cs_page_model.Group(key, title, signatures=sigs if key == "waiting" else ())
            for key, title in cs_page_model.GROUPS
        )
        return cs_page_model.PageModel(
            built="2026-12-04 22:00 +0000",
            archive=("/invented/archive",),
            groups=groups,
            archive_presence=archive_presence,
        )

    def test_header_complete_incomplete_and_absent(self) -> None:
        complete_html = cs_page_cap.render_page(
            self._model(cs_presence.ArchivePresence(total=5, retired=1, deleted=3)),
            HEALTH,
        )
        self.assertIn(
            '<p class="saved">Saved from Mac pruning: 3 deleted, 1 retired of 5 archived</p>',
            complete_html,
        )

        incomplete_html = cs_page_cap.render_page(
            self._model(cs_presence.ArchivePresence(total=5, retired=1, deleted=None)),
            HEALTH,
        )
        self.assertIn(
            '<p class="saved">Saved from Mac pruning: 1 retired of 5 archived</p>',
            incomplete_html,
        )

        absent_html = cs_page_cap.render_page(self._model(None), HEALTH)
        self.assertNotIn('class="saved"', absent_html)

    def test_signature_headline_pill_wording(self) -> None:
        cases = (
            (3, 3, 0, ('<span class="pill deleted">all deleted</span>',), ("retired",)),
            (
                1,
                1,
                0,
                ('<span class="pill deleted">1 deleted</span>',),
                ("all deleted",),
            ),
            (
                4,
                2,
                1,
                (
                    '<span class="pill deleted">2 deleted</span>',
                    '<span class="pill retired">1 retired</span>',
                ),
                ("all deleted", "all retired"),
            ),
            (2, 0, 2, ('<span class="pill retired">all retired</span>',), ("deleted",)),
            (
                1,
                0,
                1,
                ('<span class="pill retired">1 retired</span>',),
                ("all retired",),
            ),
        )
        for count, deleted, retired, present, absent in cases:
            with self.subTest(count=count, deleted=deleted, retired=retired):
                html = str(
                    cs_page_rows.signature_row(
                        self._signature(
                            count=count,
                            deleted_count=deleted,
                            retired_count=retired,
                        ),
                        waiting=True,
                    )
                )
                for snippet in present:
                    self.assertIn(snippet, html)
                for snippet in absent:
                    self.assertNotIn(snippet, html)

    def test_per_report_pills_in_all_reports_list(self) -> None:
        reports = (
            cs_page_model.ReportView(
                "t1", "a.ips", "", (), source="macOS", source_state=""
            ),
            cs_page_model.ReportView(
                "t2", "b.ips", "", (), source="macOS", source_state="retired"
            ),
            cs_page_model.ReportView(
                "t3", "c.ips", "", (), source="macOS", source_state="deleted"
            ),
        )
        html = str(
            cs_page_rows.signature_row(
                self._signature(
                    count=3, deleted_count=1, retired_count=1, reports=reports
                ),
                waiting=True,
            )
        )
        items = re.findall(r"<li>(.*?)</li>", html.split('<ol class="reports">', 1)[1])
        self.assertEqual(len(items), 3)
        self.assertNotIn("pill deleted", items[0])
        self.assertNotIn("pill retired", items[0])
        self.assertIn('<span class="pill retired">retired</span>', items[1])
        self.assertIn('<span class="pill deleted">deleted</span>', items[2])

    def test_csp_style_hash_matches_inline_style(self) -> None:
        html = cs_page_cap.render_page(
            self._model(cs_presence.ArchivePresence(total=2, retired=1, deleted=1)),
            HEALTH,
        )
        style_match = re.search(r"<style>(.*?)</style>", html, re.DOTALL)
        assert style_match is not None
        digest = hashlib.sha256(style_match.group(1).encode("utf-8")).digest()
        expected = f"'sha256-{base64.b64encode(digest).decode('ascii')}'"
        self.assertIn(f"style-src {expected};", html)
        self.assertIn(".saved", cs_page_style.STYLE)
        self.assertIn(".pill.deleted", cs_page_style.STYLE)
        self.assertIn(".pill.retired", cs_page_style.STYLE)


class PageBuildPresenceTests(unittest.TestCase):
    """cs_page_build.build_page loads presence.json from host state automatically."""

    def test_build_page_reads_presence_json_from_host(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        archive = root / "archive"
        (archive / "2026-12").mkdir(parents=True)
        write_report(archive / "2026-12", "Gone.ips", report_bytes())
        state = root / "state"
        presence_file = state / "crashkeep" / "presence.json"
        presence_file.parent.mkdir(parents=True)
        presence_file.write_bytes(
            json.dumps(
                {
                    "format": 1,
                    "finished": "2026-12-04T22:00:00+00:00",
                    "archive": str(archive),
                    "complete": True,
                    "active": [],
                    "retired": [],
                }
            ).encode("utf-8")
        )
        here = root / "crashsieve"
        here.mkdir()
        host = Host(
            env={"XDG_STATE_HOME": str(state)},
            home=root,
            now=lambda: BUILT,
            out=io.StringIO(),
            err=io.StringIO(),
            notify=lambda _t, _m: True,
            launchctl=mock.MagicMock(),
            python="/opt/py/bin/python3",
            script=here / "crashsieve.py",
            fstab=None,
            prefix="/opt/py",
            base_prefix="/opt/py",
            platform="darwin",
            scheduler=mock.Mock(side_effect=AssertionError("Task Scheduler")),
            awake_s=lambda: None,
        )
        result = sweep_folder(archive)
        with mock.patch.object(cs_page_build, "page_health", return_value=HEALTH):
            built = cs_page_build.build_page(
                result,
                cs_store.Store(()),
                RecordRead(AlertRecord(), READ_MISSING),
                host=host,
                here=here,
                archive=(str(archive),),
                config=SieveConfig(None, None, None),
                store_path=None,
            )
        self.assertIn(
            '<p class="saved">Saved from Mac pruning: 1 deleted, 0 retired of 1 archived</p>',
            built.page,
        )
        self.assertIn('<span class="pill deleted">1 deleted</span>', built.page)
        self.assertIn('<span class="pill deleted">deleted</span>', built.page)

        # Explicit presence injection bypasses disk lookup.
        injected = cs_presence.Presence(
            archive=archive,
            complete=True,
            active=frozenset(),
            retired=frozenset({"2026-12/Gone.ips"}),
        )
        with mock.patch.object(cs_page_build, "page_health", return_value=HEALTH):
            built_injected = cs_page_build.build_page(
                result,
                cs_store.Store(()),
                RecordRead(AlertRecord(), READ_MISSING),
                host=host,
                here=here,
                archive=(str(archive),),
                config=SieveConfig(None, None, None),
                store_path=None,
                presence=injected,
            )
        self.assertIn(
            '<p class="saved">Saved from Mac pruning: 0 deleted, 1 retired of 1 archived</p>',
            built_injected.page,
        )
        self.assertIn(
            '<span class="pill retired">1 retired</span>', built_injected.page
        )


if __name__ == "__main__":  # pragma: no cover - run by test_crashsieve.py's discovery
    unittest.main()

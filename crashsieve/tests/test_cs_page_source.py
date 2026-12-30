"""Tests for each report's source on the sweep page: its label, the model and the render.

Every row, report and sidecar here is invented; no real report is read.
"""

from __future__ import annotations

import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import _cs_page_fixtures as fx  # noqa: E402 - needs the library path installed above
import cs_page_cap  # noqa: E402 - as above
import cs_page_model  # noqa: E402 - as above
import cs_page_rows  # noqa: E402 - as above
import cs_sweep  # noqa: E402 - as above
from _cs_sanitizer_fixtures import REPORT, sidecar_json, write_pair  # noqa: E402 - as above
from cs_alert_record import AlertRecord  # noqa: E402 - as above
from cs_page_model import Group, SignatureView  # noqa: E402 - as above
from cs_page_text import FIELD_CAP  # noqa: E402 - as above
from cs_row import Row, SanitizerRow  # noqa: E402 - as above
from cs_store import Store  # noqa: E402 - as above

#: A middle dot, the separator between "Sanitizer" and the producer.
_DOT = "\u00b7"
_FUZZ = f"Sanitizer {_DOT} samplefuzz"
_BUILT = datetime(2021, 3, 6, 7, 8, tzinfo=timezone.utc)


def _row(file: str, minute: int, kind: type[Row] = Row, producer: str = "") -> Row:
    """An invented row of one fixed signature, in `file`, captured at `minute`."""
    return kind(
        file=file,
        time=f"2021-03-04 05:{minute:02d}:00.0000 +0000",
        process="samplecrash",
        path="/opt/sample/bin/samplecrash",
        parent="",
        responsible="",
        exception="EXC_BAD_ACCESS",
        signal="SIGSEGV",
        subtype="",
        termination="",
        abort=(),
        thread="",
        frames=("samplecrash:main",),
        build="",
        os_version="",
        symbols=("main",),
        producer=producer,
    )


def _waiting_view(*rows: Row) -> SignatureView:
    """The one Waiting signature the model builds from `rows`, with an empty store."""
    result = cs_sweep.Sweep(tuple(rows), (), ())
    model = cs_page_model.build_model(
        result, Store(()), AlertRecord(), built=_BUILT, archive=()
    )
    waiting = next(g for g in model.groups if g.key == "waiting")
    (view,) = waiting.signatures
    return view


def _waiting(view: SignatureView) -> str:
    """The Waiting panel of an invented page whose Waiting holds `view` alone."""
    group = Group("waiting", "Needs triage", signatures=(view,))
    page = cs_page_cap.render_page(fx.with_group(fx.model(), group), ())
    return fx.panel(page, "waiting")


class LabelTest(unittest.TestCase):
    """A row's source label follows the reader that read it."""

    def test_an_ips_report_is_a_crash_report(self) -> None:
        self.assertEqual(cs_sweep.source_label(_row("a.ips", 1)), "Crash report")

    def test_a_file_of_no_known_suffix_read_as_ips_is_a_crash_report(self) -> None:
        self.assertEqual(cs_sweep.source_label(_row("a.txt", 1)), "Crash report")

    def test_a_hang_file_is_a_hang_report_in_any_case(self) -> None:
        self.assertEqual(cs_sweep.source_label(_row("a.HANG", 1)), "Hang report")

    def test_a_dump_is_a_minidump(self) -> None:
        self.assertEqual(cs_sweep.source_label(_row("a.dmp", 1)), "Minidump")

    def test_a_sanitizer_row_is_sanitizer_whatever_its_name(self) -> None:
        row = _row("tool.4242", 1, SanitizerRow)
        self.assertEqual(cs_sweep.source_label(row), "Sanitizer")

    def test_a_sanitizer_row_with_a_producer_names_it(self) -> None:
        row = _row("a.sanitizer", 1, SanitizerRow, producer="samplefuzz")
        self.assertEqual(cs_sweep.source_label(row), _FUZZ)

    def test_a_producer_on_another_row_is_ignored(self) -> None:
        row = _row("a.ips", 1, producer="samplefuzz")
        self.assertEqual(cs_sweep.source_label(row), "Crash report")


class ModelTest(unittest.TestCase):
    """The model carries each report's source and the signature's distinct sources."""

    def test_each_report_carries_its_source(self) -> None:
        view = _waiting_view(_row("a.ips", 1), _row("b.hang", 2))
        self.assertEqual(
            [r.source for r in view.reports], ["Hang report", "Crash report"]
        )

    def test_the_sources_are_distinct_newest_first(self) -> None:
        view = _waiting_view(_row("a.ips", 1), _row("b.hang", 2), _row("c.ips", 3))
        self.assertEqual(view.sources, ("Crash report", "Hang report"))

    def test_one_kind_is_one_source(self) -> None:
        view = _waiting_view(_row("a.ips", 1), _row("b.ips", 2))
        self.assertEqual(view.sources, ("Crash report",))

    def test_reports_past_the_cap_still_count_toward_the_sources(self) -> None:
        rows = (_row("a.dmp", 1), _row("b.ips", 2))
        result = cs_sweep.Sweep(rows, (), ())
        model = cs_page_model.build_model(
            result, Store(()), AlertRecord(), built=_BUILT, archive=(), reports_cap=1
        )
        (view,) = next(g for g in model.groups if g.key == "waiting").signatures
        self.assertEqual(view.sources, ("Crash report", "Minidump"))

    def test_a_swept_sanitizer_report_names_its_producer(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        sidecar = sidecar_json(time="2021-03-04T05:06:07Z", producer="samplefuzz")
        write_pair(Path(tmp.name), "a.sanitizer", REPORT.encode(), sidecar)
        result = cs_sweep.sweep([Path(tmp.name)], since=None)
        model = cs_page_model.build_model(
            result, Store(()), AlertRecord(), built=_BUILT, archive=()
        )
        (view,) = next(g for g in model.groups if g.key == "waiting").signatures
        self.assertEqual(view.sources, (_FUZZ,))
        self.assertEqual(view.reports[0].source, _FUZZ)


class RenderTest(unittest.TestCase):
    """The summary line and each report line show the source as a quiet pill."""

    def test_the_summary_pill_follows_the_size_pill(self) -> None:
        view = replace(
            fx.signature(fx.NEW_SIG, None), sources=("Crash report", "Hang report")
        )
        self.assertIn(
            '<span class="size size-high">High</span> '
            '<span class="party party-third">3rd-party</span> '
            '<span class="pill source"><bdi>Crash report, Hang report</bdi></span> ',
            _waiting(view),
        )

    def test_each_report_line_shows_its_source(self) -> None:
        view = fx.signature(fx.NEW_SIG, None)
        first = replace(view.reports[0], source="Minidump")
        panel = _waiting(replace(view, reports=(first, view.reports[1])))
        self.assertIn(
            '</span> <span class="pill source"><bdi>Minidump</bdi></span> '
            '<span class="file">',
            panel,
        )
        self.assertEqual(panel.count('class="pill source"'), 1)

    def test_an_entrys_signature_list_shows_each_source(self) -> None:
        """A verdict group's signatures name their kinds too, after the size pill."""
        row = fx.entry_row("ours")
        sig = replace(row.signatures[0], sources=("Minidump",))
        markup = str(cs_page_rows.entry_row(replace(row, signatures=(sig,))))
        self.assertIn(
            '<li><span class="size size-high">High</span> '
            '<span class="party party-third">3rd-party</span> '
            '<span class="pill source"><bdi>Minidump</bdi></span> '
            '<span class="proc">',
            markup,
        )

    def test_no_source_shows_no_pill(self) -> None:
        self.assertNotIn("pill source", _waiting(fx.signature(fx.NEW_SIG, None)))

    def test_a_hostile_producer_is_escaped_and_clipped(self) -> None:
        hostile = "<script>x</script>" + "a" * (FIELD_CAP * 2)
        label = cs_sweep.source_label(
            _row("a.sanitizer", 1, SanitizerRow, producer=hostile)
        )
        view = fx.signature(fx.NEW_SIG, None)
        first = replace(view.reports[0], source=label)
        panel = _waiting(replace(view, sources=(label,), reports=(first,)))
        self.assertNotIn("<script>", panel)
        self.assertIn("&lt;script&gt;", panel)
        self.assertNotIn("a" * FIELD_CAP, panel)

    def test_a_producers_control_characters_are_spelled_out(self) -> None:
        """Any producer shows, but an escape or a bidirectional override never acts."""
        label = cs_sweep.source_label(
            _row("a.sanitizer", 1, SanitizerRow, producer="fuzz\x1b[31m\u202eer")
        )
        view = fx.signature(fx.NEW_SIG, None)
        first = replace(view.reports[0], source=label)
        panel = _waiting(replace(view, sources=(label,), reports=(first,)))
        self.assertNotIn("\x1b", panel)
        self.assertNotIn("\u202e", panel)
        self.assertIn(f"Sanitizer {_DOT} fuzz\\x1b[31m\\u202eer", panel)


if __name__ == "__main__":
    unittest.main()

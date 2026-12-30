"""Tests for cs_waiting: the list of waiting crashes, and where it may be written.

Every model is invented (``_cs_page_fixtures``), and every target is built in a temporary
folder; no test writes anywhere else.
"""

from __future__ import annotations

import json
import os
import stat
import sys
import tempfile
import threading
import unittest
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest import mock

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_waiting  # noqa: E402 - needs the library path installed above
from _cs_page_fixtures import (  # noqa: E402 - as above
    LEAD_MARK,
    LEAD_SIG,
    NEW_SIG,
    full_model,
    model,
    signature,
    with_group,
)
from cs_page_model import GROUPS, Group, PageModel, SignatureView  # noqa: E402 - as above
from cs_page_text import FIELD_CAP, TRUNCATED  # noqa: E402 - as above
from cs_page_write import PageTargetError  # noqa: E402 - as above

BUILT = datetime(2021, 3, 6, 7, 8, tzinfo=timezone.utc)
#: An invented last report's instant, an hour east of UTC.
LAST = datetime(2021, 3, 5, 4, 0, tzinfo=timezone(timedelta(hours=1)))
#: A process name of astral characters: each takes twelve bytes once escaped as ASCII.
WIDE_PROCESS = "\U0001f600" * FIELD_CAP
_FOREIGN = '{"an invented": "file someone else wrote"}\n'
#: How long a check may take before it counts as waiting on a FIFO.
_HANG_S = 5.0


def waiting_model(views: tuple[SignatureView, ...]) -> PageModel:
    """The empty model with `views` as Needs triage's signatures."""
    return with_group(model(), Group("waiting", "Needs triage", signatures=views))


def numbered(count: int, process: str = "SampleApp") -> tuple[SignatureView, ...]:
    """`count` invented waiting signatures, newest first, each named `process`."""
    return tuple(
        replace(
            signature(f"{index:012x}", None),
            process=process,
            last_instant=LAST - timedelta(minutes=index),
        )
        for index in range(count)
    )


def document(page: PageModel) -> dict[str, Any]:
    """`waiting_document(page)` at BUILT, parsed."""
    parsed: dict[str, Any] = json.loads(cs_waiting.waiting_document(page, built=BUILT))
    return parsed


class ConstantsTest(unittest.TestCase):
    """The file's name, caps and opening, and where it sits."""

    def test_the_constants(self) -> None:
        self.assertEqual(cs_waiting.WAITING_NAME, "waiting.json")
        self.assertEqual(cs_waiting.WAITING_ROWS, 20)
        self.assertEqual(cs_waiting.WAITING_MAX_BYTES, 64 * 1024)
        self.assertEqual(cs_waiting.WAITING_OPENING, '{\n  "format": 1,')

    def test_it_sits_beside_the_page(self) -> None:
        page = Path("out") / "page.html"
        self.assertEqual(cs_waiting.waiting_path(page), Path("out") / "waiting.json")


class DocumentTest(unittest.TestCase):
    """`waiting_document`: the counts and the newest waiting signatures."""

    def test_it_opens_with_the_fixed_opening_and_is_ascii(self) -> None:
        text = cs_waiting.waiting_document(full_model(), built=BUILT)
        self.assertTrue(text.startswith(cs_waiting.WAITING_OPENING))
        self.assertTrue(text.isascii())

    def test_built_is_the_instant_given(self) -> None:
        self.assertEqual(document(model())["built"], "2021-03-06T07:08:00+00:00")
        self.assertEqual(document(model())["format"], 1)

    def test_groups_count_every_group_but_simulated_in_order(self) -> None:
        full = full_model()
        groups = document(full)["groups"]
        # Simulated dumps are no crash, so the list's counts leave their group out.
        counted = [g for g in full.groups if g.key != "simulated"]
        self.assertEqual(list(groups), [key for key, _ in GROUPS if key != "simulated"])
        self.assertEqual(list(groups.values()), [g.count for g in counted])
        # Two signatures and a burst wait; the burst is counted, never listed.
        self.assertEqual(groups["waiting"], 3)

    def test_rows_are_the_waiting_signatures_not_bursts(self) -> None:
        rows = document(full_model())["waiting"]
        self.assertEqual([row["signature"] for row in rows], [NEW_SIG, LEAD_SIG])
        self.assertEqual(
            rows[1],
            {
                "signature": LEAD_SIG,
                "process": "samplecrash",
                "reports": 5,
                "grew_from": LEAD_MARK,
                "last": None,
                "size": "High",
                "severity": "High",
                "party": "third-party",
                "party_label": "3rd-party",
                "error": "EXC_BAD_ACCESS / SIGSEGV",
            },
        )
        self.assertIsNone(rows[0]["grew_from"])

    def test_last_is_the_instant_with_its_offset(self) -> None:
        (row,) = document(waiting_model(numbered(1)))["waiting"]
        self.assertEqual(row["last"], "2021-03-05T04:00:00+01:00")

    def test_an_empty_model_has_no_rows(self) -> None:
        self.assertEqual(document(model())["waiting"], [])

    def test_at_most_twenty_rows_newest_first(self) -> None:
        views = numbered(30)
        rows = document(waiting_model(views))["waiting"]
        self.assertEqual(
            [row["signature"] for row in rows], [v.signature for v in views[:20]]
        )


class NamedTest(unittest.TestCase):
    """Everything that waits is named, listed or not, so a client can tell what is new."""

    def test_every_signature_has_its_count_and_every_burst_its_id(self) -> None:
        made = document(full_model())
        views = {g.key: g for g in full_model().groups}["waiting"]
        self.assertEqual(
            made["signatures"], {v.signature: v.count for v in views.signatures}
        )
        self.assertEqual(made["bursts"], [b.burst_id for b in views.bursts])
        self.assertEqual(
            len(made["signatures"]) + len(made["bursts"]), made["groups"]["waiting"]
        )

    def test_each_signature_has_its_newest_reports_time_when_known(self) -> None:
        # A count that drops and rises tells a client nothing; a newer report does.
        views = (*numbered(2), replace(signature("aaaaaaaaaaaa", None), count=1))
        views = (*views[:2], replace(views[2], last_instant=None))
        made = document(waiting_model(views))
        self.assertEqual(
            made["newest"],
            {
                v.signature: str(v.last_instant.isoformat())
                for v in views[:2]
                if v.last_instant
            },
        )
        self.assertEqual(len(made["signatures"]), 3)

    def test_signatures_past_the_listed_rows_are_named(self) -> None:
        views = numbered(30)
        made = document(waiting_model(views))
        self.assertEqual(list(made["signatures"]), [v.signature for v in views])

    def test_what_the_page_itself_hides_is_named_after_what_it_lists(self) -> None:
        group = Group(
            "waiting",
            "Needs triage",
            signatures=numbered(1),
            rows_hidden=3,
            hidden_signatures=(("aaaaaaaaaaaa", 7, LAST), ("bbbbbbbbbbbb", 1, None)),
            hidden_bursts=("cccccccccccc",),
        )
        made = document(with_group(model(), group))
        self.assertEqual(
            list(made["signatures"].items())[1:],
            [("aaaaaaaaaaaa", 7), ("bbbbbbbbbbbb", 1)],
        )
        self.assertEqual(made["newest"]["aaaaaaaaaaaa"], LAST.isoformat())
        self.assertNotIn("bbbbbbbbbbbb", made["newest"])
        self.assertEqual(made["bursts"], ["cccccccccccc"])

    def test_the_times_take_only_the_room_the_names_leave(self) -> None:
        # What is named can be acknowledged, so a name is worth more than a time.
        made = document(waiting_model(numbered(1500)))
        self.assertEqual(len(made["signatures"]), 1500)
        self.assertGreater(len(made["newest"]), 100)
        self.assertLess(len(made["newest"]), 1500)
        self.assertEqual(
            list(made["newest"]), list(made["signatures"])[: len(made["newest"])]
        )

    def test_names_fill_what_the_rows_leave_and_never_pass_the_cap(self) -> None:
        for count in (2000, 6000):
            with self.subTest(count=count):
                page = waiting_model(numbered(count, WIDE_PROCESS))
                text = cs_waiting.waiting_document(page, built=BUILT)
                self.assertLessEqual(len(text), cs_waiting.WAITING_MAX_BYTES)
        plain = waiting_model(numbered(6000))
        text = cs_waiting.waiting_document(plain, built=BUILT)
        self.assertLessEqual(len(text), cs_waiting.WAITING_MAX_BYTES)
        self.assertGreater(len(text), cs_waiting.WAITING_MAX_BYTES - 100)
        self.assertGreater(len(json.loads(text)["signatures"]), 2000)

    def test_bursts_are_the_first_names_left_out(self) -> None:
        group = Group(
            "waiting",
            "Needs triage",
            signatures=numbered(6000),
            hidden_bursts=("cccccccccccc",),
        )
        self.assertEqual(document(with_group(model(), group))["bursts"], [])


class ProcessTest(unittest.TestCase):
    """The process passes the page's display step and its field cap."""

    def process(self, name: str) -> str:
        """The written process for one waiting signature named `name`."""
        (row,) = document(waiting_model(numbered(1, name)))["waiting"]
        written: str = row["process"]
        return written

    def test_a_bidi_override_is_spelled(self) -> None:
        self.assertEqual(self.process("Sample\u202eApp"), "Sample\\u202eApp")

    def test_a_long_name_is_clipped_to_the_field_cap(self) -> None:
        written = self.process("x" * 1000)
        self.assertEqual(len(written), FIELD_CAP)
        self.assertTrue(written.endswith(TRUNCATED))

    def test_a_name_at_the_cap_is_whole(self) -> None:
        self.assertEqual(self.process("x" * FIELD_CAP), "x" * FIELD_CAP)


class ByteCapTest(unittest.TestCase):
    """The whole document stays under its byte cap, dropping rows from the end."""

    def test_two_thousand_wide_signatures_fit(self) -> None:
        views = numbered(2000, WIDE_PROCESS)
        text = cs_waiting.waiting_document(waiting_model(views), built=BUILT)
        self.assertLessEqual(len(text.encode("ascii")), cs_waiting.WAITING_MAX_BYTES)
        self.assertLessEqual(len(json.loads(text)["waiting"]), cs_waiting.WAITING_ROWS)

    def test_rows_go_from_the_end_until_it_fits(self) -> None:
        views = numbered(2000, WIDE_PROCESS)
        cap = 10_000
        with mock.patch.object(cs_waiting, "WAITING_MAX_BYTES", cap):
            text = cs_waiting.waiting_document(waiting_model(views), built=BUILT)
        self.assertLessEqual(len(text.encode("ascii")), cap)
        rows = json.loads(text)["waiting"]
        self.assertGreater(len(rows), 0)
        self.assertLess(len(rows), cs_waiting.WAITING_ROWS)
        self.assertEqual(
            [row["signature"] for row in rows],
            [v.signature for v in views[: len(rows)]],
        )
        # One more row would not have fitted.
        with mock.patch.object(cs_waiting, "WAITING_MAX_BYTES", cap):
            fuller = waiting_model(views[: len(rows) + 1])
            self.assertEqual(
                len(
                    json.loads(cs_waiting.waiting_document(fuller, built=BUILT))[
                        "waiting"
                    ]
                ),
                len(rows),
            )

    def test_a_cap_too_small_for_any_row_keeps_the_counts(self) -> None:
        with mock.patch.object(cs_waiting, "WAITING_MAX_BYTES", 10):
            parsed = document(waiting_model(numbered(3)))
        self.assertEqual(parsed["waiting"], [])
        self.assertEqual(parsed["groups"]["waiting"], 3)


class TargetCase(unittest.TestCase):
    """A temporary folder and a `waiting.json` path in it."""

    def setUp(self) -> None:
        """Make the folder, resolved so a symlinked temp root reads as itself."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.target = self.root / cs_waiting.WAITING_NAME
        self.text = cs_waiting.waiting_document(full_model(), built=BUILT)

    def assert_refused(self, reason: str) -> None:
        """`check_waiting_target(self.target)` refuses, naming `reason`."""
        with self.assertRaises(PageTargetError) as caught:
            cs_waiting.check_waiting_target(self.target)
        self.assertIn(reason, str(caught.exception))


class CheckTargetTest(TargetCase):
    """`check_waiting_target`: nothing there, or an earlier `waiting.json`."""

    def test_a_missing_target_is_allowed(self) -> None:
        cs_waiting.check_waiting_target(self.target)

    def test_an_earlier_file_is_allowed(self) -> None:
        self.target.write_text(self.text, encoding="ascii", newline="\n")
        cs_waiting.check_waiting_target(self.target)

    def test_a_foreign_file_is_refused(self) -> None:
        self.target.write_text(_FOREIGN, encoding="utf-8", newline="\n")
        self.assert_refused("does not begin with")

    def test_a_short_file_is_refused(self) -> None:
        self.target.write_text("{", encoding="utf-8", newline="\n")
        self.assert_refused("does not begin with")

    def test_a_symlink_is_refused_even_to_an_earlier_file(self) -> None:
        real = self.root / "real.json"
        real.write_text(self.text, encoding="ascii", newline="\n")
        self.target.symlink_to(real)
        self.assert_refused("not a regular file")

    def test_a_folder_is_refused(self) -> None:
        self.target.mkdir()
        self.assert_refused("not a regular file")

    def test_a_fifo_swapped_in_after_the_type_check_is_refused_not_waited_on(
        self,
    ) -> None:
        # The type check is made to pass, as when a pipe replaces the file after it; a
        # blocking open would then wait for a writer that never comes. Skipped in the
        # body, not by decorator, so mypy narrows past the platform test.
        if sys.platform == "win32":
            self.skipTest("Windows has no named pipes in the file system")
        os.mkfifo(self.target, 0o600)
        outcome: list[BaseException | None] = []

        def check() -> None:
            try:
                cs_waiting.check_waiting_target(self.target)
                outcome.append(None)
            except BaseException as error:  # noqa: BLE001 - handed to the main thread
                outcome.append(error)

        with mock.patch.object(Path, "is_file", return_value=True):
            worker = threading.Thread(target=check, daemon=True)
            worker.start()
            worker.join(timeout=_HANG_S)
        if worker.is_alive():
            # Release the blocked open: a writer lets it return, so the suite ends.
            os.close(os.open(self.target, os.O_WRONLY | os.O_NONBLOCK))
            worker.join(timeout=_HANG_S)
            self.fail("check_waiting_target waited on a FIFO")
        self.assertIsInstance(outcome[0], PageTargetError)
        self.assertIn("not a regular file", str(outcome[0]))

    def test_an_earlier_file_over_the_cap_is_refused(self) -> None:
        oversized = self.text + " " * cs_waiting.WAITING_MAX_BYTES
        self.target.write_text(oversized, encoding="ascii", newline="\n")
        self.assert_refused(f"over {cs_waiting.WAITING_MAX_BYTES} bytes")


class WriteTest(TargetCase):
    """`write_waiting`: atomic and private, and rechecked on request."""

    def test_it_writes_the_text_privately(self) -> None:
        cs_waiting.write_waiting(self.target, self.text)
        self.assertEqual(self.target.read_text("ascii"), self.text)
        if sys.platform != "win32":
            self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o600)

    def test_an_open_file_is_made_private(self) -> None:
        self.target.write_text(self.text, encoding="ascii", newline="\n")
        self.target.chmod(0o644)
        cs_waiting.write_waiting(self.target, self.text, recheck=True)
        if sys.platform != "win32":
            self.assertEqual(stat.S_IMODE(self.target.stat().st_mode), 0o600)

    def test_a_recheck_refuses_a_foreign_file_and_leaves_it(self) -> None:
        self.target.write_text(_FOREIGN, encoding="utf-8", newline="\n")
        with self.assertRaises(PageTargetError):
            cs_waiting.write_waiting(self.target, self.text, recheck=True)
        self.assertEqual(self.target.read_text("utf-8"), _FOREIGN)
        self.assertEqual(sorted(os.listdir(self.root)), [cs_waiting.WAITING_NAME])

    def test_a_symlink_is_replaced_not_followed(self) -> None:
        real = self.root / "real.json"
        real.write_text(_FOREIGN, encoding="utf-8", newline="\n")
        self.target.symlink_to(real)
        cs_waiting.write_waiting(self.target, self.text)
        self.assertFalse(self.target.is_symlink())
        self.assertEqual(real.read_text("utf-8"), _FOREIGN)


if __name__ == "__main__":  # pragma: no cover - the suite is run by unittest discovery
    unittest.main()

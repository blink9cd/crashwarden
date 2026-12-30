"""Tests for a Windows run over a dump past its size limit: an excerpt kept, or a skip said.

The limit is lowered, so every dump here is a small invented one in a temporary folder.
"""

from __future__ import annotations

import io
import json
import os
import struct
import sys
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

import ck_copy
import ck_open_windows
import ck_state
import ck_stream
from _ck_cli_case import NOW
from _ck_dump_fixtures import FullDump, crashsieve_reader
from _ck_fixtures import write_file
from _ck_task_case import ALERT, TaskCase
from agent_scheduler import JobState
from ck_browsers_windows import is_browser_dump
from ck_excerpt import build_excerpt

SETTLED = (NOW - timedelta(hours=1)).timestamp()
MONTH = NOW.strftime("%Y-%m")
FULL = FullDump().build()
EXCERPT = build_excerpt(io.BytesIO(FULL))
#: Between the size of an excerpt and that of its dump.
LIMIT = len(FULL) - 1


class ExcerptRunTest(TaskCase):
    """`--mode run`, then status, over one folder of dumps past the limit."""

    def setUp(self) -> None:
        """A config of its defaults, and the lowered limit."""
        super().setUp()
        self.set_config()
        self.tasks.states[ALERT] = JobState.INSTALLED
        self.assertLess(len(EXCERPT), LIMIT)
        for owner, name in (
            (ck_copy, "MAX_REPORT_BYTES"),
            (ck_stream, "MAX_LAB_BYTES"),
        ):
            self.enterContext(mock.patch.object(owner, name, LIMIT))

    def big(self, name: str = "tool.exe.1.dmp", data: bytes = FULL) -> Path:
        """A settled dump in the account's own dump folder."""
        return write_file(self.dumps, name, data, mtime=SETTLED)

    def run_once(self) -> tuple[int, dict[str, object]]:
        """One run's exit code and record; what it printed is in `out` and `err`."""
        self.printed()
        self.err.seek(0)
        self.err.truncate()
        code = self.main("--mode", "run")
        return code, json.loads((self.state / ck_state.LAST_RUN_NAME).read_bytes())

    def counts(self) -> tuple[object, ...]:
        """One run's exit code, and its new, kept, skipped, waiting and failed counts."""
        code, record = self.run_once()
        names = ("copied", "present", "skipped", "failed")
        return code, *(record[n] for n in names), record.get("waiting", 0)

    def kept(self) -> dict[str, bytes]:
        """Each file in the archive, by name."""
        return {p.name: p.read_bytes() for p in self.archive.rglob("*") if p.is_file()}

    def no_open(self) -> mock._patch[mock.Mock]:
        """No dump may be opened inside this."""
        never = mock.Mock(side_effect=AssertionError)
        return mock.patch.object(ck_open_windows, "open_settled", never)

    def test_an_excerpt_is_kept_under_its_own_name_and_the_run_says_so(self) -> None:
        source = self.big()
        self.assertEqual((0, 1, 0, 0, 0, 0), self.counts())
        self.assertEqual({"tool.exe.1.excerpt.dmp": EXCERPT}, self.kept())
        copy = self.archive / MONTH / "tool.exe.1.excerpt.dmp"
        self.assertEqual(source.stat().st_mtime_ns, copy.stat().st_mtime_ns)
        self.assertEqual(FULL, source.read_bytes())
        said = self.err.getvalue()
        self.assertIn(f"crashkeep: {source}: ", said)
        self.assertIn("excerpt", said)
        self.assertEqual([ALERT], self.tasks.started)  # it is news, like any copy

    def test_crashsieve_signs_the_kept_file_as_it_would_the_dump(self) -> None:
        self.big()
        self.run_once()
        parse = crashsieve_reader().parse_minidump
        self.assertEqual(parse(FULL), parse(self.kept()["tool.exe.1.excerpt.dmp"]))

    def test_the_next_run_knows_it_without_opening_the_dump(self) -> None:
        self.big()
        self.run_once()
        with self.no_open():
            self.assertEqual((0, 0, 1, 0, 0, 0), self.counts())
        self.assertEqual("", self.err.getvalue())
        presence = json.loads((self.state / "presence.json").read_bytes())
        self.assertEqual([f"{MONTH}/tool.exe.1.excerpt.dmp"], presence["active"])
        self.assertTrue(presence["complete"])

    def test_a_later_dump_of_the_same_name_gets_an_excerpt_of_its_own(self) -> None:
        self.big()
        self.run_once()
        later = FullDump(code=0xC000_0374).build()
        source = self.big(data=later)
        os.utime(source, (SETTLED + 60, SETTLED + 60))
        self.assertEqual((0, 1, 0, 0, 0, 0), self.counts())
        kept = self.kept()
        self.assertEqual(EXCERPT, kept["tool.exe.1.excerpt.dmp"])
        self.assertEqual(
            build_excerpt(io.BytesIO(later)), kept["tool.exe.1.excerpt.1.dmp"]
        )
        with self.no_open():
            self.assertEqual((0, 0, 1, 0, 0, 0), self.counts())

    def test_a_whole_dump_named_like_an_excerpt_is_never_taken_for_one(self) -> None:
        # Of the same time, whichever is met first, in any case, numbered or not.
        for small, big, kept in (
            ("a.excerpt.dmp", "a.dmp", "a.excerpt.whole.dmp"),
            ("B.EXCERPT.1.DMP", "b.dmp", "B.EXCERPT.1.whole.dmp"),
            ("0.excerpt.dmp", "0.dmp", "0.excerpt.whole.dmp"),
            ("c.excerpt.dmp.dmp", "c.dmp", "c.excerpt.dmp.dmp"),
        ):
            with self.subTest(small=small):
                before = self.kept()
                whole = f"MDMP a whole small dump, {small}".encode()
                sources = [self.big(small, whole), self.big(big)]
                self.assertEqual((0, 2, 0), self.counts()[:3])
                self.assertEqual(
                    {**before, kept: whole, big[:-4] + ".excerpt.dmp": EXCERPT},
                    self.kept(),
                )
                with self.no_open():
                    self.assertEqual((0, 0, 2), self.counts()[:3])
                for source in sources:
                    source.unlink()

    def test_a_dump_that_gives_no_excerpt_is_skipped_said_and_counted(self) -> None:
        header = FullDump(omit=frozenset({6})).build()
        self.big("a.dmp", header + bytes(len(FULL)))
        self.big("b.dmp", b"MDMP not one" + bytes(len(FULL)))
        ordinary = self.big("c.dmp", b"MDMP small")
        # Every hour the same: nothing fails, and the dump after them is kept.
        for copied, present in ((1, 0), (0, 1)):
            self.assertEqual((0, copied, present, 2, 0, 0), self.counts())
            said = self.err.getvalue()
            self.assertIn("a.dmp: ", said)
            self.assertIn("no exception stream", said)
            self.assertIn("b.dmp: ", said)
            self.assertIn("MB", said)
            self.assertNotIn("Traceback", said)
        self.assertEqual({ordinary.name: b"MDMP small"}, self.kept())
        self.assertEqual([ALERT], self.tasks.started)
        self.assertEqual(2, self.run_once()[1]["no_excerpt"])
        self.assertTrue(
            json.loads((self.state / "presence.json").read_bytes())["complete"]
        )

    def test_no_excerpt_is_made_of_a_browser_s_dump(self) -> None:
        crashes = self.local / "Google/Chrome/User Data/Crashpad/reports"
        edge = self.local / "Microsoft/Edge/User Data/Crashpad/reports"
        never = mock.Mock(side_effect=AssertionError("a browser's dump was read"))
        sources = (
            write_file(crashes, "a.dmp", FULL, mtime=SETTLED),
            write_file(edge, "b.dmp", FULL, mtime=SETTLED),
            self.big("chrome.exe.1.dmp"),
            self.big("MSEDGE.EXE.1.dmp"),
        )
        with mock.patch.object(ck_stream, "build_excerpt", never):
            self.assertEqual((0, 0, 0, 4, 0, 0), self.counts())
        for source in sources:
            with self.subTest(source.name):
                said = f"{source}: not kept: the dump is "
                self.assertIn(said, self.err.getvalue())
        self.assertEqual(4, self.err.getvalue().count("a browser's"))
        self.assertEqual({}, self.kept())

    def test_a_dump_named_for_a_browser_with_a_plain_name_is_one(self) -> None:
        for name in (
            *("librewolf", "waterfox", "MicrosoftEdge", "msedgewebview2"),
            *("Arc", "zen", "floorp", "palemoon", "seamonkey", "thorium"),
        ):
            with self.subTest(name):
                dump = self.dumps / f"{name}.exe.42.dmp"
                self.assertTrue(is_browser_dump(dump, (self.local,)))
        for name in ("archiver", "zenith", "tool"):
            with self.subTest(name):
                dump = self.dumps / f"{name}.exe.42.dmp"
                self.assertFalse(is_browser_dump(dump, (self.local,)))

    def test_an_app_s_own_crash_folder_gives_an_excerpt(self) -> None:
        folder = self.local / "Tool/Crashpad/reports"
        write_file(folder, "a.dmp", FULL, mtime=SETTLED)
        self.assertEqual((0, 1, 0, 0, 0, 0), self.counts())
        self.assertEqual({"a.excerpt.dmp": EXCERPT}, self.kept())

    def test_status_names_the_count_and_stays_healthy(self) -> None:
        self.big("a.dmp", b"MDMP" + bytes(len(FULL)))
        self.assertEqual(0, self.main("--mode", "install"))
        self.run_once()
        self.printed()
        self.assertEqual(0, self.main("--mode", "status"), self.err.getvalue())
        self.assertIn("1 dump(s) over the size limit gave no excerpt", self.printed())

    def test_only_the_first_lines_are_printed_with_a_count_of_the_rest(self) -> None:
        for number in range(ck_state.MAX_FAILURES_KEPT + 3):
            self.big(f"{number:02}.dmp", b"MDMP" + bytes(len(FULL)))
        self.run_once()
        lines = self.err.getvalue().splitlines()
        self.assertEqual(ck_state.MAX_FAILURES_KEPT + 1, len(lines))
        self.assertIn("3 more", lines[-1])

    def test_a_simulated_dump_past_the_limit_is_skipped_without_a_word(self) -> None:
        # Its exception is past what is read of an ordinary dump to classify it.
        shifted = bytearray(FullDump(code=0x4350_7378).build())
        shifted += bytes(ck_stream.PREFIX_BYTES)
        entry = 32 + 12
        size, at = struct.unpack_from("<II", shifted, entry + 4)
        struct.pack_into("<I", shifted, entry + 8, len(shifted))
        shifted += shifted[at : at + size]
        self.big("a.dmp", bytes(shifted))
        self.assertEqual((0, 0, 0, 1, 0, 0), self.counts())
        self.assertEqual("", self.err.getvalue())
        self.assertNotIn("no_excerpt", self.run_once()[1])

    def test_a_fresh_or_open_one_waits_like_any_dump(self) -> None:
        source = self.big()
        os.utime(source, (NOW.timestamp(), NOW.timestamp()))
        self.assertEqual((0, 0, 0, 0, 0, 1), self.counts())
        os.utime(source, (SETTLED, SETTLED))
        busy = mock.Mock(side_effect=ck_open_windows.StillOpen(13, "in use"))
        with mock.patch.object(ck_open_windows, "open_settled", busy):
            self.assertEqual((0, 0, 0, 0, 0, 1), self.counts())
        if sys.platform == "win32":
            with source.open("r+b"):
                self.assertEqual((0, 0, 0, 0, 0, 1), self.counts())
        self.assertEqual({}, self.kept())

    def test_free_space_is_judged_by_the_excerpt_s_own_size(self) -> None:
        self.big()
        enough = ck_stream.KEEP_FREE_BYTES + len(EXCERPT)
        for space, counts in ((enough - 1, (1, 0, 0, 0, 1)), (enough, (0, 1, 0, 0, 0))):
            with mock.patch.object(ck_stream, "free_bytes", return_value=space):
                self.assertEqual(counts, self.counts()[:5])

    def test_an_excerpt_that_reads_back_different_is_removed_and_fails(self) -> None:
        self.big()
        with mock.patch.object(ck_copy, "file_digest", return_value="other"):
            self.assertEqual((1, 0, 0, 0, 1, 0), self.counts())
        self.assertEqual({}, self.kept())


if __name__ == "__main__":
    unittest.main()

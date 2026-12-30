"""Tests for cs_presence: reading crashkeep's presence.json and classifying reports."""

from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from hypothesis import given
from hypothesis import strategies as st

import _cs_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_presence  # noqa: E402 - needs the library path installed above
from cs_row import Row  # noqa: E402 - as above

HOME = Path("/nonexistent-home")
#: Absolute on the host running the test: a rooted path with no drive is not, on Windows.
ARCHIVE = Path("/invented/archive").absolute()


def _row(file: str) -> Row:
    """An invented Row whose only meaningful field for presence is `file`."""
    return Row(
        file=file,
        time="2026-12-04 10:00:00.0000 +0000",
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


def _valid_payload(**overrides: object) -> bytes:
    """A valid v1 presence.json payload with optional field overrides."""
    doc: dict[str, object] = {
        "format": 1,
        "finished": "2026-12-04T22:00:00-05:00",
        "archive": str(ARCHIVE),
        "complete": True,
        "active": ["2026-12/Active-2026-12-04.ips"],
        "retired": ["2026-11/Retired-2026-11-10.ips"],
    }
    doc.update(overrides)
    return json.dumps(doc).encode("utf-8")


class PresencePathTests(unittest.TestCase):
    """Locating crashkeep's presence.json from XDG_STATE_HOME or home."""

    def test_uses_absolute_xdg_state_home(self) -> None:
        state = Path("/var/state").absolute()
        self.assertEqual(
            cs_presence.presence_path({"XDG_STATE_HOME": str(state)}, HOME),
            state / "crashkeep" / "presence.json",
        )

    def test_ignores_relative_xdg_state_home(self) -> None:
        self.assertEqual(
            cs_presence.presence_path({"XDG_STATE_HOME": "relative/state"}, HOME),
            HOME / ".local" / "state" / "crashkeep" / "presence.json",
        )

    def test_falls_back_to_home_when_unset_or_empty(self) -> None:
        expected = HOME / ".local" / "state" / "crashkeep" / "presence.json"
        self.assertEqual(cs_presence.presence_path({}, HOME), expected)
        self.assertEqual(
            cs_presence.presence_path({"XDG_STATE_HOME": ""}, HOME), expected
        )


class ParsePresenceTests(unittest.TestCase):
    """Parsing and validating untrusted presence.json bytes."""

    def test_valid_payload_parses(self) -> None:
        parsed = cs_presence.parse_presence(_valid_payload())
        self.assertEqual(
            parsed,
            cs_presence.Presence(
                archive=ARCHIVE,
                complete=True,
                active=frozenset({"2026-12/Active-2026-12-04.ips"}),
                retired=frozenset({"2026-11/Retired-2026-11-10.ips"}),
            ),
        )

    def test_rejects_oversized_payload(self) -> None:
        oversized = b" " * (cs_presence.MAX_PRESENCE_BYTES + 1)
        self.assertIsNone(cs_presence.parse_presence(oversized))

    def test_rejects_invalid_json_and_non_utf8(self) -> None:
        for raw in (b"", b"\xff\xfe", b"{not json", b"[]", b"123", b'"text"'):
            with self.subTest(raw=raw):
                self.assertIsNone(cs_presence.parse_presence(raw))

    def test_rejects_invalid_format_and_metadata(self) -> None:
        bad_cases: tuple[dict[str, object], ...] = (
            {"format": 2},
            {"format": 0},
            {"format": True},
            {"format": 1.0},
            {"format": "1"},
            {"finished": 123},
            {"finished": ""},
            {"finished": "2026-12-04\n"},
            {"archive": ""},
            {"archive": 42},
            {"archive": "relative/archive"},
            {"archive": "/invented/\x00archive"},
            {"complete": 1},
            {"complete": "true"},
            {"active": "not-a-list"},
            {"retired": "not-a-list"},
            {"active": [123]},
            {"retired": [None]},
        )
        for overrides in bad_cases:
            with self.subTest(overrides=overrides):
                self.assertIsNone(
                    cs_presence.parse_presence(_valid_payload(**overrides))
                )

    def test_rejects_missing_required_keys(self) -> None:
        for missing in (
            "format",
            "finished",
            "archive",
            "complete",
            "active",
            "retired",
        ):
            with self.subTest(missing=missing):
                doc = json.loads(_valid_payload())
                del doc[missing]
                self.assertIsNone(
                    cs_presence.parse_presence(json.dumps(doc).encode("utf-8"))
                )

    def test_rejects_invalid_relative_paths(self) -> None:
        bad_paths = (
            "",
            "/abs/path.ips",
            "../escape.ips",
            "2026-12/../escape.ips",
            "./dot.ips",
            "2026-12/./dot.ips",
            "2026-12//empty.ips",
            "2026-12/trailing/",
            "2026-12/nul\x00.ips",
            "2026-12/ctrl\n.ips",
            "2026-12/del\x7f.ips",
        )
        for bad in bad_paths:
            with self.subTest(bad=bad):
                self.assertIsNone(
                    cs_presence.parse_presence(_valid_payload(active=[bad]))
                )
                self.assertIsNone(
                    cs_presence.parse_presence(_valid_payload(retired=[bad]))
                )

    def test_rejects_overlapping_active_and_retired(self) -> None:
        same = "2026-12/Overlap.ips"
        self.assertIsNone(
            cs_presence.parse_presence(_valid_payload(active=[same], retired=[same]))
        )

    @given(st.binary())
    def test_fuzz_parse_presence(self, data: bytes) -> None:
        """Arbitrary bytes never crash parse_presence and preserve invariants."""
        parsed = cs_presence.parse_presence(data)
        self.assertTrue(parsed is None or isinstance(parsed, cs_presence.Presence))
        if parsed is not None:
            self.assertTrue(parsed.archive.is_absolute())
            self.assertTrue(parsed.active.isdisjoint(parsed.retired))


class LoadPresenceTests(unittest.TestCase):
    """Reading presence.json from disk safely (missing, symlink, corrupt, valid)."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = self.root / "state"
        self.env = {"XDG_STATE_HOME": str(self.state)}
        self.target = self.state / "crashkeep" / "presence.json"
        self.target.parent.mkdir(parents=True)

    def test_missing_file_returns_none(self) -> None:
        self.assertIsNone(cs_presence.load_presence(self.env, self.root))

    def test_valid_file_loads(self) -> None:
        self.target.write_bytes(_valid_payload())
        loaded = cs_presence.load_presence(self.env, self.root)
        self.assertIsNotNone(loaded)
        assert loaded is not None
        self.assertEqual(loaded.archive, ARCHIVE)
        self.assertTrue(loaded.complete)

    def test_corrupt_json_returns_none(self) -> None:
        self.target.write_bytes(b"{corrupt")
        self.assertIsNone(cs_presence.load_presence(self.env, self.root))

    @unittest.skipIf(sys.platform == "win32", "POSIX symlink refusal")
    def test_symlink_is_refused_and_returns_none(self) -> None:
        real = self.root / "real.json"
        real.write_bytes(_valid_payload())
        os.symlink(real, self.target)
        self.assertIsNone(cs_presence.load_presence(self.env, self.root))


class ClassifyAndCountTests(unittest.TestCase):
    """Classifying files and computing swept archive counts."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.archive = self.root / "archive"
        self.archive.mkdir()
        self.other = self.root / "other"
        self.other.mkdir()
        self.presence = cs_presence.Presence(
            archive=self.archive,
            complete=True,
            active=frozenset(
                {
                    "2026-12/active.ips",
                    "2026-12/live.hang",
                    "2026-12/live.panic",
                }
            ),
            retired=frozenset(
                {
                    "2026-11/old.ips",
                    "2026-11/old.dmp",
                    "2026-11/old.panic",
                }
            ),
        )

    def test_classify_file_states(self) -> None:
        self.assertEqual(
            cs_presence.classify_file(
                self.archive / "2026-12/active.ips", self.presence
            ),
            "",
        )
        self.assertEqual(
            cs_presence.classify_file(
                self.archive / "2026-12/live.panic", self.presence
            ),
            "",
        )
        self.assertEqual(
            cs_presence.classify_file(self.archive / "2026-11/old.ips", self.presence),
            "retired",
        )
        self.assertEqual(
            cs_presence.classify_file(self.archive / "2026-11/old.dmp", self.presence),
            "retired",
        )
        self.assertEqual(
            cs_presence.classify_file(
                self.archive / "2026-11/old.panic", self.presence
            ),
            "retired",
        )
        self.assertEqual(
            cs_presence.classify_file(self.archive / "2026-10/gone.ips", self.presence),
            "deleted",
        )
        self.assertEqual(
            cs_presence.classify_file(
                self.archive / "2026-10/gone.hang", self.presence
            ),
            "deleted",
        )
        self.assertEqual(
            cs_presence.classify_file(
                self.archive / "2026-10/gone.panic", self.presence
            ),
            "deleted",
        )
        self.assertEqual(
            cs_presence.classify_file(
                self.archive / "2026-10/CRASH.DMP", self.presence
            ),
            "deleted",
        )
        self.assertEqual(
            cs_presence.classify_file(
                self.archive / "2026-10/REPORT.IPS", self.presence
            ),
            "deleted",
        )

    def test_classify_file_incomplete_never_marks_deleted(self) -> None:
        incomplete = cs_presence.Presence(
            archive=self.archive,
            complete=False,
            active=self.presence.active,
            retired=self.presence.retired,
        )
        self.assertEqual(
            cs_presence.classify_file(self.archive / "2026-10/gone.ips", incomplete),
            "",
        )
        self.assertEqual(
            cs_presence.classify_file(self.archive / "2026-11/old.ips", incomplete),
            "retired",
        )

    def test_classify_file_excludes_non_source_outside_and_none(self) -> None:
        self.assertEqual(
            cs_presence.classify_file(self.archive / "2026-10/gone.ips", None), ""
        )
        for name in ("a.sanitizer", "a.json", "a.claim.json", "notes.txt"):
            with self.subTest(name=name):
                self.assertEqual(
                    cs_presence.classify_file(self.archive / name, self.presence), ""
                )
        self.assertEqual(
            cs_presence.classify_file(self.other / "2026-10/gone.ips", self.presence),
            "",
        )

    def test_classify_file_handles_oserror_on_resolve(self) -> None:
        with mock.patch.object(Path, "resolve", side_effect=OSError("loop")):
            self.assertEqual(
                cs_presence.classify_file(
                    self.archive / "2026-10/gone.ips", self.presence
                ),
                "",
            )
        with mock.patch.object(
            Path, "resolve", side_effect=[self.archive.resolve(), OSError("loop")]
        ):
            self.assertEqual(
                cs_presence.classify_file(
                    self.archive / "2026-10/gone.ips", self.presence
                ),
                "",
            )

    def test_archive_counts_complete_and_excludes_inbox(self) -> None:
        rows = (
            _row(str(self.archive / "2026-12/active.ips")),
            _row(str(self.archive / "2026-11/old.ips")),
            _row(str(self.archive / "2026-11/old.panic")),
            _row(str(self.archive / "2026-10/gone.ips")),
            _row(str(self.archive / "2026-10/gone2.dmp")),
            _row(str(self.archive / "2026-10/GONE4.DMP")),
            _row(str(self.archive / "2026-10/gone3.panic")),
            _row(str(self.archive / "inbox/run.sanitizer")),
            _row(str(self.archive / "inbox/run.json")),
            _row(str(self.other / "2026-10/other.ips")),
        )
        counts = cs_presence.archive_counts(rows, (str(self.archive),), self.presence)
        self.assertEqual(
            counts, cs_presence.ArchivePresence(total=7, retired=2, deleted=4)
        )

    def test_archive_counts_incomplete_sets_deleted_none(self) -> None:
        incomplete = cs_presence.Presence(
            archive=self.archive,
            complete=False,
            active=self.presence.active,
            retired=self.presence.retired,
        )
        rows = (
            _row(str(self.archive / "2026-12/active.ips")),
            _row(str(self.archive / "2026-11/old.ips")),
            _row(str(self.archive / "2026-10/gone.ips")),
        )
        counts = cs_presence.archive_counts(rows, (self.archive,), incomplete)
        self.assertEqual(
            counts, cs_presence.ArchivePresence(total=3, retired=1, deleted=None)
        )

    def test_archive_counts_none_cases(self) -> None:
        rows = (_row(str(self.archive / "2026-10/gone.ips")),)
        self.assertIsNone(cs_presence.archive_counts(rows, (str(self.archive),), None))
        self.assertIsNone(
            cs_presence.archive_counts(rows, (str(self.other),), self.presence)
        )
        self.assertIsNone(
            cs_presence.archive_counts((), (str(self.archive),), self.presence)
        )
        inbox_only = (_row(str(self.archive / "inbox/a.sanitizer")),)
        self.assertIsNone(
            cs_presence.archive_counts(inbox_only, (str(self.archive),), self.presence)
        )

    def test_archive_counts_handles_oserror_on_resolve(self) -> None:
        rows = (_row(str(self.archive / "2026-10/gone.ips")),)
        with mock.patch.object(Path, "resolve", side_effect=OSError("loop")):
            self.assertIsNone(
                cs_presence.archive_counts(rows, (str(self.archive),), self.presence)
            )


if __name__ == "__main__":  # pragma: no cover - run by test_crashsieve.py's discovery
    unittest.main()

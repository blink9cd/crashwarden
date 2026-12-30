"""Tests for crashsieve.py's record, ledger and capture modes, through a fake Host."""

from __future__ import annotations

import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cs_libs

# The CLI's modules import the shared libraries, so a suite imported alone installs them
# first, through the same bounded lookup the tool runs.
cs_libs.install(Path(cs_libs.__file__))

import cs_capture  # noqa: E402 - import follows the library install above
import cs_group  # noqa: E402 - as above
import cs_ledger  # noqa: E402 - as above
import cs_store  # noqa: E402 - as above
from _cs_cli_harness import (  # noqa: E402 - as above
    HOME_PATH,
    INTRO,
    OUTRO,
    CliCase,
    crashsieve,
)
from _cs_dump_fixtures import dump_bytes  # noqa: E402 - as above
from _cs_fixtures import report_bytes, write_report  # noqa: E402 - as above


def _can_symlink() -> bool:
    """Return whether creating a symbolic link works on this host."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        try:
            (root / "link").symlink_to(root / "target")
        except OSError:
            return False
        return True


_NEEDS_SYMLINKS = unittest.skipUnless(
    _can_symlink(), "symlinks require privilege on this host"
)


class RecordModeTest(CliCase):
    """--mode record: a new entry, a signature added, and every refusal."""

    def record(self, *extra: str) -> int:
        """Record this test's first signature into `sample-overflow`."""
        return self.main(
            "--mode",
            "record",
            "--store",
            str(self.store),
            "--signature",
            self.first,
            "--entry",
            "sample-overflow",
            *extra,
        )

    def new_entry(self, summary: str = "fixed in a later release") -> tuple[str, ...]:
        """The options that describe a new `sample-overflow` entry."""
        return (
            "--verdict",
            "fixed-upstream",
            "--label",
            "an invented overflow",
            "--summary",
            summary,
        )

    def test_record_creates_the_entry_and_writes_the_store(self) -> None:
        self.assertEqual(self.record(*self.new_entry()), 0)
        store = cs_store.load_store(self.store)
        (entry,) = store.entries
        self.assertEqual(entry.slug, "sample-overflow")
        self.assertEqual(entry.first_seen, "2021-03-06")
        self.assertEqual(entry.signatures, (self.first,))
        self.assertEqual(entry.link, "")
        self.assertIn("sample-overflow", self.out.getvalue())

    def test_a_second_record_adds_to_the_entry(self) -> None:
        self.assertEqual(
            self.record(*self.new_entry(), "--link", "https://x.test/1"), 0
        )
        code = self.main(
            "--mode",
            "record",
            "--store",
            str(self.store),
            "--signature",
            self.second,
            "--entry",
            "sample-overflow",
        )
        self.assertEqual(code, 0)
        (entry,) = cs_store.load_store(self.store).entries
        self.assertEqual(entry.signatures, (self.first, self.second))
        self.assertEqual(entry.link, "https://x.test/1")

    @unittest.skipIf(sys.platform == "win32", "POSIX file modes")
    def test_the_store_is_written_world_readable(self) -> None:
        self.record(*self.new_entry())
        self.assertEqual(stat.S_IMODE(self.store.stat().st_mode), 0o644)

    def test_the_configs_store_is_used_without_store(self) -> None:
        self.write_config(f'store = "{self.store.as_posix()}"\n')
        code = self.main(
            "--mode",
            "record",
            "--signature",
            self.first,
            "--entry",
            "sample-overflow",
            *self.new_entry(),
        )
        self.assertEqual(code, 0)
        self.assertTrue(self.store.exists())

    def test_a_home_path_in_the_summary_is_refused(self) -> None:
        self.store.write_text("# an empty store\n", encoding="utf-8", newline="\n")
        before = self.store.read_bytes()
        self.assertEqual(self.record(*self.new_entry(f"see {HOME_PATH}")), 2)
        self.assertIn("home-folder path", self.err.getvalue())
        self.assertEqual(self.store.read_bytes(), before)

    def test_record_needs_a_store(self) -> None:
        code = self.main("--mode", "record", "--signature", self.first, "--entry", "x")
        self.assertEqual(code, 2)
        self.assertIn("--store", self.err.getvalue())

    def test_record_needs_a_signature_and_an_entry(self) -> None:
        code = self.main("--mode", "record", "--store", str(self.store))
        self.assertEqual(code, 2)
        self.assertIn("--signature and --entry", self.err.getvalue())

    def test_a_verdict_needs_a_label_and_a_summary(self) -> None:
        self.assertEqual(self.record("--verdict", "ours", "--label", "x"), 2)
        self.assertIn("--label and --summary", self.err.getvalue())
        self.assertFalse(self.store.exists())

    def test_new_entry_fields_without_a_verdict_are_refused(self) -> None:
        self.assertEqual(self.record("--summary", "x"), 2)
        self.assertIn("give --verdict", self.err.getvalue())

    def test_an_unknown_entry_is_refused(self) -> None:
        self.assertEqual(self.record(), 2)
        self.assertIn("no entry named", self.err.getvalue())
        self.assertFalse(self.store.exists())

    def test_a_malformed_signature_is_refused(self) -> None:
        self.write_store()
        code = self.main(
            "--mode",
            "record",
            "--store",
            str(self.store),
            "--signature",
            "XYZ",
            "--entry",
            "sample-overflow",
        )
        self.assertEqual(code, 2)
        self.assertIn("12-character", self.err.getvalue())


class LedgerModeTest(CliCase):
    """--mode ledger: only the marked block is rewritten."""

    def setUp(self) -> None:
        """A store with one entry and a ledger around an old block."""
        super().setUp()
        self.write_store((self.first,))
        self.ledger = self.root / "ledger.md"
        self.old = f"{INTRO}{cs_ledger.BEGIN}\nold rows\n{cs_ledger.END}\n{OUTRO}"
        self.ledger.write_bytes(self.old.encode())

    def ledger_mode(self) -> int:
        """Run the ledger mode on this test's store and ledger."""
        return self.main(
            "--mode", "ledger", "--store", str(self.store), "--ledger", str(self.ledger)
        )

    def test_ledger_rewrites_only_the_marked_block(self) -> None:
        self.assertEqual(self.ledger_mode(), 0)
        text = self.ledger.read_text(encoding="utf-8")
        self.assertTrue(text.startswith(f"{INTRO}{cs_ledger.BEGIN}\n"))
        self.assertTrue(text.endswith(f"{cs_ledger.END}\n{OUTRO}"))
        self.assertNotIn("old rows", text)
        self.assertIn("| an invented overflow | 2021-03-05 |", text)
        self.assertIn("1 entry", self.out.getvalue())

    def test_a_crlf_ledger_stays_crlf(self) -> None:
        self.ledger.write_bytes(self.old.replace("\n", "\r\n").encode())
        self.assertEqual(self.ledger_mode(), 0)
        data = self.ledger.read_bytes()
        self.assertNotIn(b"\n", data.replace(b"\r\n", b""))

    @unittest.skipIf(sys.platform == "win32", "POSIX file modes")
    def test_the_ledger_is_written_world_readable(self) -> None:
        self.ledger_mode()
        self.assertEqual(stat.S_IMODE(self.ledger.stat().st_mode), 0o644)

    def test_the_configs_paths_are_used(self) -> None:
        self.write_config(
            f'store = "{self.store.as_posix()}"\nledger = "{self.ledger.as_posix()}"\n'
        )
        self.assertEqual(self.main("--mode", "ledger"), 0)
        self.assertIn("an invented overflow", self.ledger.read_text(encoding="utf-8"))

    def test_ledger_needs_a_store_and_a_ledger(self) -> None:
        self.assertEqual(self.main("--mode", "ledger", "--store", str(self.store)), 2)
        self.assertIn("--store and --ledger", self.err.getvalue())

    def test_a_missing_ledger_is_an_error(self) -> None:
        self.ledger.unlink()
        self.assertEqual(self.ledger_mode(), 2)
        self.assertTrue(self.err.getvalue().startswith("crashsieve: "))

    def test_a_ledger_without_markers_is_left_alone(self) -> None:
        self.ledger.write_bytes(b"no markers\n")
        self.assertEqual(self.ledger_mode(), 2)
        self.assertIn("marker", self.err.getvalue())
        self.assertEqual(self.ledger.read_bytes(), b"no markers\n")

    def test_a_ledger_that_is_not_utf8_is_an_error(self) -> None:
        self.ledger.write_bytes(b"\xff\xfe" + self.old.encode())
        self.assertEqual(self.ledger_mode(), 2)
        self.assertIn("UTF-8", self.err.getvalue())

    def test_an_oversized_ledger_is_refused(self) -> None:
        with mock.patch.object(crashsieve, "_MAX_LEDGER_BYTES", 8):
            self.assertEqual(self.ledger_mode(), 2)
        self.assertIn("cannot read", self.err.getvalue())

    @_NEEDS_SYMLINKS
    def test_a_symlink_ledger_or_parent_is_refused(self) -> None:
        real = self.root / "real-ledger.md"
        real.write_bytes(self.old.encode())
        self.ledger.unlink()
        self.ledger.symlink_to(real)
        self.assertEqual(self.ledger_mode(), 2)
        self.assertIn("symlink", self.err.getvalue())
        self.assertEqual(real.read_bytes(), self.old.encode())
        real_dir = self.root / "real-dir"
        real_dir.mkdir()
        (real_dir / "ledger.md").write_bytes(self.old.encode())
        link_dir = self.root / "link-dir"
        link_dir.symlink_to(real_dir, target_is_directory=True)
        self.ledger = link_dir / "ledger.md"
        self.err.seek(0)
        self.err.truncate()
        self.assertEqual(self.ledger_mode(), 2)
        self.assertIn("symlink directory", self.err.getvalue())
        self.assertEqual((real_dir / "ledger.md").read_bytes(), self.old.encode())

    def test_a_linked_ledger_or_parent_is_refused_on_any_host(self) -> None:
        for linked, needle in (
            (self.ledger, "symlink"),
            (self.ledger.parent, "symlink directory"),
        ):
            self.err.seek(0)
            self.err.truncate()
            with (
                self.subTest(linked=linked.name),
                mock.patch.object(
                    Path,
                    "is_symlink",
                    autospec=True,
                    side_effect=lambda path, linked=linked: path == linked,
                ),
            ):
                self.assertEqual(self.ledger_mode(), 2)
                self.assertIn(needle, self.err.getvalue())
                self.assertEqual(self.ledger.read_bytes(), self.old.encode())

    def test_two_entries_are_counted_as_entries(self) -> None:
        self.main(
            "--mode",
            "record",
            "--store",
            str(self.store),
            "--signature",
            self.second,
            "--entry",
            "other-finding",
            "--verdict",
            "ours",
            "--label",
            "another",
            "--summary",
            "ours",
        )
        self.assertEqual(self.ledger_mode(), 0)
        self.assertIn("2 entries", self.out.getvalue())


class CaptureModeTest(CliCase):
    """--mode capture: a signature's or a burst's reports, copied as evidence."""

    def setUp(self) -> None:
        """A destination folder beside the reports."""
        super().setUp()
        self.dest = self.root / "evidence"

    def capture(self, *extra: str) -> int:
        """Capture from this test's reports into its destination."""
        return self.main(
            "--mode",
            "capture",
            "--path",
            str(self.reports),
            "--to",
            str(self.dest),
            *extra,
        )

    def burst_id(self) -> str:
        """The one burst this test's reports form, at the default window."""
        (burst,) = cs_group.find_bursts(
            crashsieve.cs_sweep.sweep([self.reports], since=None).rows
        )
        return burst.id

    def test_capture_copies_a_signatures_reports(self) -> None:
        self.assertEqual(self.capture("--signature", self.first), 0)
        names = sorted(p.name for p in self.dest.iterdir())
        self.assertEqual(names, ["SHA256SUMS", "a.ips", "b.ips"])
        self.assertIn("2 copied", self.out.getvalue())

    def test_capture_copies_a_bursts_reports(self) -> None:
        self.assertEqual(self.capture("--burst", self.burst_id()), 0)
        names = sorted(p.name for p in self.dest.iterdir())
        self.assertEqual(names, ["SHA256SUMS", "a.ips", "b.ips", "c.ips"])

    def test_an_unknown_id_exits_2(self) -> None:
        self.assertEqual(self.capture("--signature", "0123456789ab"), 2)
        self.assertIn("no reports for 0123456789ab", self.err.getvalue())
        self.assertFalse(self.dest.exists())

    def test_an_unknown_burst_exits_2(self) -> None:
        self.assertEqual(self.capture("--burst", "0123456789ab"), 2)
        self.assertIn("no reports for 0123456789ab", self.err.getvalue())

    def test_capture_needs_exactly_one_id(self) -> None:
        for extra in ((), ("--signature", self.first, "--burst", self.burst_id())):
            with self.subTest(extra=extra):
                self.err.seek(0)
                self.err.truncate()
                self.assertEqual(self.capture(*extra), 2)
                self.assertIn("exactly one of", self.err.getvalue())

    def test_a_conflict_exits_1_and_is_named(self) -> None:
        write_report(self.dest, "a.ips", b"something else")
        self.assertEqual(self.capture("--signature", self.first), 1)
        self.assertIn("1 copied", self.out.getvalue())
        self.assertIn("a.ips", self.err.getvalue())
        self.assertEqual((self.dest / "a.ips").read_bytes(), b"something else")

    def test_a_refused_source_exits_1_named_with_its_controls_spelled_out(
        self,
    ) -> None:
        refused = (
            ("a\x1b[2J\n.ips", "not copied: its name holds a control character"),
        )
        result = cs_capture.CaptureResult((), (), (), refused)
        with mock.patch.object(cs_capture, "capture", return_value=result):
            self.assertEqual(self.capture("--signature", self.first), 1)
        err = self.err.getvalue()
        self.assertNotIn("\x1b", err)
        self.assertIn(
            "conflict: a\\x1b[2J\\x0a.ips: not copied: its name holds a control "
            "character",
            err,
        )
        self.assertIn("1 in conflict", self.out.getvalue())

    def test_a_minidump_signature_is_refused_and_nothing_written(self) -> None:
        dumps = self.root / "dumps"
        write_report(dumps, "a.dmp", dump_bytes())
        (row,) = crashsieve.cs_sweep.sweep([dumps], since=None).rows
        root = self.root / "bugs"
        root.mkdir()
        self.write_config(f'evidence_root = "{root.as_posix()}"\n')
        code = self.main(
            "--mode",
            "capture",
            "--path",
            str(dumps),
            "--signature",
            cs_group.signature_id(row),
            "--entry",
            "sample-overflow",
        )
        self.assertEqual(code, 2)
        self.assertEqual(
            self.err.getvalue(),
            "crashsieve: a minidump is not captured: it holds the process's memory, "
            "and ips_scrub cannot scrub it\n",
        )
        self.assertEqual(list(root.iterdir()), [])

    def test_a_second_capture_finds_them_present(self) -> None:
        self.capture("--signature", self.first)
        self.assertEqual(self.capture("--signature", self.first), 0)
        self.assertIn("2 already present", self.out.getvalue())

    def test_the_evidence_root_and_entry_name_the_folder(self) -> None:
        root = self.root / "bugs"
        root.mkdir()
        self.write_config(f'evidence_root = "{root.as_posix()}"\n')
        code = self.main(
            "--mode",
            "capture",
            "--path",
            str(self.reports),
            "--signature",
            self.first,
            "--entry",
            "sample-overflow",
        )
        self.assertEqual(code, 0)
        folder = root / "sample-overflow" / "evidence" / "crash-reports"
        self.assertTrue((folder / "a.ips").is_file())

    def test_no_destination_is_an_error(self) -> None:
        code = self.main(
            "--mode", "capture", "--path", str(self.reports), "--signature", self.first
        )
        self.assertEqual(code, 2)
        self.assertIn("give --to", self.err.getvalue())

    def test_an_unreadable_source_is_a_clean_error(self) -> None:
        denied = PermissionError(13, "Permission denied", str(self.reports / "a.ips"))
        with mock.patch.object(cs_capture, "capture", side_effect=denied):
            self.assertEqual(self.capture("--signature", self.first), 2)
        self.assertIn("Permission denied", self.err.getvalue())
        self.assertNotIn("Traceback", self.err.getvalue())

    def test_capture_honors_since(self) -> None:
        code = self.capture("--signature", self.first, "--since", "2021-03-09")
        self.assertEqual(code, 2)
        self.assertIn("no reports for", self.err.getvalue())

    def test_the_window_decides_a_bursts_members(self) -> None:
        # Four minutes after the third report: inside the default window, outside 3 minutes.
        write_report(
            self.reports, "d.ips", report_bytes(time="2021-03-04 05:12:00.0000 +0000")
        )
        burst = self.burst_id()
        self.assertEqual(self.capture("--burst", burst, "--window-minutes", "3"), 0)
        self.assertEqual(
            sorted(p.name for p in self.dest.glob("*.ips")), ["a.ips", "b.ips", "c.ips"]
        )
        self.assertEqual(self.capture("--burst", burst), 0)
        self.assertEqual(
            sorted(p.name for p in self.dest.glob("*.ips")),
            ["a.ips", "b.ips", "c.ips", "d.ips"],
        )

    def test_an_entry_that_would_leave_the_evidence_root_exits_2(self) -> None:
        root = self.root / "bugs"
        root.mkdir()
        self.write_config(f'evidence_root = "{root.as_posix()}"\n')
        escape = self.root / "escaped"
        for entry in (str(escape), "../escaped"):
            with self.subTest(entry=entry):
                code = self.main(
                    "--mode",
                    "capture",
                    "--path",
                    str(self.reports),
                    "--signature",
                    self.first,
                    "--entry",
                    entry,
                )
                self.assertEqual(code, 2)
                self.assertIn("slug", self.err.getvalue())
        self.assertFalse(escape.exists())
        self.assertEqual(list(root.iterdir()), [])

    def test_a_lone_surrogate_in_an_id_is_escaped_on_stderr(self) -> None:
        self.assertEqual(self.capture("--signature", "x\udcff"), 2)
        self.assertIn("no reports for x\\udcff", self.err.getvalue())


if __name__ == "__main__":
    unittest.main()

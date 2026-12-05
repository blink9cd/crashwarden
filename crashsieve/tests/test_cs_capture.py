"""Tests for cs_capture: freezing reports as evidence, with checksums, never overwriting."""

from __future__ import annotations

import hashlib
import os
import shutil
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import cs_libs

# cs_capture imports the shared atomic_write library, so a suite imported alone (by a
# runner that imports each test file on its own, not the aggregator) installs the shared
# libraries first, through the same bounded lookup the tool runs.
cs_libs.install(Path(cs_libs.__file__))

import atomic_write  # noqa: E402 - import follows the library install above
import bounded_run  # noqa: E402 - as above
import cs_capture  # noqa: E402 - as above
import ips_parse  # noqa: E402 - as above
from _cs_dump_fixtures import dump_bytes  # noqa: E402 - as above
from _cs_fixtures import report_bytes, write_report  # noqa: E402 - as above
from cs_capture import CaptureError  # noqa: E402 - as above


class DestinationTest(unittest.TestCase):
    """destination: the --to override, the evidence folder, and the unmounted root."""

    def setUp(self) -> None:
        """Make a temporary folder to stand in for an evidence root."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_to_wins_over_the_root(self) -> None:
        got = cs_capture.destination(to=Path("/x"), root=Path("/r"), slug="s")
        self.assertEqual(got, Path("/x"))

    def test_root_and_slug_give_the_bug_evidence_folder(self) -> None:
        got = cs_capture.destination(to=None, root=self.root, slug="s")
        self.assertEqual(got, self.root / "s" / "evidence" / "crash-reports")

    def test_a_missing_root_is_refused_rather_than_created(self) -> None:
        gone = self.root / "gone"
        with self.assertRaisesRegex(CaptureError, "mounted"):
            cs_capture.destination(to=None, root=gone, slug="s")
        self.assertFalse(gone.exists())

    def test_without_to_both_root_and_slug_are_needed(self) -> None:
        with self.assertRaises(CaptureError):
            cs_capture.destination(to=None, root=None, slug="s")
        with self.assertRaises(CaptureError):
            cs_capture.destination(to=None, root=self.root, slug=None)

    def test_a_slug_that_would_leave_the_root_is_refused(self) -> None:
        outside = self.root / "outside"
        for slug in (str(outside), "../outside", "a/../../outside", "a/b", "", "Upper"):
            with self.subTest(slug=slug), self.assertRaisesRegex(CaptureError, "slug"):
                cs_capture.destination(to=None, root=self.root, slug=slug)
        self.assertFalse(outside.exists())

    def test_a_slug_is_not_checked_when_to_is_given(self) -> None:
        got = cs_capture.destination(to=self.root, root=None, slug="../x")
        self.assertEqual(got, self.root)


class CaptureTest(unittest.TestCase):
    """capture: private copies, checksums, and never overwriting anything."""

    def setUp(self) -> None:
        """Name a source folder and a not-yet-created destination in a temporary folder."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.src = root / "src"
        self.dest = root / "dest"

    def test_copies_and_writes_checksums(self) -> None:
        a = write_report(self.src, "a.ips", report_bytes("one"))
        result = cs_capture.capture([a], self.dest)
        self.assertEqual(result, cs_capture.CaptureResult(("a.ips",), (), ()))
        self.assertEqual((self.dest / "a.ips").read_bytes(), a.read_bytes())
        digest = hashlib.sha256(a.read_bytes()).hexdigest()
        self.assertEqual(
            (self.dest / cs_capture.SUMS_NAME).read_text(encoding="utf-8"),
            f"{digest}  a.ips\n",
        )

    def test_a_minidump_is_refused_before_anything_is_written(self) -> None:
        a = write_report(self.src, "a.ips", report_bytes("one"))
        dump = write_report(self.src, "b.dmp", dump_bytes())
        with self.assertRaises(CaptureError) as caught:
            cs_capture.capture([a, dump], self.dest)
        self.assertEqual(str(caught.exception), cs_capture.MINIDUMP_REFUSED)
        self.assertFalse(self.dest.exists())

    @unittest.skipIf(
        sys.platform == "win32", "POSIX file modes do not apply on Windows"
    )
    def test_copies_are_private(self) -> None:
        a = write_report(self.src, "a.ips", report_bytes("one"))
        cs_capture.capture([a], self.dest)
        mode = stat.S_IMODE((self.dest / "a.ips").stat().st_mode)
        self.assertEqual(mode, 0o600)

    def test_a_copy_keeps_the_source_modification_time(self) -> None:
        a = write_report(self.src, "a.ips", report_bytes("one"))
        os.utime(a, ns=(1_000_000_000_000_000_000, 1_000_000_000_000_000_000))
        cs_capture.capture([a], self.dest)
        self.assertEqual((self.dest / "a.ips").stat().st_mtime_ns, a.stat().st_mtime_ns)

    def test_an_identical_copy_is_present_and_a_different_one_is_a_conflict(
        self,
    ) -> None:
        a = write_report(self.src, "a.ips", report_bytes("one"))
        cs_capture.capture([a], self.dest)
        self.assertEqual(cs_capture.capture([a], self.dest).present, ("a.ips",))
        changed = write_report(self.src / "other", "a.ips", report_bytes("two"))
        result = cs_capture.capture([changed], self.dest)
        self.assertEqual(result, cs_capture.CaptureResult((), (), ("a.ips",)))
        self.assertEqual((self.dest / "a.ips").read_bytes(), report_bytes("one"))

    def test_checksums_cover_every_file_in_the_folder_sorted(self) -> None:
        files = [write_report(self.src, n, report_bytes(n)) for n in ("b.ips", "a.ips")]
        cs_capture.capture(files, self.dest)
        text = (self.dest / cs_capture.SUMS_NAME).read_text(encoding="utf-8")
        names = [line.split("  ")[1] for line in text.splitlines()]
        self.assertEqual(names, ["a.ips", "b.ips"])

    def test_checksums_skip_subfolders(self) -> None:
        a = write_report(self.src, "a.ips", report_bytes("one"))
        (self.dest / "notes").mkdir(parents=True)
        cs_capture.capture([a], self.dest)
        text = (self.dest / cs_capture.SUMS_NAME).read_text(encoding="utf-8")
        self.assertEqual([line.split("  ")[1] for line in text.splitlines()], ["a.ips"])


_NO_SYMLINKS = (
    "creating a symbolic link needs a privilege Windows does not grant by default"
)


#: The checker macOS ships, which reads GNU's escaped SHA256SUMS lines.
_SHASUM = shutil.which("shasum")
#: Bounds the live checker run; it hashes three bytes.
_SHASUM_TIMEOUT_S = 30


@unittest.skipIf(sys.platform == "win32", "Windows refuses these names itself")
class OddNameInFolderTest(unittest.TestCase):
    """A file already in the folder whose name a checksum line could not hold as written."""

    def setUp(self) -> None:
        """One report to capture, and a destination already holding an odd name."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.report = write_report(root / "src", "a.ips", report_bytes("one"))
        self.dest = root / "dest"
        self.dest.mkdir()

    def _sums(self) -> str:
        return (self.dest / cs_capture.SUMS_NAME).read_text("utf-8")

    def test_a_line_break_in_a_name_is_written_escaped_as_gnu_does(self) -> None:
        forged = "b.ips\n" + "0" * 64 + "  forged.ips"
        (self.dest / forged).write_bytes(b"x")
        result = cs_capture.capture([self.report], self.dest)
        digest = hashlib.sha256(b"x").hexdigest()
        lines = self._sums().splitlines()
        self.assertEqual(len(lines), 2)
        self.assertIn(f"\\{digest}  b.ips\\n{'0' * 64}  forged.ips", lines)
        self.assertEqual(result.refused, ())

    def test_a_backslash_in_a_name_is_written_escaped(self) -> None:
        (self.dest / "c\\d.ips").write_bytes(b"y")
        cs_capture.capture([self.report], self.dest)
        digest = hashlib.sha256(b"y").hexdigest()
        self.assertIn(f"\\{digest}  c\\\\d.ips\n", self._sums())

    def test_another_control_character_is_left_out_and_reported(self) -> None:
        (self.dest / "e\x1b[2J.ips").write_bytes(b"z")
        result = cs_capture.capture([self.report], self.dest)
        self.assertNotIn("\x1b", self._sums())
        self.assertEqual(len(self._sums().splitlines()), 1)
        self.assertEqual([name for name, _ in result.refused], ["e\x1b[2J.ips"])
        self.assertIn("left out of SHA256SUMS", result.refused[0][1])

    @unittest.skipIf(_SHASUM is None, "no shasum on this host")
    def test_shasum_verifies_the_escaped_lines(self) -> None:
        """Live: the checker the doc names accepts every line capture writes."""
        (self.dest / "b.ips\nx").write_bytes(b"x")
        (self.dest / "c\\d.ips").write_bytes(b"y")
        cs_capture.capture([self.report], self.dest)
        assert _SHASUM is not None
        # bounded_run kills the whole tree before reading the pipes, so the bound holds.
        done = bounded_run.run_bounded(
            [_SHASUM, "-a", "256", "-c", cs_capture.SUMS_NAME],
            cwd=self.dest,
            timeout=_SHASUM_TIMEOUT_S,
        )
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(done.stdout.count(": OK"), 3)


class RefusedSourceTest(unittest.TestCase):
    """A source whose name or size capture cannot vouch for is refused, never copied."""

    def setUp(self) -> None:
        """Write one ordinary report into a source folder; name a destination."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.report = write_report(self.root / "src", "a.ips", report_bytes("one"))
        self.dest = self.root / "dest"

    def _sums_lines(self) -> list[str]:
        return (self.dest / cs_capture.SUMS_NAME).read_text("utf-8").splitlines()

    @unittest.skipIf(sys.platform == "win32", "Windows refuses these names itself")
    def test_a_name_with_a_line_break_is_refused_and_forges_no_checksum_line(
        self,
    ) -> None:
        forged = "b.ips\n" + "0" * 64 + "  forged.ips"
        odd = write_report(self.root / "src", forged, report_bytes("two"))
        result = cs_capture.capture([odd, self.report], self.dest)
        self.assertEqual(result.copied, ("a.ips",))
        self.assertEqual([name for name, _ in result.refused], [forged])
        self.assertIn("control character", result.refused[0][1])
        self.assertEqual(len(self._sums_lines()), 1)
        self.assertFalse((self.dest / forged).exists())

    @unittest.skipIf(sys.platform == "win32", "Windows refuses these names itself")
    def test_a_name_with_a_terminal_escape_is_refused(self) -> None:
        odd = write_report(self.root / "src", "c\x1b[2J.ips", report_bytes("two"))
        result = cs_capture.capture([odd], self.dest)
        self.assertEqual(result.copied, ())
        self.assertEqual([name for name, _ in result.refused], ["c\x1b[2J.ips"])

    def test_a_source_over_the_report_bound_is_refused(self) -> None:
        with mock.patch.object(cs_capture, "MAX_REPORT_BYTES", 4):
            result = cs_capture.capture([self.report], self.dest)
        self.assertEqual(result.copied, ())
        self.assertEqual([name for name, _ in result.refused], ["a.ips"])
        self.assertIn("4", result.refused[0][1])
        self.assertFalse((self.dest / "a.ips").exists())

    def test_an_upper_case_dmp_is_refused_like_a_dump(self) -> None:
        dump = write_report(self.root / "src", "x.DMP", dump_bytes())
        with self.assertRaises(CaptureError) as caught:
            cs_capture.capture([self.report, dump], self.dest)
        self.assertEqual(str(caught.exception), cs_capture.MINIDUMP_REFUSED)

    def test_the_report_bound_is_the_parsers(self) -> None:
        self.assertEqual(cs_capture.MAX_REPORT_BYTES, ips_parse.MAX_BYTES)

    @unittest.skipIf(sys.platform == "win32", _NO_SYMLINKS)
    def test_a_source_that_is_a_link_is_refused_not_followed(self) -> None:
        link = self.root / "src" / "b.ips"
        link.symlink_to(self.report)
        result = cs_capture.capture([link], self.dest)
        self.assertEqual([name for name, _ in result.refused], ["b.ips"])


class NeverOverwriteTest(unittest.TestCase):
    """capture never replaces, follows or races past anything already at a name."""

    def setUp(self) -> None:
        """Write one report into a source folder and create an empty destination."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.report = write_report(self.root / "src", "a.ips", report_bytes("one"))
        self.dest = self.root / "dest"
        self.dest.mkdir()
        self.target = self.dest / "a.ips"

    def _sums_names(self) -> list[str]:
        """The file names the destination's SHA256SUMS lists, in order."""
        text = (self.dest / cs_capture.SUMS_NAME).read_text(encoding="utf-8")
        return [line.split("  ")[1] for line in text.splitlines()]

    @unittest.skipIf(sys.platform == "win32", _NO_SYMLINKS)
    def test_a_dangling_symlink_at_the_target_is_a_conflict_left_alone(self) -> None:
        nowhere = self.root / "nowhere"
        os.symlink(nowhere, self.target)
        result = cs_capture.capture([self.report], self.dest)
        self.assertEqual(result, cs_capture.CaptureResult((), (), ("a.ips",)))
        self.assertTrue(self.target.is_symlink())
        self.assertEqual(Path(os.readlink(self.target)), nowhere)
        self.assertFalse(nowhere.exists())
        self.assertEqual(self._sums_names(), [])

    @unittest.skipIf(sys.platform == "win32", _NO_SYMLINKS)
    def test_a_symlink_to_identical_bytes_is_a_conflict_not_present(self) -> None:
        os.symlink(self.report, self.target)
        result = cs_capture.capture([self.report], self.dest)
        self.assertEqual(result, cs_capture.CaptureResult((), (), ("a.ips",)))
        self.assertTrue(self.target.is_symlink())

    def test_a_directory_at_the_target_is_a_conflict(self) -> None:
        self.target.mkdir()
        result = cs_capture.capture([self.report], self.dest)
        self.assertEqual(result, cs_capture.CaptureResult((), (), ("a.ips",)))
        self.assertTrue(self.target.is_dir())

    def test_a_file_appearing_before_the_rename_vetoes_the_copy(self) -> None:
        real = atomic_write.replace_bytes

        def racer(
            path: Path,
            data: bytes,
            *,
            mode: int | None,
            before_rename: atomic_write.BeforeRename | None = None,
        ) -> bool:
            # Another writer creates the name after capture's first check.
            if path == self.target:
                path.write_bytes(b"theirs")
            return real(path, data, mode=mode, before_rename=before_rename)

        with mock.patch.object(atomic_write, "replace_bytes", racer):
            result = cs_capture.capture([self.report], self.dest)
        self.assertEqual(result, cs_capture.CaptureResult((), (), ("a.ips",)))
        self.assertEqual(self.target.read_bytes(), b"theirs")

    @unittest.skipIf(sys.platform == "win32", _NO_SYMLINKS)
    def test_a_symlinked_destination_is_refused(self) -> None:
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        linked = self.root / "linked"
        os.symlink(elsewhere, linked)
        with self.assertRaisesRegex(CaptureError, "symbolic link"):
            cs_capture.capture([self.report], linked)
        self.assertEqual(list(elsewhere.iterdir()), [])

    @unittest.skipIf(sys.platform == "win32", _NO_SYMLINKS)
    def test_a_symlinked_checksum_file_is_refused(self) -> None:
        elsewhere = self.root / "elsewhere"
        sums = self.dest / cs_capture.SUMS_NAME
        os.symlink(elsewhere, sums)
        with self.assertRaisesRegex(CaptureError, "symbolic link"):
            cs_capture.capture([self.report], self.dest)
        self.assertTrue(sums.is_symlink())
        self.assertFalse(elsewhere.exists())
        self.assertFalse(self.target.exists())

    def test_a_source_named_like_the_checksum_file_is_a_conflict(self) -> None:
        named = write_report(self.root / "odd", cs_capture.SUMS_NAME, b"not sums")
        result = cs_capture.capture([named, self.report], self.dest)
        self.assertEqual(
            result, cs_capture.CaptureResult(("a.ips",), (), (cs_capture.SUMS_NAME,))
        )
        self.assertEqual(self._sums_names(), ["a.ips"])


class PortableGuardTest(unittest.TestCase):
    """Cross-platform checks for guards whose filesystem triggers are POSIX-only."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dest = Path(tmp.name)

    def test_sums_line_escapes_backslash_and_newline_and_refuses_controls(self) -> None:
        digest = "a" * 64
        self.assertEqual(
            cs_capture.sums_line(digest, "c\\d.ips"), f"\\{digest}  c\\\\d.ips\n"
        )
        self.assertEqual(
            cs_capture.sums_line(digest, "b.ips\nx"), f"\\{digest}  b.ips\\nx\n"
        )
        self.assertIsNone(cs_capture.sums_line(digest, "e\x1b[2J.ips"))

    def test_write_sums_records_unsummable_names(self) -> None:
        (self.dest / "a.ips").write_bytes(b"x")
        with mock.patch.object(cs_capture, "sums_line", return_value=None):
            left_out = cs_capture._write_sums(self.dest)
        self.assertEqual(left_out, [("a.ips", cs_capture.UNSUMMABLE_NAME)])

    def test_refuse_links_rejects_a_symlinked_target(self) -> None:
        with (
            mock.patch.object(Path, "is_symlink", return_value=True),
            self.assertRaisesRegex(CaptureError, "symbolic link"),
        ):
            cs_capture._refuse_links(self.dest)

    def test_read_source_refuses_unsafe_names_without_opening(self) -> None:
        self.assertEqual(
            cs_capture._read_source(Path("c\x1b[2J.ips")), cs_capture.UNSAFE_NAME
        )


if __name__ == "__main__":
    unittest.main()

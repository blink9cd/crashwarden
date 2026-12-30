"""Tests for dp_flatten: a nested copy flattened into a destination, never overwriting.

Every tree is built in a temporary folder; the file contents are invented bytes.
"""

from __future__ import annotations

import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _dp_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import dp_flatten  # puts the shared libraries on sys.path, so it comes before them
from hypothesis import given, settings
from hypothesis import strategies as st

import atomic_write  # findable only once dp_flatten is imported

#: Checked off Windows only, where `os.geteuid` exists; mypy narrows on the platform test.
_IS_ROOT = sys.platform != "win32" and os.geteuid() == 0

MTIME = 1_600_000_000


def _write(path: Path, data: bytes) -> Path:
    """Write `data` at `path`, making its folders, with a fixed modification time."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    os.utime(path, (MTIME, MTIME))
    return path


def _contents(folder: Path) -> dict[str, bytes]:
    """Every regular file directly in `folder`, by name."""
    return {
        entry.name: entry.read_bytes()
        for entry in folder.iterdir()
        if entry.is_file() and not entry.is_symlink()
    }


class CandidateNamesTest(unittest.TestCase):
    """candidate_names: crashkeep's suffix rule."""

    def test_the_suffix_goes_before_the_extension(self) -> None:
        names = dp_flatten.candidate_names("a.b.ips")
        self.assertEqual(
            [next(names) for _ in range(3)], ["a.b.ips", "a.b.1.ips", "a.b.2.ips"]
        )

    def test_a_name_without_an_extension_takes_the_suffix_last(self) -> None:
        for name in ("plain", ".hidden"):
            with self.subTest(name):
                names = dp_flatten.candidate_names(name)
                self.assertEqual([next(names), next(names)], [name, f"{name}.1"])

    def test_the_names_are_bounded(self) -> None:
        self.assertEqual(
            len(list(dp_flatten.candidate_names("x.ips"))), dp_flatten.MAX_SAME_NAME
        )


class FlattenTest(unittest.TestCase):
    """flatten_tree against temporary copy and destination folders."""

    def setUp(self) -> None:
        """An empty copy folder and an empty destination."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.copy = self.root / "copy"
        self.dest = self.root / "dest"
        self.copy.mkdir()
        self.dest.mkdir()

    def flatten(self) -> dp_flatten.FlattenResult:
        """Flatten this test's copy into its destination."""
        return dp_flatten.flatten_tree(self.copy, self.dest)

    def test_nested_files_land_flat_private_with_their_mtime(self) -> None:
        _write(self.copy / "top.ips", b"1")
        _write(self.copy / "Retired" / "old.ips", b"2")
        _write(self.copy / "Panics" / "deep" / "p.panic", b"3")
        result = self.flatten()
        self.assertEqual(result, dp_flatten.FlattenResult(3, 0, 0, ()))
        self.assertEqual(
            _contents(self.dest), {"top.ips": b"1", "old.ips": b"2", "p.panic": b"3"}
        )
        info = os.stat(self.dest / "old.ips")
        self.assertEqual(stat.S_IMODE(info.st_mode), 0o600)
        self.assertEqual(int(info.st_mtime), MTIME)

    def test_a_second_run_adds_nothing(self) -> None:
        _write(self.copy / "a.ips", b"1")
        _write(self.copy / "sub" / "a.ips", b"2")
        self.flatten()
        self.assertEqual(self.flatten(), dp_flatten.FlattenResult(0, 2, 0, ()))
        self.assertEqual(_contents(self.dest), {"a.ips": b"1", "a.1.ips": b"2"})

    def test_an_existing_file_is_never_overwritten(self) -> None:
        _write(self.dest / "a.ips", b"owner's")
        _write(self.copy / "a.ips", b"device's")
        self.assertEqual(self.flatten().added, 1)
        self.assertEqual(
            _contents(self.dest), {"a.ips": b"owner's", "a.1.ips": b"device's"}
        )

    def test_an_identical_existing_file_counts_as_present(self) -> None:
        _write(self.dest / "a.ips", b"same")
        _write(self.copy / "a.ips", b"same")
        self.assertEqual(self.flatten(), dp_flatten.FlattenResult(0, 1, 0, ()))

    def test_a_link_in_the_destination_is_a_taken_name_never_followed(self) -> None:
        outside = _write(self.root / "outside.ips", b"same")
        (self.dest / "a.ips").symlink_to(outside)
        _write(self.copy / "a.ips", b"same")
        self.assertEqual(self.flatten().added, 1)
        self.assertTrue((self.dest / "a.ips").is_symlink())
        self.assertEqual((self.dest / "a.1.ips").read_bytes(), b"same")

    def test_links_and_special_files_in_the_copy_are_skipped(self) -> None:
        # Skipped in the body, not by decorator, so mypy narrows past the platform test.
        if sys.platform == "win32":
            self.skipTest("Windows has no named pipes in the file system")
        target = _write(self.root / "elsewhere" / "secret.ips", b"x")
        (self.copy / "link.ips").symlink_to(target)
        (self.copy / "linkdir").symlink_to(target.parent)
        os.mkfifo(self.copy / "pipe")
        _write(self.copy / "real.ips", b"r")
        result = self.flatten()
        self.assertEqual(result, dp_flatten.FlattenResult(1, 0, 3, ()))
        self.assertEqual(_contents(self.dest), {"real.ips": b"r"})

    def test_stat_errors_during_walk_are_recorded_without_stopping(self) -> None:
        _write(self.copy / "bad_dir" / "nested.ips", b"hidden")
        _write(self.copy / "bad.ips", b"x")
        _write(self.copy / "good.ips", b"ok")
        real_is_symlink = Path.is_symlink
        real_is_regular = dp_flatten._is_regular

        def flaky_is_symlink(path: Path) -> bool:
            if path.name == "bad_dir":
                raise PermissionError(13, "Permission denied", str(path))
            return real_is_symlink(path)

        def flaky_is_regular(path: Path) -> bool:
            if path.name == "bad.ips":
                raise PermissionError(13, "Permission denied", str(path))
            return real_is_regular(path)

        with (
            mock.patch.object(
                Path, "is_symlink", autospec=True, side_effect=flaky_is_symlink
            ),
            mock.patch.object(dp_flatten, "_is_regular", side_effect=flaky_is_regular),
        ):
            result = self.flatten()
        self.assertEqual((result.added, result.present, result.skipped), (1, 0, 0))
        self.assertEqual(len(result.failures), 2)
        joined = "\n".join(result.failures)
        self.assertIn("bad_dir", joined)
        self.assertIn("bad.ips", joined)
        self.assertTrue(all("Permission denied" in msg for msg in result.failures))
        self.assertEqual(_contents(self.dest), {"good.ips": b"ok"})

    def test_an_oversized_file_fails_alone(self) -> None:
        _write(self.copy / "big.ips", b"12345")
        _write(self.copy / "small.ips", b"1")
        with mock.patch.object(dp_flatten, "MAX_FILE_BYTES", 2):
            result = self.flatten()
        self.assertEqual(result.added, 1)
        self.assertEqual(len(result.failures), 1)
        self.assertIn("big.ips", result.failures[0])

    def test_running_out_of_names_fails_that_file(self) -> None:
        _write(self.dest / "a.ips", b"1")
        _write(self.dest / "a.1.ips", b"2")
        _write(self.copy / "a.ips", b"3")
        with mock.patch.object(dp_flatten, "MAX_SAME_NAME", 2):
            result = self.flatten()
        self.assertEqual(result.added, 0)
        self.assertIn("already named a.ips", result.failures[0])

    def test_the_destination_is_listed_once_and_never_probed_per_name(self) -> None:
        _write(self.dest / "a.ips", b"old")
        _write(self.dest / "a.2.ips", b"older")
        for n in range(5):
            _write(self.copy / f"sub{n}" / "a.ips", f"new {n}".encode())
        real_listdir, real_lexists = os.listdir, os.path.lexists
        listed: list[Path] = []
        probed: list[Path] = []

        def listdir(path: Path) -> list[str]:
            listed.append(Path(path))
            return real_listdir(path)

        def lexists(path: Path) -> bool:
            probed.append(Path(path))
            return real_lexists(path)

        with (
            mock.patch.object(dp_flatten.os, "listdir", side_effect=listdir),
            mock.patch.object(dp_flatten.os.path, "lexists", side_effect=lexists),
        ):
            result = self.flatten()
        self.assertEqual(result, dp_flatten.FlattenResult(5, 0, 0, ()))
        self.assertEqual(listed.count(self.dest), 1)
        self.assertEqual([p for p in probed if p.parent == self.dest], [])
        # Never overwritten, the gap at a.1.ips filled first, then past a.2.ips.
        self.assertEqual(
            sorted(_contents(self.dest)),
            ["a.1.ips", "a.2.ips", "a.3.ips", "a.4.ips", "a.5.ips", "a.6.ips", "a.ips"],
        )
        self.assertEqual(_contents(self.dest)["a.2.ips"], b"older")

    def test_a_destination_that_cannot_be_listed_places_nothing(self) -> None:
        _write(self.copy / "a.ips", b"1")
        refused = PermissionError(13, "Permission denied", str(self.dest))
        with mock.patch.object(dp_flatten.os, "listdir", side_effect=refused):
            result = self.flatten()
        self.assertEqual((result.added, result.present), (0, 0))
        self.assertEqual(len(result.failures), 1)
        self.assertIn("Permission denied", result.failures[0])
        self.assertEqual(_contents(self.dest), {})

    def test_a_name_taken_during_the_write_is_checked_like_any_other(self) -> None:
        _write(self.copy / "a.ips", b"same")
        real = os.link

        def race(source: Path, target: Path) -> None:
            """Another writer lands the same bytes first, so the link is refused."""
            real(source, target)
            raise FileExistsError(17, "File exists", str(target))

        with mock.patch.object(os, "link", side_effect=race):
            self.assertEqual(self.flatten(), dp_flatten.FlattenResult(0, 1, 0, ()))
        self.assertEqual(_contents(self.dest), {"a.ips": b"same"})

    def test_a_name_taken_at_every_attempt_fails_that_file(self) -> None:
        _write(self.copy / "a.ips", b"mine")
        refused = FileExistsError(17, "File exists")
        with mock.patch.object(os, "link", side_effect=refused):
            result = self.flatten()
        self.assertEqual(result.added, 0)
        self.assertIn("taken during the write", result.failures[0])
        self.assertEqual(_contents(self.dest), {})
        self.assertEqual(self.leftovers(), [])

    def leftovers(self) -> list[str]:
        """Staging files left in the destination."""
        pattern = atomic_write.staging_name("*", "*")
        return [p.name for p in self.dest.iterdir() if p.match(pattern)]

    def test_a_failed_utime_places_nothing(self) -> None:
        _write(self.copy / "a.ips", b"1")
        broken = PermissionError(1, "Operation not permitted")
        with mock.patch.object(os, "utime", side_effect=broken):
            result = self.flatten()
        self.assertEqual(result.added, 0)
        self.assertIn("Operation not permitted", result.failures[0])
        self.assertEqual(list(self.dest.iterdir()), [])
        # The next run places it whole, with its time.
        self.assertEqual(self.flatten().added, 1)
        self.assertEqual(int(os.stat(self.dest / "a.ips").st_mtime), MTIME)

    def test_a_placed_file_has_its_mtime_when_it_first_appears(self) -> None:
        _write(self.copy / "a.ips", b"1")
        seen: list[int] = []
        real = os.link

        def watch(source: Path, target: Path) -> None:
            """Note the staged file's mtime at the moment it is linked into place."""
            seen.append(int(os.stat(source).st_mtime))
            real(source, target)

        with mock.patch.object(os, "link", side_effect=watch):
            self.assertEqual(self.flatten().added, 1)
        self.assertEqual(seen, [MTIME])

    def test_identical_bytes_past_a_gap_in_the_suffixes_count_as_present(
        self,
    ) -> None:
        _write(self.dest / "a.ips", b"1")
        _write(self.dest / "a.2.ips", b"3")
        _write(self.copy / "a.ips", b"3")
        self.assertEqual(self.flatten(), dp_flatten.FlattenResult(0, 1, 0, ()))
        self.assertEqual(_contents(self.dest), {"a.ips": b"1", "a.2.ips": b"3"})

    def test_a_new_file_takes_the_first_free_name_in_a_gap(self) -> None:
        _write(self.dest / "a.ips", b"1")
        _write(self.dest / "a.2.ips", b"3")
        _write(self.copy / "a.ips", b"4")
        self.assertEqual(self.flatten().added, 1)
        self.assertEqual((self.dest / "a.1.ips").read_bytes(), b"4")

    def test_an_existing_file_of_the_same_size_that_differs_is_kept(self) -> None:
        _write(self.dest / "a.ips", b"AA")
        _write(self.copy / "a.ips", b"BB")
        self.assertEqual(self.flatten().added, 1)
        self.assertEqual(_contents(self.dest), {"a.ips": b"AA", "a.1.ips": b"BB"})

    @unittest.skipIf(_IS_ROOT, "root reads a mode-000 file")
    def test_an_unreadable_file_and_folder_each_fail_alone(self) -> None:
        bad = _write(self.copy / "bad.ips", b"x")
        hidden = self.copy / "locked"
        _write(hidden / "inner.ips", b"y")
        _write(self.copy / "good.ips", b"g")
        bad.chmod(0)
        hidden.chmod(0)
        self.addCleanup(hidden.chmod, 0o700)
        result = self.flatten()
        self.assertEqual(result.added, 1)
        self.assertEqual(len(result.failures), 2)

    def test_a_synced_suffix_is_stripped_from_the_placed_name(self) -> None:
        # iOS marks a report a computer has synced `X.ips.synced`; crashkeep reads `.ips`.
        _write(self.copy / "Retired" / "a.ips.synced", b"1")
        self.assertEqual(self.flatten(), dp_flatten.FlattenResult(1, 0, 0, ()))
        self.assertEqual(_contents(self.dest), {"a.ips": b"1"})

    def test_a_stripped_name_with_identical_bytes_counts_as_present(self) -> None:
        _write(self.dest / "a.ips", b"same")
        _write(self.copy / "a.ips.synced", b"same")
        self.assertEqual(self.flatten(), dp_flatten.FlattenResult(0, 1, 0, ()))
        self.assertEqual(_contents(self.dest), {"a.ips": b"same"})

    def test_a_stripped_name_with_different_bytes_takes_a_suffix(self) -> None:
        _write(self.dest / "a.ips", b"owner's")
        _write(self.copy / "a.ips.synced", b"device's")
        self.assertEqual(self.flatten().added, 1)
        self.assertEqual(
            _contents(self.dest), {"a.ips": b"owner's", "a.1.ips": b"device's"}
        )

    def test_a_name_that_is_only_the_synced_suffix_is_kept(self) -> None:
        self.assertEqual(dp_flatten.placed_name(".synced"), ".synced")
        self.assertEqual(dp_flatten.placed_name("a.synced.ips"), "a.synced.ips")
        self.assertEqual(dp_flatten.placed_name("a.ips.synced"), "a.ips")

    def test_failure_lines_spell_out_control_characters(self) -> None:
        _write(self.copy / "a\x1bb.ips", b"12345")
        with mock.patch.object(dp_flatten, "MAX_FILE_BYTES", 2):
            result = self.flatten()
        self.assertNotIn("\x1b", result.failures[0])


#: Short names, so collisions across folders and with the destination are common.
_NAMES = st.sampled_from(["a.ips", "b.ips", "a", ".h", "c.panic"])
_FOLDERS = st.sampled_from(["", "Retired", "Panics", "Retired/x"])
_CONTENT = st.binary(min_size=0, max_size=4)


@settings(max_examples=60)
@given(
    tree=st.lists(st.tuples(_FOLDERS, _NAMES, _CONTENT), max_size=8),
    existing=st.dictionaries(_NAMES, _CONTENT, max_size=3),
)
def test_fuzz_flatten_tree(
    tree: list[tuple[str, str, bytes]], existing: dict[str, bytes]
) -> None:
    """Never overwrites; every source file's bytes end up present; a re-run adds nothing."""
    with tempfile.TemporaryDirectory() as tmp:
        copy, dest = Path(tmp, "copy"), Path(tmp, "dest")
        copy.mkdir()
        dest.mkdir()
        sources: dict[Path, bytes] = {}
        for folder, name, data in tree:
            path = copy / folder / name
            if path.parent.is_file() or path.is_dir():
                continue
            _write(path, data)
            sources[path] = data
        for name, data in existing.items():
            _write(dest / name, data)
        first = dp_flatten.flatten_tree(copy, dest)
        after = _contents(dest)
        assert not first.failures
        for name, data in existing.items():
            assert after[name] == data
        for path, data in sources.items():
            # Present by content, under its own name or one of that name's suffixed forms.
            allowed = set(dp_flatten.candidate_names(path.name))
            assert any(after[n] == data for n in allowed.intersection(after))
        second = dp_flatten.flatten_tree(copy, dest)
        assert second.added == 0
        assert _contents(dest) == after


class PropertyTest(unittest.TestCase):
    """Runs the module-level property under unittest."""

    def test_the_flatten_property(self) -> None:
        test_fuzz_flatten_tree()


if __name__ == "__main__":
    unittest.main()

"""mb_bundle: the build, the bundle it assembles, its Info.plist, and the identity's handling.

Every tool is a fake from `_mb_fixtures`, every path is under a temporary root, and the
signing identity is an invented one that must appear in no output. The generic steps'
own failures (a failed compile, codesign, an unwritable bundle, a refused setting, a
private folder) are tested in signed_app's suites, beside the code that holds them.
"""

from __future__ import annotations

import contextlib
import dataclasses
import os
import plistlib
import stat
import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mb_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import mb_bundle  # noqa: E402 - on sys.path once _mb_fixtures is imported
import menubar  # noqa: E402 - on sys.path once _mb_fixtures is imported

#: The Info.plist bytes the shipped layout builds, checked in so any change is seen.
_GOLDEN_PLIST = Path(__file__).resolve().parent / "golden" / "info_plist.xml"
#: The bundle folder's name.
_APP = "Crashwarden.app"


class BundleCase(unittest.TestCase):
    """A fresh kit per test, and an output folder under its root."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.out_dir = self.kit.home.parent / "out"
        self.out_dir.mkdir()

    def build(self, *, sign: bool = False) -> int:
        """Run the build command against the kit."""
        return mb_bundle.run_build(
            self.kit.host, self.kit.layout, self.out_dir, sign=sign
        )

    def assert_identity_hidden(self) -> None:
        """Neither the fake identity's name nor its team ID reached any output."""
        for secret in (fx.FAKE_IDENTITY, fx.FAKE_NAME, fx.FAKE_TEAM):
            self.assertNotIn(secret, self.kit.output())


class InfoPlistTest(BundleCase):
    """The Info.plist: a menu-bar app, and nothing it does not need."""

    def test_the_property_list_matches_the_golden_file(self) -> None:
        self.assertEqual(
            mb_bundle.info_plist(self.kit.layout), _GOLDEN_PLIST.read_bytes()
        )

    def test_the_property_list_holds_exactly_its_keys(self) -> None:
        layout = self.kit.layout
        self.assertEqual(
            plistlib.loads(mb_bundle.info_plist(layout)),
            {
                "CFBundleIdentifier": "local.crashwarden.menubar",
                "CFBundleName": "Crashwarden",
                "CFBundleDisplayName": "Crashwarden",
                "CFBundleExecutable": "crashwarden-menubar",
                "CFBundlePackageType": "APPL",
                "CFBundleShortVersionString": layout.version,
                "CFBundleVersion": layout.version,
                "LSMinimumSystemVersion": "14.0",
                # A menu-bar app: no Dock icon and no app menu.
                "LSUIElement": True,
            },
        )

    def test_no_apple_events_or_network_key(self) -> None:
        # The app sends no Apple event and opens no network connection, so it states
        # neither reason; one stated would be a prompt macOS could show for nothing.
        text = mb_bundle.info_plist(self.kit.layout).decode("utf-8")
        for key in (
            "NSAppleEventsUsageDescription",
            "NSAppTransportSecurity",
            "NSAllowsLocalNetworking",
            "NSLocalNetworkUsageDescription",
        ):
            with self.subTest(key=key):
                self.assertNotIn(key, text)


class BuildTest(BundleCase):
    """`build` compiles outside the checkout and assembles the bundle exactly."""

    def test_the_bundle_holds_the_executable_and_the_property_list(self) -> None:
        self.assertEqual(self.build(), 0)
        bundle = self.out_dir / _APP
        self.assertEqual((bundle / fx.EXECUTABLE).read_bytes(), fx.BUILT_BYTES)
        self.assertEqual(
            (bundle / "Contents" / "Info.plist").read_bytes(),
            _GOLDEN_PLIST.read_bytes(),
        )
        self.assertIn(str(bundle), self.kit.out.getvalue())
        self.assertEqual(self.kit.log, ["build"])

    def test_the_package_is_the_app_folder_beside_the_entry_script(self) -> None:
        self.build()
        swift = self.kit.tools.calls[0]
        package = Path(swift[swift.index("--package-path") + 1])
        self.assertEqual(package, self.kit.checkout / "crashwarden/menubar/app")

    def test_the_bin_path_is_asked_of_swift(self) -> None:
        self.build()
        self.assertIn("--show-bin-path", self.kit.tools.calls[1])

    def test_the_scratch_folder_is_private_and_in_the_data_folder(self) -> None:
        self.build()
        swift = self.kit.tools.calls[0]
        scratch = Path(swift[swift.index("--scratch-path") + 1])
        self.assertEqual(
            scratch, mb_bundle.scratch_path(self.kit.host, self.kit.layout)
        )
        self.assertEqual(scratch.parent, self.kit.paths.data_dir / ".scratch")
        for folder in (scratch.parent.parent, scratch.parent, scratch):
            with self.subTest(folder=folder):
                self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o700)

    def test_two_checkouts_scratch_apart(self) -> None:
        other = fx.make_kit(self)
        mine = mb_bundle.scratch_path(self.kit.host, self.kit.layout)
        theirs = mb_bundle.scratch_path(other.host, self.kit.layout)
        self.assertNotEqual(mine.name, theirs.name)

    def test_sign_signs_verifies_and_never_prints_the_identity(self) -> None:
        self.kit.write_identity()
        self.assertEqual(self.build(sign=True), 0)
        self.assertEqual(self.kit.log, ["build", "sign", "verify"])
        self.assertIn("signed and verified", self.kit.out.getvalue())
        self.assert_identity_hidden()

    def test_the_app_is_signed_with_the_hardened_runtime(self) -> None:
        # The loader then ignores DYLD_ variables and loads only Apple's or the app's
        # own team's libraries into the app.
        self.kit.write_identity()
        self.build(sign=True)
        (sign,) = [call for call in self.kit.tools.calls if "--sign" in call]
        self.assertIn("--options", sign)
        self.assertEqual(sign[sign.index("--options") + 1], "runtime")

    def test_the_verify_is_strict(self) -> None:
        self.kit.write_identity()
        self.build(sign=True)
        self.assertEqual(
            self.kit.tools.calls[-1][:3], ["codesign", "--verify", "--strict"]
        )

    def test_sign_without_a_setting_is_refused_before_building(self) -> None:
        with self.assertRaises(mb_bundle.Refused):
            self.build(sign=True)
        self.assertEqual(self.kit.log, [])


class SignableFolderTest(BundleCase):
    """With --sign, an output folder unsafe to sign in is refused before anything runs."""

    def assert_nothing_left(self) -> None:
        """No tool ran, no scratch folder was made, and the output folder holds nothing."""
        self.assertEqual(self.kit.log, [])
        scratch = mb_bundle.scratch_path(self.kit.host, self.kit.layout)
        self.assertFalse(scratch.parent.exists())
        if self.out_dir.exists():
            self.assertEqual(list(self.out_dir.iterdir()), [])

    def test_a_folder_others_may_write_is_refused_before_building(self) -> None:
        self.kit.write_identity()
        self.out_dir.chmod(0o775)
        with self.assertRaisesRegex(mb_bundle.Refused, "lets group or others write"):
            self.build(sign=True)
        self.assert_nothing_left()

    def test_a_folder_of_another_user_is_refused_before_building(self) -> None:
        # The suite cannot chown, so the running user is made someone else instead.
        self.kit.write_identity()
        other = self.out_dir.stat().st_uid + 1
        with (
            mock.patch.object(mb_bundle.app_bundle, "_running_uid", return_value=other),
            self.assertRaisesRegex(mb_bundle.Refused, "belongs to another user"),
        ):
            self.build(sign=True)
        self.assert_nothing_left()

    def test_a_missing_folder_is_made_private_and_the_build_goes_ahead(self) -> None:
        # Its missing parents are made as assemble makes them; the folder itself is 0700.
        self.kit.write_identity()
        self.out_dir.rmdir()
        self.out_dir = self.out_dir / "nested" / "out"
        self.assertEqual(self.build(sign=True), 0)
        self.assertEqual(stat.S_IMODE(self.out_dir.stat().st_mode), 0o700)
        self.assertTrue((self.out_dir / _APP).is_dir())
        self.assertEqual(self.kit.log, ["build", "sign", "verify"])

    def test_a_folder_that_cannot_be_made_is_a_build_failure(self) -> None:
        self.kit.write_identity()
        (self.out_dir / "file").write_bytes(b"")
        self.out_dir = self.out_dir / "file" / "out"
        with self.assertRaisesRegex(mb_bundle.BuildFailed, "could not make"):
            self.build(sign=True)
        self.assertEqual(self.kit.log, [])

    def test_an_existing_folder_keeps_its_mode(self) -> None:
        self.kit.write_identity()
        self.out_dir.chmod(0o755)
        self.assertEqual(self.build(sign=True), 0)
        self.assertEqual(stat.S_IMODE(self.out_dir.stat().st_mode), 0o755)

    def test_an_unsigned_build_does_not_judge_the_folder(self) -> None:
        self.out_dir.chmod(0o775)
        self.assertEqual(self.build(), 0)
        self.assertEqual(self.kit.log, ["build"])


class ResolvedFolderTest(BundleCase):
    """Security round two: the output folder is made absolute, resolved, and kept.

    M1: the bundle is assembled and signed in the folder the check judged, so a link
    swapped after it leads nowhere. L1: a relative --out is made absolute against the
    working folder, not judged in one folder and signed from another. L4: a folder made
    here is chmodded through a descriptor that never follows a link swapped in.
    """

    def signed_paths(self) -> list[str]:
        """The bundle path each codesign call was handed, in call order."""
        return [call[-1] for call in self.kit.tools.calls if call[0] == "codesign"]

    def test_a_link_swapped_during_the_build_does_not_move_the_bundle(self) -> None:
        self.kit.write_identity()
        link = self.out_dir.parent / "link"
        link.symlink_to(self.out_dir)
        planted = self.out_dir.parent / "planted"
        planted.mkdir()
        real_run = self.kit.tools.run

        def swap_on_build(
            argv: Sequence[str], *, cwd: Path, timeout: float
        ) -> subprocess.CompletedProcess[str]:
            # The swap lands after the folder check and before assembly.
            if argv[0] == "swift" and link.is_symlink():
                link.unlink()
                link.symlink_to(planted)
            return real_run(argv, cwd=cwd, timeout=timeout)

        self.kit.host = dataclasses.replace(self.kit.host, run=swap_on_build)
        self.out_dir = link
        self.assertEqual(self.build(sign=True), 0)
        built = self.out_dir.parent / "out" / _APP
        self.assertTrue(built.is_dir())
        self.assertEqual(list(planted.iterdir()), [])
        self.assertEqual(self.signed_paths(), [str(built)] * 2)

    def test_a_relative_out_is_built_and_signed_in_the_working_folder(self) -> None:
        self.kit.write_identity()
        built = self.out_dir / _APP
        with contextlib.chdir(self.out_dir.parent):
            code = menubar.main(
                ["--mode", "build", "--out", "out", "--sign"],
                host=self.kit.host,
                env={},
            )
        self.assertEqual(code, 0)
        self.assertIn(f"built {built},", self.kit.out.getvalue())
        self.assertEqual(self.signed_paths(), [str(built)] * 2)

    def test_a_relative_out_unsigned_is_reported_absolute(self) -> None:
        with contextlib.chdir(self.out_dir.parent):
            bundle = mb_bundle.build_bundle(
                self.kit.host, self.kit.layout, Path("out"), None
            )
        self.assertEqual(bundle, self.out_dir / _APP)

    def test_a_link_swapped_in_after_the_mkdir_is_never_chmodded(self) -> None:
        self.kit.write_identity()
        victim = self.out_dir.parent / "victim"
        victim.mkdir()
        victim.chmod(0o755)
        self.out_dir.rmdir()
        made = self.out_dir
        real_mkdir = Path.mkdir

        def mkdir_then_swap(
            path: Path, mode: int = 0o777, parents: bool = False, exist_ok: bool = False
        ) -> None:
            real_mkdir(path, mode=mode, parents=parents, exist_ok=exist_ok)
            if path == made:
                os.rmdir(path)
                os.symlink(victim, path)

        with (
            mock.patch.object(Path, "mkdir", mkdir_then_swap),
            self.assertRaisesRegex(mb_bundle.BuildFailed, "could not make"),
        ):
            self.build(sign=True)
        self.assertEqual(stat.S_IMODE(victim.stat().st_mode), 0o755)
        self.assertEqual(self.kit.log, [])


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()

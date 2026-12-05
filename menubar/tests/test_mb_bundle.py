"""mb_bundle: the tray's package and options, and the Info.plist and signature they make.

Every tool is a fake from `_mb_fixtures`, every path is under a temporary root, and the
signing identity is an invented one. The build's own steps (the compile, the scratch
folder, the output folder's checks, the signature and its verify) are menubar_kit's and
signed_app's, tested in their suites beside the code that holds them; this suite holds
what the tray passes them.
"""

from __future__ import annotations

import plistlib
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mb_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import mb_bundle  # noqa: E402 - on sys.path once _mb_fixtures is imported
import mk_bundle  # noqa: E402 - on sys.path once _mb_fixtures is imported

#: The Info.plist bytes the shipped layout builds, checked in so any change is seen.
_GOLDEN_PLIST = Path(__file__).resolve().parent / "golden" / "info_plist.xml"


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

    def info_plist(self) -> bytes:
        """The Info.plist the tray's build writes, through the kit, with its options."""
        return mk_bundle.info_plist(self.kit.layout, mb_bundle.OPTIONS)


class InfoPlistTest(BundleCase):
    """The Info.plist: a menu-bar app with its icon, and nothing it does not need."""

    def test_the_property_list_matches_the_golden_file(self) -> None:
        self.assertEqual(self.info_plist(), _GOLDEN_PLIST.read_bytes())

    def test_the_property_list_holds_exactly_its_keys(self) -> None:
        layout = self.kit.layout
        self.assertEqual(
            plistlib.loads(self.info_plist()),
            {
                "CFBundleIdentifier": "local.crashwarden.menubar",
                "CFBundleName": "Crashwarden",
                "CFBundleDisplayName": "Crashwarden",
                "CFBundleExecutable": "crashwarden-menubar",
                "CFBundleIconFile": "AppIcon",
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
        text = self.info_plist().decode("utf-8")
        for key in (
            "NSAppleEventsUsageDescription",
            "NSAppTransportSecurity",
            "NSAllowsLocalNetworking",
            "NSLocalNetworkUsageDescription",
        ):
            with self.subTest(key=key):
                self.assertNotIn(key, text)


class BuildTest(BundleCase):
    """`build` compiles the tray's package and signs it with the hardened runtime."""

    @unittest.skipIf(sys.platform == "win32", "menubar build needs POSIX make_private")
    def test_the_package_is_the_app_folder_beside_the_entry_script(self) -> None:
        self.build()
        swift = self.kit.tools.calls[0]
        package = Path(swift[swift.index("--package-path") + 1])
        self.assertEqual(package, self.kit.checkout / "crashwarden/menubar/app")

    @unittest.skipIf(sys.platform == "win32", "menubar build needs POSIX make_private")
    def test_the_app_is_signed_with_the_hardened_runtime(self) -> None:
        # The loader then ignores DYLD_ variables and loads only Apple's or the app's
        # own team's libraries into the app.
        self.kit.write_identity()
        self.build(sign=True)
        (sign,) = [call for call in self.kit.tools.calls if "--sign" in call]
        self.assertIn("--options", sign)
        self.assertEqual(sign[sign.index("--options") + 1], "runtime")

    def test_the_options_ask_for_the_hardened_runtime(self) -> None:
        self.assertTrue(mb_bundle.OPTIONS.hardened_runtime)


class IconTest(BundleCase):
    """The bundle's icon: both committed drawings, rendered in the scratch folder."""

    def test_the_drawings_are_the_committed_ones(self) -> None:
        folder = Path(mb_bundle.__file__).resolve().parents[1] / "icon"
        self.assertEqual(mb_bundle.ICON_DIR, folder)
        self.assertTrue(mb_bundle.LARGE_ICON.is_file())
        self.assertTrue(mb_bundle.SMALL_ICON.is_file())

    @unittest.skipIf(sys.platform == "win32", "menubar build needs POSIX make_private")
    def test_the_build_renders_both_and_bundles_the_icon(self) -> None:
        assert self.kit.icon_tools is not None
        self.assertEqual(self.build(), 0)
        rendered = [
            c[1] for c in self.kit.icon_tools.calls if c[0].endswith("inkscape")
        ]
        self.assertEqual(
            rendered, [str(mb_bundle.LARGE_ICON), str(mb_bundle.SMALL_ICON)]
        )
        icns = (
            self.out_dir / self.kit.layout.app_name / "Contents/Resources/AppIcon.icns"
        )
        self.assertEqual(icns.read_bytes(), b"iconutil output\n")

    @unittest.skipIf(sys.platform == "win32", "menubar build needs POSIX make_private")
    def test_a_failed_render_is_a_build_failure_naming_the_tool(self) -> None:
        assert self.kit.icon_tools is not None
        self.kit.icon_tools.fail("inkscape")
        with self.assertRaises(mk_bundle.BuildFailed) as caught:
            self.build()
        self.assertIn("inkscape", str(caught.exception))


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()

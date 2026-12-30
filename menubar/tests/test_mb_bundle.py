"""mb_bundle: the tray's package and options, and the Info.plist and signature they make.

Every tool is a fake from `_mb_fixtures`, every path is under a temporary root, and the
signing identity is an invented one. The build's own steps (the compile, the scratch
folder, the output folder's checks, the signature and its verify) are menubar_kit's and
signed_app's, tested in their suites beside the code that holds them; this suite holds
what the tray passes them.
"""

from __future__ import annotations

import json
import plistlib
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mb_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import mb_bundle  # noqa: E402 - on sys.path once _mb_fixtures is imported
import menubar  # noqa: E402 - on sys.path once _mb_fixtures is imported
import mb_portable  # noqa: E402 - as above
import mk_bundle  # noqa: E402 - on sys.path once _mb_fixtures is imported
import sa_notarize  # noqa: E402 - on sys.path once _mb_fixtures is imported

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
                "CFBundleURLTypes": [
                    {
                        "CFBundleURLName": "local.crashwarden.menubar",
                        "CFBundleURLSchemes": ["crashwarden"],
                    }
                ],
                "CFBundleVersion": layout.version,
                "LSMinimumSystemVersion": "14.0",
                # A menu-bar app: no Dock icon and no app menu.
                "LSUIElement": True,
            },
        )

    def test_registers_crashwarden_url_scheme(self) -> None:
        info = plistlib.loads(self.info_plist())
        self.assertEqual(
            info.get("CFBundleURLTypes"),
            [
                {
                    "CFBundleURLName": "local.crashwarden.menubar",
                    "CFBundleURLSchemes": ["crashwarden"],
                }
            ],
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
    """The bundle's icon: prebuilt beside the drawings, with SVG fallback when absent."""

    def test_the_drawings_and_prebuilt_icns_are_committed(self) -> None:
        folder = Path(mb_bundle.__file__).resolve().parents[1] / "icon"
        self.assertEqual(mb_bundle.ICON_DIR, folder)
        self.assertTrue(mb_bundle.LARGE_ICON.is_file())
        self.assertTrue(mb_bundle.SMALL_ICON.is_file())
        self.assertTrue((mb_bundle.ICON_DIR / "AppIcon.icns").is_file())

    @unittest.skipIf(sys.platform == "win32", "menubar build needs POSIX make_private")
    def test_the_build_copies_the_prebuilt_icon_without_inkscape(self) -> None:
        assert self.kit.icon_tools is not None
        self.assertEqual(self.build(), 0)
        self.assertEqual(self.kit.icon_tools.calls, [])
        icns = (
            self.out_dir / self.kit.layout.app_name / "Contents/Resources/AppIcon.icns"
        )
        self.assertEqual(
            icns.read_bytes(), (mb_bundle.ICON_DIR / "AppIcon.icns").read_bytes()
        )

    @unittest.skipIf(sys.platform == "win32", "menubar build needs POSIX make_private")
    def test_the_build_renders_both_when_no_prebuilt_icns_exists(self) -> None:
        assert self.kit.icon_tools is not None
        with tempfile.TemporaryDirectory() as tmp:
            large = Path(tmp) / mb_bundle.LARGE_ICON.name
            small = Path(tmp) / mb_bundle.SMALL_ICON.name
            shutil.copyfile(mb_bundle.LARGE_ICON, large)
            shutil.copyfile(mb_bundle.SMALL_ICON, small)
            with (
                mock.patch.object(mb_bundle, "LARGE_ICON", large),
                mock.patch.object(mb_bundle, "SMALL_ICON", small),
            ):
                self.assertEqual(self.build(), 0)
        rendered = [
            c[1] for c in self.kit.icon_tools.calls if c[0].endswith("inkscape")
        ]
        self.assertEqual(rendered, [str(large), str(small)])
        icns = (
            self.out_dir / self.kit.layout.app_name / "Contents/Resources/AppIcon.icns"
        )
        self.assertEqual(icns.read_bytes(), b"iconutil output\n")

    @unittest.skipIf(sys.platform == "win32", "menubar build needs POSIX make_private")
    def test_a_failed_render_is_a_build_failure_naming_the_tool(self) -> None:
        assert self.kit.icon_tools is not None
        self.kit.icon_tools.fail("inkscape")
        with tempfile.TemporaryDirectory() as tmp:
            large = Path(tmp) / mb_bundle.LARGE_ICON.name
            small = Path(tmp) / mb_bundle.SMALL_ICON.name
            shutil.copyfile(mb_bundle.LARGE_ICON, large)
            shutil.copyfile(mb_bundle.SMALL_ICON, small)
            with (
                mock.patch.object(mb_bundle, "LARGE_ICON", large),
                mock.patch.object(mb_bundle, "SMALL_ICON", small),
                self.assertRaises(mk_bundle.BuildFailed) as caught,
            ):
                self.build()
        self.assertIn("inkscape", str(caught.exception))


class TriageWebResourcesTest(BundleCase):
    """The bundle carries `page-app.json` and the staged triage web assets."""

    @unittest.skipIf(sys.platform == "win32", "menubar build needs POSIX make_private")
    def test_build_bundles_page_app_settings_and_web_assets(self) -> None:
        self.assertEqual(self.build(), 0)
        res = self.out_dir / self.kit.layout.app_name / "Contents/Resources"
        settings_path = res / "page-app.json"
        self.assertTrue(settings_path.is_file())
        settings = json.loads(settings_path.read_text(encoding="utf-8"))
        self.assertEqual(settings["name"], "crashwarden")
        self.assertEqual(settings["open_file_extensions"], [".html"])
        self.assertEqual(
            set(settings["actions"]),
            {
                "load",
                "detail",
                "record",
                "scrub-excerpt",
                "reinstall-crashkeep",
                "capture",
                "record-bucket",
                "ledger-view",
                "ledger-sync",
                "confirm-sourcewarden",
                "doctor",
                "init-setup",
                "devices",
                "device-add",
                "device-rename",
                "device-remove",
                "device-switch",
                "device-pull",
                "setup-state",
                "install-agent",
                "reinstall-agent",
                "uninstall-agent",
                "save-config",
            },
        )
        for name, spec in settings["actions"].items():
            self.assertEqual(spec["command"][0], "{python}")
            self.assertEqual(spec["command"][-1], "{request}")
            self.assertIn("triage-action", spec["command"])
            expected_timeout = {
                "load": 280,
                "record": 430,
                "record-bucket": 430,
                "scrub-excerpt": 130,
                "doctor": 130,
                "reinstall-crashkeep": 780,
                "devices": 270,
                "device-add": 710,
                "device-pull": 640,
                "setup-state": 415,
                "install-agent": 1475,
                "reinstall-agent": 915,
                "uninstall-agent": 535,
                "save-config": 990,
            }.get(name, 70)
            self.assertEqual(spec["timeout_seconds"], expected_timeout)

        web_dir = res / "web"
        for name in (
            "index.html",
            "styles.css",
            "panels.css",
            "app.js",
            "clipboard.js",
            "triage_panels.js",
            "triage_state.js",
            "devices_panel.js",
            "devices_rows.js",
            "devices_state.js",
            "setup_state.js",
            "setup_panel.js",
            "slow_calls.js",
        ):
            self.assertTrue((web_dir / name).is_file(), f"missing {name}")
        for excluded in (
            "package.json",
            "app.test.js",
            "devices.test.js",
            "devices_fakes.js",
            "tsconfig.json",
        ):
            self.assertFalse((web_dir / excluded).exists(), f"unexpected {excluded}")

    def test_page_app_settings_uses_current_interpreter(self) -> None:
        doc = mb_bundle.page_app_settings(self.kit.host)
        self.assertEqual(doc["python"], sys.executable)

    def test_portable_page_app_settings_omits_machine_paths(self) -> None:
        doc = mb_bundle.page_app_settings(self.kit.host, portable_formula="crashwarden")
        self.assertNotIn("python", doc)
        self.assertEqual(
            doc["homebrew"],
            {
                "formula": "crashwarden",
                "python_rel": mb_portable.PORTABLE_PYTHON_REL,
                "root_rel": mb_portable.PORTABLE_ROOT_REL,
            },
        )
        actions = doc["actions"]
        assert isinstance(actions, dict)
        for spec in actions.values():
            self.assertEqual(spec["command"][0], "{python}")
            self.assertEqual(spec["command"][1], mb_bundle.PORTABLE_PAGE_APP_SCRIPT)
            self.assertNotIn(str(self.kit.host.script), spec["command"])
        for bad in ("foo_bar", "foo.bar", "foo--bar", "foo-", "1tool"):
            with self.subTest(bad=bad), self.assertRaises(mk_bundle.Refused):
                mb_bundle.page_app_settings(self.kit.host, portable_formula=bad)

    @unittest.skipIf(sys.platform == "win32", "menubar build needs POSIX make_private")
    def test_portable_build_writes_portable_resources_and_notarizes(self) -> None:
        self.kit.write_identity()
        fake_result = sa_notarize.NotarizeResult(
            zip_path=self.out_dir / f"{self.kit.layout.app_name}.zip",
            sha256="c" * 64,
            submission_id="sub-789",
        )
        with mock.patch.object(
            sa_notarize, "notarize_bundle", return_value=fake_result
        ) as mocked:
            code = mb_bundle.run_build(
                self.kit.host,
                self.kit.layout,
                self.out_dir,
                sign=True,
                portable_formula="crashwarden",
                secure_timestamp=True,
                notarize_profile="release-profile",
            )
        self.assertEqual(code, 0)
        res = self.out_dir / self.kit.layout.app_name / "Contents" / "Resources"
        page_doc = json.loads((res / "page-app.json").read_text(encoding="utf-8"))
        self.assertNotIn("python", page_doc)
        self.assertEqual(page_doc["homebrew"]["formula"], "crashwarden")
        runtime_doc = json.loads(
            (res / mk_bundle.HOMEBREW_RUNTIME_RESOURCE).read_text(encoding="utf-8")
        )
        self.assertEqual(
            runtime_doc,
            {
                "formula": "crashwarden",
                "python_rel": mb_portable.PORTABLE_PYTHON_REL,
                "script_rel": mb_portable.PORTABLE_SCRIPT_REL,
                "scripts": {
                    "crashkeep": mb_portable.PORTABLE_CRASHKEEP_REL,
                    "crashsieve": mb_portable.PORTABLE_CRASHSIEVE_REL,
                    "devicepull": mb_portable.PORTABLE_DEVICEPULL_REL,
                },
            },
        )
        (sign_call,) = [c for c in self.kit.tools.calls if "--sign" in c]
        self.assertIn("--timestamp", sign_call)
        mocked.assert_called_once()
        self.assertIn("notarized", self.kit.out.getvalue())

    @unittest.skipIf(sys.platform == "win32", "menubar build needs POSIX make_private")
    def test_notarize_requires_sign_and_secure_timestamp(self) -> None:
        with self.assertRaises(mk_bundle.Refused):
            mb_bundle.run_build(
                self.kit.host,
                self.kit.layout,
                self.out_dir,
                sign=False,
                secure_timestamp=True,
                notarize_profile="release-profile",
            )
        with self.assertRaises(mk_bundle.Refused):
            mb_bundle.run_build(
                self.kit.host,
                self.kit.layout,
                self.out_dir,
                sign=True,
                secure_timestamp=False,
                notarize_profile="release-profile",
            )
        with self.assertRaises(mk_bundle.Refused):
            mb_bundle.run_build(
                self.kit.host,
                self.kit.layout,
                self.out_dir,
                sign=True,
                secure_timestamp=True,
                notarize_profile="-bad-profile",
            )
        self.assertEqual(self.kit.tools.calls, [])


class PortableBuildCliTest(BundleCase):
    """Verify portable build CLI flags pair cleanly and forward to `mb_bundle`."""

    def test_portable_flags_forbidden_outside_build_and_notarize_requires_sign(
        self,
    ) -> None:
        out = str(self.kit.home / "out")
        for argv in (
            ["--mode", "version", "--portable-formula", "crashwarden"],
            ["--mode", "version", "--secure-timestamp"],
            ["--mode", "version", "--notarize-profile", "prof"],
            ["--mode", "version", "--signing-config", "release.toml"],
            [
                "--mode",
                "build",
                "--out",
                out,
                "--secure-timestamp",
                "--notarize-profile",
                "prof",
            ],
            ["--mode", "build", "--out", out, "--sign", "--notarize-profile", "prof"],
        ):
            with self.subTest(argv=argv):
                self.assertEqual(menubar.main(argv, host=self.kit.host, env={}), 2)

    @unittest.skipIf(sys.platform == "win32", "menubar build needs POSIX make_private")
    def test_portable_build_cli_dispatches_options(self) -> None:
        out = self.kit.home / "portable-out"
        with mock.patch("mb_bundle.run_build", return_value=0) as mocked:
            rc = menubar.main(
                [
                    "--mode",
                    "build",
                    "--out",
                    str(out),
                    "--sign",
                    "--portable-formula",
                    "crashwarden",
                    "--secure-timestamp",
                    "--notarize-profile",
                    "release-profile",
                ],
                host=self.kit.host,
                env={},
            )
        self.assertEqual(rc, 0)
        self.assertEqual(mocked.call_args.kwargs["portable_formula"], "crashwarden")
        self.assertTrue(mocked.call_args.kwargs["secure_timestamp"])
        self.assertEqual(mocked.call_args.kwargs["notarize_profile"], "release-profile")
        self.assertIsNone(mocked.call_args.kwargs["signing_config"])

    @unittest.skipIf(sys.platform == "win32", "menubar build needs POSIX make_private")
    def test_signing_config_names_the_identity_the_build_signs_with(self) -> None:
        self.kit.write_identity()
        release = self.kit.home / "release-signing.toml"
        release.write_bytes(b'identity = "Example Release Identity"\n')
        out = str(self.kit.home / "release-out")
        argv = ["--mode", "build", "--out", out, "--sign"]
        rc = menubar.main(
            [*argv, "--signing-config", str(release)], host=self.kit.host, env={}
        )
        self.assertEqual(rc, 0, self.kit.err.getvalue())
        (sign,) = [call for call in self.kit.tools.calls if "--sign" in call]
        self.assertIn("Example Release Identity", sign)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()

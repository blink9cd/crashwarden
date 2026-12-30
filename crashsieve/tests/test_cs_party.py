"""Tests for cs_party: 1st-party (Apple / Microsoft) vs 3rd-party classification."""

from __future__ import annotations

import unittest
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_party  # noqa: E402 - needs the library path installed above


class ClassifyPartyTest(unittest.TestCase):
    """`classify_party` classifies macOS/iOS, Windows, panic, and kernel dumps."""

    def test_kernel_panic_is_always_apple(self) -> None:
        self.assertEqual(cs_party.classify_party(is_panic=True), cs_party.APPLE)
        self.assertEqual(
            cs_party.classify_party(proc_path="/Applications/Foo.app", is_panic=True),
            cs_party.APPLE,
        )

    def test_windows_kernel_dump_is_always_microsoft(self) -> None:
        self.assertEqual(
            cs_party.classify_party(is_windows_kernel=True), cs_party.MICROSOFT
        )
        self.assertEqual(
            cs_party.classify_party(
                proc_path=r"C:\Program Files\Acme\app.exe", is_windows_kernel=True
            ),
            cs_party.MICROSOFT,
        )

    def test_windows_paths(self) -> None:
        microsoft_paths = (
            r"C:\Windows\System32\svchost.exe",
            r"\\?\C:\Windows\System32\svchost.exe",
            "//?/C:/Windows/System32/cmd.exe",
            r"D:\Windows\System32\cmd.exe",
            "c:/windows/explorer.exe",
            r"\SystemRoot\System32\csrss.exe",
            r"C:\Program Files\WindowsApps\Microsoft.WindowsTerminal_1.0\wt.exe",
            r"\Program Files\WindowsApps\Microsoft.Paint_1.0\mspaint.exe",
        )
        for path in microsoft_paths:
            with self.subTest(path=path):
                self.assertEqual(
                    cs_party.classify_party(proc_path=path, is_windows=True),
                    cs_party.MICROSOFT,
                )
        third_party_paths = (
            r"C:\Program Files\Acme\widget.exe",
            r"D:\Apps\microsoft.fake\app.exe",
            r"C:\Program Files\Acme\microsoft.helper.exe",
            r"C:\temp\c:\windows\fake.exe",
            r"D:\Games\Sample\game.exe",
            "",
        )
        for path in third_party_paths:
            with self.subTest(path=path):
                self.assertEqual(
                    cs_party.classify_party(proc_path=path, is_windows=True),
                    cs_party.THIRD_PARTY,
                )

    def test_apple_bundle_id_and_system_paths(self) -> None:
        apple_cases = (
            ("", "com.apple.Safari"),
            ("", "COM.APPLE.WebKit.WebContent"),
            ("/System/Library/CoreServices/Finder.app/Contents/MacOS/Finder", ""),
            ("/system/library/coreservices/Finder.app/Contents/MacOS/Finder", ""),
            ("/usr/libexec/opendirectoryd", ""),
            ("/Library/Apple/System/Library/CoreServices/XProtect.app", ""),
            ("/LIBRARY/APPLE/usr/bin/tool", ""),
            ("/sbin/launchd", ""),
            ("/bin/zsh", ""),
            ("/private/preboot/Cryptexes/OS/System/Library/Frameworks/foo", ""),
        )
        for proc_path, bundle_id in apple_cases:
            with self.subTest(proc_path=proc_path, bundle_id=bundle_id):
                self.assertEqual(
                    cs_party.classify_party(proc_path=proc_path, bundle_id=bundle_id),
                    cs_party.APPLE,
                )

    def test_third_party_macos_paths_including_usr_local(self) -> None:
        third_party_cases = (
            ("/usr/local/bin/sampletool", ""),
            ("/USR/LOCAL/bin/sampletool", "com.apple.spoof"),
            ("/usr/local/bin/helper", "com.apple.internal.helper"),
            ("/System/Volumes/Data/Applications/Widget.app/Contents/MacOS/Widget", ""),
            ("/system/volumes/data/Applications/Widget.app", "com.apple.spoof"),
            ("/System/Volumes/Data/Users/alice/app", "com.apple.spoof"),
            ("/opt/homebrew/bin/python3", ""),
            ("/Applications/Widget.app/Contents/MacOS/Widget", "com.example.widget"),
            ("", "com.example.app"),
            ("", ""),
        )
        for proc_path, bundle_id in third_party_cases:
            with self.subTest(proc_path=proc_path, bundle_id=bundle_id):
                self.assertEqual(
                    cs_party.classify_party(proc_path=proc_path, bundle_id=bundle_id),
                    cs_party.THIRD_PARTY,
                )


class HelpersTest(unittest.TestCase):
    """`is_first_party`, `party_label`, and `party_rank`."""

    def test_is_first_party(self) -> None:
        self.assertTrue(cs_party.is_first_party(cs_party.APPLE))
        self.assertTrue(cs_party.is_first_party(cs_party.MICROSOFT))
        self.assertFalse(cs_party.is_first_party(cs_party.THIRD_PARTY))
        self.assertFalse(cs_party.is_first_party("unknown"))

    def test_party_label(self) -> None:
        self.assertEqual(cs_party.party_label(cs_party.APPLE), "1st-party (Apple)")
        self.assertEqual(
            cs_party.party_label(cs_party.MICROSOFT), "1st-party (Microsoft)"
        )
        self.assertEqual(cs_party.party_label(cs_party.THIRD_PARTY), "3rd-party")
        self.assertEqual(cs_party.party_label("unknown"), "3rd-party")

    def test_party_rank(self) -> None:
        self.assertEqual(cs_party.party_rank(cs_party.APPLE), 0)
        self.assertEqual(cs_party.party_rank(cs_party.MICROSOFT), 0)
        self.assertEqual(cs_party.party_rank(cs_party.THIRD_PARTY), 1)
        self.assertEqual(cs_party.party_rank("unknown"), 1)


if __name__ == "__main__":  # pragma: no cover - run under unittest discovery
    unittest.main()

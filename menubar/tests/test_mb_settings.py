"""mb_agent: the settings.json install writes, private, whole, and only once the app is in.

Every tool and launchd are fakes from `_mb_fixtures` and the home is a temporary folder,
so nothing here reaches the real launchd, ~/Library or state folder.
"""

from __future__ import annotations

import json
import stat
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mb_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import mb_agent  # noqa: E402 - on sys.path once _mb_fixtures is imported
import mk_agent  # noqa: E402 - on sys.path once _mb_fixtures is imported
import mk_bundle  # noqa: E402 - on sys.path once _mb_fixtures is imported

#: The page path an earlier install wrote, an invented one.
_OLD_PAGE = "/opt/sample/old/sweep.html"


class SettingsCase(unittest.TestCase):
    """A fresh kit per test, with a signing setting."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.kit.write_identity()

    def install(self, python: str | None = None, **env: str) -> int:
        """Run install against the kit, under the kit's interpreter by default."""
        chosen = str(self.kit.python) if python is None else python
        return mb_agent.install(self.kit.host, self.kit.layout, python=chosen, env=env)

    def settings(self) -> dict[str, object]:
        """The settings file install wrote."""
        document: dict[str, object] = json.loads(
            self.kit.paths.settings_file.read_text(encoding="utf-8")
        )
        return document


@unittest.skipIf(sys.platform == "win32", "menubar install needs POSIX make_private")
class SettingsKeysTest(SettingsCase):
    """The keys the app's `MenubarSettings` reads, each an absolute path."""

    def test_the_settings_name_every_file(self) -> None:
        self.install()
        self.assertEqual(self.settings(), self.kit.settings_document())

    def test_the_menubar_key_names_this_tools_own_script(self) -> None:
        # The app runs it with --mode disable and --mode enable to switch itself.
        self.install()
        self.assertEqual(self.settings()["menubar"], str(self.kit.host.script))

    def test_the_signer_is_pinned_by_its_designated_requirement(self) -> None:
        # Read from the staged bundle once it is signed, so status can tell a bundle
        # re-signed by another identity from the one install put in place.
        self.install()
        self.assertEqual(self.settings()["requirement"], fx.FAKE_REQUIREMENT)
        display = [call for call in self.kit.tools.calls if "-d" in call]
        self.assertEqual(len(display), 1)
        self.assertIn(".staging-", display[0][-1])

    def test_a_requirement_codesign_cannot_give_fails_before_the_swap(self) -> None:
        self.kit.tools.display_rc = 1
        with self.assertRaises(mk_bundle.BuildFailed) as caught:
            self.install()
        self.assertIn("designated requirement", str(caught.exception))
        self.assertFalse(self.kit.paths.settings_file.exists())
        self.assertFalse(self.kit.paths.app_bundle.exists())

    def test_every_path_is_absolute(self) -> None:
        self.install()
        for key, value in self.settings().items():
            if key not in ("format", "requirement"):
                with self.subTest(key=key):
                    self.assertTrue(Path(str(value)).is_absolute())

    def test_the_interpreter_is_named_as_launched_never_resolved(self) -> None:
        # A venv's interpreter is a link; resolving it would lose the venv.
        link = self.kit.home / "venv-python"
        link.symlink_to(self.kit.python)
        self.install(str(link))
        self.assertEqual(self.settings()["python"], str(link))

    def test_the_state_files_follow_xdg_state_home(self) -> None:
        state = self.kit.home / "invented-state"
        self.install(XDG_STATE_HOME=str(state))
        self.assertEqual(
            self.settings()["waiting_file"], str(state / "crashwarden/waiting.json")
        )
        self.assertEqual(
            self.settings()["page_file"], str(state / "crashwarden/sweep.html")
        )


@unittest.skipIf(sys.platform == "win32", "menubar install needs POSIX make_private")
class DevicepullTest(SettingsCase):
    """devicepull is named only when its script and its config both exist."""

    def test_no_config_leaves_devicepull_out(self) -> None:
        self.kit.devicepull_config.unlink()
        self.install()
        self.assertNotIn("devicepull", self.settings())

    def test_no_script_leaves_devicepull_out(self) -> None:
        self.kit.devicepull.unlink()
        self.install()
        self.assertNotIn("devicepull", self.settings())

    def test_the_config_is_looked_for_under_xdg_config_home(self) -> None:
        self.kit.devicepull_config.unlink()
        config = self.kit.home / "invented-config"
        fx.touch(config / "crashwarden" / "devicepull.toml")
        self.install(XDG_CONFIG_HOME=str(config))
        self.assertEqual(self.settings()["devicepull"], str(self.kit.devicepull))


@unittest.skipIf(sys.platform == "win32", "menubar install needs POSIX make_private")
class SettingsWriteTest(SettingsCase):
    """The file is private, replaced atomically, and written after the swap."""

    def test_the_settings_file_and_its_folder_are_private(self) -> None:
        self.install()
        if sys.platform != "win32":
            mode = stat.S_IMODE(self.kit.paths.settings_file.stat().st_mode)
            self.assertEqual(mode, 0o600)
            folder = stat.S_IMODE(self.kit.paths.data_dir.stat().st_mode)
            self.assertEqual(folder, 0o700)

    def test_the_settings_are_replaced_atomically(self) -> None:
        self.kit.write_settings(page_file=_OLD_PAGE)
        with mock.patch.object(
            mk_agent.atomic_write,
            "replace_bytes",
            wraps=mk_agent.atomic_write.replace_bytes,
        ) as replace:
            self.install()
        settings_calls = [
            call
            for call in replace.call_args_list
            if call.args[0] == self.kit.paths.settings_file
        ]
        self.assertEqual(len(settings_calls), 1)
        self.assertEqual(settings_calls[0].kwargs["mode"], 0o600)
        self.assertNotEqual(self.settings()["page_file"], _OLD_PAGE)

    def test_the_settings_are_written_before_the_agent_loads(self) -> None:
        seen: list[bool] = []
        self.kit.launchd.on_bootstrap = lambda: seen.append(
            self.kit.paths.settings_file.is_file()
        )
        self.install()
        self.assertEqual(seen, [True])

    def test_a_failed_build_leaves_the_old_settings_alone(self) -> None:
        self.kit.write_settings(page_file=_OLD_PAGE)
        self.kit.tools.build_rc = 1
        with self.assertRaises(mk_bundle.BuildFailed):
            self.install()
        self.assertEqual(self.settings()["page_file"], _OLD_PAGE)

    def test_a_failed_swap_leaves_the_old_settings_alone(self) -> None:
        self.kit.install_app()
        self.kit.write_settings(page_file=_OLD_PAGE)

        def failing(_staged: Path, _final: Path) -> None:
            raise OSError("invented")

        with mock.patch.object(mk_agent, "swap_in", failing):
            with self.assertRaises(mk_bundle.BuildFailed):
                self.install()
        self.assertEqual(self.settings()["page_file"], _OLD_PAGE)

    def test_the_settings_are_written_once_the_new_app_is_in_place(self) -> None:
        self.kit.write_settings(page_file=_OLD_PAGE)
        seen: list[object] = []
        real_swap = mk_agent.swap_in

        def watched_swap(staged: Path, final: Path) -> None:
            seen.append(self.settings()["page_file"])
            real_swap(staged, final)

        with mock.patch.object(mk_agent, "swap_in", watched_swap):
            self.assertEqual(self.install(), 0)
        self.assertEqual(seen, [_OLD_PAGE])
        self.assertNotEqual(self.settings()["page_file"], _OLD_PAGE)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()

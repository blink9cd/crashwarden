"""mb_agent: install's refusals, what it hands menubar_kit's install, and uninstall.

Every tool and launchd are fakes from `_mb_fixtures`, and the home is a temporary
folder. Nothing here reaches the real launchd, the real ~/Library, or a real signing
identity. The install's own order of steps, its agent, its failures, its running
confirmation and its launch-constraint warning are the kit's, tested in its suites; the
settings install writes are `test_mb_settings`'s.
"""

from __future__ import annotations

import plistlib
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mb_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import mb_agent  # noqa: E402 - on sys.path once _mb_fixtures is imported
import mb_bundle  # noqa: E402 - on sys.path once _mb_fixtures is imported
import mb_layout  # noqa: E402 - on sys.path once _mb_fixtures is imported
import mk_agent  # noqa: E402 - on sys.path once _mb_fixtures is imported
import mk_bundle  # noqa: E402 - on sys.path once _mb_fixtures is imported


class AgentCase(unittest.TestCase):
    """A fresh kit per test, with a signing setting."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.kit.write_identity()

    def install(self, python: str | None = None, **env: str) -> int:
        """Run install against the kit, under the kit's interpreter by default."""
        chosen = str(self.kit.python) if python is None else python
        return mb_agent.install(self.kit.host, self.kit.layout, python=chosen, env=env)


class InstallRefusalTest(AgentCase):
    """What install refuses, before anything is built."""

    def test_a_linked_worktree_is_refused(self) -> None:
        self.kit.tools.git_dir = ".git/worktrees/lane"
        with self.assertRaises(mk_bundle.Refused) as caught:
            self.install()
        self.assertIn("linked git worktree", str(caught.exception))
        self.assertEqual(self.kit.log, ["git"])
        self.assertFalse(self.kit.paths.settings_file.exists())

    @unittest.skipIf(
        sys.platform == "win32", "menubar install needs POSIX make_private"
    )
    def test_a_folder_outside_every_repository_may_install(self) -> None:
        self.kit.tools.repos.clear()
        self.assertEqual(self.install(), 0)

    @unittest.skipIf(
        sys.platform == "win32", "menubar install needs POSIX make_private"
    )
    def test_no_signing_setting_falls_back_to_adhoc_with_warning(self) -> None:
        self.kit.paths.signing_config.unlink()
        self.assertEqual(self.install(), 0)
        (sign_call,) = [call for call in self.kit.tools.calls if "--sign" in call]
        self.assertEqual(sign_call[sign_call.index("--sign") + 1], "-")
        self.assertIn("ad-hoc", self.kit.err.getvalue())

    def test_a_malformed_signing_setting_is_refused_before_building(self) -> None:
        self.kit.paths.signing_config.write_text(
            "not toml = [\n", encoding="utf-8", newline="\n"
        )
        with self.assertRaises(mk_bundle.Refused):
            self.install()
        self.assertNotIn("build", self.kit.log)

    def test_a_relative_or_absent_interpreter_is_refused(self) -> None:
        for python in ("python3", "", str(self.kit.home / "absent-python")):
            with self.subTest(python=python):
                with self.assertRaises(mk_bundle.Refused) as caught:
                    self.install(python)
                self.assertIn("interpreter", str(caught.exception))
                self.assertIn(
                    "run install as <venv>/bin/python menubar/menubar.py --mode install",
                    str(caught.exception),
                )
        self.assertNotIn("build", self.kit.log)

    def test_a_missing_required_script_is_refused(self) -> None:
        for script in (self.kit.crashkeep, self.kit.crashsieve):
            with self.subTest(script=script.name):
                script.unlink()
                with self.assertRaises(mk_bundle.Refused) as caught:
                    self.install()
                self.assertIn(script.name, str(caught.exception))
                fx.touch(script)
        self.assertNotIn("build", self.kit.log)

    def test_a_relative_xdg_folder_is_refused(self) -> None:
        for name in ("XDG_STATE_HOME", "XDG_CONFIG_HOME"):
            with self.subTest(name=name):
                with self.assertRaises(mk_bundle.Refused) as caught:
                    self.install(**{name: "relative/folder"})
                self.assertEqual(
                    str(caught.exception),
                    f"{name} (relative/folder) is not an absolute path; "
                    "set it to one, or unset it",
                )
        self.assertNotIn("build", self.kit.log)

    def test_a_symlinked_settings_file_is_refused(self) -> None:
        # Writing through a planted link would replace a file outside the data folder.
        target = self.kit.home.parent / "outside.json"
        target.write_bytes(b"outside")
        link = self.kit.paths.settings_file
        link.parent.mkdir(parents=True)
        link.symlink_to(target)
        with self.assertRaises(mk_bundle.Refused) as caught:
            self.install()
        self.assertIn(str(link), str(caught.exception))
        self.assertNotIn("build", self.kit.log)
        self.assertNotIn("bootout", self.kit.log)
        self.assertTrue(link.is_symlink())
        self.assertEqual(link.resolve(), target.resolve())
        self.assertEqual(target.read_bytes(), b"outside")

    def test_an_absolute_xdg_folder_is_accepted(self) -> None:
        fallback = self.kit.home / "fallback"
        got = mb_agent._xdg_home(
            {"XDG_CONFIG_HOME": str(self.kit.home)}, "XDG_CONFIG_HOME", fallback
        )
        self.assertEqual(got, self.kit.home)

    def test_absent_and_plain_settings_files_are_not_refused_as_links(self) -> None:
        mb_agent._refuse_linked_settings(self.kit.paths)
        settings = self.kit.paths.settings_file
        settings.parent.mkdir(parents=True, exist_ok=True)
        settings.write_bytes(b"{}")
        mb_agent._refuse_linked_settings(self.kit.paths)


@unittest.skipIf(sys.platform == "win32", "menubar install needs POSIX make_private")
class InstallHandOffTest(AgentCase):
    """What the tray hands the kit's install."""

    def test_the_kit_installs_with_the_trays_spec(self) -> None:
        with mock.patch.object(
            mb_agent.mk_agent, "install_app", wraps=mk_agent.install_app
        ) as install_app:
            self.assertEqual(self.install(), 0)
        install_app.assert_called_once()
        package, spec = install_app.call_args.args[2:]
        self.assertEqual(package, self.kit.package)
        self.assertIs(spec.bundle, mb_bundle.OPTIONS)
        self.assertEqual(spec.stopped_note, mb_agent.STOPPED_NOTE)

    def test_the_settings_carry_the_staged_signer(self) -> None:
        self.assertEqual(self.install(), 0)
        written = mb_layout.parse_settings(self.kit.paths.settings_file.read_bytes())
        self.assertEqual(written.requirement, fx.FAKE_REQUIREMENT)

    def test_the_settings_are_private(self) -> None:
        self.install()
        self.assertEqual(self.kit.paths.settings_file.stat().st_mode & 0o777, 0o600)

    def test_the_agent_carries_the_xdg_variables(self) -> None:
        xdg = str(self.kit.home / "xdg")
        self.install(XDG_CONFIG_HOME=xdg)
        plist = plistlib.loads(self.kit.paths.launch_agent_plist.read_bytes())
        self.assertEqual(plist["EnvironmentVariables"]["XDG_CONFIG_HOME"], xdg)

    def test_the_build_is_hardened(self) -> None:
        self.install()
        (sign,) = [call for call in self.kit.tools.calls if "--sign" in call]
        self.assertEqual(sign[sign.index("--options") + 1], "runtime")

    def test_the_installed_bundle_carries_the_icon(self) -> None:
        self.assertEqual(self.install(), 0)
        contents = self.kit.paths.app_bundle / "Contents"
        self.assertTrue((contents / "Resources" / "AppIcon.icns").is_file())
        info = plistlib.loads((contents / "Info.plist").read_bytes())
        self.assertEqual(info["CFBundleIconFile"], "AppIcon")

    def test_a_failure_after_the_stop_names_it(self) -> None:
        self.kit.install_app()

        def failing(_staged: Path, _final: Path) -> None:
            raise OSError("invented")

        with (
            mock.patch.object(mk_agent, "swap_in", failing),
            self.assertRaises(mk_bundle.BuildFailed) as caught,
        ):
            self.install()
        self.assertIn(mb_agent.STOPPED_NOTE, str(caught.exception))


class UninstallTest(AgentCase):
    """uninstall unloads the agent and removes its plist; the app and settings stay."""

    def test_uninstall_keeps_the_app_and_the_settings(self) -> None:
        self.kit.install_app()
        mb_agent.uninstall(self.kit.host, self.kit.layout)
        self.assertNotIn(self.kit.layout.launchd_label, self.kit.launchd.loaded)
        self.assertFalse(self.kit.paths.launch_agent_plist.exists())
        self.assertTrue(self.kit.executable().is_file())
        self.assertTrue(self.kit.paths.settings_file.is_file())
        self.assertIn("kept", self.kit.out.getvalue())

    def test_uninstall_without_an_install_is_quiet_success(self) -> None:
        mb_agent.uninstall(self.kit.host, self.kit.layout)
        self.assertFalse(self.kit.paths.launch_agent_plist.exists())


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()

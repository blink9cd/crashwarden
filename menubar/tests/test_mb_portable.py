"""mb_portable: the triage window's files on a Homebrew install with no settings.json.

The fixture lays a formula out as Homebrew does, a versioned Cellar folder reached
through an `opt` link. By default the interpreter is named inside the Cellar, since
Homebrew's framework Python resolves the link it was launched through; a build that
does not resolve it names the `opt` path, and both must be recognized.
"""

from __future__ import annotations

import dataclasses
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mb_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import mb_portable  # noqa: E402 - on sys.path once _mb_fixtures is imported
from test_mb_triage import TriageCase, _cp  # noqa: E402 - as above


@unittest.skipIf(sys.platform == "win32", "a Homebrew install needs POSIX links")
class PortableCase(TriageCase):
    """A fake formula install, with the host's script inside its Cellar folder."""

    def setUp(self) -> None:
        super().setUp()
        brew = self.kit.home.parent / "brew"
        keg = brew / "Cellar" / "crashwarden" / "9.9.9"
        for name in ("menubar", "crashkeep", "crashsieve", "devicepull"):
            fx.touch(keg / "libexec" / name / f"{name}.py")
        fx.touch(keg / "libexec" / "venv" / "bin" / "python")
        (brew / "opt").mkdir()
        self.keg = keg
        self.opt = brew / "opt" / "crashwarden"
        self.opt.symlink_to(keg, target_is_directory=True)
        self.libexec = keg / "libexec"
        self.python = self.libexec / "venv" / "bin" / "python"
        script = (keg / "libexec" / "menubar" / "menubar.py").resolve()
        self.kit.host = dataclasses.replace(self.kit.host, script=script)
        self.launch_as(self.python)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("XDG_STATE_HOME", None)

    def launch_as(self, python: Path) -> None:
        """Run the rest of the test under `python`, as `sys.executable` reports it."""
        patched = mock.patch.object(sys, "executable", str(python))
        patched.start()
        self.addCleanup(patched.stop)


class NamedFilesTest(PortableCase):
    """Which files a formula install names, and what is not a formula install."""

    def test_every_script_is_named_beside_the_interpreter(self) -> None:
        named = mb_portable.named_files(self.kit.host)
        assert named is not None
        self.assertEqual(named.python, self.python)
        self.assertEqual(named.crashkeep, self.libexec / "crashkeep/crashkeep.py")
        self.assertEqual(named.crashsieve, self.libexec / "crashsieve/crashsieve.py")
        self.assertEqual(named.devicepull, self.libexec / "devicepull/devicepull.py")
        self.assertEqual(named.menubar, self.libexec / "menubar/menubar.py")
        self.assertEqual(named.waiting_file, self.kit.state_dir / "waiting.json")
        self.assertEqual(named.page_file, self.kit.state_dir / "sweep.html")

    def test_an_interpreter_named_through_the_opt_link_is_recognized(self) -> None:
        libexec = self.opt / "libexec"
        self.launch_as(libexec / "venv/bin/python")
        named = mb_portable.named_files(self.kit.host)
        assert named is not None
        self.assertEqual(named.crashsieve, libexec / "crashsieve/crashsieve.py")

    def test_an_absolute_state_home_is_followed(self) -> None:
        os.environ["XDG_STATE_HOME"] = "/opt/example/state"
        named = mb_portable.named_files(self.kit.host)
        assert named is not None
        self.assertEqual(
            named.waiting_file, Path("/opt/example/state/crashwarden/waiting.json")
        )

    def test_an_empty_or_relative_state_home_is_ignored_as_the_app_ignores_it(
        self,
    ) -> None:
        for value in ("", "relative/state"):
            with self.subTest(value=value):
                os.environ["XDG_STATE_HOME"] = value
                named = mb_portable.named_files(self.kit.host)
                assert named is not None
                self.assertEqual(
                    named.waiting_file, self.kit.state_dir / "waiting.json"
                )

    def test_a_missing_optional_devicepull_is_left_out(self) -> None:
        (self.keg / "libexec/devicepull/devicepull.py").unlink()
        named = mb_portable.named_files(self.kit.host)
        assert named is not None
        self.assertIsNone(named.devicepull)

    def test_a_missing_required_script_names_nothing(self) -> None:
        for name in ("crashkeep", "crashsieve"):
            with self.subTest(name=name):
                script = self.keg / "libexec" / name / f"{name}.py"
                script.unlink()
                self.assertIsNone(mb_portable.named_files(self.kit.host))
                fx.touch(script)

    def test_an_interpreter_outside_a_formulas_venv_names_nothing(self) -> None:
        self.launch_as(self.kit.python)
        self.assertIsNone(mb_portable.named_files(self.kit.host))

    def test_another_formulas_interpreter_names_nothing(self) -> None:
        other = self.kit.home.parent / "brew/opt/other/libexec"
        fx.touch(other / "menubar/menubar.py")
        self.launch_as(fx.touch(other / "venv/bin/python"))
        self.assertIsNone(mb_portable.named_files(self.kit.host))


class TriageFallbackTest(PortableCase):
    """The triage actions on a formula install, before and beside a settings.json."""

    def answer(self, argv: list[str]) -> subprocess.CompletedProcess[str]:
        """Answer every sibling tool with an empty JSON object."""
        return _cp(argv, stdout="{}")

    def test_load_is_configured_with_no_settings_file(self) -> None:
        self.set_runner(self.answer)
        self.kit.state_dir.mkdir(parents=True)
        waiting = {"built": "2026-12-19T01:00:00Z", "groups": {}, "waiting": []}
        (self.kit.state_dir / "waiting.json").write_bytes(json.dumps(waiting).encode())
        (self.kit.state_dir / "sweep.html").write_bytes(b"<html></html>")
        _, reply = self.run_action({"action": "load"})
        self.assertTrue(reply["configured"])
        self.assertEqual(reply["built"], "2026-12-19T01:00:00Z")
        self.assertEqual(reply["page_file"], str(self.kit.state_dir / "sweep.html"))

    def test_detail_runs_the_formulas_own_crashsieve(self) -> None:
        self.set_runner(self.answer)
        _, reply = self.run_action({"action": "detail", "signature": "a1b2c3d4e5f6"})
        self.assertTrue(reply["ok"], reply)
        self.assertEqual(
            self.calls[0][:2],
            [str(self.python), str(self.libexec / "crashsieve/crashsieve.py")],
        )

    def test_a_settings_file_wins(self) -> None:
        self.kit.write_settings()
        self.set_runner(self.answer)
        self.run_action({"action": "detail", "signature": "a1b2c3d4e5f6"})
        self.assertEqual(
            self.calls[0][:2], [str(self.kit.python), str(self.kit.crashsieve)]
        )

    def test_a_malformed_settings_file_is_reported_not_papered_over(self) -> None:
        self.kit.write_settings_bytes(b"{bad")
        _, reply = self.run_action({"action": "load"})
        self.assertFalse(reply["ok"])
        self.assertIn("settings file cannot be used", str(reply["error"]))

    def test_a_linked_settings_file_is_reported_not_papered_over(self) -> None:
        self.kit.write_settings()
        settings = self.kit.paths.settings_file
        settings.symlink_to(settings.rename(settings.with_name("elsewhere.json")))
        _, reply = self.run_action({"action": "load"})
        self.assertFalse(reply["ok"])
        self.assertIn("settings file cannot be used", str(reply["error"]))


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()

"""mb_agent: the environment the agent's plist hands the app.

The app runs each status command with its own environment, so the plist carries each
XDG home install read, for the tools to look in the folders the settings name, and no
`TMPDIR`, whatever fstab the host names. Every tool and launchd are fakes from
`_mb_fixtures`, and the fstab is a file beside the fake home, never the real one.
"""

from __future__ import annotations

import dataclasses
import plistlib
import sys
import unittest
from collections.abc import Mapping
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mb_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import mb_agent  # noqa: E402 - on sys.path once _mb_fixtures is imported

#: The PATH every plist carries.
_PATH = {"PATH": "/usr/bin:/bin"}


class EnvironmentCase(unittest.TestCase):
    """A fresh kit per test, with a signing setting."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)
        self.kit.write_identity()

    def environment(
        self, fstab: Path | None = None, env: Mapping[str, str] | None = None
    ) -> object:
        """The installed plist's EnvironmentVariables, for `fstab` and `env`."""
        self.kit.host = dataclasses.replace(self.kit.host, fstab=fstab)
        python = str(self.kit.python)
        given = {} if env is None else env
        mb_agent.install(self.kit.host, self.kit.layout, python=python, env=given)
        plist = plistlib.loads(self.kit.paths.launch_agent_plist.read_bytes())
        return plist["EnvironmentVariables"]

    def write_fstab(self, mount_point: Path) -> Path:
        """An fstab beside the fake home, never the real /etc/fstab."""
        fstab = self.kit.home.parent / "fstab"
        line = f"UUID=0000-1111 {mount_point} apfs rw,nobrowse\n"
        fstab.write_text(line, encoding="utf-8", newline="\n")
        return fstab


@unittest.skipIf(sys.platform == "win32", "menubar install needs POSIX make_private")
class ScratchRoutingTest(EnvironmentCase):
    """No TMPDIR, whether the fstab mounts a volume in home or there is none."""

    def test_no_tmpdir_for_a_volume_mounted_in_home_or_no_fstab(self) -> None:
        mounted = self.write_fstab(self.kit.home / "volume")
        for fstab in (mounted, None):
            with self.subTest(fstab=fstab):
                self.assertEqual(self.environment(fstab), _PATH)


@unittest.skipIf(sys.platform == "win32", "menubar install needs POSIX make_private")
class XdgRoutingTest(EnvironmentCase):
    """Each XDG home install read reaches the app, so its status commands agree."""

    def test_both_xdg_homes_ride_beside_the_path(self) -> None:
        config = self.kit.home / "elsewhere" / "config"
        state = self.kit.home / "elsewhere" / "state"
        self.assertEqual(
            self.environment(
                env={"XDG_CONFIG_HOME": str(config), "XDG_STATE_HOME": str(state)},
            ),
            {
                **_PATH,
                "XDG_CONFIG_HOME": str(config),
                "XDG_STATE_HOME": str(state),
            },
        )

    def test_one_xdg_home_rides_alone(self) -> None:
        state = self.kit.home / "elsewhere" / "state"
        self.assertEqual(
            self.environment(env={"XDG_STATE_HOME": str(state)}),
            {**_PATH, "XDG_STATE_HOME": str(state)},
        )

    def test_unset_or_empty_xdg_homes_are_omitted(self) -> None:
        cases: tuple[dict[str, str], ...] = (
            {},
            {"XDG_CONFIG_HOME": "", "XDG_STATE_HOME": ""},
        )
        for env in cases:
            with self.subTest(env=env):
                self.assertEqual(self.environment(env=env), _PATH)


if __name__ == "__main__":  # pragma: no cover - the CLI entry, not a test subject
    unittest.main()

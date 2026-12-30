"""The menu-bar tool's kit for the build, agent and status suites, on menubar_kit's fakes.

`make_kit` builds the menu-bar kit's fake host (`_mk_fixtures`, over signed_app's
`_app_fixtures.make_host_kit`: a temporary home, a `FakeClock`, a scripted `FakeLaunchd`,
and `FakeTools`, so no test reaches the real HOME, `~/Library`, launchd, a real
repository, swift or codesign) for the menu-bar tool's entry script inside an invented
checkout. The kit's own fakes answer launchd's switch for each label (`answer_switch`, a
scripted double of `launchctl print-disabled`, `enable` and `disable` that the real
`launchd_agent` functions drive) and log a `kickstart` that starts the app as the test
sets it to. This module adds what only this tool has: its layout, the three agents'
scripts and its own, devicepull's config, the interpreter its settings name, and helpers
that write its settings and an installed app.

The fakes and constants the suites use are re-exported from `_mk_fixtures`, so a suite
reads them all from this module.

Entry point assumptions: imported only, by the suites in this folder; importing it puts
the tool's modules and its shared libraries on `sys.path` through `menubar.py`, and the
kit's fixtures (with signed_app's under them) through the folder `mk_libs` finds the kit
in.
"""

from __future__ import annotations

import dataclasses
import json
import os
import sys
import unittest
from dataclasses import dataclass
from pathlib import Path
from unittest import mock

_TOOL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_TOOL_ROOT))

import menubar  # noqa: E402, F401 - puts src/ and the shared libraries on sys.path
import mk_libs  # noqa: E402 - on sys.path once menubar is imported

# The menu-bar kit's own fixtures (its fake host over signed_app's fakes), in the tests/
# folder of the kit that mk_libs finds.
sys.path.insert(
    0,
    str(mk_libs.library_dirs(Path(__file__).resolve(), ("menubar_kit",))[0] / "tests"),
)

import _mk_fixtures as mkfx  # noqa: E402 - after the sys.path line above
import mb_layout  # noqa: E402 - on sys.path once menubar is imported
from _app_fixtures import IconTools  # noqa: E402 - on sys.path once _mk_fixtures is imported
from _mk_fixtures import (  # noqa: E402 - after the sys.path line above
    ABSENT_RC,
    BUILT_BYTES,
    DEAD_PID,
    FAKE_IDENTITY,
    FAKE_NAME,
    FAKE_REQUIREMENT,
    FAKE_TEAM,
    PID,
    PRINT_CDHASH,
    PRINT_CRASHED,
    PRINT_FAILED,
    PRINT_IDENTITY,
    PRINT_NOT_STARTED,
    PRINT_QUIT,
    PRINT_RUNNING,
    UID,
    FakeClock,
    FakeLaunchd,
    FakeTools,
    done,
    touch,
)

__all__ = [
    "ABSENT_RC",
    "BUILT_BYTES",
    "DEAD_PID",
    "FAKE_IDENTITY",
    "FAKE_NAME",
    "FAKE_REQUIREMENT",
    "FAKE_TEAM",
    "PID",
    "PRINT_CDHASH",
    "PRINT_CRASHED",
    "PRINT_FAILED",
    "PRINT_IDENTITY",
    "PRINT_NOT_STARTED",
    "PRINT_QUIT",
    "PRINT_RUNNING",
    "UID",
    "FakeClock",
    "FakeLaunchd",
    "FakeTools",
    "Kit",
    "done",
    "make_kit",
    "touch",
]

#: The entry script's place in the invented checkout, as it sits in this tree.
SCRIPT = "crashwarden/menubar/menubar.py"
#: Each agent's script in the invented checkout, beside the menu-bar tool's folder.
CRASHKEEP = "crashwarden/crashkeep/crashkeep.py"
CRASHSIEVE = "crashwarden/crashsieve/crashsieve.py"
DEVICEPULL = "crashwarden/devicepull/devicepull.py"
#: devicepull's config under the home, its default place.
DEVICEPULL_CONFIG = ".config/crashwarden/devicepull.toml"
#: An invented interpreter's place under the kit's root; nothing ever runs it.
PYTHON = "venv/bin/python3"
#: The executable inside the installed bundle, relative to the bundle.
EXECUTABLE = "Contents/MacOS/crashwarden-menubar"


@dataclass
class Kit(mkfx.Kit):
    """The kit's fake host over the tool's real layout, with the files its settings name."""

    python: Path = Path()
    crashkeep: Path = Path()
    crashsieve: Path = Path()
    devicepull: Path = Path()
    devicepull_config: Path = Path()
    #: The entry script, as install names it in the settings.
    menubar: Path = Path()
    #: inkscape, sips and iconutil's fake, in front of the kit's other tools.
    icon_tools: IconTools | None = None

    @property
    def state_dir(self) -> Path:
        """The default crashsieve state folder under the fake home."""
        return self.home / ".local" / "state" / "crashwarden"

    def settings_document(self, **changed: object) -> dict[str, object]:
        """The settings install writes for this kit, with `changed` keys replaced."""
        return {
            "format": 1,
            "python": str(self.python),
            "crashkeep": str(self.crashkeep),
            "crashsieve": str(self.crashsieve),
            "devicepull": str(self.devicepull),
            "waiting_file": str(self.state_dir / "waiting.json"),
            "page_file": str(self.state_dir / "sweep.html"),
            "menubar": str(self.menubar),
            "requirement": FAKE_REQUIREMENT,
            **changed,
        }

    def write_settings(self, **changed: object) -> None:
        """Write the settings file as install would, with `changed` keys replaced."""
        self.write_settings_bytes(
            json.dumps(self.settings_document(**changed)).encode()
        )

    def write_settings_bytes(self, data: bytes) -> None:
        """Write `data` as the settings file."""
        self.paths.settings_file.parent.mkdir(parents=True, exist_ok=True)
        self.paths.settings_file.write_bytes(data)

    def executable(self) -> Path:
        """The installed app's executable."""
        return self.paths.app_bundle / EXECUTABLE

    def install_app(self) -> None:
        """Put an installed app, its settings, and the agent's plist in place, loaded."""
        self.executable().parent.mkdir(parents=True, exist_ok=True)
        self.executable().write_bytes(BUILT_BYTES)
        self.write_settings()
        self.paths.launch_agent_plist.parent.mkdir(parents=True, exist_ok=True)
        self.paths.launch_agent_plist.write_bytes(b"invented plist")
        self.launchd.loaded.add(self.layout.launchd_label)


def make_kit(test: unittest.TestCase) -> Kit:
    """A host on a temporary home, removed when `test` ends, with fresh fakes.

    The invented checkout holds the three agents' scripts, as this tree does, and the
    Swift package folder beside the entry script; devicepull's config sits under the
    fake home, and an invented interpreter file sits beside the checkout. The checkout is
    a repository's main checkout by default: one fake repository whose git folder and
    common folder agree.
    """
    layout = mb_layout.load_layout()
    base = mkfx.make_host_kit(test, script=SCRIPT, product=layout.executable)
    shared = {
        field_.name: getattr(base, field_.name) for field_ in dataclasses.fields(base)
    }
    package = base.host.script.parent / "app"
    package.mkdir(parents=True)
    kit = Kit(
        **shared,
        layout=layout,
        paths=layout.paths(base.home),
        package=package,
        python=touch(base.checkout.parent / PYTHON),
        crashkeep=touch(base.checkout / CRASHKEEP),
        crashsieve=touch(base.checkout / CRASHSIEVE),
        devicepull=touch(base.checkout / DEVICEPULL),
        devicepull_config=touch(base.home / DEVICEPULL_CONFIG),
        menubar=touch(base.host.script),
    )
    mkfx._answer_print_with_text(kit)  # noqa: SLF001 - the kit's own seam, shared on purpose
    _keep_named_files_private(kit)
    # inkscape, sips and iconutil are answered here, so no test renders anything real;
    # INKSCAPE names an invented path, so inkscape_locate never looks at the real host.
    kit.icon_tools = IconTools(kit.host.run)
    kit.host = dataclasses.replace(
        kit.host, run=kit.icon_tools.run, uid=base.home.lstat().st_uid
    )
    patched = mock.patch.dict(os.environ, {"INKSCAPE": "/opt/example/inkscape"})
    patched.start()
    os.environ.pop("XDG_STATE_HOME", None)
    os.environ.pop("XDG_CONFIG_HOME", None)
    test.addCleanup(patched.stop)
    return kit


def _keep_named_files_private(kit: Kit) -> None:
    """Make each file the settings run, and its folder, writable by its owner alone.

    status flags a named file the group or others could change, so the kit's must not
    depend on the umask the suite happens to run under.
    """
    for path in (
        kit.python,
        kit.crashkeep,
        kit.crashsieve,
        kit.devicepull,
        kit.menubar,
    ):
        path.chmod(0o755)
        path.parent.chmod(0o755)

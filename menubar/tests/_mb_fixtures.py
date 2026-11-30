"""The menu-bar tool's kit for the build, agent and status suites, on signed_app's fakes.

`make_kit` builds signed_app's fake host (`_app_fixtures.make_host_kit`: a temporary
home, a `FakeClock`, a scripted `FakeLaunchd`, and `FakeTools`, so no test reaches the
real HOME, `~/Library`, launchd, a real repository, swift or codesign) for the menu-bar
tool's entry script inside an invented checkout, and adds what only this tool has: its
layout, its paths, the three agents' scripts and its own, devicepull's config, the
interpreter its settings name, launchd's switch for each label (`answer_switch`, a
scripted double of `launchctl print-disabled`, `enable` and `disable` that the real
`launchd_agent` functions drive), a logged `kickstart` that starts the app as the test
sets it to, and helpers that write its signing setting, its settings and an installed
app.

The fakes and constants the suites use are re-exported from `_app_fixtures`, so a suite
reads them all from this module.

Entry point assumptions: imported only, by the suites in this folder; importing it puts
the tool's modules and its shared libraries on `sys.path` through `menubar.py`, and
signed_app's fixtures through the folder `mb_libs` finds signed_app in.
"""

from __future__ import annotations

import dataclasses
import json
import subprocess
import sys
import unittest
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

_TOOL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_TOOL_ROOT))

import menubar  # noqa: E402, F401 - puts src/ and the shared libraries on sys.path
import mb_libs  # noqa: E402 - on sys.path once menubar is imported

# signed_app's fixtures, in the tests/ folder of the signed_app mb_libs found.
sys.path.insert(0, str(mb_libs.signed_app_folder(Path(mb_libs.__file__)) / "tests"))

from _app_fixtures import (  # noqa: E402 - import follows the sys.path bootstrap above
    ABSENT_RC,
    BUILT_BYTES,
    DEAD_PID,
    FAKE_IDENTITY,
    FAKE_NAME,
    FAKE_REQUIREMENT,
    FAKE_TEAM,
    PID,
    UID,
    FakeClock,
    FakeLaunchd,
    FakeTools,
    HostKit,
    done,
    make_host_kit,
)
import atomic_write  # noqa: E402 - on sys.path once menubar is imported
import mb_layout  # noqa: E402 - on sys.path once menubar is imported

__all__ = [
    "ABSENT_RC",
    "BUILT_BYTES",
    "DEAD_PID",
    "FAKE_IDENTITY",
    "FAKE_NAME",
    "FAKE_REQUIREMENT",
    "FAKE_TEAM",
    "PID",
    "UID",
    "FakeClock",
    "FakeLaunchd",
    "FakeTools",
    "Kit",
    "done",
    "make_kit",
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
#: The launchctl verbs the kit's own double answers: the agent's switch, read and set.
SWITCH_VERBS = ("print-disabled", "enable", "disable")
#: The executable inside the installed bundle, relative to the bundle.
EXECUTABLE = "Contents/MacOS/crashwarden-menubar"
#: A loaded agent's `launchctl print` text, modeled on its real top-level fields (one tab
#: deep; a nested block's are two): the app running, first start.
PRINT_RUNNING = (
    "gui/4242/local.crashwarden.menubar = {\n\tstate = running\n\tpid = 4243\n"
    "\tlast exit code = (never exited)\n}\n"
)
#: The app quit from its menu: not running, last exit 0.
PRINT_QUIT = "\tstate = not running\n\tlast exit code = 0\n"
#: The app exited with a failure, waiting out launchd's throttle before a restart.
PRINT_FAILED = "\tstate = not running\n\tlast exit code = 1\n"
#: The app crashed: ended by a signal, which launchd reports in place of an exit code.
PRINT_CRASHED = "\tstate = not running\n\tlast terminating signal = Trace/BPT trap: 5\n"
#: Loaded, not yet started: no exit to report.
PRINT_NOT_STARTED = "\tstate = not running\n\tlast exit code = (never exited)\n"
#: A running app whose launch constraint keys on its executable's cdhash, as an ad-hoc
#: signature leaves it.
PRINT_CDHASH = (
    '\tstate = running\n\tLWCR = {\n\t\t"reqs" => {\n'
    '\t\t\t"cdhash" => <invented>\n\t\t}\n\t}\n'
)
#: A running app whose launch constraint keys on its signing identity and team.
PRINT_IDENTITY = (
    '\tstate = running\n\tLWCR = {\n\t\t"reqs" => {\n'
    '\t\t\t"signing-identifier" => "invented"\n'
    '\t\t\t"team-identifier" => "invented"\n\t\t}\n\t}\n'
)


@dataclass
class Kit(HostKit):
    """A fake host and the fakes behind it, with the tool's layout and paths."""

    layout: mb_layout.Layout
    paths: mb_layout.MbPaths
    python: Path
    crashkeep: Path
    crashsieve: Path
    devicepull: Path
    devicepull_config: Path
    #: The entry script, as install names it in the settings.
    menubar: Path
    #: What `launchctl print` writes for the agent while it is loaded.
    print_text: str = PRINT_RUNNING
    #: The labels launchd's override record holds disabled.
    disabled: set[str] = field(default_factory=set)
    #: The switch verbs (`SWITCH_VERBS`) that fail when run.
    failing: set[str] = field(default_factory=set)
    #: Each switch call's argv, in order.
    switch_calls: list[list[str]] = field(default_factory=list)
    #: Each `launchctl kickstart` argv, in order.
    kickstarts: list[list[str]] = field(default_factory=list)
    #: What a kickstart does: the print it leaves (the app running), or an exception
    #: (a timeout, say) the call raises instead.
    kickstart_answer: str | BaseException = PRINT_RUNNING

    @property
    def state_dir(self) -> Path:
        """The default crashsieve state folder under the fake home."""
        return self.home / ".local" / "state" / "crashwarden"

    def write_identity(self, identity: str = FAKE_IDENTITY) -> None:
        """Write the signing setting under the fake home."""
        self.paths.signing_config.parent.mkdir(parents=True, exist_ok=True)
        atomic_write.replace_text(
            self.paths.signing_config, f'identity = "{identity}"\n'
        )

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


def touch(path: Path) -> Path:
    """Make an empty file at `path`, and its folders; return it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write.replace_text(path, "")
    return path


def make_kit(test: unittest.TestCase) -> Kit:
    """A host on a temporary home, removed when `test` ends, with fresh fakes.

    The invented checkout holds the three agents' scripts, as this tree does, devicepull's
    config sits under the fake home, and an invented interpreter file sits beside the
    checkout. The checkout is a repository's main checkout by default: one fake
    repository whose git folder and common folder agree.
    """
    layout = mb_layout.load_layout()
    base = make_host_kit(test, script=SCRIPT, product=layout.executable)
    shared = {
        field.name: getattr(base, field.name) for field in dataclasses.fields(base)
    }
    kit = Kit(
        **shared,
        layout=layout,
        paths=layout.paths(base.home),
        python=touch(base.checkout.parent / PYTHON),
        crashkeep=touch(base.checkout / CRASHKEEP),
        crashsieve=touch(base.checkout / CRASHSIEVE),
        devicepull=touch(base.checkout / DEVICEPULL),
        devicepull_config=touch(base.home / DEVICEPULL_CONFIG),
        menubar=touch(base.host.script),
    )
    _answer_print_with_text(kit)
    _keep_named_files_private(kit)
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


def answer_switch(kit: Kit, args: list[str]) -> subprocess.CompletedProcess[str]:
    """Answer one switch verb as launchd would, from and into `kit.disabled`.

    `print-disabled` lists every disabled label in launchd's own `"<label>" => disabled`
    form; `enable` and `disable` set the label's switch. A verb in `kit.failing` exits 1.
    """
    kit.switch_calls.append(args)
    verb = args[1]
    if verb in kit.failing:
        return done(args, 1, err="invented failure\n")
    if verb == "print-disabled":
        lines = "".join(f'\t"{label}" => disabled\n' for label in sorted(kit.disabled))
        return done(args, 0, out=f"disabled services = {{\n{lines}}}\n")
    label = args[2].rsplit("/", 1)[1]
    if verb == "disable":
        kit.disabled.add(label)
    else:
        kit.disabled.discard(label)
    return done(args, 0)


def _answer_kickstart(kit: Kit, args: list[str]) -> subprocess.CompletedProcess[str]:
    """Log one kickstart and start the app as `kit.kickstart_answer` says, or raise it."""
    kit.kickstarts.append(args)
    if isinstance(kit.kickstart_answer, BaseException):
        raise kit.kickstart_answer
    kit.print_text = kit.kickstart_answer
    return done(args, 0)


def _answer_print_with_text(kit: Kit) -> None:
    """Make the kit's launchctl print `kit.print_text`, and answer the switch verbs.

    signed_app's fake launchd answers a loaded print with no text; this tool reads the
    print's fields, so its kit puts the text it is set to in that answer. It knows no
    switch, so the kit's own `answer_switch` answers those verbs instead.
    """
    answer = kit.launchd.run

    def run(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
        if list(argv)[1] in SWITCH_VERBS:
            return answer_switch(kit, list(argv))
        if list(argv)[1] == "kickstart":
            return _answer_kickstart(kit, list(argv))
        done_ = answer(argv, timeout)
        if list(argv)[1] == "print" and done_.returncode == 0:
            return done(argv, 0, out=kit.print_text)
        return done_

    launchctl = dataclasses.replace(kit.host.launchctl, run=run)
    kit.host = dataclasses.replace(kit.host, launchctl=launchctl)

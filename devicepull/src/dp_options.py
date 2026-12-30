"""devicepull's command line: its modes, its options, and which mode takes which option."""

from __future__ import annotations

import argparse
from pathlib import Path
from typing import TextIO

import dp_config  # puts the shared libraries on sys.path, so it comes first
import dp_config_cli
import dp_manage
import dp_snooze


EXIT_USAGE = 2
#: The modes that take `--id`, `--name`, and `--format json`.
_ID_MODES = (
    "set-device",
    "snooze",
    "unsnooze",
    "add-device",
    "rename-device",
    "remove-device",
)
_NAME_MODES = ("add-device", "rename-device")
_TEXT_MODES = dp_config_cli.MODES
_JSON_MODES = (
    "status",
    "init",
    "doctor",
    "add-device",
    "pull-now",
    "devices",
    *dp_config_cli.MODES,
)
MODES = (
    "run",
    "status",
    "install",
    "uninstall",
    "enable",
    "disable",
    "set-device",
    "snooze",
    "unsnooze",
    "reset-snoozes",
    "init",
    "doctor",
    *dp_manage.MODES,
    *dp_config_cli.MODES,
)
#: How a mode answers: text lines for a person, or one JSON object for a program.
FORMATS = ("table", "text", "json")
EPILOG = (
    "Prerequisites: macOS and Python 3.12 or later, and each device's route: for an "
    'iPhone or iPad, route = "idevicecrashreport" needs no Developer Mode, only '
    "libimobiledevice (brew install libimobiledevice) and the device reachable over USB "
    "or Wi-Fi; for an Apple TV (or an iPhone with Developer Mode on), the default "
    "devicectl route needs Xcode (for xcrun devicectl) and the device paired with this "
    "Mac. --mode add-device finds a connected device, adds it to the config, creating "
    "the config if there is none, makes sure the agent is installed, and starts a pull; "
    "with several new devices it adds none, lists them and exits 3, and --id picks one. "
    "--mode rename-device --id <id> --name <name> labels a device, an empty name "
    "clearing it; --mode remove-device --id <id> removes one and keeps every copied file; "
    "--mode pull-now starts a pull; --mode devices lists each device and its last pull. "
    "With a config written by hand instead (devicepull.md describes it), "
    "run --mode install once: it loads a user LaunchAgent that runs --mode run daily and at "
    "login. --mode disable and --mode enable switch that agent off and on, keeping its "
    "plist, and print one line on stdout either way (exit 0 done, 2 not); so does "
    "--mode set-device --id <id> --enabled true|false, which edits only that device's "
    "enabled line in the config. "
    "--mode snooze --id <id> [--days N] keeps a device knowingly out of reach from "
    "making status need attention until its next copy or the snooze's end; "
    "--mode unsnooze --id <id> lifts it early; "
    "--mode reset-snoozes moves a snooze file that cannot be used aside, deleting nothing. "
    "--mode status exits 0 when healthy or switched off, 1 when something needs "
    "attention, 2 when it cannot judge (no config, an unreadable install time, or no "
    "agent), and 75 when launchd was too slow to answer and nothing else is wrong; "
    "--format json prints that verdict as one JSON object. "
    "--mode init discovers paired or USB device UDIDs and writes a starter config "
    "(--force replaces an existing one, its whole device list included); --mode doctor "
    "checks prerequisites and discovered devices. "
    "--mode show-config prints the config path, daily_at and device count (or defaults "
    "when no config exists); --mode set-config --daily-at HH:MM updates top-level "
    "daily_at while keeping comments and devices."
)


def _listed(modes: tuple[str, ...]) -> str:
    """The modes in a sentence: `a, b or c`."""
    return f"{', '.join(modes[:-1])} or {modes[-1]}"


def add_options(parser: argparse.ArgumentParser) -> None:
    """Give `parser` every option; each is named, none positional."""
    parser.add_argument("--mode", required=True, choices=MODES, help="what to do")
    parser.add_argument(
        "--config",
        type=Path,
        default=None,
        help="the config file; unset means $XDG_CONFIG_HOME/crashwarden/devicepull.toml, "
        "else ~/.config/crashwarden/devicepull.toml",
    )
    parser.add_argument(
        "--state",
        type=Path,
        default=None,
        help="the state folder (record, lock, agent log); unset means "
        "$XDG_STATE_HOME/devicepull, else ~/.local/state/devicepull",
    )
    parser.add_argument(
        "--format",
        choices=FORMATS,
        default="table",
        help=f"how --mode {_listed(_JSON_MODES)} answers: text lines, or one JSON object",
    )
    parser.add_argument(
        "--id",
        default=None,
        help=f"for --mode {_listed(_ID_MODES)}: the device's id, as its config table "
        "names it, or for add-device as a found device was listed",
    )
    parser.add_argument(
        "--name",
        default=None,
        help="for --mode add-device or rename-device: the label shown for the device, at "
        f"most {dp_config.MAX_NAME_LENGTH} characters; empty clears it",
    )
    parser.add_argument(
        "--days",
        type=int,
        default=None,
        help=f"for --mode snooze: how many days, {dp_snooze.MIN_DAYS} to "
        f"{dp_snooze.MAX_DAYS}; unset means {dp_snooze.DEFAULT_DAYS}",
    )
    parser.add_argument(
        "--enabled",
        default=None,
        # Checked by set-device, not by choices: argparse's refusal reaches only stderr.
        help="for --mode set-device: true switches the device on, false off",
    )
    parser.add_argument(
        "--daily-at",
        default=None,
        help='for --mode set-config: the daily run time, "HH:MM" on a 24-hour clock',
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="for --mode init: replace an existing devicepull.toml, its whole device list "
        "included",
    )


def check_mode_options(args: object, err: TextIO) -> int | None:
    """Refuse options paired with the wrong mode; return EXIT_USAGE or None."""
    mode = str(getattr(args, "mode"))
    form = str(getattr(args, "format"))
    if form == "json" and mode not in _JSON_MODES:
        print(
            f"devicepull: --format {form} is for --mode {_listed(_JSON_MODES)} only",
            file=err,
        )
        return EXIT_USAGE
    if form == "text" and mode not in _TEXT_MODES:
        print(
            f"devicepull: --format {form} is for --mode {_listed(_TEXT_MODES)} only",
            file=err,
        )
        return EXIT_USAGE
    if getattr(args, "force") and mode != "init":
        print("devicepull: --force is for --mode init only", file=err)
        return EXIT_USAGE
    if mode != "set-device" and getattr(args, "enabled") is not None:
        print("devicepull: --enabled is for --mode set-device only", file=err)
        return EXIT_USAGE
    if mode != "set-config" and getattr(args, "daily_at") is not None:
        print("devicepull: --daily-at is for --mode set-config only", file=err)
        return EXIT_USAGE
    if mode not in _ID_MODES and getattr(args, "id") is not None:
        print(f"devicepull: --id is for --mode {_listed(_ID_MODES)} only", file=err)
        return EXIT_USAGE
    if mode not in _NAME_MODES and getattr(args, "name") is not None:
        print(f"devicepull: --name is for --mode {_listed(_NAME_MODES)} only", file=err)
        return EXIT_USAGE
    if mode != "snooze" and getattr(args, "days", None) is not None:
        print("devicepull: --days is for --mode snooze only", file=err)
        return EXIT_USAGE
    return None

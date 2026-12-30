"""devicepull's device modes: add, rename, remove, pull now, and list.

Each does one thing a person would otherwise do by editing the config and running launchctl,
and answers either as lines or as the one JSON object the triage window reads.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Final, TextIO

import dp_added
import dp_config
import dp_device_type
import dp_devicectl
import dp_discover
import dp_edit
import dp_idevice
import dp_listing
import dp_problem
import dp_pull
import dp_snooze
import dp_state
from dp_switch import SwitchError

import cw_devices
import run_lock
from launchd_agent import Launchctl, LaunchdError

MODES: Final = ("add-device", "rename-device", "remove-device", "pull-now", "devices")
EXIT_OK: Final = 0
EXIT_NONE: Final = 1
EXIT_USAGE: Final = 2
#: Several new devices, and none was named: used for nothing else, so a program can ask.
EXIT_CHOOSE: Final = 3
#: How long the text form follows a new device's first pull, and how often it looks.
WAIT_S: Final = 300.0
POLL_S: Final = 2.0
#: How long a pull just started may read as idle before it counts as ended: launchd holds a
#: job back for up to 10 s after its last start.
SETTLE_S: Final = 15.0
_DIR_MODE: Final = 0o700
_CONNECT: Final = (
    "Connect the device with a cable, unlock it, tap Trust, then try again."
)
_MAYBE_ADDED: Final = (
    "This device may already be added: the config names a device by an identifier only "
    "Xcode's devicectl can match, and devicectl gave no answer. Nothing was changed; try "
    "again in a moment."
)
_PULL_WORDS: Final[Mapping[str, str]] = {
    dp_pull.STARTED: "Copying its crash reports now.",
    dp_pull.RUNNING: "A pull is already running.",
    dp_pull.OFF: (
        "Device pulls are switched off, so nothing is copied yet. Turn them on under "
        "Settings in the menu."
    ),
}


@dataclass(frozen=True)
class Desk:
    """What the modes use of the process, injected so no test reaches the real host."""

    config_path: Path
    state: Path
    home: Path
    path_env: str | None
    runner: dp_devicectl.Runner
    locate: dp_idevice.Locator
    launchctl: Callable[[], Launchctl]
    #: Installs the agent quietly, as `--mode install` does.
    install: Callable[[], None]
    now: Callable[[], datetime]
    out: TextIO
    err: TextIO

    def say(self, line: str) -> None:
        """Print one line, anything a device or a file put in it spelled out."""
        print(f"devicepull: {dp_state.shown(line)}", file=self.out)

    def warn(self, line: str) -> None:
        """Print one warning, which changes no answer and no exit code."""
        print(f"devicepull: warning: {dp_state.shown(line)}", file=self.err)


@dataclass(frozen=True)
class Answer:
    """What `add-device` did: the contract's fields, before they are lines or JSON."""

    code: int
    outcome: str
    message: str
    device: dp_discover.DiscoveredDevice | None = None
    choices: tuple[dp_discover.DiscoveredDevice, ...] = ()
    pull: str | None = None
    since: str | None = None

    def as_json(self) -> dict[str, object]:
        """The contract's object, every field present."""
        return {
            "ok": self.code == EXIT_OK,
            "outcome": self.outcome,
            "message": self.message,
            "device": None if self.device is None else _choice(self.device),
            "choices": [_choice(device) for device in self.choices],
            "pull": self.pull,
            "since": self.since,
        }


def _choice(found: dp_discover.DiscoveredDevice) -> dict[str, object]:
    """A found device as the contract names it."""
    return {"id": found.udid, "model": dp_device_type.clean_label(found.model)}


def _config(desk: Desk) -> dp_config.Config:
    """The config, or an empty one when there is no file yet."""
    if not desk.config_path.exists() and not desk.config_path.is_symlink():
        return dp_config.parse_config("", home=desk.home, base=desk.config_path.parent)
    return dp_config.load_config(desk.config_path, home=desk.home)


def _new_devices(
    desk: Desk, config: dp_config.Config
) -> tuple[list[dp_discover.DiscoveredDevice], str]:
    """The found devices not yet added, and what to say when there are none.

    :raises SwitchError: a found device may be one the config names by another identifier.
    """
    found, devicectl_ok, _pull_tool, list_tool = dp_discover.discover_devices(
        runner=desk.runner,
        locate=desk.locate,
        path_env=desk.path_env,
        configured=config.idevicecrashreport,
    )
    known = {device.id.lower() for device in config.devices}
    # devicectl knows one device by several identifiers, and the config may name any.
    new = [d for d in found if known.isdisjoint(name.lower() for name in d.identifiers)]
    if new and not devicectl_ok and any(map(dp_discover.is_core_id, known)):
        # With no list from devicectl every find is idevice_id's, which knows only UDIDs.
        raise SwitchError(_MAYBE_ADDED)
    lead = "Every device found is already added." if found else "No device found."
    words = [lead, _CONNECT if list_tool else dp_problem.MISSING_TOOL]
    if not devicectl_ok:
        words.append("An Apple TV also needs Xcode.")
    return new, " ".join(words)


def _picked(desk: Desk, device_id: str | None) -> dp_discover.DiscoveredDevice | Answer:
    """The one device to add, or the answer when there is not exactly one.

    :raises SwitchError: `device_id` names no new device, or one may already be added.
    """
    new, none_words = _new_devices(desk, _config(desk))
    if device_id is not None:
        for device in new:
            if device.udid.lower() == device_id.lower():
                return device
        raise SwitchError("That device was not found, or is already added.")
    if not new:
        return Answer(EXIT_NONE, "none", none_words)
    if len(new) > 1:
        words = "Several new devices were found. Choose one."
        return Answer(EXIT_CHOOSE, "choose", words, choices=tuple(new))
    return new[0]


def _refuse_used_folder(desk: Desk, folder: Path) -> None:
    """Refuse `folder` when a configured device's reports already land in it.

    Compared as the disk would: links resolved, and without case, as macOS's own is.

    :raises SwitchError: one does; two devices' reports would mix in one folder.
    """
    wanted = os.path.realpath(folder).casefold()
    for known in _config(desk).devices:
        if os.path.realpath(known.destination).casefold() == wanted:
            called = dp_listing.label(known, None)
            raise SwitchError(
                f"{called} already keeps its reports in this device's folder, "
                f"{known.destination}. Remove {called} first, then add this device."
            )


def _write_device(desk: Desk, device: dp_config.Device) -> None:
    """Make the device's folder, then name it in the config, creating the config if needed."""
    # Proved alone first, so a refused name or id leaves no folder behind.
    dp_edit.add_device("", device)
    if device.destination.is_symlink():
        # crashkeep reads no linked folder, so its reports would never be archived.
        raise SwitchError(f"{device.destination} is a link; move it away first")
    cw_devices.ensure_root(desk.home)
    device.destination.mkdir(exist_ok=True, mode=_DIR_MODE)
    dp_edit.apply(
        desk.config_path,
        desk.state,
        lambda text: dp_edit.add_device(text, device),
        home=desk.home,
        create=True,
    )


def _record_added(desk: Desk, device_id: str, stamp: str) -> None:
    """Record when the device was added, which status counts it from until its first copy.

    The device is added whatever happens here, so a failure is only a warning.
    """
    try:
        configured = [device.id for device in _config(desk).devices]
        dp_added.record(desk.state, device_id, stamp, configured)
    except (OSError, dp_config.ConfigError) as exc:
        desk.warn(f"when it was added could not be recorded: {exc}")


def _start(desk: Desk) -> tuple[str, str]:
    """Start a pull: its word, and what to say about it."""
    try:
        word = dp_pull.start(desk.launchctl(), desk.home, desk.install)
    except (LaunchdError, dp_config.ConfigError, OSError, ValueError) as exc:
        return dp_pull.FAILED, f"The pull could not be started: {exc}"
    return word, _PULL_WORDS[word]


def add(desk: Desk, device_id: str | None, name: str | None) -> Answer:
    """Add one new device and start a pull. A pull that cannot start keeps the device.

    :raises SwitchError: the device or the config was refused; the config is as it was.
    """
    picked = _picked(desk, device_id)
    if isinstance(picked, Answer):
        return picked
    folder = dp_discover.safe_folder_name(picked.udid)
    device = dp_config.Device(
        picked.udid,
        cw_devices.devices_root(desk.home) / folder,
        picked.route,
        True,
        name or dp_device_type.clean_label(picked.model),
    )
    _refuse_used_folder(desk, device.destination)
    since = desk.now().isoformat(timespec="seconds")
    _write_device(desk, device)
    _record_added(desk, device.id, since)
    word, words = _start(desk)
    message = f"{dp_listing.label(device, None)} was added. {words}"
    return Answer(EXIT_OK, "added", message, picked, pull=word, since=since)


def _result(state: Path, device_id: str, since: str) -> dp_state.DeviceRecord | None:
    """The device's record once an attempt at or after `since` is in it."""
    record = dp_state.read_last_run(state).record
    entry = record.devices.get(device_id) if record is not None else None
    if entry is None:
        return None
    tried = dp_state.read_time(entry.last_attempt)
    begun = datetime.fromisoformat(since)
    return entry if tried is not None and tried >= begun else None


def _result_words(entry: dp_state.DeviceRecord) -> str:
    """The new device's first result, said."""
    problem = dp_problem.sentence(entry.error, entry.failure)
    if problem is not None:
        # An unknown error says the same thing first, so it is said once.
        advice = problem.removeprefix(f"{dp_problem.NOT_COPIED} ")
        return f"Its first copy did not work. {advice}"
    return f"Copied {entry.files_added} crash report(s)."


def follow(desk: Desk, device_id: str, since: str, word: str) -> str:
    """Wait for the new device's first result and say it.

    A run already going when the device was added (`word` is `running`) read the old list,
    so one more is started when it ends. Once only, since a run that fails before its first
    device would otherwise be started for ever.

    :raises OSError, LaunchdError: the record or launchd could not be asked.
    """
    ctl = desk.launchctl()
    asked = ctl.clock()
    deadline = asked + WAIT_S
    owed = word == dp_pull.RUNNING
    while True:
        # Asked before the record is read, so a run that records its result and then ends
        # between the two is never taken for one that ended without it. None is not known,
        # which is never "ended".
        ended = dp_pull.running(ctl) is False
        entry = _result(desk.state, device_id, since)
        if entry is not None:
            return _result_words(entry)
        if ctl.clock() >= deadline:
            return (
                f"No result after {WAIT_S / 60:.0f} minutes; the pull may be still going. "
                "--mode devices shows its result when it lands."
            )
        if ended and owed:
            owed = False
            word, words = _start(desk)
            if word in (dp_pull.FAILED, dp_pull.OFF):
                return words
            asked = ctl.clock()
        elif ended and ctl.clock() - asked >= SETTLE_S:
            return "The pull ended without trying it. --mode pull-now tries again."
        ctl.sleep(POLL_S)


def _add_mode(desk: Desk, device_id: str | None, name: str | None, form: str) -> int:
    """`--mode add-device` in either form."""
    answer = add(desk, device_id, name)
    if form == "json":
        print(json.dumps(answer.as_json()), file=desk.out)
        return answer.code
    desk.say(answer.message)
    for choice in answer.choices:
        model = dp_device_type.clean_label(choice.model) or "unknown model"
        desk.say(f"  {model}: --id {choice.udid}")
    if (
        answer.device is not None
        and answer.since is not None
        and answer.pull in (dp_pull.STARTED, dp_pull.RUNNING)
    ):
        try:
            line = follow(desk, answer.device.udid, answer.since, answer.pull)
        except (OSError, LaunchdError) as exc:
            # The device is added whatever its first pull does, so this is no refusal.
            line = f"Its result could not be read: {exc}"
        desk.say(line)
    return answer.code


def _pull_mode(desk: Desk, form: str) -> int:
    """`--mode pull-now` in either form."""
    since = desk.now().isoformat(timespec="seconds")
    word, words = _start(desk)
    ok = word != dp_pull.FAILED
    if form == "json":
        reply = {"ok": ok, "pull": word, "message": words, "since": since}
        print(json.dumps(reply), file=desk.out)
    else:
        desk.say(words)
    return EXIT_OK if ok else EXIT_USAGE


def _agent_facts(desk: Desk) -> tuple[bool | None, str]:
    """Whether a pull is running, and the agent's word; unknown when launchd can't be had."""
    try:
        ctl = desk.launchctl()
    except LaunchdError:
        return None, "unknown"
    return dp_pull.running(ctl), dp_pull.agent_word(ctl, desk.home)


def _devices_mode(desk: Desk, form: str) -> int:
    """`--mode devices` in either form; it only reads."""
    config = _config(desk)
    running, agent = _agent_facts(desk)
    answer = dp_listing.listing(
        config, desk.state, home=desk.home, running=running, agent=agent
    )
    if form == "json":
        print(json.dumps(answer), file=desk.out)
        return EXIT_OK
    rows = answer["devices"]
    assert isinstance(rows, list)
    if not rows:
        desk.say("no devices are set up")
    for row in rows:
        state = row["problem"] or f"last copied {row['last_success'] or 'never'}"
        switch = "on" if row["enabled"] else "off"
        desk.say(f"{row['label']} ({row['id']}): {switch}, {state}")
    return EXIT_OK


def _rename_mode(desk: Desk, device_id: str, name: str) -> int:
    """`--mode rename-device`: one line, as `set-device` prints."""
    dp_edit.apply(
        desk.config_path,
        desk.state,
        lambda text: dp_edit.rename_device(text, device_id, name or None),
        home=desk.home,
    )
    print(
        f"{dp_state.shown(device_id)}: {'renamed' if name else 'name cleared'}",
        file=desk.out,
    )
    return EXIT_OK


def _forget(state: Path, device_id: str) -> None:
    """Drop the device's history. A run in progress owns the record; the next one drops it."""
    lock = run_lock.acquire(state / dp_state.LOCK_NAME, private=True)
    if lock is None:
        return
    with lock:
        record = dp_state.read_last_run(state).record
        if record is None or device_id not in record.devices:
            return
        kept = {key: value for key, value in record.devices.items() if key != device_id}
        dp_state.write_last_run(state, dp_state.RunRecord(record.finished, kept))


def _remove_mode(desk: Desk, device_id: str) -> int:
    """`--mode remove-device`: the table, and what the state folder holds; every file stays.

    Once the table is gone the device is removed, so what is left of it in the state folder,
    which nothing reads for a device not configured, is a warning and not a refusal.
    """
    dp_edit.apply(
        desk.config_path,
        desk.state,
        lambda text: dp_edit.remove_device(text, device_id),
        home=desk.home,
    )
    steps: tuple[tuple[str, Callable[[], None]], ...] = (
        ("history", lambda: _forget(desk.state, device_id)),
        ("added time", lambda: dp_added.forget(desk.state, device_id)),
        ("snooze", lambda: dp_snooze.clear(desk.state, [device_id])),
    )
    for what, step in steps:
        try:
            step()
        except OSError as exc:
            desk.warn(f"its {what} could not be cleared: {exc}")
    print(f"{dp_state.shown(device_id)}: removed", file=desk.out)
    return EXIT_OK


def _run(
    mode: str, desk: Desk, *, device_id: str | None, name: str | None, form: str
) -> int:
    """Run one of `MODES`; a refusal is raised."""
    if mode == "add-device":
        return _add_mode(desk, device_id, name, form)
    if mode == "pull-now":
        return _pull_mode(desk, form)
    if mode == "devices":
        return _devices_mode(desk, form)
    if mode == "remove-device":
        if device_id is None:
            raise SwitchError("needs --id")
        return _remove_mode(desk, device_id)
    if device_id is None or name is None:
        raise SwitchError("needs --id and --name")
    return _rename_mode(desk, device_id, name)


def handle(
    mode: str, desk: Desk, *, device_id: str | None, name: str | None, form: str
) -> int:
    """Run one of `MODES`, turning a refusal into one line, or one JSON object, and exit 2.

    The line is on stdout, which a client program reads, and on stderr, as `set-device`'s is.
    """
    try:
        return _run(mode, desk, device_id=device_id, name=name, form=form)
    except (SwitchError, dp_config.ConfigError, LaunchdError, OSError) as exc:
        reason = dp_state.shown(str(exc))
        if form == "json":
            refused = Answer(EXIT_USAGE, "refused", reason)
            print(json.dumps(refused.as_json()), file=desk.out)
        else:
            print(f"{mode}: {dp_state.shown(reason)}", file=desk.out)
        print(f"devicepull: {dp_state.shown(reason)}", file=desk.err)
        return EXIT_USAGE

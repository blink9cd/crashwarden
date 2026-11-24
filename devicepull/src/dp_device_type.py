"""What a device is, read after a successful pull, and the label status shows for it.

A run records each device's type so status, and any client reading its JSON, can label the
device (`AppleTV`, `iPhone`) rather than show only the end of its identifier. The type is read
through the route the pull already used:

- devicectl: from the device list the run already read (`dp_devicectl.ListedDevice.model`),
  so it costs no extra call.
- idevicecrashreport: the same list's model when the run read one (a run reads it only
  when a switched-on device uses devicectl) and it names the device; otherwise one
  `ideviceinfo -u <id> -k DeviceClass` call (libimobiledevice installs it beside
  `idevicecrashreport`), over the network when the copy went that way, and
  `-k ProductType` when the device class comes back empty.

Each call goes through the run's own runner, bounded by `TYPE_TIMEOUT_S`, and it runs only
after the copy has succeeded, so it can neither fail nor delay a pull. Every failure, a
timeout, a missing tool or a non-zero exit, is simply no type: the run keeps the type it
recorded before, and says nothing.

`clean_label` is the one place a label is made safe to show: whatever a device or a
config says, a label has no control or format character and at most `MAX_LABEL_LENGTH`
characters.
"""

from __future__ import annotations

import subprocess
import unicodedata
from pathlib import Path

import dp_devicectl

#: The longest label shown: short enough for one row's title in a client such as a
#: menu-bar app.
MAX_LABEL_LENGTH = 40
#: Seconds one ideviceinfo call may take; a reachable device answers in well under one.
TYPE_TIMEOUT_S = 10.0
#: libimobiledevice's device-information tool, installed beside idevicecrashreport.
INFO_NAME = "ideviceinfo"
#: The lockdown keys asked, in order: the class (`iPhone`), else the model (`iPhone0,0`).
TYPE_KEYS = ("DeviceClass", "ProductType")


def is_plain(char: str) -> bool:
    """True unless `char` is a control, format, surrogate, private or unassigned one."""
    return not unicodedata.category(char).startswith("C")


# fuzz-target
def clean_label(text: object) -> str | None:
    """`text` as a label, or None when nothing is left or it is no string.

    Control and format characters are dropped, outer spaces stripped, and the label cut
    to at most `MAX_LABEL_LENGTH` characters.
    """
    if not isinstance(text, str):
        return None
    kept = "".join(char for char in text if is_plain(char)).strip()
    # Stripped again after the cut, so a label is its own cleaned form.
    label = kept[:MAX_LABEL_LENGTH].strip()
    return label or None


def info_argv(executable: str, device_id: str, key: str, *, network: bool) -> list[str]:
    """The ideviceinfo command reading one `key`, run from `executable`'s own folder."""
    info = str(Path(executable).with_name(INFO_NAME))
    over = ["-n"] if network else []
    return [info, "-u", device_id, *over, "-k", key]


def _one_key(argv: list[str], runner: dp_devicectl.Runner) -> tuple[bool, str | None]:
    """Run one read: whether it answered, and the answer's first line when not blank."""
    try:
        done = runner(argv, TYPE_TIMEOUT_S)
    except (subprocess.TimeoutExpired, OSError):
        return False, None
    if done.returncode != 0:
        return False, None
    return True, dp_devicectl.first_line(done.stdout or "")


def read_idevice_type(
    executable: str, device_id: str, *, network: bool, runner: dp_devicectl.Runner
) -> str | None:
    """The device's class, else its product type; None when neither could be read.

    Only an empty answer moves on to the next key: a call that failed or timed out
    would most likely do so again, and each one is a wait.
    """
    for key in TYPE_KEYS:
        argv = info_argv(executable, device_id, key, network=network)
        answered, value = _one_key(argv, runner)
        if not answered:
            return None
        label = clean_label(value)
        if label is not None:
            return label
    return None


def listed_type(listing: dp_devicectl.Listing | None, device_id: str) -> str | None:
    """The model devicectl's list gave `device_id`, cleaned; None when it gave none."""
    if listing is None:
        return None
    models = (d.model for d in listing if device_id in d.identifiers)
    return clean_label(next(models, None))

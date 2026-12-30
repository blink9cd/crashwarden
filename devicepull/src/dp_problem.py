"""Say a recorded pull failure as something a person can do about it.

The tools' lines name lockdown errors and identifiers. A known one becomes a sentence; an
unknown one keeps its own words, since a guess would send someone the wrong way, but says they
are the tool's: a device chooses part of that line, so it must never read as the app's advice.
The note that devicectl's device list last showed Developer Mode off is left out of both: that
list can be stale, so it is no cause, and it speaks of the config file.

libimobiledevice names a lockdown error in words (`Password protected`) in some lines and only
by number in others (`Could not connect to lockdownd, error code -17`), so both are known. The
numbers are its `lockdown.h`'s `lockdownd_error_t`.
"""

from __future__ import annotations

import re
from typing import Final

import dp_devicectl
import dp_idevice
import dp_state

TRUST: Final = "Unlock the device, tap Trust, then try again."
LOCKED: Final = "Unlock the device, then try again."
MISSING_TOOL: Final = (
    "Crashwarden needs the libimobiledevice package. Reinstall Crashwarden to add it."
)
DEVELOPER_MODE: Final = "Turn on Developer Mode on the device (Settings, Privacy & Security), then try again."
SLOW: Final = (
    "The copy took too long. Keep the device connected and unlocked, then try again."
)
CONNECT: Final = "Connect the device with a cable, or put it on the same Wi-Fi network, then try again."
#: How an unknown tool error starts, and what comes before the tool's own words.
NOT_COPIED: Final = "The copy did not work."
_TOOL_SAID: Final = "The tool said:"
#: The cached Developer Mode note, up to the next route's half of a joined reason or the end.
_CACHED_NOTE: Final = re.compile(
    rf"; {re.escape(dp_devicectl.CACHED_OFF_LEAD)}.*?(?=; {dp_idevice.NAME}: |\Z)",
    re.DOTALL,
)
#: The numbers that mean the device does not trust this Mac: pairing failed, denied or
#: awaiting the Trust dialog, and a host id or pair record that is missing or no longer valid.
_TRUST_CODES: Final = "4|18|19|20|21|29|31"
_LOCKED_CODES: Final = "17"
#: Pairing is prohibited over this connection: no Trust dialog appears until another is used.
_CONNECT_CODES: Final = "36"
#: What comes before the number when the tool prints no words.
_BARE_CODE: Final = r"lockdownd, error code -"
#: Each cause's words, first match wins. One reason can join several tries' lines, so the
#: causes a person must act on come before "not reached", which any other try may add. What
#: only devicectl said (slow, or Developer Mode off) comes last: where idevicecrashreport was
#: tried too, that tool needs no Developer Mode, so its own reason is the one to act on.
_CAUSES: Final = (
    (
        re.compile(
            r"pairing(?! prohibited)|HostID|not paired|(?:missing|invalid) pair record"
            rf"|{_BARE_CODE}(?:{_TRUST_CODES})\b",
            re.IGNORECASE,
        ),
        TRUST,
    ),
    (
        re.compile(
            rf"password protected|device is locked|{_BARE_CODE}(?:{_LOCKED_CODES})\b",
            re.IGNORECASE,
        ),
        LOCKED,
    ),
    (re.compile(r"idevicecrashreport not found"), MISSING_TOOL),
    (re.compile(rf"{dp_idevice.NAME} did not finish within"), SLOW),
    (
        re.compile(
            r"no device found|unable to locate a device|no route|not connected"
            r"|tunnel connection failed"
            rf"|pairing prohibited|{_BARE_CODE}(?:{_CONNECT_CODES})\b",
            re.IGNORECASE,
        ),
        CONNECT,
    ),
    (re.compile(r"did not finish within"), SLOW),
    (re.compile(re.escape(dp_devicectl.DEVELOPER_MODE_LEAD)), DEVELOPER_MODE),
)


def sentence(error: str | None, failure: str | None) -> str | None:
    """What to tell a person about `error`; None when the last try did not fail."""
    if error is None:
        return None
    if failure == dp_state.FAILURE_LOCAL:
        return error
    said = _CACHED_NOTE.sub("", error)
    unknown = f"{NOT_COPIED} {_TOOL_SAID} {said}"
    return next((words for cause, words in _CAUSES if cause.search(said)), unknown)

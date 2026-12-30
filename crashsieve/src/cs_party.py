"""Classify a crashed binary as 1st-party (Apple or Microsoft) or 3rd-party.

Pure helpers that derive the party from a report's process path, bundle identifier, or
report kind (Apple kernel panic, Windows kernel dump, or Windows user-mode minidump).
Used both to escalate 1st-party memory corruption to Critical severity (`cs_size`) and
to rank 1st-party crashes ahead of 3rd-party ones within the same severity and access
tier (`cs_size.triage_key`).
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from types import MappingProxyType
from typing import Final

#: First-party Apple binary or kernel panic.
APPLE: Final = "first-party-apple"
#: First-party Microsoft binary or Windows kernel dump.
MICROSOFT: Final = "first-party-microsoft"
#: Any non-OS / third-party binary.
THIRD_PARTY: Final = "third-party"

_LABELS: Final[Mapping[str, str]] = MappingProxyType(
    {
        APPLE: "1st-party (Apple)",
        MICROSOFT: "1st-party (Microsoft)",
        THIRD_PARTY: "3rd-party",
    }
)

#: Anchored Windows OS / first-party Microsoft Store app prefixes (forward-slash, lowercase).
_WINDOWS_FIRST_PARTY_RE: Final = re.compile(
    r"^(?://\?/)?(?:[a-z]:/windows/|/systemroot/|(?:[a-z]:)?/program files/windowsapps/microsoft\.)"
)

_APPLE_PREFIXES: Final = (
    "/system/",
    "/usr/",
    "/library/apple/",
    "/sbin/",
    "/bin/",
    "/private/preboot/",
)

#: macOS prefixes under system roots that hold user or third-party binaries (including APFS Data).
_APPLE_EXCLUDED_PREFIXES: Final = (
    "/usr/local/",
    "/system/volumes/data/",
)


def classify_party(
    *,
    proc_path: str = "",
    bundle_id: str = "",
    is_panic: bool = False,
    is_windows_kernel: bool = False,
    is_windows: bool = False,
) -> str:
    """Return `APPLE`, `MICROSOFT`, or `THIRD_PARTY` for one crash report."""
    if is_panic:
        return APPLE
    if is_windows_kernel:
        return MICROSOFT
    if is_windows:
        norm = proc_path.replace("\\", "/").lower()
        if _WINDOWS_FIRST_PARTY_RE.match(norm):
            return MICROSOFT
        return THIRD_PARTY
    lower_path = proc_path.lower()
    if lower_path.startswith(_APPLE_EXCLUDED_PREFIXES):
        return THIRD_PARTY
    if lower_path.startswith(_APPLE_PREFIXES):
        return APPLE
    if not lower_path and bundle_id.lower().startswith("com.apple."):
        return APPLE
    return THIRD_PARTY


def is_first_party(party: str) -> bool:
    """True when `party` is a 1st-party OS vendor (`APPLE` or `MICROSOFT`)."""
    return party in (APPLE, MICROSOFT)


def party_label(party: str) -> str:
    """Human-readable label for `party`, defaulting to `"3rd-party"`."""
    return _LABELS.get(party, _LABELS[THIRD_PARTY])


def party_rank(party: str) -> int:
    """Sort rank for `party`: 0 for 1st-party, 1 for 3rd-party."""
    return 0 if is_first_party(party) else 1

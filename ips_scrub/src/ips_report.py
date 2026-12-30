"""Write and walk a macOS crash report (``.ips``), and name its keep-list.

Reading and bounding a report, and the :class:`Report` it parses into, live in
``ips_parse``; this module re-exports those names, so its importers need only this one.

The keep-list is the four sets below. A top-level key on a ``*_KEEP`` set keeps its value; every other top-level key is replaced by
:data:`REDACTED`. The ``*_REDACT`` sets are the keys known to identify a machine, account,
session or run, which are redacted without comment; any key on neither set is redacted too,
and reported, so the keep-list is extended deliberately. Each key's reason is in
``ips_scrub.md``, which a test holds to these sets.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path

# The parsing half lives in ips_parse so a reader that never scrubs can import it alone.
# Re-exported here because ips_check, ips_redact, ips_excerpt and the suites import these
# names from ips_report.
from ips_parse import (
    BODY,
    HEADER,
    MAX_BYTES,
    MAX_DEPTH,
    IpsError,
    ReadError,
    Report,
    parse_report,
    read_report,
)

__all__ = [
    "BODY",
    "BODY_KEEP",
    "BODY_REDACT",
    "HEADER",
    "HEADER_KEEP",
    "HEADER_REDACT",
    "MAX_BYTES",
    "MAX_DEPTH",
    "REDACTED",
    "IpsError",
    "ReadError",
    "Removed",
    "Report",
    "dump_report",
    "parse_report",
    "read_report",
    "shape_path",
    "write_atomic",
]

#: What every removed value reads as.
REDACTED = "<redacted>"

HEADER_KEEP = frozenset(
    {
        "app_name",
        "app_version",
        "build_version",
        "bug_type",
        "bundleID",
        "is_first_party",
        "name",
        "os_version",
        "platform",
        "roots_installed",
        "share_with_app_devs",
        "slice_uuid",
        "timestamp",
    }
)
HEADER_REDACT = frozenset({"incident_id"})
BODY_KEEP = frozenset(
    {
        "bug_type",
        "buildInfo",
        "bundleInfo",
        "captureTime",
        "codeSigningFlags",
        "codeSigningID",
        "codeSigningTeamID",
        "codeSigningTrustLevel",
        "codeSigningValidationCategory",
        "cpuType",
        "deployVersion",
        "developerMode",
        "exception",
        "extMods",
        "faultingThread",
        "instructionByteStream",
        "ktriageinfo",
        "legacyInfo",
        "modelCode",
        "osVersion",
        "os_fault",
        "pid",
        "procLaunch",
        "procName",
        "procPath",
        "procRole",
        "roots_installed",
        "sharedCache",
        "sip",
        "termination",
        "threads",
        "throttleTimeout",
        "translated",
        "trmStatus",
        "usedImages",
        "version",
        "vmRegionInfo",
        "vmSummary",
        "vmregioninfo",
    }
)
BODY_REDACT = frozenset(
    {
        "bootSessionUUID",
        "chargingStatus",
        "coalitionID",
        "coalitionName",
        "codeSigningAuxiliaryInfo",
        "codeSigningMonitor",
        "crashReporterKey",
        "incident",
        "logWritingSignature",
        "parentPid",
        "parentProc",
        "procExitAbsTime",
        "procStartAbsTime",
        "responsiblePid",
        "responsibleProc",
        "sleepWakeUUID",
        "trialInfo",
        "uptime",
        "userID",
    }
)

_INDEX = re.compile(r"\[\d+\]")


@dataclass(frozen=True)
class Removed:
    """What a scrub removed, for the leftover check to search the output for.

    ``strings`` and ``numbers`` are every string and integer value it redacted;
    ``processes`` the parent and responsible process names among them, which a field
    naming a process is compared against at any length.
    """

    strings: tuple[str, ...] = ()
    numbers: tuple[int, ...] = ()
    processes: tuple[str, ...] = ()


def dump_report(report: Report) -> str:
    """Serialize *report* in the two-part shape: a one-line header, then the indented body."""
    return json.dumps(report.head) + "\n" + json.dumps(report.body, indent=2) + "\n"


def write_atomic(path: Path, text: str) -> None:
    """Write *text* beside *path* and rename it over *path*, so no reader sees half a file.

    The temp file gets a fresh unique name (``mkstemp``), never a fixed one a leftover or a
    planted link could already hold. A failure leaves *path* as it was.
    """
    handle, name = tempfile.mkstemp(
        dir=path.parent, prefix=f".{path.name}.", suffix=".new"
    )
    temp = Path(name)
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def shape_path(where: str) -> str:
    """A location with its list indices dropped: ``body.usedImages[3].uuid`` to ``[]``."""
    return _INDEX.sub("[]", where)

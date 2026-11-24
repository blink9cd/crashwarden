"""Shared test fixture: an INVENTED macOS crash report, built by hand to the ``.ips`` shape.

Every value here is an obvious fake: zero-padded UUIDs, the account name ``fakeperson``,
and process names no machine runs. Home and temp paths are assembled at runtime from parts,
so this source holds no home-rooted path literal for a PII scanner to
refuse. The module also puts the tool's folder and its ``src/`` on ``sys.path``, so each
suite needs only ``import _ips_fixture``.
"""

from __future__ import annotations

import copy
import json
import re
import sys
from pathlib import Path
from typing import Any

TOOL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOL_DIR))
sys.path.insert(0, str(TOOL_DIR / "src"))

#: The invented account the fixture's home paths belong to.
FAKE_USER = "fakeperson"
#: A second invented account, for home paths that are not the running account's.
OTHER_USER = "otheracct"
#: A home folder for that account, built from parts (see the module docstring).
FAKE_HOME = "/" + "Users" + "/" + FAKE_USER
#: A per-user temp folder in the shape macOS gives one.
FAKE_TEMP = "/private/var/" + "folders/zz/zyxw_fake0000000000000000gn/T"

#: Identifier-shaped fakes, one per shape the leftover check recognizes.
FAKE_SESSION_UUID = "00000000-0000-4000-8000-0000000000AA"
FAKE_SIGNATURE = "0" * 39 + "f"
FAKE_BINARY_UUID = "00000000-0000-4000-8000-0000000000bb"
FAKE_DYLD_UUID = "00000000-0000-4000-8000-0000000000cc"
FAKE_CACHE_UUID = "00000000-0000-4000-8000-0000000000dd"

_HEAD: dict[str, Any] = {
    "app_name": "demo_tool",
    "timestamp": "2001-02-03 04:05:06.00 -0500",
    "app_version": "",
    "slice_uuid": FAKE_BINARY_UUID,
    "build_version": "",
    "platform": 1,
    "share_with_app_devs": 0,
    "is_first_party": 1,
    "bug_type": "309",
    "os_version": "macOS 99.1 (99A123)",
    "roots_installed": 0,
    "name": "demo_tool",
    "incident_id": FAKE_SESSION_UUID,
}


def _frames() -> list[dict[str, Any]]:
    """The crashing thread's stack: two symbolized frames and one bare offset."""
    return [
        {
            "imageOffset": 100,
            "symbol": "demo_crash",
            "symbolLocation": 8,
            "imageIndex": 0,
        },
        {"imageOffset": 200, "imageIndex": 0},
        {"imageOffset": 300, "symbol": "start", "symbolLocation": 4, "imageIndex": 1},
    ]


def _state() -> dict[str, Any]:
    """An ARM64 thread state with four general registers and the named ones."""
    return {
        "x": [{"value": n} for n in (0, 1, 2, 10)],
        "flavor": "ARM_THREAD_STATE64",
        "fp": {"value": 16},
        "lr": {"value": 32},
        "sp": {"value": 48},
        "pc": {"value": 64},
        "far": {"value": 10},
        "cpsr": {"value": 0},
        "esr": {"value": 0, "description": "(Data Abort) byte read Translation fault"},
    }


def _body() -> dict[str, Any]:
    """The JSON body, with every redacted field holding an invented value."""
    return {
        "uptime": 1000,
        "procRole": "Unspecified",
        "version": 2,
        "userID": 501,
        "deployVersion": 210,
        "modelCode": "DemoModel1,1",
        "coalitionID": 4242,
        "osVersion": {"train": "macOS 99.1", "build": "99A123", "releaseType": "User"},
        "captureTime": "2001-02-03 04:05:06.7890 -0500",
        "codeSigningMonitor": 2,
        "incident": FAKE_SESSION_UUID,
        "pid": 4321,
        "translated": False,
        "cpuType": "ARM-64",
        "roots_installed": 0,
        "bug_type": "309",
        "procLaunch": "2001-02-03 04:05:05.1234 -0500",
        "procStartAbsTime": 1111111111,
        "procExitAbsTime": 2222222222,
        "procName": "demo_tool",
        "procPath": FAKE_HOME + "/*/demo_tool",
        "parentProc": "fakeparentshell",
        "parentPid": 4000,
        "coalitionName": "com.example.fakecoalition",
        "crashReporterKey": FAKE_SESSION_UUID,
        "responsiblePid": 3999,
        "responsibleProc": "fakeresponsible",
        "codeSigningID": "demo_tool",
        "codeSigningTeamID": "",
        "codeSigningFlags": 570425857,
        "codeSigningValidationCategory": 10,
        "codeSigningTrustLevel": 4294967295,
        "codeSigningAuxiliaryInfo": 0,
        "chargingStatus": {"externalSourceConnected": True},
        "instructionByteStream": {"beforePC": "AAAA", "atPC": "BBBB"},
        "bootSessionUUID": FAKE_SESSION_UUID,
        "sleepWakeUUID": FAKE_SESSION_UUID,
        "sip": "enabled",
        "vmRegionInfo": "0xa is not in any region.\nREGION TYPE  START - END\n--->",
        "exception": {
            "codes": "0x0000000000000001, 0x000000000000000a",
            "rawCodes": [1, 10],
            "type": "EXC_BAD_ACCESS",
            "signal": "SIGSEGV",
            "subtype": "KERN_INVALID_ADDRESS at 0x000000000000000a",
        },
        "termination": {
            "flags": 0,
            "code": 11,
            "namespace": "SIGNAL",
            "indicator": "Segmentation fault: 11",
            "byProc": "exc handler",
            "byPid": 4321,
        },
        "vmregioninfo": "0xa is not in any region.",
        "extMods": {"warnings": 0},
        "faultingThread": 0,
        "threads": [
            {
                "triggered": True,
                "id": 77,
                "threadState": _state(),
                "queue": "com.apple.main-thread",
                "frames": _frames(),
            }
        ],
        "usedImages": [
            {
                "source": "P",
                "arch": "arm64",
                "base": 4294967296,
                "size": 16384,
                "uuid": FAKE_BINARY_UUID,
                "path": FAKE_HOME + "/*/demo_tool",
                "name": "demo_tool",
                "CFBundleShortVersionString": "1.0",
                "CFBundleVersion": "7",
            },
            {
                "source": "P",
                "arch": "arm64e",
                "base": 6442450944,
                "size": 655360,
                "uuid": FAKE_DYLD_UUID,
                "path": "/usr/lib/dyld",
                "name": "dyld",
            },
            {"source": "A", "base": 0, "size": 0},
        ],
        "sharedCache": {"base": 1, "size": 2, "uuid": FAKE_CACHE_UUID},
        "vmSummary": (
            "Writable regions: Total=1M\n"
            "Malloc                 1M   2\n"
            "Stack                  1M   1\n"
            "Other                  1M   1\n"
            "TOTAL                  3M   4"
        ),
        "legacyInfo": {"threadTriggered": {"queue": "com.apple.main-thread"}},
        "logWritingSignature": FAKE_SIGNATURE,
        "trialInfo": {"rollouts": [{"rolloutId": "fake", "deploymentId": 1}]},
        "trmStatus": 1,
    }


def raw_head() -> dict[str, Any]:
    """A fresh copy of the invented report's header."""
    return copy.deepcopy(_HEAD)


def raw_body() -> dict[str, Any]:
    """A fresh copy of the invented report's body."""
    return _body()


def ips_text(
    head: dict[str, Any] | None = None, body: dict[str, Any] | None = None
) -> str:
    """Serialize a report the way macOS writes one: a one-line header, then the body."""
    head = raw_head() if head is None else head
    body = raw_body() if body is None else body
    return json.dumps(head) + "\n" + json.dumps(body, indent=2) + "\n"


def write_ips(path: Path, text: str | None = None) -> Path:
    """Write *text* (default: the invented report) to *path* and return it."""
    path.write_text(
        ips_text() if text is None else text, encoding="utf-8", newline="\n"
    )
    return path


#: How long a separator run the start-of-run probes put before each path: any length
#: shows the property, and a short run keeps an unanchored pattern's cost trivial.
PROBE_RUN = 64
#: A separator (plain, JSON-escaped, escaped twice) and a home or temp path written with
#: it: behind a run of that separator, the path patterns match from the run's first
#: character, and from nowhere later inside the run.
RUN_PROBES = (
    ("/", "Users/" + "x9/q"),
    ("\\/", "Users\\/" + "x9"),
    ("\\\\/", "home\\\\/" + "x9"),
    ("/", "var/" + "folders/zz/x"),
    ("\\/", "private\\/var\\/" + "folders\\/zz"),
)


def probe_texts() -> list[str]:
    """Each probe path behind a :data:`PROBE_RUN`-long run of its separator."""
    return [sep * PROBE_RUN + path for sep, path in RUN_PROBES]


def mid_run_starts(pattern: re.Pattern[str], text: str) -> list[int]:
    """The positions inside *text*'s leading separator run where *pattern* matches.

    Every position after the run's first character is tried, the halves of an escaped
    separator included. A pattern that may begin there scans the rest of the run from
    each of them, which is quadratic in the run's length; the anchored path patterns
    refuse every one, which is what keeps a hostile run linear.
    """
    run_end = len(text) - len(text.lstrip("\\/"))
    return [pos for pos in range(1, run_end) if pattern.match(text, pos)]


def unanchored(patterns: tuple[re.Pattern[str], ...]) -> list[str]:
    """Each probe text one of *patterns* matches from inside its separator run.

    Empty when every pattern is anchored to a run's start. A suite asserts this before it
    feeds a megabyte-long run to the patterns, so losing the anchor fails in
    milliseconds rather than hanging the suite for hours.
    """
    return [
        text
        for text in probe_texts()
        for pattern in patterns
        if mid_run_starts(pattern, text)
    ]

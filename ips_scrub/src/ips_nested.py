"""The known key set of each object inside a kept top-level key.

A kept top-level key keeps its value, but an object inside it keeps only the keys listed
for its path here; any other key's value is redacted and reported, as at the top level, so
a key a later macOS adds inside ``threads`` or ``termination`` does not ship unread. Each
set was read from the keys present in real reports and the test fixture; each group's
reason is in ``ips_scrub.md``, which a test holds to this table.

Paths are locations with list indices dropped (``body.threads[].frames[]``). Every register
of a thread state shares one set, so its path names the register ``*``. An object at a path
with no entry (an object where a string was expected, say) has no known keys at all.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from types import MappingProxyType

#: The keys a register object carries: its value and the annotations macOS adds to it.
_REGISTER_KEYS = frozenset(
    {
        "description",
        "matchesCrashFrame",
        "objc-selector",
        "symbol",
        "symbolLocation",
        "value",
    }
)
#: The three counters macOS keeps for each kind of outside modification.
_EXT_MOD_COUNTS = frozenset({"task_for_pid", "thread_create", "thread_set_state"})

NESTED_KEEP: Mapping[str, frozenset[str]] = MappingProxyType(
    {
        "body.buildInfo": frozenset({"BuildVersion", "ProjectName", "SourceVersion"}),
        "body.bundleInfo": frozenset(
            {"CFBundleIdentifier", "CFBundleShortVersionString", "CFBundleVersion"}
        ),
        "body.exception": frozenset(
            {
                "codes",
                "message",
                "namespc",
                "rawCodes",
                "reason",
                "signal",
                "subtype",
                "type",
            }
        ),
        "body.extMods": frozenset({"caller", "system", "targeted", "warnings"}),
        "body.extMods.caller": _EXT_MOD_COUNTS,
        "body.extMods.system": _EXT_MOD_COUNTS,
        "body.extMods.targeted": _EXT_MOD_COUNTS,
        "body.instructionByteStream": frozenset({"atPC", "beforePC"}),
        "body.legacyInfo": frozenset({"threadTriggered"}),
        "body.legacyInfo.threadTriggered": frozenset({"name", "queue"}),
        "body.osVersion": frozenset({"build", "releaseType", "train"}),
        "body.os_fault": frozenset({"category", "format", "process", "subsystem"}),
        "body.sharedCache": frozenset({"base", "size", "uuid"}),
        "body.termination": frozenset(
            {"byPid", "byProc", "code", "flags", "indicator", "namespace"}
        ),
        "body.threads[]": frozenset(
            {"frames", "id", "name", "queue", "threadState", "triggered"}
        ),
        "body.threads[].frames[]": frozenset(
            {
                "imageIndex",
                "imageOffset",
                "sourceFile",
                "sourceLine",
                "symbol",
                "symbolLocation",
            }
        ),
        "body.threads[].threadState": frozenset(
            {"cpsr", "esr", "far", "flavor", "fp", "lr", "pc", "sp", "x"}
        ),
        "body.threads[].threadState.*": _REGISTER_KEYS,
        "body.threads[].threadState.*[]": _REGISTER_KEYS,
        "body.usedImages[]": frozenset(
            {
                "CFBundleIdentifier",
                "CFBundleShortVersionString",
                "CFBundleVersion",
                "arch",
                "base",
                "name",
                "path",
                "size",
                "source",
                "uuid",
            }
        ),
    }
)

#: A register's own name inside a thread state, which every register's path shares.
_REGISTER = re.compile(r"(\.threadState)\.[^.\[]+")


def known_keys(shape: str) -> frozenset[str]:
    """The keys an object at *shape* (a location without indices) may keep."""
    return NESTED_KEEP.get(_REGISTER.sub(r"\1.*", shape), frozenset())

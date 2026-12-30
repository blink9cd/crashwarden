"""Bucket rules: sort each crash report into a named bucket before triage.

The rules file is an ordered list of `[[rule]]` tables, read as strictly as the store
(`cs_store`): an unknown key, a bad value, a NUL, a lone surrogate, or a home-folder path is
refused. The first rule whose every match key matches a row names its bucket; no match is
`wild`. crashsieve ships no rules: which tools count as a lab, a fuzzer, or a build is the
user's data, never code.

cs_row imports the shared `ips_parse` library, so the caller installs it through
`cs_libs.install` before importing this module.
"""

from __future__ import annotations

import fnmatch
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path

import atomic_write
import cs_store
from cs_row import Row

#: Far above any bucket-rules file; a larger file is refused before decoding.
MAX_BUCKETS_BYTES = 1024 * 1024

#: On the session line, in notifications, and under the page's Needs triage.
HEADLINE = "headline"
#: Counted on the session line; listed apart on the page and in the sweep.
QUIET = "quiet"
#: Counted only: never listed as new, never announced.
SILENT = "silent"
#: How loudly a bucket's reports are shown, most visible first. Every module names a
#: display through the three constants above, never by its spelling.
DISPLAYS = (HEADLINE, QUIET, SILENT)
_RULE_KEYS = (
    "bucket",
    "display",
    "producer",
    "process",
    "parent",
    "responsible",
    "claimed",
    "coalition",
)
_NAME = re.compile(r"[a-z][a-z-]{0,63}\Z")
_RESERVED = "wild"
_SURROGATE = re.compile("[\ud800-\udfff]")


class BucketsError(Exception):
    """The rules file cannot be used; the message says why."""


@dataclass(frozen=True)
class Bucket:
    """A report's bucket: its name, how loudly it is shown, and a claim's link if any."""

    name: str
    display: str
    link: str = ""


#: The bucket of every report no rule matches.
WILD = Bucket(_RESERVED, HEADLINE)


@dataclass(frozen=True)
class Rule:
    """One `[[rule]]`: a bucket and the match keys it requires (None means any)."""

    bucket: str
    display: str
    producer: tuple[str, ...] | None = None
    process: str | None = None
    parent: str | None = None
    responsible: tuple[str, ...] | None = None
    claimed: bool | None = None
    #: Globs on the report's coalition: a launchd job's label, which only a crash
    #: report (`.ips`) states.
    coalition: tuple[str, ...] | None = None


@dataclass(frozen=True)
class Rules:
    """The parsed file, rules in file order."""

    rules: tuple[Rule, ...] = ()

    def display_of(self, name: str) -> str | None:
        """The display a bucket name was given, or None when no rule names it."""
        return next((r.display for r in self.rules if r.bucket == name), None)


def _clean(key: str, value: object, kind: str) -> str:
    """`value` as a clean name, or refused, naming why."""
    if isinstance(value, str) and _SURROGATE.search(value):
        raise BucketsError(f"`{key}` holds a lone surrogate code point")
    if not isinstance(value, str) or not value or "\x00" in value:
        raise BucketsError(f"`{key}` must be {kind}")
    return value


def _text(raw: dict[str, object], key: str) -> str | None:
    """An optional non-empty match string, refused when it holds a home-folder path."""
    if key not in raw:
        return None
    value = _clean(key, raw[key], "a non-empty string")
    if cs_store.holds_home_path(value):
        raise BucketsError(f"`{key}` holds a home-folder path")
    return value


def _names(raw: dict[str, object], key: str) -> tuple[str, ...] | None:
    """An optional name or non-empty list of names, any of which may match.

    A list lets one rule survive a client's rename: archived reports keep the name they
    were written with, so `producer = ["new", "old"]` matches both.
    """
    if key not in raw:
        return None
    value = raw[key]
    items = [value] if isinstance(value, str) else value
    kind = "a name or a non-empty list of names"
    if not isinstance(items, list) or not items:
        raise BucketsError(f"`{key}` must be {kind}")
    names = [_clean(key, item, kind) for item in items]
    if any(cs_store.holds_home_path(name) for name in names):
        raise BucketsError(f"`{key}` holds a home-folder path")
    return tuple(names)


def _rule(raw: object) -> Rule:
    """One checked rule table."""
    if not isinstance(raw, dict):
        raise BucketsError("each `rule` must be a table")
    unknown = sorted(set(raw) - set(_RULE_KEYS))
    if unknown:
        raise BucketsError(f"unknown rule key(s): {', '.join(unknown)}")
    bucket = raw.get("bucket")
    if not isinstance(bucket, str) or not _NAME.match(bucket):
        raise BucketsError("`bucket` must be lowercase letters and hyphens")
    if bucket == _RESERVED:
        raise BucketsError("`wild` is reserved for reports no rule matches")
    display = raw.get("display")
    if display not in DISPLAYS:
        raise BucketsError(f"`display` must be one of {', '.join(DISPLAYS)}")
    claimed = raw.get("claimed")
    if claimed is not None and not isinstance(claimed, bool):
        raise BucketsError("`claimed` must be true or false")
    return Rule(
        bucket,
        str(display),
        _names(raw, "producer"),
        _text(raw, "process"),
        _text(raw, "parent"),
        _names(raw, "responsible"),
        claimed,
        _names(raw, "coalition"),
    )


def _check_displays(rules: tuple[Rule, ...]) -> None:
    """A bucket named twice must keep one display, or its reports would flicker."""
    seen: dict[str, str] = {}
    for rule in rules:
        if seen.setdefault(rule.bucket, rule.display) != rule.display:
            raise BucketsError(f"bucket `{rule.bucket}` has two displays")


def _check_repeats(rules: tuple[Rule, ...]) -> None:
    """An identical rule twice is a copy-paste slip: the second could never match first."""
    seen: set[Rule] = set()
    for rule in rules:
        if rule in seen:
            raise BucketsError(f"bucket `{rule.bucket}` repeats a rule")
        seen.add(rule)


# fuzz-target
def parse_buckets(text: str) -> Rules:
    """Parse a rules file's text, refusing anything malformed.

    :raises BucketsError: not TOML, an unknown key, a bad value, a bucket given two
        displays, or a rule repeated exactly.
    """
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as error:
        raise BucketsError(f"not TOML: {error}") from None
    except RecursionError:
        # tomllib parses nested arrays recursively, so deep enough nesting exhausts the
        # stack before it can report a decode error (as `cs_store.parse_store` notes).
        raise BucketsError("not TOML: nested too deeply") from None
    unknown = sorted(set(data) - {"rule"})
    if unknown:
        raise BucketsError(f"unknown top-level key(s): {', '.join(unknown)}")
    raw = data.get("rule", [])
    if not isinstance(raw, list):
        raise BucketsError("`rule` must be an array of tables ([[rule]])")
    rules = tuple(_rule(item) for item in raw)
    _check_displays(rules)
    _check_repeats(rules)
    return Rules(rules)


def load_buckets(path: Path | None) -> Rules:
    """Read the rules file; none named, or none there, is no rules (every report wild).

    Only a missing file reads as empty, as in `cs_store.load_store`: a directory or an
    unsearchable folder is refused, never taken as "no rules".

    :raises BucketsError: the file cannot be read, or `parse_buckets` refuses it.
    """
    if path is None:
        return Rules()
    try:
        raw = atomic_write.read_bytes_nofollow(path, max_bytes=MAX_BUCKETS_BYTES).data
        text = raw.decode("utf-8")
    except FileNotFoundError:
        return Rules()
    except (atomic_write.ReadRefused, OSError, UnicodeDecodeError) as error:
        raise BucketsError(f"cannot read {path}: {error}") from None
    return parse_buckets(text)


def _matches(rule: Rule, row: Row, claim_bucket: str | None) -> bool:
    """Whether every match key the rule sets holds for the row."""
    checks = (
        rule.producer is None or row.producer in rule.producer,
        rule.process is None or fnmatch.fnmatchcase(row.process, rule.process),
        rule.parent is None or row.parent == rule.parent,
        rule.responsible is None or row.responsible in rule.responsible,
        rule.claimed is None or rule.claimed == (claim_bucket is not None),
        rule.coalition is None or _coalition_matches(row.coalition, rule.coalition),
    )
    return all(checks)


def _coalition_matches(coalition: str, globs: tuple[str, ...]) -> bool:
    """Whether any glob matches `coalition`, case-sensitively, as `process` is matched.

    A report that states no coalition (a hang, a dump, a sanitizer report, or an `.ips`
    without the field) matches no glob, not even `*`: the rule asks for a launchd job,
    and such a report names none.
    """
    return bool(coalition) and any(fnmatch.fnmatchcase(coalition, g) for g in globs)


def assign(row: Row, rules: Rules, *, claim_bucket: str | None) -> Bucket:
    """The row's bucket: a claim's bucket when the rules name it, else the first match.

    `claim_bucket` is the bucket a matching claim asked for, None when no claim matched.
    """
    if claim_bucket is not None:
        display = rules.display_of(claim_bucket)
        if display is not None:
            return Bucket(claim_bucket, display)
    for rule in rules.rules:
        if _matches(rule, row, claim_bucket):
            return Bucket(rule.bucket, rule.display)
    return WILD

"""Checks on the fields of a triage request, shared by the bridge's record and capture actions.

Each check returns the usable value or raises `TriageError`, whose text the triage window
shows. Split out of `mb_triage.py` to keep it under the file-length cap.
"""

from __future__ import annotations

import re
from typing import Final

_SIGNATURE_RE: Final = re.compile(r"^[0-9a-f]{12}\Z")
_SLUG_RE: Final = re.compile(r"^[a-z0-9][a-z0-9-]*\Z")
_MAX_SLUG_LEN: Final = 128
_MAX_LINK_LEN: Final = 500
_MAX_PATH_LEN: Final = 4096
_MAX_LIST_ITEMS: Final = 64
_DAILY_AT_RE: Final = re.compile(r"^(\d{2}):(\d{2})\Z")
_NUL: Final = "\x00"


class TriageError(ValueError):
    """A refused request or failed sibling-tool call, safe to show in the triage UI."""


def validate_signature(value: object) -> str:
    """Validate a 12-character lowercase hexadecimal signature ID."""
    if not isinstance(value, str) or _SIGNATURE_RE.match(value) is None:
        raise TriageError("signature must be 12 lowercase hexadecimal characters")
    return value


def validate_bounded_text(
    value: object, *, field: str, max_len: int, allow_newlines: bool = False
) -> str:
    """Validate a required non-empty bounded string free of NUL and control characters."""
    if not isinstance(value, str):
        raise TriageError(f"{field} must be a string")
    stripped = value.strip()
    if not stripped:
        raise TriageError(f"{field} must not be empty")
    if len(stripped) > max_len:
        raise TriageError(f"{field} exceeds {max_len} characters")
    if _NUL in stripped:
        raise TriageError(f"{field} must not contain NUL")
    if not allow_newlines and any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in stripped):
        raise TriageError(f"{field} must not contain control characters")
    return stripped


def validate_link(value: object) -> str:
    """Validate an optional HTTP(S) reference URL."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise TriageError("link must be a string")
    stripped = value.strip()
    if not stripped:
        return ""
    if len(stripped) > _MAX_LINK_LEN:
        raise TriageError(f"link exceeds {_MAX_LINK_LEN} characters")
    if not (stripped.startswith("https://") or stripped.startswith("http://")):
        raise TriageError("link must start with https:// or http://")
    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in stripped):
        raise TriageError("link must not contain control characters")
    return stripped


def validate_slug(value: object) -> str:
    """Validate a 1-128 character lowercase store entry slug."""
    if (
        not isinstance(value, str)
        or not value
        or len(value) > _MAX_SLUG_LEN
        or _SLUG_RE.match(value) is None
    ):
        raise TriageError(
            "entry slug must be 1-128 lowercase letters, digits, or hyphens"
        )
    return value


def validate_path(
    value: object, *, field: str, allow_empty: bool, error_cls: type[Exception]
) -> str:
    """Validate a filesystem path string (no NUL or newlines, bounded length)."""
    if (
        not isinstance(value, str)
        or len(value) > _MAX_PATH_LEN
        or any(ch in value for ch in (_NUL, "\n", "\r"))
    ):
        raise error_cls(f"{field} must be a valid path string")
    trimmed = value.strip()
    if not allow_empty and not trimmed:
        raise error_cls(f"{field} must be a non-empty path")
    return trimmed


def validate_daily_at(value: object, error_cls: type[Exception]) -> str:
    """Validate a 24-hour `HH:MM` schedule string."""
    match = _DAILY_AT_RE.match(value.strip()) if isinstance(value, str) else None
    if match is None:
        raise error_cls("daily_at must be formatted as HH:MM")
    hour, minute = int(match.group(1)), int(match.group(2))
    if hour > 23 or minute > 59:
        raise error_cls("daily_at must be a valid 24-hour time (00:00-23:59)")
    return f"{hour:02d}:{minute:02d}"


def validate_path_list(
    value: object, *, field: str, allow_empty: bool, error_cls: type[Exception]
) -> list[str]:
    """Validate a JSON list of non-empty path strings."""
    if not isinstance(value, list) or len(value) > _MAX_LIST_ITEMS:
        raise error_cls(f"{field} must be a list of paths")
    cleaned = [
        validate_path(item, field=field, allow_empty=False, error_cls=error_cls)
        for item in value
    ]
    if not allow_empty and not cleaned:
        raise error_cls(f"{field} must contain at least one path")
    return cleaned

"""A sanitizer report's text into its tool, kind and signed frames, by rule version 3.

The rule is `sanitizer-reports.md` beside this suite, and every pattern here is its pattern,
matched with ASCII classes and `.` matching any character. Pure: bytes in, a `Parsed` or a
refusal reason out, never an exception. The file's size cap and its sidecar are
`cs_sanitizer`'s and `cs_sidecar`'s. The two normalization steps the contract states as
end-anchored patterns are written as scans from the end instead: the same result, in time
linear in the frame's length, where a backtracking search is quadratic on a hostile line.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

#: The most lines a report may hold, counting the text after its last `\n` as one.
MAX_LINES: Final = 65536
#: The longest line, in UTF-8 bytes after its one `\r` is dropped.
MAX_LINE_BYTES: Final = 4096
#: The most frame lines a stack may hold.
MAX_STACK: Final = 256
#: Frames signed, at most.
SIGNED_FRAMES: Final = 3
#: Frames kept for page display, at most (matches `.ips`'s `TOP_FRAMES`).
DISPLAY_FRAMES: Final = 8
#: The frame that ends a fuzzer's stack, itself kept.
HARNESS: Final = "LLVMFuzzerTestOneInput"
#: Prefixes of the runtime frames dropped from the top of a stack, case-sensitive.
RUNTIME_PREFIXES: Final = (
    "__sanitizer",
    "__asan",
    "__ubsan",
    "__lsan",
    "__interceptor",
    "___interceptor_",
    "wrap_",
    "fuzzer::",
    "_sigtramp",
)
#: The abort machinery's frames, dropped from the top with the runtime frames: exact,
#: case-sensitive names, and the unsymbolized system C library modules normalization gives.
ABORT_FRAMES: Final = frozenset(
    {
        "abort",
        "__assert_rtn",
        "pthread_kill",
        "__pthread_kill",
        "__pthread_kill_implementation",
        "__pthread_kill_internal",
        "__GI___pthread_kill",
        "raise",
        "__GI_raise",
        "__GI_abort",
        "__assert_fail",
        "__assert_fail_base",
        "libsystem_c.dylib",
        "libsystem_kernel.dylib",
        "libsystem_pthread.dylib",
        "libc.so.6",
    }
)
#: The contract's whitespace: `\s` with ASCII classes, and the only characters trimmed.
WHITESPACE: Final = " \t\n\r\v\f"

TOO_MANY_LINES: Final = f"more than {MAX_LINES} lines"
NOT_UTF8: Final = "not UTF-8"
LONG_LINE: Final = f"a line over {MAX_LINE_BYTES} bytes"
NO_START: Final = "no report start line"
NO_SUMMARY: Final = "no SUMMARY line"
TOO_MANY_FRAMES: Final = f"more than {MAX_STACK} frame lines"

_FLAGS: Final = re.ASCII | re.DOTALL
_START: Final = re.compile(r"ERROR: (?:\w+Sanitizer|libFuzzer):|runtime error:", _FLAGS)
_SUMMARY: Final = re.compile(r"SUMMARY: ([^ ]+): ([^ ]+)", _FLAGS)
_FRAME: Final = re.compile(r"\s*#(\d+)\s+0x[0-9a-fA-F]+\s+(?:in\s+)?(.*)", _FLAGS)
#: A module's inside, between its `(` and the final `)`, which holds no parenthesis.
_MODULE_INSIDE: Final = re.compile(r"([^()]+)\+0x[0-9a-fA-F]+", _FLAGS)
#: A source location's token, which holds no whitespace.
_LOCATION_TOKEN: Final = re.compile(r"\S+:\d+(?::\d+)?", _FLAGS)
_OFFSET: Final = re.compile(r"\+0x[0-9a-fA-F]+\Z", _FLAGS)


@dataclass(frozen=True)
class Parsed:
    """What a report's text gives: tool, kind, signed frames, display frames, headline."""

    tool: str
    kind: str
    frames: tuple[str, ...]
    display_frames: tuple[str, ...] = ()
    headline: str = ""


def holds_start_line(text: str) -> bool:
    """True when `text` holds a match of either start pattern."""
    return _START.search(text) is not None


def program_from_name(name: str) -> str:
    """A report's program from its file name: the name up to its first `.`."""
    return name.split(".", 1)[0]


def _lines(data: bytes) -> list[bytes] | str:
    """The lines of `data`, each without one trailing carriage return, or the refusal.

    The line count is taken from the bytes before anything is decoded or split, so a
    report of many short lines is refused without building a list of them: the cap bounds
    memory as well as time.
    """
    if data.count(b"\n") >= MAX_LINES:
        return TOO_MANY_LINES
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return NOT_UTF8
    lines = [line.removesuffix(b"\r") for line in data.split(b"\n")]
    if any(len(line) > MAX_LINE_BYTES for line in lines):
        return LONG_LINE
    return lines


def _base_name(text: str) -> str:
    """Everything after the last `/`, cut at its first `:`."""
    return text.rsplit("/", 1)[-1].split(":", 1)[0]


def _strip_module(text: str) -> tuple[str, str | None]:
    """`text` without a final `(<module>+0x<hex>)` and the whitespace before it.

    The pattern's `[^()]+` admits no parenthesis, so its `(` can only be the last `(`.
    """
    if not text.endswith(")"):
        return text, None
    opening = text.rfind("(", 0, len(text) - 1)
    inside = text[opening + 1 : -1]
    match = _MODULE_INSIDE.fullmatch(inside)
    if opening < 0 or ")" in inside or match is None:
        return text, None
    return text[:opening].rstrip(WHITESPACE), match.group(1)


def _strip_location(text: str) -> str:
    """`text` without a final whitespace run and `<file>:<line>[:<column>]` token.

    The token holds no whitespace and ends the text, so it is the text's last
    whitespace-free run, and the match starts where the whitespace run before it does.
    """
    token_start = len(text)
    while token_start > 0 and text[token_start - 1] not in WHITESPACE:
        token_start -= 1
    if token_start == 0 or not _LOCATION_TOKEN.fullmatch(text[token_start:]):
        return text
    return text[:token_start].rstrip(WHITESPACE)


# fuzz-target
def normalize_frame(text: str) -> str:
    """One frame line's text, normalized by the contract's four steps, each at most once."""
    start = text.strip(WHITESPACE)
    rest, module = _strip_module(start)
    rest = _strip_location(rest)
    offset = _OFFSET.search(rest)
    if offset is not None:
        rest = rest[: offset.start()]
    frame = rest.strip(WHITESPACE)
    if frame:
        return frame
    return _base_name(module if module is not None else start)


def _is_dropped_on_top(frame: str) -> bool:
    """Whether `frame`, at the top of the stack, is a runtime frame or an abort frame."""
    return frame.startswith(RUNTIME_PREFIXES) or frame in ABORT_FRAMES


def cut_frames(frames: Sequence[str]) -> tuple[str, ...]:
    """The signed frames: runtime and abort frames off the top, the harness cut, three.

    The two kinds drop in one loop, since `_sigtramp` can sit among the abort frames.
    """
    first = 0
    while first < len(frames) and _is_dropped_on_top(frames[first]):
        first += 1
    signed: list[str] = []
    for frame in frames[first : first + SIGNED_FRAMES]:
        signed.append(frame)
        if frame == HARNESS:
            break
    return tuple(signed)


def _is_absolute_path(token: str) -> bool:
    r"""True for POSIX `/...`, Windows drive `C:\...`/`C:/...`, or UNC `\\...` paths."""
    if token.startswith(("/", "\\\\")):
        return True
    return (
        len(token) >= 3 and token[0].isalpha() and token[1] == ":" and token[2] in "/\\"
    )


def _path_basename(text: str) -> str:
    r"""Return the final component of `text`, splitting on both `/` and `\`."""
    sep = max(text.rfind("/"), text.rfind("\\"))
    return text[sep + 1 :] if sep >= 0 else text


def _short_location(text: str) -> str:
    """Shorten a trailing absolute location token to its basename."""
    token_start = len(text)
    while token_start > 0 and text[token_start - 1] not in WHITESPACE:
        token_start -= 1
    token = text[token_start:]
    if (
        token_start == 0
        or not _is_absolute_path(token)
        or not _LOCATION_TOKEN.fullmatch(token)
    ):
        return text
    return f"{text[:token_start]}{_path_basename(token)}"


def _display_frame(text: str) -> str:
    """One raw frame line for display: keeps symbol, source location and basename+offset."""
    start = text.strip(WHITESPACE)
    rest, module = _strip_module(start)
    short_rest = _short_location(rest)
    if module is None:
        return short_rest
    # Keep the basename and offset from `(<path>+0x<hex>)` without leaking host paths.
    opening = start.rfind("(", 0, len(start) - 1)
    inside = start[opening + 1 : -1]
    short_mod = _path_basename(inside)
    return f"{short_rest} ({short_mod})" if short_rest else short_mod


def cut_display_frames(
    raw_frames: Sequence[str], normalized: Sequence[str]
) -> tuple[str, ...]:
    """Up to `DISPLAY_FRAMES` display frames, dropping leading runtime/abort frames."""
    first = 0
    while first < len(normalized) and _is_dropped_on_top(normalized[first]):
        first += 1
    kept: list[str] = []
    for raw_frame, norm in zip(
        raw_frames[first : first + DISPLAY_FRAMES],
        normalized[first : first + DISPLAY_FRAMES],
        strict=True,
    ):
        kept.append(_display_frame(raw_frame))
        if norm == HARNESS:
            break
    return tuple(kept)


def _start_index(lines: Sequence[str]) -> int | None:
    """The index of the first line holding a start pattern, or None."""
    return next((i for i, line in enumerate(lines) if holds_start_line(line)), None)


def _summary(lines: Sequence[str]) -> tuple[str, str] | None:
    """The tool and kind from the first `SUMMARY:` line in `lines`, or None."""
    for line in lines:
        match = _SUMMARY.match(line)
        if match is not None:
            return match.group(1), match.group(2)
    return None


def _stack(lines: Sequence[str]) -> list[str] | None:
    """The stack's frame texts, or None when it holds more than `MAX_STACK` lines.

    The first frame line opens the stack; a later one numbered zero (`#00` too) ends it.
    """
    stack: list[str] = []
    for line in lines:
        match = _FRAME.fullmatch(line)
        if match is None:
            continue
        if stack and not match.group(1).strip("0"):
            break
        stack.append(match.group(2))
        if len(stack) > MAX_STACK:
            return None
    return stack


def parse_report(data: bytes) -> Parsed | str:
    """Parse a report's bytes, or give the first refusal the contract names.

    The checks run in the contract's order: line count, UTF-8, line length, start line,
    `SUMMARY:` line, frame count. The file's size is the caller's check, made before reading.
    """
    raw = _lines(data)
    if isinstance(raw, str):
        return raw
    lines = [line.decode("utf-8") for line in raw]
    start = _start_index(lines)
    if start is None:
        return NO_START
    after = lines[start + 1 :]
    summary = _summary(after)
    if summary is None:
        return NO_SUMMARY
    stack = _stack(after)
    if stack is None:
        return TOO_MANY_FRAMES
    normalized = [normalize_frame(text) for text in stack]
    frames = cut_frames(normalized)
    display_frames = cut_display_frames(stack, normalized)
    headline = lines[start].strip(WHITESPACE)
    return Parsed(summary[0], summary[1], frames, display_frames, headline)

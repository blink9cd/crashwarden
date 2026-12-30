"""Freeze reports as evidence: copy them into a bug's evidence folder with a SHA256SUMS file.

Under investigation, a report must not depend on macOS or crashkeep keeping it, so capture
copies it first. Nothing is overwritten; a same-named file with other content is
a conflict for the person to resolve. When the evidence root is missing (its volume is not
mounted), capture refuses rather than writing somewhere else. A source is refused, also as a
conflict, when its name holds a control character (a line break in it would forge a
SHA256SUMS line), when it is a link or not a regular file, or when it is larger than the
parser's report bound. A minidump is refused outright, before anything is written: it holds
the crashed process's memory, which no scrubber here can clean. So is an Apple kernel panic
report: it holds kernel memory and addresses that `ips_scrub` cannot scrub. So is a sanitizer
report: it holds source paths, often under the home folder, and whatever the program printed.

The shared `atomic_write`, `stdio_utf8` and `ips_parse` libraries must already be
importable: the caller installs them through `cs_libs.install` first.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import atomic_write
import ips_parse
import stdio_utf8
from cs_panic import is_panic_header
from cs_read import read_head
from cs_sanitizer import is_sanitizer_file
from cs_store import is_slug

SUMS_NAME = "SHA256SUMS"
EVIDENCE_PARTS = ("evidence", "crash-reports")
# Evidence can hold whatever a crash captured, so it is readable by its owner only.
COPY_MODE = 0o600
DIR_MODE = 0o700
#: The largest source copied: the parser's report bound, so a `.hang`, which the sweep reads
#: only a prefix of, is bounded like an `.ips`.
MAX_REPORT_BYTES = ips_parse.MAX_BYTES
#: Why a source whose name a terminal or a checksum line would misread is not copied.
UNSAFE_NAME = "not copied: its name holds a control character"
#: Why a capture holding a minidump stops before it writes anything.
MINIDUMP_REFUSED = (
    "a minidump is not captured: it holds the process's memory, "
    "and ips_scrub cannot scrub it"
)
_DUMP_SUFFIX = ".dmp"
#: Why a capture holding a kernel panic stops before it writes anything.
PANIC_REFUSED = (
    "a kernel panic is not captured: it holds kernel memory and addresses, "
    "and ips_scrub cannot scrub it"
)
_PANIC_SUFFIX = ".panic"
_PANIC_HEADER_BYTES = 64 * 1024
#: Why a capture holding a sanitizer report stops before it writes anything.
SANITIZER_REFUSED = (
    "a sanitizer report is not captured: it holds home-folder paths, "
    "and ips_scrub cannot scrub it"
)
#: Why a file already in the folder has no SHA256SUMS line.
UNSUMMABLE_NAME = "left out of SHA256SUMS: its name holds a control character no checksum line can hold"
#: What GNU `sha256sum`, and macOS's `shasum -c`, read back from an escaped line's name.
_GNU_ESCAPES = str.maketrans({"\\": "\\\\", "\n": "\\n"})


class CaptureError(Exception):
    """The destination cannot be used; the message says why."""


@dataclass(frozen=True)
class CaptureResult:
    """File names copied, already present with the same content, and in conflict.

    `refused` holds each source not copied, and each file left out of SHA256SUMS, as
    (name, reason); each counts as a conflict.
    """

    copied: tuple[str, ...]
    present: tuple[str, ...]
    conflicts: tuple[str, ...]
    refused: tuple[tuple[str, str], ...] = ()


def destination(*, to: Path | None, root: Path | None, slug: str | None) -> Path:
    """Where capture writes: `to` if given, else `<root>/<slug>/evidence/crash-reports`.

    :raises CaptureError: neither `to` nor both `root` and `slug`, a slug that is not a
        store slug (so it cannot leave the root), or `root` does not exist.
    """
    if to is not None:
        return to
    if root is None or slug is None:
        raise CaptureError("give --to, or an evidence_root in the config plus --entry")
    # The slug becomes a path under the root: an absolute one or one holding `..` would put
    # the evidence outside it, which the root check below could not see.
    if not is_slug(slug):
        raise CaptureError(
            f"the entry slug {slug!r} must be lowercase letters, digits and hyphens"
        )
    # A missing root most often means its volume is unmounted; creating it would write the
    # evidence onto the startup disk, where nobody will look for it.
    if not root.is_dir():
        raise CaptureError(
            f"the evidence root {root} does not exist: is its volume mounted?"
        )
    return root.joinpath(slug, *EVIDENCE_PARTS)


def _digest(data: bytes) -> str:
    """The hex SHA-256 of `data`."""
    return hashlib.sha256(data).hexdigest()


def sums_line(digest: str, name: str) -> str | None:
    r"""One SHA256SUMS line for `name`, as GNU `sha256sum` writes it; None if none can be.

    A name holding a backslash or a line break is escaped (`\\`, `\n`) and its line starts
    with a backslash, which GNU `sha256sum -c` and macOS's `shasum -a 256 -c` both undo, so
    a line break can never forge a second line. Any other control character, or a lone
    surrogate, has no escape either checker reads, so such a name gets no line.
    """
    if has_unsafe_name(name.replace("\n", "")):
        return None
    if "\\" in name or "\n" in name:
        return f"\\{digest}  {name.translate(_GNU_ESCAPES)}\n"
    return f"{digest}  {name}\n"


def _write_sums(dest: Path) -> list[tuple[str, str]]:
    """Rewrite `dest`'s SHA256SUMS over every regular file in it, sorted, `sha256sum` style.

    A symbolic link in `dest` is skipped, not followed: it is not a captured copy.

    :returns: (name, reason) for each file left out because no line can hold its name.
    """
    lines: list[str] = []
    left_out: list[tuple[str, str]] = []
    for path in sorted(dest.iterdir()):
        if path.name == SUMS_NAME:
            continue
        try:
            data = atomic_write.read_bytes_nofollow(
                path, max_bytes=MAX_REPORT_BYTES
            ).data
        except OSError:
            continue
        line = sums_line(_digest(data), path.name)
        if line is None:
            left_out.append((path.name, UNSUMMABLE_NAME))
        else:
            lines.append(line)
    atomic_write.replace_bytes(
        dest / SUMS_NAME, "".join(lines).encode(), mode=COPY_MODE
    )
    return left_out


def _refuse_dumps(files: Sequence[Path]) -> None:
    """Refuse the whole capture when any source is a minidump.

    Evidence may later be shared, and a dump carries the process's memory, which may hold
    anything the app had open; ips_scrub reads only `.ips` reports.

    :raises CaptureError: with `MINIDUMP_REFUSED`.
    """
    if any(source.suffix.lower() == _DUMP_SUFFIX for source in files):
        raise CaptureError(MINIDUMP_REFUSED)


def _is_panic_source(source: Path) -> bool:
    """True when `source` is a `.panic` file or has a `bug_type: "210"` JSON header."""
    if source.suffix.lower() == _PANIC_SUFFIX:
        return True
    try:
        head = read_head(source, _PANIC_HEADER_BYTES)
    except OSError:
        return False
    if head is None:
        return False
    first_line, sep, _ = head.partition(b"\n")
    if not sep and len(head) >= _PANIC_HEADER_BYTES:
        # First line exceeds our sniff bound: fail closed if it looks like a 210 header.
        return (
            first_line.lstrip().startswith(b"{")
            and b'"bug_type"' in first_line
            and b"210" in first_line
        )
    try:
        parsed = json.loads(first_line.decode("utf-8"))
    except (UnicodeDecodeError, ValueError, RecursionError):
        return False
    return isinstance(parsed, dict) and is_panic_header(parsed)


def _refuse_panics(files: Sequence[Path]) -> None:
    """Refuse the whole capture when any source is an Apple kernel panic report.

    :raises CaptureError: with `PANIC_REFUSED`.
    """
    if any(_is_panic_source(source) for source in files):
        raise CaptureError(PANIC_REFUSED)


def _refuse_sanitizer_reports(files: Sequence[Path]) -> None:
    """Refuse the whole capture when any source is read as a sanitizer report.

    :raises CaptureError: with `SANITIZER_REFUSED`.
    """
    if any(is_sanitizer_file(source) for source in files):
        raise CaptureError(SANITIZER_REFUSED)


def _refuse_links(dest: Path) -> None:
    """Refuse a `dest`, or a SHA256SUMS in it, that is a symbolic link.

    Writing through either would put evidence somewhere other than where the person
    asked, or replace a file outside the evidence folder.

    :raises CaptureError: naming the link.
    """
    for path in (dest, dest / SUMS_NAME):
        if path.is_symlink():
            raise CaptureError(
                f"{path} is a symbolic link: refusing to write through it"
            )


def _matches(target: Path, data: bytes) -> bool | None:
    """Compare what is at `target` with `data`, without following a link.

    :returns: None when nothing is there (a dangling link counts as something), True
        for a regular file holding exactly `data`, False for anything else.
    """
    try:
        existing = atomic_write.read_bytes_nofollow(
            target, max_bytes=MAX_REPORT_BYTES
        ).data
    except FileNotFoundError:
        return None
    except atomic_write.ReadRefused:
        return False
    return _digest(existing) == _digest(data)


def _still_absent(target: Path) -> atomic_write.BeforeRename:
    """A `before_rename` veto: True only while nothing at all is at `target`."""

    def check(_staging: Path) -> bool:
        return not os.path.lexists(target)

    return check


def has_unsafe_name(name: str) -> bool:
    """True when `name` holds a character a terminal acts on or UTF-8 cannot encode."""
    return stdio_utf8.spell_unsafe(stdio_utf8.printable(name)) != name


def _read_source(source: Path) -> atomic_write.NofollowRead | str:
    """The bytes and stat of `source`, or the reason it is refused.

    Read without following a link and at most `MAX_REPORT_BYTES`, so a link, a pipe or an
    endless file put among the reports is refused rather than followed or read for ever.

    :raises FileNotFoundError: nothing is at `source`.
    """
    if has_unsafe_name(source.name):
        return UNSAFE_NAME
    try:
        return atomic_write.read_bytes_nofollow(source, max_bytes=MAX_REPORT_BYTES)
    except atomic_write.ReadRefused as exc:
        return f"not copied: {exc}"


def _copy_new(read: atomic_write.NofollowRead, target: Path) -> bool:
    """Copy `read.data` to the absent `target` with `read.status`'s times; False if it appeared."""
    # The re-check runs just before the rename, so only the rename itself is unguarded:
    # capture assumes it is the only writer into an evidence folder.
    if not atomic_write.replace_bytes(
        target, read.data, mode=COPY_MODE, before_rename=_still_absent(target)
    ):
        return False
    # Keep the source's times from the open descriptor: a report's modification time is
    # part of its evidence, and reusing fstat avoids a post-read stat on the source path.
    os.utime(target, ns=(read.status.st_atime_ns, read.status.st_mtime_ns))
    return True


def capture(files: Sequence[Path], dest: Path) -> CaptureResult:
    """Copy each file into `dest`, never overwriting, then rewrite `dest`'s SHA256SUMS.

    Anything already at a name, other than a regular file with the same bytes, is a
    conflict and is left as it is; so is a source named like the checksum file. A source
    `_read_source` refuses is not copied, and is listed in `refused` with its reason; so is
    a file in the folder whose name no SHA256SUMS line can hold.

    :raises CaptureError: a source is a minidump, a kernel panic, or a sanitizer report, or
        `dest` or its SHA256SUMS is a symbolic link; either way before anything is written.
    """
    _refuse_dumps(files)
    _refuse_panics(files)
    _refuse_sanitizer_reports(files)
    _refuse_links(dest)
    dest.mkdir(parents=True, exist_ok=True, mode=DIR_MODE)
    copied: list[str] = []
    present: list[str] = []
    conflicts: list[str] = []
    refused: list[tuple[str, str]] = []
    for source in files:
        if source.name == SUMS_NAME:
            conflicts.append(source.name)
            continue
        read = _read_source(source)
        if isinstance(read, str):
            refused.append((source.name, read))
            continue
        target = dest / source.name
        same = _matches(target, read.data)
        if same is None:
            (copied if _copy_new(read, target) else conflicts).append(source.name)
        else:
            (present if same else conflicts).append(source.name)
    refused += _write_sums(dest)
    return CaptureResult(
        tuple(copied), tuple(present), tuple(conflicts), tuple(refused)
    )

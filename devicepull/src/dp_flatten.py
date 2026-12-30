"""Flatten a device's nested crash-log copy into one folder, never overwriting anything there.

devicectl copies the domain with its subfolders (`Retired`, `Panics` and others), but
crashkeep reads only files directly in a source, so every regular file anywhere under the
copy goes directly into the destination, by its own name, less a trailing `.synced`: iOS
marks a report a computer has synced `X.ips.synced`, and crashkeep knows a report by `.ips`.

- **Links and special files are skipped.** The walk never follows a link, a linked folder is
  not descended, and anything but a regular file (a link, a pipe, a device) is counted as
  skipped. Each file is read through a no-follow open, so one swapped for a link after the
  walk is refused too.
- **Nothing in the destination is overwritten or deleted.** It is the user's own folder. A
  file with the same bytes under the name or any of its suffixed forms means the file is
  already there, so every existing form is compared, past any gap in the suffixes; a
  different file of that name means the new one takes the first free numeric suffix
  (`name.1.ips`), the rule crashkeep's archive uses. Any entry at a name, a dangling link
  included, makes that name taken. The destination is listed once per flatten, and each
  name is looked up in that listing, kept current as files are placed, rather than probed
  on disk; a name taken by another writer after the listing is still refused by the link
  below, and then judged by its bytes. A destination that cannot be listed places nothing.
- **Each file is written whole, with its time, or not at all.** It is staged beside its
  target (`atomic_write.staging_name`), given the source's modification time, then hard
  linked into place, which refuses a name taken in the meantime rather than replacing it.
  A placed file therefore always carries its time, and a failure before the link places
  nothing. Files are private (`0600`): crash logs carry personal data. The hard link needs
  a file system that has them (APFS or HFS+, not exFAT).

One file that fails (unreadable, too large, no free name) fails alone; the rest go on.

Importing this module puts the shared `atomic_write` library on `sys.path` through
`dp_libs`, so it imports alone as well as from the entry point.
"""

from __future__ import annotations

import os
import secrets
import stat
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import dp_libs
import dp_state

dp_libs.install(Path(__file__).resolve(), ("atomic_write",))

import atomic_write  # noqa: E402 - found only once dp_libs.install above has run

ADDED = "added"
PRESENT = "present"
DEST_FILE_MODE = 0o600
#: Far above any real crash log or panic; a larger file in the domain is not one.
MAX_FILE_BYTES = 64 * 1024 * 1024
#: How many different same-named files the destination may hold.
MAX_SAME_NAME = 1000
#: How many times a file is placed again after its chosen name was taken mid-write.
PLACE_ATTEMPTS = 3
#: What iOS appends to the name of a report a computer has synced.
SYNCED_SUFFIX = ".synced"
#: Bytes of randomness in a staging file's name, as `atomic_write` uses.
_STAGING_TOKEN_BYTES = 8


@dataclass(frozen=True)
class FlattenResult:
    """Counts of files added, already there and skipped, and one line per failed file."""

    added: int
    present: int
    skipped: int
    failures: tuple[str, ...]


@dataclass(frozen=True)
class _Walk:
    """The regular files under a copy, the entries skipped, and the folders unreadable."""

    files: tuple[Path, ...]
    skipped: int
    unreadable: tuple[str, ...]


def candidate_names(name: str) -> Iterator[str]:
    """Yield `name`, then `stem.1.ext`, `stem.2.ext`, ... up to `MAX_SAME_NAME` names."""
    yield name
    stem, dot, ext = name.rpartition(".")
    for n in range(1, MAX_SAME_NAME):
        # A name with no dot, or only a leading one (".a"), has no extension to keep last.
        yield f"{stem}.{n}.{ext}" if dot and stem else f"{name}.{n}"


def _is_regular(path: Path) -> bool:
    """True when `path` is a regular file, judged without following a link."""
    return stat.S_ISREG(os.lstat(path).st_mode)


def _walk(root: Path) -> _Walk:
    """Every regular file under `root`, in a fixed order, never following a link."""
    files: list[Path] = []
    skipped = 0
    unreadable: list[str] = []

    def record_error(exc: OSError) -> None:
        """Note a folder the walk could not list; the rest of the copy still goes on."""
        unreadable.append(dp_state.reason(f"{exc.filename}: {exc.strerror or exc}"))

    for folder, dirs, names in os.walk(root, onerror=record_error, followlinks=False):
        here = Path(folder)
        # A link to a folder is listed among the folders and never descended: count it.
        kept_dirs: list[str] = []
        for name in sorted(dirs):
            candidate = here / name
            try:
                is_link = candidate.is_symlink()
            except OSError as exc:
                record_error(exc)
                continue
            if is_link:
                skipped += 1
            else:
                kept_dirs.append(name)
        dirs[:] = kept_dirs
        for name in sorted(names):
            path = here / name
            try:
                regular = _is_regular(path)
            except OSError as exc:
                record_error(exc)
                continue
            if regular:
                files.append(path)
            else:
                skipped += 1
    return _Walk(tuple(files), skipped, tuple(unreadable))


def _same_bytes(path: Path, data: bytes) -> bool:
    """True when `path` is a regular file holding exactly `data`; a link never matches."""
    info = os.lstat(path)
    if not stat.S_ISREG(info.st_mode) or info.st_size != len(data):
        return False
    return atomic_write.read_bytes_nofollow(path, max_bytes=len(data)).data == data


def _holds(path: Path, data: bytes) -> bool | None:
    """Whether the entry at `path` holds exactly `data`; None when no entry is there.

    A listed name can be gone by the time it is read (a writer that refused our link and
    then removed its own file, say): it is free again, as an on-disk probe would find it.
    """
    try:
        return _same_bytes(path, data)
    except FileNotFoundError:
        return None


def _free_name_or_match(
    data: bytes, name: str, destination: Path, taken: set[str]
) -> str | None:
    """The first free form of `name`, or None when some existing form holds `data`.

    `taken` is every name in `destination`, as listed once by `flatten_tree`; only a taken
    form is read. Every form is looked at, so a copy sitting past a gap (`a.2.ips` with no
    `a.1.ips`) is still found; the forms are bounded by `MAX_SAME_NAME`.

    :raises OSError: every form is taken by different bytes, or one cannot be read.
    """
    free: str | None = None
    for candidate in candidate_names(name):
        held = _holds(destination / candidate, data) if candidate in taken else None
        if held:
            return None
        if held is None and free is None:
            free = candidate
    if free is None:
        raise OSError(f"{MAX_SAME_NAME} different files already named {name}")
    return free


def _create_with_time(target: Path, data: bytes, mtime_ns: tuple[int, int]) -> None:
    """Create `target` holding `data` and carrying `mtime_ns`, whole, or not at all.

    The file is staged beside `target`, finished (bytes, mode and time), then hard linked
    into place, so `target` never appears without its time. The staging name is removed
    whatever happens.

    :raises FileExistsError: something is at `target`; nothing there is changed.
    :raises OSError: staging, writing, setting the time or linking failed.
    """
    staging = target.parent / atomic_write.staging_name(
        target.name, secrets.token_hex(_STAGING_TOKEN_BYTES)
    )
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(staging, flags, DEST_FILE_MODE)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            # On the descriptor, so the mode is exact whatever the umask took off.
            os.chmod(handle.fileno(), DEST_FILE_MODE)
            handle.write(data)
            handle.flush()
            # After the last write, which would otherwise move the time on again.
            os.utime(handle.fileno(), ns=mtime_ns)
            os.fsync(handle.fileno())
        os.link(staging, target)
    finally:
        staging.unlink(missing_ok=True)


def _place(
    data: bytes,
    name: str,
    destination: Path,
    mtime_ns: tuple[int, int],
    taken: set[str],
) -> str:
    """Put `data` in `destination` under `name` or a suffixed form; return the outcome.

    `taken`, the destination's names, gains each name placed or found taken mid-write.

    :raises OSError: a write failed, every candidate name is taken by different bytes, or
        the chosen name kept being taken during the write.
    """
    for _attempt in range(PLACE_ATTEMPTS):
        free = _free_name_or_match(data, name, destination, taken)
        if free is None:
            return PRESENT
        try:
            _create_with_time(destination / free, data, mtime_ns)
        except FileExistsError:
            taken.add(free)
            continue  # taken since the listing: look again, judging it by its bytes
        taken.add(free)
        return ADDED
    raise OSError(f"every free name for {name} was taken during the write")


def place_file(source: Path, destination: Path, taken: set[str]) -> str:
    """Copy the regular file `source` into `destination`, flat; return ADDED or PRESENT.

    `taken` is the destination's names, listed once by the caller and kept current here.

    :raises OSError: `source` is a link, not a regular file, over `MAX_FILE_BYTES` or
        unreadable, or it could not be written.
    """
    read = atomic_write.read_bytes_nofollow(source, max_bytes=MAX_FILE_BYTES)
    times = (read.status.st_atime_ns, read.status.st_mtime_ns)
    return _place(read.data, placed_name(source.name), destination, times, taken)


def placed_name(name: str) -> str:
    """`name` without a trailing `.synced`, the mark iOS adds to a report a computer synced.

    crashkeep knows a report by its `.ips` extension, so `X.ips.synced` must land as
    `X.ips`. A name that is only the suffix is kept as it is.
    """
    stem = name.removesuffix(SYNCED_SUFFIX)
    return stem if stem else name


# fuzz-target
def flatten_tree(root: Path, destination: Path) -> FlattenResult:
    """Flatten every regular file under `root` into the existing folder `destination`.

    The destination is listed once, here, when there is a file to place; one that cannot
    be listed is one failure line and places nothing, since no name in it could be known
    to be free.
    """
    walk = _walk(root)
    added = present = 0
    failures = list(walk.unreadable)
    if not walk.files:
        return FlattenResult(0, 0, walk.skipped, tuple(failures))
    try:
        taken = set(os.listdir(destination))
    except OSError as exc:
        failures.append(dp_state.reason(f"{destination}: {exc.strerror or exc}"))
        return FlattenResult(0, 0, walk.skipped, tuple(failures))
    for path in walk.files:
        try:
            outcome = place_file(path, destination, taken)
        except OSError as exc:
            failures.append(dp_state.reason(f"{path}: {exc.strerror or exc}"))
            continue
        if outcome == ADDED:
            added += 1
        else:
            present += 1
    return FlattenResult(added, present, walk.skipped, tuple(failures))

"""Whether crashwarden's agents start through the signed launcher, decided by location.

Why this exists
---------------
launchd keys a venv agent's launch constraint on the interpreter's code hash, so an
interpreter upgrade kills the agent's next launch. Started through the stably signed
launcher app, the agent is keyed on the launcher's signing identity instead. The
launcher, and its client ``launcher_client``, live in the author's source tree and do not
ship with crashwarden, so a published copy must install the direct form.

So the client is never imported by name. :func:`launcher_client` looks for it under one
root only, with no search upward: the folder as many levels above this module as
:data:`_LAYOUT` has parts, taken only when this module sits at exactly that path under it
and it holds ``.git``. A published copy keeps this module at ``<root>/cw_launcher/``, which
is not that path, so it gets the direct form; only a copy placed at
``<X>/projects/crashwarden/`` matches it, and then the form depends on whether ``<X>``
holds ``.git`` and the client. Even then the client is loaded only when that root,
each folder down to it, the client file, and the launcher CLI the client runs (when
present) are owned by the current user, writable by neither group nor others, and no
symlink (``_trusted_client``): a tree another local account can write must not supply
code that runs as you. The client is then compiled from the source just judged, never
through the import system, whose bytecode cache no one judges (``_exec_client``); the
descriptor it is read from is judged again the same way, so a file swapped in after the
judgment is refused (``_read_source``).

The CLI's bytecode caches are not trusted either: the run seam starts it with ``-B`` and a
``pycache_prefix`` naming a fresh, empty, owner-only folder removed after the call, so no
``__pycache__`` beside its imports is read or written (``_as_locate_run``).

What the check does not cover: the CLI's own imports (its ``src/`` siblings and other
``utilities/`` folders) are trusted as the source tree's own source files. A stranger
cannot create them under a root and folders only you can write; only files of your own
already left writable to others would matter. Everything after the client is found (the
health check, the refusal's wording, the interpreter's spelling) is the client's.

Entry point assumptions: import-only, standard library only. crashkeep, crashsieve, and
devicepull reach it through their bounded library searches. The client's one ``locate`` call goes through
the caller's ``launchd_agent``-shaped run seam, so a test's fake answers it.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable, Sequence
from pathlib import Path
from types import ModuleType
from typing import Final

#: The client's module name, and its folder relative to the source tree's root.
_CLIENT_MODULE: Final = "launcher_client"
_CLIENT_DIR: Final = ("utilities", "stable_launcher", "src")
#: The launcher CLI the client runs, the folder above the client's: judged when present.
_CLI_NAME: Final = "stable_launcher.py"
#: Interpreter flags the CLI runs under: write no bytecode, and look for it only under
#: the prefix that follows, a fresh empty folder per call, so no ``__pycache__`` beside
#: the CLI's imports is ever read (``_as_locate_run``).
_NO_BYTECODE: Final = ("-B", "-X")
_CACHE_PREFIX_OPTION: Final = "pycache_prefix="
#: Opens the judged client: never through a link at its name, and never blocking on a FIFO.
_OPEN_FLAGS: Final = (
    os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
)
#: What marks a checkout's root: a folder in a primary checkout, a file in a linked worktree.
_CHECKOUT_MARKER: Final = ".git"
#: This module's path relative to the source tree's root: the only layout a root is taken from.
_LAYOUT: Final = ("projects", "crashwarden", "cw_launcher", "cw_launcher.py")
#: Where this module sits, and the platform; read at call time, so a test can stand in others.
_LOCATION = Path(__file__).resolve()
_PLATFORM = sys.platform
#: The ownership seams, by path and by open descriptor, read at call time so a test can
#: stand in another file's owner.
_lstat = os.lstat
_fstat = os.fstat
#: Permission bits that let a group or other users write.
_WRITABLE_BY_OTHERS: Final = stat.S_IWGRP | stat.S_IWOTH
#: The only platform the launcher exists on.
_DARWIN: Final = "darwin"
#: The launcher profile crashwarden's agents start through in the author's source tree:
#: Crashwarden Launcher, an app of its own, so the privacy grants its scripts need belong to
#: no other tool's launcher.
PROFILE: Final = "crashwarden"

#: The caller's run seam, ``launchd_agent.Launchctl.run``'s shape.
RunCmd = Callable[[Sequence[str], float], "subprocess.CompletedProcess[str]"]
#: The client's run seam: (argv, timeout in seconds) -> (exit code, stdout, stderr).
LocateRun = Callable[[Sequence[str], float], tuple[int, str, str]]


class LauncherRefused(Exception):
    """The launcher is present but not healthy; ``str()`` is the client's refusal sentence."""


def _launcher_root(location: Path) -> Path | None:
    """The source tree's root holding *location*, or None: never a search upward."""
    depth = len(_LAYOUT)
    if len(location.parts) <= depth or location.parts[-depth:] != _LAYOUT:
        return None
    root = location.parents[depth - 1]
    return root if (root / _CHECKOUT_MARKER).exists() else None


def _uid() -> int | None:
    """The current user's id, or None on Windows, which has no POSIX owners or modes."""
    if sys.platform == "win32":
        return None
    return os.getuid()  # pragma: only-on posix


def _is_yours(info: os.stat_result, uid: int, *, regular: bool = False) -> bool:
    """Whether *info* is no symlink, is owned by *uid*, and is writable by no one else.

    With *regular*, it must also be a regular file.
    """
    return (
        not stat.S_ISLNK(info.st_mode)
        and info.st_uid == uid
        and not info.st_mode & _WRITABLE_BY_OTHERS
        and (not regular or stat.S_ISREG(info.st_mode))
    )


def _owned_by_you(place: Path, uid: int, *, regular: bool = False) -> bool:
    """Whether *place*, judged by ``lstat``, passes ``_is_yours``; False when unreadable."""
    try:
        info = _lstat(place)
    except OSError:
        return False
    return _is_yours(info, uid, regular=regular)


def _cli_trusted(root: Path, uid: int) -> bool:
    """Whether the launcher CLI the client runs is yours, or absent.

    Absent is the client's own answer to give (the direct form), so only a CLI that is
    there is judged.
    """
    cli = root.joinpath(*_CLIENT_DIR[:-1], _CLI_NAME)
    try:
        info = _lstat(cli)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return _is_yours(info, uid, regular=True)


def _client_path(root: Path) -> Path:
    """The client's source file under *root*."""
    return root.joinpath(*_CLIENT_DIR, f"{_CLIENT_MODULE}.py")


def _trusted_client(root: Path, uid: int) -> bool:
    """Whether *root*, each folder down to the client, the client file, and the CLI are yours.

    The client runs as the current user and its answer goes into the agent's plist, so a
    tree another local account could write (a shared or temporary folder) must never
    supply it, nor the CLI it runs. Each place is judged by ``lstat``, so a symlinked one
    counts as untrusted; the client must be a regular file, and the CLI is judged only
    when present (``_cli_trusted``). *uid* is the current user's.
    """
    folders = [
        root.joinpath(*_CLIENT_DIR[:depth]) for depth in range(len(_CLIENT_DIR) + 1)
    ]
    return (
        all(_owned_by_you(place, uid) for place in folders)
        and _owned_by_you(_client_path(root), uid, regular=True)
        and _cli_trusted(root, uid)
    )


def _read_source(path: Path, uid: int) -> bytes | None:
    """The bytes of the judged file at *path*, opened without following a link.

    The opened descriptor is judged again as ``_trusted_client`` judged the path (owned
    by *uid*, writable by no one else, a regular file), so the bytes read are provably
    from a file that passed, even if the path was swapped after it was judged. None when
    it fails, or when the open itself fails: a path swapped for a link refuses with
    ELOOP, and the descriptor is judged before anything is read, so a folder never
    reaches a read.
    """
    try:
        descriptor = os.open(path, _OPEN_FLAGS)
    except OSError:
        return None
    try:
        # Judged before fdopen, which itself refuses a folder with an error, and closed in
        # finally on refusal or error since no file object owns the descriptor yet.
        if not _is_yours(_fstat(descriptor), uid, regular=True):
            return None
        with os.fdopen(descriptor, "rb") as handle:
            descriptor = -1
            return handle.read()
    except OSError:
        return None
    finally:
        if descriptor >= 0:
            os.close(descriptor)


def _exec_client(path: Path, uid: int) -> ModuleType | None:
    """Run the client's source from *path* in a fresh module registered under its name.

    Compiled here from the bytes just read, never through the import system: an import
    would prefer a cached ``.pyc`` in ``__pycache__`` whose recorded mtime and size match
    the source, and no one judges that cache, so its state must not matter. Registered
    before it runs, as an import would be; removed again when running it fails. None,
    with nothing run, when the opened file fails its judgment (``_read_source``).
    """
    source = _read_source(path, uid)
    if source is None:
        return None
    code = compile(source, str(path), "exec", dont_inherit=True)
    module = ModuleType(_CLIENT_MODULE)
    module.__file__ = str(path)
    sys.modules[_CLIENT_MODULE] = module
    try:
        # exec, not an import: only the judged source may run (see the docstring).
        exec(code, module.__dict__)
    except BaseException:
        sys.modules.pop(_CLIENT_MODULE, None)
        raise
    return module


def launcher_client() -> ModuleType | None:
    """``launcher_client`` from this module's source-tree root, or None for the direct form.

    None off macOS, before anything is read, and when the root is not found or holds no
    client, or when the client is not plausibly yours (``_trusted_client``). The client is
    read from its own folder alone (``_exec_client``), so a same-named module elsewhere on
    ``sys.path`` or already in ``sys.modules`` is never taken for it, and ``sys.path`` is
    left as it was. A second call returns the module the first loaded from that file.
    """
    root = None if _PLATFORM != _DARWIN else _launcher_root(_LOCATION)
    uid = None if root is None else _uid()
    if root is None or uid is None or not _trusted_client(root, uid):
        return None
    path = _client_path(root)
    loaded = sys.modules.get(_CLIENT_MODULE)
    if loaded is not None and getattr(loaded, "__file__", None) == str(path):
        return loaded
    return _exec_client(path, uid)


def _without_bytecode_cache(argv: Sequence[str], prefix: str) -> list[str]:
    """*argv*, an interpreter's command, with bytecode off and its cache under *prefix*.

    The flags go right after the interpreter, ahead of the script, where Python reads its
    own options; every other item is passed as given.
    """
    flags = [*_NO_BYTECODE, f"{_CACHE_PREFIX_OPTION}{prefix}"]
    return [argv[0], *flags, *argv[1:]]


def _as_locate_run(run: RunCmd) -> LocateRun:
    """*run* in the client's shape: the completed process's code, stdout and stderr.

    The client's command is the launcher CLI under the venv's interpreter, and the CLI
    imports its ``src/`` siblings and other ``utilities/`` folders through the import
    system, which would prefer a cached ``.pyc`` whose recorded mtime and size match the
    source. No one judges those caches, so the CLI runs with ``-B`` and a
    ``pycache_prefix`` naming a fresh, empty, owner-only folder made for this call alone
    and removed after it: Python then neither reads nor writes any ``__pycache__`` beside
    the sources, and compiles every module it imports from source.
    """

    def locate_run(argv: Sequence[str], timeout: float) -> tuple[int, str, str]:
        """One bounded call through the caller's run seam, with no bytecode cache."""
        prefix = tempfile.mkdtemp(prefix="cw_launcher-")
        try:
            done = run(_without_bytecode_cache(argv, prefix), timeout)
        finally:
            shutil.rmtree(prefix)
        return done.returncode, done.stdout, done.stderr

    return locate_run


def launcher_program(
    script: Path,
    script_args: Sequence[str],
    *,
    run: RunCmd,
    executable: str,
    prefix: str,
    base_prefix: str,
) -> list[str] | None:
    """The agent's launcher-form ProgramArguments, or None for the caller's direct form.

    *script* is passed as given, so the caller hands it resolved; the interpreter is the
    client's spelling of *executable* in the environment *prefix* and *base_prefix* name.
    The launcher asked is :data:`PROFILE`'s, so a refusal ends with that profile's fix.

    :raises LauncherRefused: the launcher is present but not healthy.
    """
    client = launcher_client()
    if client is None:
        return None
    python = client.venv_python(executable, prefix, base_prefix)
    try:
        program = client.launcher_program(
            str(script),
            list(script_args),
            run=_as_locate_run(run),
            python=python,
            platform=_PLATFORM,
            profile=PROFILE,
        )
    except client.LauncherRefused as error:
        raise LauncherRefused(str(error)) from error
    return None if program is None else [str(arg) for arg in program]

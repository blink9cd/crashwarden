"""`build`: compile the app's package, assemble the `.app` bundle, and sign and verify it.

`build_bundle` runs ``swift build -c release`` on the package under ``app/`` beside the
entry script, into a private (0700) scratch folder inside the app's data folder (never
into the checkout, where swift_gate builds, and never under a shared temporary folder where
another user could swap the product before it is signed), asks SwiftPM with
``--show-bin-path`` where the product went, and assembles
``<out>/<app name>/Contents/{MacOS/<executable>, Info.plist}``. With an identity it then
signs the bundle with the hardened runtime and verifies the signature with
``codesign --verify --strict``. The output folder is made absolute first. Before making
anything else a signed build makes a missing output folder 0700 (chmodded through a
descriptor that never follows a link) and refuses one that is not a secure path: a link
is resolved once, and the folder and every folder above it must be the user's or root's
and closed to others' writes (a sticky folder above it excepted, as ``/tmp`` is); the
bundle is then assembled and signed in that resolved folder. An existing folder's mode
is never changed. The hardened runtime makes the loader ignore ``DYLD_``
variables and load only Apple's or the app's own team's libraries, so nothing can be
injected into the app through its environment; the app needs no entitlement to give any
of that back, since it loads no plug-in, runs no JIT code, and asks for no privacy grant.

The steps themselves are signed_app's (`app_bundle` builds, assembles and signs,
`app_install.make_private` makes each private folder); this module supplies the app's
values: its package, its scratch folder, its Info.plist and the signing setting its
layout names. The Info.plist marks a menu-bar app (`LSUIElement`, which
`app_bundle.info_plist` always sets) and nothing more: the app sends no Apple event and
opens no network connection, so it states no Apple-events or local-networking key, and
its status commands read only their own state, so it states no privacy reason either.

The signing identity is a local setting, read by swift_gate's own reader from a file that
must live outside every checkout. It is never printed: it is shown only by
`render_identity`, and every codesign output passes through `redact` first.

A refusal is `Refused` (exit 2); a build, sign or verify that fails is `BuildFailed`
(exit 1). Both carry a message that is safe to print.

Entry point assumptions: imported by the tool's modules, with `src/`, signed_app's
``src/`` and the shared libraries on `sys.path`.
"""

from __future__ import annotations

import hashlib
import os
import sys
from pathlib import Path
from typing import Final

import app_bundle
import swgate_signing
from app_bundle import BuildFailed, Refused, bundle_executable, verify_argv
from app_install import make_private
from mb_host import Host
from mb_layout import Layout

if sys.platform == "win32":
    # A missing output folder is chmodded through a POSIX no-follow descriptor; this arm
    # also lets a win32 type-check pass treat those names as unreachable.
    raise ImportError("the menu-bar app needs macOS")  # pragma: only-on win32

__all__ = [
    "APP_PACKAGE_DIRNAME",
    "SCRATCH_DIRNAME",
    "BuildFailed",
    "Refused",
    "app_package",
    "build_bundle",
    "bundle_executable",
    "info_plist",
    "read_identity",
    "run_build",
    "scratch_path",
    "verify_argv",
]

#: The Swift package's folder, beside the entry script.
APP_PACKAGE_DIRNAME: Final = "app"
#: The folder inside the data folder every build scratches into.
SCRATCH_DIRNAME: Final = ".scratch"
#: The mode a missing output folder is made with: the user's alone.
_PRIVATE_MODE: Final = 0o700
#: How a folder this module made is opened to chmod it: never through a link.
_NO_FOLLOW_FOLDER: Final = os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY
#: How many hex digits of the package path's digest name its scratch folder.
_SCRATCH_HASH_CHARS: Final = 16


def app_package(host: Host) -> Path:
    """The Swift package beside this checkout's entry script."""
    return host.script.parent / APP_PACKAGE_DIRNAME


def scratch_path(host: Host, layout: Layout) -> Path:
    """The package's own scratch folder in the data folder, keyed on the package's path.

    Keyed so two checkouts never share one SwiftPM cache.
    """
    resolved = str(app_package(host).resolve()).encode("utf-8")
    digest = hashlib.sha256(resolved).hexdigest()[:_SCRATCH_HASH_CHARS]
    return layout.paths(host.home).data_dir / SCRATCH_DIRNAME / digest


def _prepare_scratch(host: Host, layout: Layout) -> Path:
    """The scratch folder, made private along with the two folders that hold it."""
    scratch = scratch_path(host, layout)
    for folder in (scratch.parent.parent, scratch.parent, scratch):
        make_private(folder)
    return scratch


def info_plist(layout: Layout) -> bytes:
    """The bundle's Info.plist: its names, its version, and the menu-bar app mark."""
    return app_bundle.info_plist(layout)


def read_identity(host: Host, layout: Layout) -> str:
    """The configured signing identity; Refused when absent, inside a checkout or malformed."""
    return app_bundle.read_identity(host, layout.paths(host.home).signing_config)


def _make_missing_out_dir(out_dir: Path) -> None:
    """Make `out_dir` mode 0700 when it is missing; an existing one is left as it is.

    Missing parents are made as `assemble` makes them. Only a folder this call made is
    chmodded (the umask may have narrowed it), and through a descriptor opened without
    following a link, so a link swapped in after the mkdir fails the open rather than
    having its target chmodded. A folder the caller chose keeps its mode.
    """
    try:
        out_dir.mkdir(mode=_PRIVATE_MODE, parents=True)
    except FileExistsError:
        return
    except OSError as error:
        raise _not_made(out_dir, error) from None
    try:
        descriptor = os.open(out_dir, _NO_FOLLOW_FOLDER)
    except OSError as error:
        raise _not_made(out_dir, error) from None
    try:
        os.fchmod(descriptor, _PRIVATE_MODE)
    finally:
        os.close(descriptor)


def _not_made(out_dir: Path, error: OSError) -> BuildFailed:
    """The failure naming the output folder that could not be made, and the error's kind."""
    return BuildFailed(
        f"could not make the output folder {out_dir} ({type(error).__name__})"
    )


def build_bundle(
    host: Host, layout: Layout, out_dir: Path, identity: str | None
) -> Path:
    """Build, assemble, and, with an `identity`, sign and verify; return the bundle.

    `out_dir` is made absolute first, against this process's working folder, since the
    tools run from the entry script's. With an `identity`, a missing `out_dir` is made
    private, then judged as a secure path (`require_signable_folder`): a folder that
    another user, or anything above it, could change is refused before the scratch folder
    is made or anything compiles. The bundle is then assembled and signed in the resolved
    folder that check returned, so a link swapped after it leads nowhere.
    """
    out_dir = Path(os.path.abspath(out_dir))
    if identity is not None:
        _make_missing_out_dir(out_dir)
        out_dir = app_bundle.require_signable_folder(out_dir, host.home)
    scratch = _prepare_scratch(host, layout)
    built = app_bundle.swift_build(host, app_package(host), scratch, layout.executable)
    bundle = app_bundle.assemble(layout, out_dir, built, info_plist(layout))
    if identity is not None:
        app_bundle.sign_bundle(host, bundle, identity, hardened_runtime=True)
    return bundle


def run_build(host: Host, layout: Layout, out_dir: Path, *, sign: bool) -> int:
    """`--mode build --out DIR [--sign]`: 0 built, and with --sign signed and verified."""
    identity = read_identity(host, layout) if sign else None
    bundle = build_bundle(host, layout, out_dir, identity)
    note = ""
    if identity is not None:
        note = f", signed and verified with {swgate_signing.render_identity(identity)}"
    print(f"built {bundle}{note}", file=host.out)
    return 0

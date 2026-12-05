"""`build`: the tray's package and bundle options, handed to menubar_kit's build.

The build itself is the kit's `mk_bundle`: it compiles the Swift package under ``app/``
beside the entry script into a private scratch folder inside the app's data folder,
assembles
``<out>/<app name>/Contents/{MacOS/<executable>, Info.plist, Resources/AppIcon.icns}``,
and with ``--sign`` makes the output folder safe to sign in, signs the bundle, and
verifies the signature with ``codesign --verify --strict``. This module supplies what is
the tray's own: the package folder, and its options, which sign with the hardened
runtime and carry the app's icon. The hardened runtime makes the loader ignore ``DYLD_``
variables and load only Apple's or the app's own team's libraries, so nothing can be
injected into the app through its environment; the app needs no entitlement to give any
of that back, since it loads no plug-in, runs no JIT code, and asks for no privacy grant.

The Info.plist marks a menu-bar app (`LSUIElement`) and names its icon
(`CFBundleIconFile`), and nothing more: the app sends no Apple event and opens no network
connection, so it states no Apple-events or local-networking key, and its status
commands read only their own state, so it states no privacy reason either. The icon is
built from the two committed drawings in ``icon/`` beside the entry script: signed_app's
`app_icon` renders them with Inkscape into the build's scratch folder, the small drawing for
32 pixels and below, and the kit copies ``AppIcon.icns`` into ``Contents/Resources/``.

Entry point assumptions: imported by the tool's modules, with `src/`, the kit's `src/`,
signed_app's ``src/`` and the shared libraries on `sys.path`, as `menubar.py` arranges.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

import app_icon
import mk_bundle

if TYPE_CHECKING:
    from app_host import Host
    from mk_layout import Layout

#: The Swift package's folder name, beside the entry script.
APP_PACKAGE_DIRNAME: Final = "app"
#: The app's icon drawings, committed beside the entry script.
ICON_DIR: Final = Path(__file__).resolve().parents[1] / "icon"
LARGE_ICON: Final = ICON_DIR / "app-icon.svg"
SMALL_ICON: Final = ICON_DIR / "app-icon-small.svg"


def icon_resources(
    host: Host, scratch: Path
) -> Mapping[str, Path]:  # pragma: only-on posix
    """The app's icon, built in the build's scratch folder from the committed drawings."""
    icns = app_icon.build_icns(LARGE_ICON, scratch, run=host.run, small_svg=SMALL_ICON)
    return {app_icon.ICNS_NAME: icns}


#: Crashwarden signs with the hardened runtime, as its 0.3.0 build did, and carries its
#: icon.
OPTIONS: Final[mk_bundle.BundleOptions] = mk_bundle.BundleOptions(
    hardened_runtime=True,
    plist_extra=MappingProxyType({"CFBundleIconFile": app_icon.ICON_FILE_KEY}),
    resources=icon_resources,
)


def app_package(host: Host) -> Path:  # pragma: only-on posix
    """Return the Swift package beside the entry script."""
    return host.script.parent / APP_PACKAGE_DIRNAME


def run_build(
    host: Host, layout: Layout, out_dir: Path, *, sign: bool
) -> int:  # pragma: only-on posix
    """`--mode build --out DIR [--sign]` through the kit, with the hardened runtime."""
    return mk_bundle.run_build(
        host, layout, app_package(host), out_dir, sign=sign, options=OPTIONS
    )

"""`build`: the tray's package and bundle options, handed to menubar_kit's build.

The build itself is the kit's `mk_bundle`: it compiles the Swift package under ``app/``
beside the entry script into a private scratch folder inside the app's data folder,
assembles
``<out>/<app name>/Contents/{MacOS/<executable>, Info.plist, Resources/{AppIcon.icns,
page-app.json, web/}}``, and with ``--sign`` makes the output folder safe to sign in,
signs the bundle, and verifies the signature with ``codesign --verify --strict``. This
module supplies what is the tray's own: the package folder, and its options, which sign
with the hardened runtime, carry the app's icon, bake ``page-app.json`` for the
interactive triage window, and stage the shipped web UI assets.

The hardened runtime makes the loader ignore ``DYLD_`` variables and load only Apple's or
the app's own team's libraries, so nothing can be injected into the app through its
environment; the app needs no entitlement to give any of that back, since it loads no
plug-in, runs no JIT code, and asks for no privacy grant.

The Info.plist marks a menu-bar app (`LSUIElement`), names its icon
(`CFBundleIconFile`), and registers its `crashwarden://` URL scheme
(`CFBundleURLTypes`) for alert notification hand-off, and nothing more: the app sends no
Apple event and opens no network connection, so it states no Apple-events or
local-networking key, and its status commands read only their own state, so it states no
privacy reason either. The icon is copied from the prebuilt ``AppIcon.icns`` beside the
two committed drawings in ``icon/`` (or rendered from those SVGs by signed_app's
`app_icon` when the prebuilt file is absent, the small drawing for 32 pixels and below),
and the kit copies ``AppIcon.icns``, ``page-app.json``, and ``web/`` into
``Contents/Resources/``.

Entry point assumptions: imported by the tool's modules, with `src/`, the kit's `src/`,
signed_app's ``src/`` and the shared libraries on `sys.path`, as `menubar.py` arranges.
"""

from __future__ import annotations

import json
import shutil
import sys
from collections.abc import Mapping
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING, Final

import app_icon
import atomic_write
import mb_triage
import mk_bundle
import sa_notarize
from mb_portable import (
    PORTABLE_CRASHKEEP_REL,
    PORTABLE_CRASHSIEVE_REL,
    PORTABLE_DEVICEPULL_REL,
    PORTABLE_PYTHON_REL,
    PORTABLE_ROOT_REL,
    PORTABLE_SCRIPT_REL,
)

if TYPE_CHECKING:
    from app_host import Host
    from mk_layout import Layout

#: The Swift package's folder name, beside the entry script.
APP_PACKAGE_DIRNAME: Final = "app"
#: The app's icon drawings, committed beside the entry script.
ICON_DIR: Final = Path(__file__).resolve().parents[1] / "icon"
LARGE_ICON: Final = ICON_DIR / "app-icon.svg"
SMALL_ICON: Final = ICON_DIR / "app-icon-small.svg"
#: The interactive triage web UI source folder, beside the entry script.
WEB_DIR: Final = Path(__file__).resolve().parents[1] / "web"
#: The shipped web UI files copied into ``Contents/Resources/web/`` (dev/test files stay out).
WEB_FILES: Final = (
    "index.html",
    "styles.css",
    "panels.css",
    "app.js",
    "clipboard.js",
    "triage_panels.js",
    "triage_state.js",
    "devices_panel.js",
    "devices_rows.js",
    "devices_state.js",
    "setup_state.js",
    "setup_panel.js",
    "slow_calls.js",
)
#: Resource names for the baked PageApp settings and web folder.
PAGE_APP_SETTINGS_NAME: Final = "page-app.json"
WEB_RESOURCE_NAME: Final = "web"
#: How far the app's limit on an action, baked into ``page-app.json``, outlasts the bounded
#: calls the action makes, so a tool that hangs is stopped and named by the bridge.
ACTION_MARGIN_S: Final = 10


def _action_limit(action: str) -> int:
    """The app's limit on `action`, in seconds, past everything the action may wait for."""
    budget = mb_triage.ACTION_BUDGETS_S.get(action, mb_triage.TOOL_TIMEOUT_S)
    return int(budget) + ACTION_MARGIN_S


#: The entry script inside ``page-app.json``'s root, `mb_portable.PORTABLE_ROOT_REL`.
PORTABLE_PAGE_APP_SCRIPT: Final = "./menubar/menubar.py"


def page_app_settings(
    host: Host, *, portable_formula: str | None = None
) -> dict[str, object]:
    """Build the `PageAppCore` settings document for the interactive triage window."""
    if portable_formula is not None:
        mk_bundle.validate_formula(portable_formula)
    script_arg = (
        PORTABLE_PAGE_APP_SCRIPT if portable_formula is not None else str(host.script)
    )
    actions: dict[str, object] = {
        action: {
            "command": [
                "{python}",
                script_arg,
                "--mode",
                "triage-action",
                "--request",
                "{request}",
            ],
            "timeout_seconds": _action_limit(action),
            "cancelable": False,
        }
        for action in mb_triage.ALLOWED_ACTIONS
    }
    doc: dict[str, object] = {
        "name": "crashwarden",
        "display_name": "Crashwarden Triage",
        "open_file_extensions": [".html"],
        "actions": actions,
    }
    if portable_formula is not None:
        doc["homebrew"] = {
            "formula": portable_formula,
            "python_rel": PORTABLE_PYTHON_REL,
            "root_rel": PORTABLE_ROOT_REL,
        }
    else:
        doc["python"] = sys.executable
    return doc


def _build_resources(
    host: Host, scratch: Path, *, portable_formula: str | None = None
) -> Mapping[str, Path]:  # pragma: only-on posix
    """Build the bundle resources in `scratch`: icon, `page-app.json`, and staged `web/`."""
    icns = app_icon.build_icns(LARGE_ICON, scratch, run=host.run, small_svg=SMALL_ICON)
    settings_file = scratch / PAGE_APP_SETTINGS_NAME
    atomic_write.replace_text(
        settings_file,
        json.dumps(
            page_app_settings(host, portable_formula=portable_formula),
            indent=2,
            ensure_ascii=True,
        )
        + "\n",
    )
    staged_web = scratch / WEB_RESOURCE_NAME
    staged_web.mkdir(parents=True, exist_ok=True)
    for name in WEB_FILES:
        shutil.copyfile(WEB_DIR / name, staged_web / name)
    return {
        app_icon.ICNS_NAME: icns,
        PAGE_APP_SETTINGS_NAME: settings_file,
        WEB_RESOURCE_NAME: staged_web,
    }


def icon_resources(
    host: Host, scratch: Path
) -> Mapping[str, Path]:  # pragma: only-on posix
    """Build local bundle resources in `scratch`: icon, `page-app.json`, and `web/`."""
    return _build_resources(host, scratch)


#: The custom URL scheme the app registers for crashsieve alert hand-off.
URL_SCHEME: Final = "crashwarden"
#: The URL type identifier registered in Info.plist.
URL_TYPE_NAME: Final = "local.crashwarden.menubar"
#: Crashwarden signs with the hardened runtime, as its 0.3.0 build did, carries its
#: icon, triage `page-app.json`, and web assets, and registers its `crashwarden://` URL
#: scheme for notification hand-off.
OPTIONS: Final[mk_bundle.BundleOptions] = mk_bundle.BundleOptions(
    hardened_runtime=True,
    plist_extra=MappingProxyType(
        {
            "CFBundleIconFile": app_icon.ICON_FILE_KEY,
            "CFBundleURLTypes": [
                {
                    "CFBundleURLName": URL_TYPE_NAME,
                    "CFBundleURLSchemes": [URL_SCHEME],
                }
            ],
        }
    ),
    resources=icon_resources,
)


def bundle_options(
    *,
    portable_formula: str | None = None,
    secure_timestamp: bool = False,
) -> mk_bundle.BundleOptions:
    """Return `BundleOptions` for local or portable notarizable builds."""
    if portable_formula is None and not secure_timestamp:
        return OPTIONS
    runtime = (
        None
        if portable_formula is None
        else {
            "formula": portable_formula,
            "python_rel": PORTABLE_PYTHON_REL,
            "script_rel": PORTABLE_SCRIPT_REL,
            "scripts": {
                "crashkeep": PORTABLE_CRASHKEEP_REL,
                "crashsieve": PORTABLE_CRASHSIEVE_REL,
                "devicepull": PORTABLE_DEVICEPULL_REL,
            },
        }
    )

    def portable_resources(
        host: Host, scratch: Path
    ) -> Mapping[str, Path]:  # pragma: only-on posix
        return _build_resources(host, scratch, portable_formula=portable_formula)

    return mk_bundle.BundleOptions(
        hardened_runtime=True,
        plist_extra=OPTIONS.plist_extra,
        resources=portable_resources,
        secure_timestamp=secure_timestamp,
        homebrew_runtime=runtime,
    )


def app_package(host: Host) -> Path:  # pragma: only-on posix
    """Return the Swift package beside the entry script."""
    return host.script.parent / APP_PACKAGE_DIRNAME


def run_build(
    host: Host,
    layout: Layout,
    out_dir: Path,
    *,
    sign: bool,
    portable_formula: str | None = None,
    secure_timestamp: bool = False,
    notarize_profile: str | None = None,
    signing_config: str | None = None,
) -> int:  # pragma: only-on posix
    """`--mode build --out DIR [--sign]` through the kit, with the hardened runtime."""
    if notarize_profile is not None:
        if not sign or not secure_timestamp:
            raise mk_bundle.Refused(
                "--notarize-profile requires --sign and --secure-timestamp"
            )
        mk_bundle.validate_notarize_profile(notarize_profile)
    options = bundle_options(
        portable_formula=portable_formula, secure_timestamp=secure_timestamp
    )
    resolved_out = out_dir.resolve()
    code = mk_bundle.run_build(
        host,
        layout,
        app_package(host),
        resolved_out,
        sign=sign,
        options=options,
        signing_config=signing_config,
    )
    if notarize_profile is not None and code == 0:
        bundle = resolved_out / layout.app_name
        result = sa_notarize.notarize_bundle(
            host,
            bundle,
            keychain_profile=notarize_profile,
            out_zip=resolved_out / f"{layout.app_name}.zip",
        )
        print(
            f"notarized {result.zip_path} (sha256 {result.sha256})",
            file=host.out,
        )
    return code

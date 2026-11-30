"""The process-level facts the menu-bar tool's commands read: signed_app's injectable `Host`.

The `Host` and `real_host` live in signed_app's `app_host`; this module names them for the
tool's modules, so each reads its host from here.

Entry point assumptions: imported by the tool's modules, with `src/`, signed_app's
``src/`` and the shared libraries on `sys.path`, as `menubar.py` arranges.
"""

from __future__ import annotations

from app_host import Host, real_host

__all__ = ["Host", "real_host"]

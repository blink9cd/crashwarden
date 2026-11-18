"""Live smoke test: one real notification through osascript.

Opt-in only (CRASHSIEVE_LIVE_NOTIFY=1 on macOS), so an ordinary test run never shows a notification.
Run it by hand once after changing cs_notify, and look for the banner.
"""

from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_notify  # noqa: E402 - needs the library path installed above

#: The explicit opt-in for the one test that shows a real notification.
_LIVE = os.environ.get("CRASHSIEVE_LIVE_NOTIFY") == "1"


@unittest.skipUnless(
    _LIVE and sys.platform == "darwin",
    "set CRASHSIEVE_LIVE_NOTIFY=1 on macOS: it shows a real notification",
)
class LiveNotifyTest(unittest.TestCase):  # pragma: no cover - an explicit opt-in only
    """Post one notification through the real seam."""

    def test_osascript_accepts_the_notification(self) -> None:
        self.assertTrue(
            cs_notify.notify(
                cs_notify.TITLE, "crashsieve live test", run=cs_notify.real_run
            )
        )


if __name__ == "__main__":
    unittest.main()

"""The running process's `Host`: the one place crashsieve reaches the real machine from.

Nothing here runs a process or posts a notification: the notifier, launchd, and Task
Scheduler are handed over as callables that a mode calls only when it needs them.

The shared libraries must already be importable: the caller installs them through
`cs_libs.install` first.
"""

from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path

import cs_agent
import cs_config
import cs_notify
import cw_windows
import launchd_agent
from cs_host import Host


def build(script: Path) -> Host:
    """The real host, `script` being the one an installed agent runs.

    A missing standard stream is replaced for the whole process, not only in the Host, so
    argparse's refusals and an uncaught traceback reach the log as well.
    """
    home = Path.home()
    sys.stdout, sys.stderr = cw_windows.with_log(
        sys.stdout,
        sys.stderr,
        argv=sys.argv[1:],
        default_state=cs_config.default_state_dir(os.environ, home),
    )
    return Host(
        env=os.environ,
        home=home,
        now=lambda: datetime.now().astimezone(),
        out=sys.stdout,
        err=sys.stderr,
        notify=lambda title, text: cs_notify.notify(
            title, text, run=cs_notify.real_run
        ),
        notify_state=lambda title, text, state: cs_notify.notify(
            title, text, run=cs_notify.real_run, state=state
        ),
        launchctl=launchd_agent.real_launchctl,
        python=sys.executable,
        script=script,
        fstab=cs_agent.LIVE_FSTAB,
        prefix=sys.prefix,
        base_prefix=sys.base_prefix,
        platform=sys.platform,
        scheduler=cw_windows.real_scheduler,
        awake_s=cw_windows.real_awake_s,
    )

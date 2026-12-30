"""Tests that a crashsieve run with no standard streams keeps its lines in agent.log.

`cw_windows` is what does it, and its own suite covers the log itself.
"""

from __future__ import annotations

import dataclasses
import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cw_windows  # noqa: E402 - needs the library path installed above
from _cs_cli_harness import CliCase  # noqa: E402 - as above
from bounded_run import run_bounded  # noqa: E402 - as above

SCRIPT = Path(__file__).resolve().parents[1] / "crashsieve.py"
#: Runs the script named first as `pythonw.exe` would: with no standard streams.
_AS_PYTHONW = (
    "import runpy, sys; sys.argv = sys.argv[1:]; sys.stdout = sys.stderr = None; "
    "runpy.run_path(sys.argv[0], run_name='__main__')"
)
_RUN_TIMEOUT_S = 120


class LogThroughMainTest(CliCase):
    """The log's escaping, once `main` has forced the streams to UTF-8."""

    def test_a_lone_surrogate_never_raises_on_the_log(self) -> None:
        kept = io.TextIOWrapper(io.BytesIO(), encoding="ascii")
        for name, out, err in (("both", None, None), ("out", None, kept)):
            with self.subTest(missing=name):
                state = self.root / f"log-{name}"
                streams = cw_windows.with_log(out, err, argv=(), default_state=state)
                self.addCleanup(streams[0].close)
                self.host = dataclasses.replace(
                    self.host, out=streams[0], err=streams[1]
                )
                self.assertEqual(self.main("--mode", "session-check"), 0)
                self.host.out.write("said \udc80\n")
                self.assertEqual((state / "agent.log").read_bytes(), b"said \\udc80\n")
        # A stream that was not missing is still forced, and still strict.
        self.assertEqual((kept.encoding, kept.errors), ("utf-8", "strict"))


class NoStreamsEndToEndTest(unittest.TestCase):
    """The real script in a process that has no standard streams."""

    def test_a_refusal_and_its_usage_reach_the_log(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            env = {
                **os.environ,
                "XDG_CONFIG_HOME": str(root / "config"),
                "XDG_STATE_HOME": str(root / "state-home"),
            }
            state = root / "state"
            command = [sys.executable, "-c", _AS_PYTHONW, str(SCRIPT), "--mode"]
            # Neither run reaches a notifier or a scheduler: both are refused first.
            for extra, code in ((("alert",), 2), (("nonsense",), 2)):
                done = run_bounded(
                    [*command, *extra, "--state", str(state)],
                    env=env,
                    timeout=_RUN_TIMEOUT_S,
                )
                self.assertEqual((done.returncode, done.stdout), (code, ""))
            log = (state / "agent.log").read_text("utf-8")
        self.assertIn("crashsieve: alert needs --store", log)
        self.assertIn("invalid choice: 'nonsense'", log)


if __name__ == "__main__":
    unittest.main()

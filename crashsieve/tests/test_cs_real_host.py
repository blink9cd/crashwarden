"""Tests for cs_real_host: what the real Host is built from, with nothing real run.

Building the Host reaches nothing, so no test reads a real task.
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cw_windows  # noqa: E402 - needs the library path installed above
from _cs_cli_harness import SCRIPT, crashsieve  # noqa: E402 - as above


class RealHostTest(unittest.TestCase):
    """The seams the Windows alerts read, through crashsieve's own `real_host`."""

    def test_it_reads_this_systems_name(self) -> None:
        with mock.patch.object(sys, "platform", "invented"):
            self.assertEqual(crashsieve.real_host().platform, "invented")

    def test_it_reads_the_real_clock_and_the_real_scheduler(self) -> None:
        host = crashsieve.real_host()
        self.assertIs(host.awake_s, cw_windows.real_awake_s)
        self.assertIs(host.scheduler, cw_windows.real_scheduler)
        self.assertEqual(host.script, SCRIPT)


if __name__ == "__main__":
    unittest.main()

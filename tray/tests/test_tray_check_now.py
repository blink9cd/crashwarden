"""Tests for crashwarden's Windows tray `--mode check-now` workflow."""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from collections.abc import Callable
from pathlib import Path

_TESTS_DIR = Path(__file__).resolve().parent
_TRAY_DIR = _TESTS_DIR.parent
_REPO_ROOT = _TRAY_DIR.parent
_TRAY_KIT_TESTS = _REPO_ROOT / "tray_kit" / "tests"
for _entry in (str(_TRAY_DIR), str(_TRAY_KIT_TESTS)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

import _tk_fixtures  # noqa: E402 - after sys.path bootstrap
import tray  # noqa: E402 - module under test


class TestTrayCheckNow(unittest.TestCase):
    """Behavior tests for `--mode check-now`."""

    def setUp(self) -> None:
        """Create an isolated temp directory for each test."""
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_check_now_runs_crashkeep_then_crashsieve(self) -> None:
        """--mode check-now runs crashkeep then crashsieve and exits 0 on success."""
        self.assertTrue(tray.CRASHKEEP_SCRIPT.is_file())
        self.assertTrue(tray.CRASHSIEVE_SCRIPT.is_file())
        state_dir = self.tmp / "cw-state"
        calls: list[tuple[list[str], float]] = []

        def fake_run(
            cmd: list[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            calls.append((cmd, timeout))
            return subprocess.CompletedProcess(cmd, 0, "", "")

        host, _sched, _log, _out, err = _tk_fixtures.make_host(self.tmp)
        code = tray.main(
            ["--mode", "check-now", "--state", str(state_dir)],
            host=host,
            run=fake_run,
        )
        self.assertEqual(code, 0)
        self.assertEqual(err.getvalue(), "")
        self.assertEqual(
            calls,
            [
                (
                    [tray.INTERPRETER, str(tray.CRASHKEEP_SCRIPT), "--mode", "run"],
                    tray.CHECK_STEP_TIMEOUT_S,
                ),
                (
                    [
                        tray.INTERPRETER,
                        str(tray.CRASHSIEVE_SCRIPT),
                        "--mode",
                        "page",
                        "--state",
                        str(state_dir),
                    ],
                    tray.CHECK_STEP_TIMEOUT_S,
                ),
            ],
        )
        # Default --state expands $HOME and works when host is omitted.
        calls.clear()
        fake_home = self.tmp / "home"
        self.assertEqual(
            tray.main(["--mode", "check-now"], home=fake_home, run=fake_run), 0
        )
        self.assertEqual(
            calls[1][0][-1], str(fake_home / ".local" / "state" / "crashwarden")
        )

    def _check_now_run(
        self,
        name: str,
        run_fn: Callable[[list[str], float], subprocess.CompletedProcess[str]],
    ) -> tuple[int, str]:
        """Run `--mode check-now --state <tmp>/st` with *run_fn* and return (code, err)."""
        host, _s, _l, _o, err = _tk_fixtures.make_host(self.tmp / name)
        argv = ["--mode", "check-now", "--state", str(self.tmp / "st")]
        return tray.main(argv, host=host, run=run_fn), err.getvalue()

    def test_check_now_crashkeep_failure_still_runs_crashsieve(self) -> None:
        """crashkeep non-zero still runs crashsieve and exits 2 with truncated detail."""
        calls: list[list[str]] = []
        long_err = "perm denied " * 40

        def fake_run(cmd: list[str], _t: float) -> subprocess.CompletedProcess[str]:
            calls.append(cmd)
            rc = 1 if len(calls) == 1 else 0
            return subprocess.CompletedProcess(cmd, rc, "", long_err if rc else "")

        code, err = self._check_now_run("ck", fake_run)
        self.assertEqual(code, 2)
        self.assertEqual(len(calls), 2)
        self.assertIn("ERROR: crashkeep exited 1: ...", err)

    def test_check_now_crashsieve_failure_and_exceptions_exit_2(self) -> None:
        """crashsieve failure, TimeoutExpired, and OSError each report ERROR and exit 2."""
        sieve = str(tray.CRASHSIEVE_SCRIPT)
        keep = str(tray.CRASHKEEP_SCRIPT)

        def fail_stdout(cmd: list[str], _t: float) -> subprocess.CompletedProcess[str]:
            if sieve in cmd:
                return subprocess.CompletedProcess(cmd, 1, "bad ledger\n", "")
            return subprocess.CompletedProcess(cmd, 0, "", "")

        code1, err1 = self._check_now_run("t1", fail_stdout)
        self.assertEqual(code1, 2)
        self.assertIn("ERROR: crashsieve exited 1: bad ledger", err1)

        def fail_silent(cmd: list[str], _t: float) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(cmd, 1 if sieve in cmd else 0, "", "")

        code2, err2 = self._check_now_run("t2", fail_silent)
        self.assertEqual(code2, 2)
        self.assertEqual(err2.strip(), "ERROR: crashsieve exited 1")

        def fail_exc(
            cmd: list[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            if keep in cmd:
                raise subprocess.TimeoutExpired(cmd, timeout)
            raise OSError("spawn failed")

        code3, err3 = self._check_now_run("t3", fail_exc)
        self.assertEqual(code3, 2)
        self.assertIn("ERROR: crashkeep timed out", err3)
        self.assertIn("ERROR: crashsieve could not start: spawn failed", err3)


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()

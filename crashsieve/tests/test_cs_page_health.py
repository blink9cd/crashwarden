"""Tests for cs_page_health: each agent's health as one sweep page sidebar row."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import time
import types
import unittest
from collections.abc import Callable, Sequence
from pathlib import Path
from unittest import mock

import cs_libs

# cs_page_health imports cs_alert_status, which imports launchd_agent: only cs_libs
# puts that library on sys.path.
cs_libs.install(Path(cs_libs.__file__))
# Test support, so not among the libraries the tool itself installs.
cs_libs.install(
    Path(cs_libs.__file__),
    (("live_pid_guard", ("live_pid_guard",)),),
)

import cs_page_health  # noqa: E402 - needs the library path installed above
from cs_alert_status import OFF, Verdict  # noqa: E402 - as above
from cs_page_health import Health  # noqa: E402 - as above
import live_pid_guard  # noqa: E402 - as above

_Call = tuple[tuple[str, ...], float]
#: How often a test re-probes whether a killed process is gone.
_POLL_S = 0.05
#: The grandchild test's bound: long enough that a loaded machine still starts the child
#: and lets it write its grandchild's pid before the kill.
_GRANDCHILD_BOUND_S = 3.0
#: Windows has no POSIX owners or modes, and root's files are its own whatever it runs.
_SKIP_MODES = sys.platform == "win32" or os.geteuid() == 0
#: The constant reasons a sibling's status is not run.
_WRITABLE_SCRIPT = "status script is writable by others"
_WRITABLE_FOLDER = "status script's folder is writable by others"
_NOT_OWNED_SCRIPT = "status script is not owned by you"
_WRITABLE_SRC = "status script's src folder is writable by others"


def _runner(
    result: tuple[int, bytes] | None,
) -> tuple[Callable[[Sequence[str], float], tuple[int, bytes] | None], list[_Call]]:
    """A fake runner answering `result`, and the list of calls it records."""
    calls: list[_Call] = []

    def run(argv: Sequence[str], timeout: float) -> tuple[int, bytes] | None:
        calls.append((tuple(argv), timeout))
        return result

    return run, calls


def _alive(pid: int) -> bool:
    """Whether a process with `pid` still runs, probed without signaling it.

    Never `os.kill(pid, 0)` alone: on Windows signal 0 is Ctrl+C for the whole console.
    """
    return live_pid_guard.is_running(pid)


def _gone_within(pid: int, *, seconds: float) -> bool:
    """Poll until `pid` is gone, for at most `seconds`: the reaping parent may lag the kill."""
    deadline = time.monotonic() + seconds
    while _alive(pid):
        if time.monotonic() > deadline:
            os.kill(pid, signal.SIGTERM)  # never leave the stray behind the suite
            return False
        time.sleep(_POLL_S)
    return True


class _TempDirCase(unittest.TestCase):
    """A test case with a fresh temporary folder, removed after each test."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)


class SiblingHealthTests(_TempDirCase):
    """sibling_health, through a fake runner."""

    def setUp(self) -> None:
        super().setUp()
        self.script = self.dir / "crashkeep.py"
        self.script.write_text("", encoding="utf-8", newline="\n")
        # Private, whatever the umask: a sibling writable by others is never run.
        self.script.chmod(0o600)

    def _health(self, result: tuple[int, bytes] | None) -> Health:
        run, _ = _runner(result)
        return cs_page_health.sibling_health("c", self.script, python="py", run=run)

    def test_a_switched_off_sibling_is_an_off_row(self) -> None:
        run, _ = _runner((0, b"crashkeep: off (switched off)\n"))
        got = cs_page_health.sibling_health(
            "crashkeep", self.script, python="py", run=run
        )
        self.assertEqual(
            got,
            Health(
                "crashkeep",
                0,
                "crashkeep: off (switched off)",
                "crashkeep.py",
                off=True,
            ),
        )

    def test_the_off_line_counts_only_with_exit_0_and_its_own_name(self) -> None:
        for name, result in (
            ("crashkeep", (1, b"crashkeep: off (switched off)\n")),
            ("crashkeep", (0, b"devicepull: off (switched off)\n")),
            ("crashkeep", (0, b"crashkeep: off (switched off) and more\n")),
        ):
            with self.subTest(result=result):
                run, _ = _runner(result)
                got = cs_page_health.sibling_health(
                    name, self.script, python="py", run=run
                )
                self.assertFalse(got.off)

    def test_a_healthy_status_takes_its_first_line(self) -> None:
        run, calls = _runner((0, b"crashkeep: healthy: last run 2021-03-04\nmore\n"))
        got = cs_page_health.sibling_health(
            "crashkeep", self.script, python="py", run=run
        )
        self.assertEqual(
            got,
            Health(
                "crashkeep",
                0,
                "crashkeep: healthy: last run 2021-03-04",
                "crashkeep.py",
            ),
        )
        self.assertEqual(
            calls,
            [
                (
                    ("py", str(self.script), "--mode", "status"),
                    cs_page_health.STATUS_TIMEOUT,
                )
            ],
        )

    def test_the_timeout_is_ten_seconds(self) -> None:
        self.assertEqual(cs_page_health.STATUS_TIMEOUT, 10.0)

    def test_exit_one_and_two_are_kept(self) -> None:
        for code in (1, 2):
            with self.subTest(code=code):
                self.assertEqual(
                    self._health((code, b"x\n")), Health("c", code, "x", "crashkeep.py")
                )

    def test_another_exit_code_cannot_be_judged(self) -> None:
        for code in (70, -9, 3):
            with self.subTest(code=code):
                self.assertEqual(
                    self._health((code, b"boom\n")),
                    Health("c", 2, f"status exited {code}", "crashkeep.py"),
                )

    def test_no_answer_cannot_be_judged(self) -> None:
        # None is an OSError, or output past the limit.
        self.assertEqual(
            self._health(None),
            Health(
                "c", 2, "status could not run, or wrote over 64 KiB", "crashkeep.py"
            ),
        )

    def test_a_status_that_ran_out_of_time_is_waiting(self) -> None:
        def slow(argv: Sequence[str], timeout: float) -> tuple[int, bytes] | None:
            raise subprocess.TimeoutExpired(list(argv), timeout)

        waiting = Health("c", 75, "status did not answer in time", "crashkeep.py")
        self.assertEqual(
            cs_page_health.sibling_health("c", self.script, python="py", run=slow),
            waiting,
        )
        # Its own launchd reads ran out: the line is the first thing it printed.
        self.assertEqual(
            self._health((75, b"launchd was slow\n")),
            Health("c", 75, "launchd was slow", "crashkeep.py"),
        )

    def test_a_missing_script_reads_not_installed_and_runs_nothing(self) -> None:
        run, calls = _runner((0, b""))
        got = cs_page_health.sibling_health(
            "c", self.dir / "absent.py", python="py", run=run
        )
        self.assertEqual((got, calls), (Health("c", 2, "not installed", ""), []))

    def test_a_folder_in_the_script_place_reads_not_installed(self) -> None:
        folder = self.dir / "folder.py"
        folder.mkdir()
        run, calls = _runner((0, b""))
        got = cs_page_health.sibling_health("c", folder, python="py", run=run)
        self.assertEqual((got, calls), (Health("c", 2, "not installed", ""), []))

    def test_undecodable_output_is_replaced_not_raised(self) -> None:
        self.assertEqual(self._health((0, b"\xff\xfeok\n")).line, "\ufffd\ufffdok")

    def test_empty_output_gives_an_empty_line(self) -> None:
        self.assertEqual(self._health((0, b"")).line, "")


@unittest.skipIf(_SKIP_MODES, "POSIX owners and modes; root owns what it writes anyway")
class SiblingTrustTests(_TempDirCase):
    """A sibling's status runs only when its script and folder are plausibly ours."""

    def setUp(self) -> None:
        super().setUp()
        self.script = self.dir / "crashkeep.py"
        self.script.write_text("", encoding="utf-8", newline="\n")
        self.script.chmod(0o644)
        self.dir.chmod(0o700)

    def _health(self) -> tuple[Health, list[_Call]]:
        run, calls = _runner((0, b"crashkeep: an invented healthy line\n"))
        got = cs_page_health.sibling_health("c", self.script, python="py", run=run)
        return got, calls

    def test_a_private_script_in_a_private_folder_runs(self) -> None:
        got, calls = self._health()
        self.assertEqual(
            got, Health("c", 0, "crashkeep: an invented healthy line", "crashkeep.py")
        )
        self.assertEqual(len(calls), 1)

    def test_a_script_writable_by_others_is_not_run(self) -> None:
        for mode in (0o664, 0o646):
            with self.subTest(mode=oct(mode)):
                self.script.chmod(mode)
                got, calls = self._health()
                self.assertEqual(
                    (got, calls), (Health("c", 2, _WRITABLE_SCRIPT, "crashkeep.py"), [])
                )

    def test_a_folder_writable_by_others_is_not_run(self) -> None:
        for mode in (0o770, 0o707):
            with self.subTest(mode=oct(mode)):
                self.dir.chmod(mode)
                got, calls = self._health()
                self.assertEqual(
                    (got, calls), (Health("c", 2, _WRITABLE_FOLDER, "crashkeep.py"), [])
                )

    def test_a_src_folder_writable_by_others_is_not_run(self) -> None:
        # The sibling puts its src/ on sys.path, so code there runs as the status does.
        src = self.dir / "src"
        src.mkdir()
        for mode in (0o770, 0o707):
            with self.subTest(mode=oct(mode)):
                src.chmod(mode)
                got, calls = self._health()
                self.assertEqual(
                    (got, calls), (Health("c", 2, _WRITABLE_SRC, "crashkeep.py"), [])
                )

    def test_a_private_src_folder_runs(self) -> None:
        (self.dir / "src").mkdir(mode=0o700)
        got, calls = self._health()
        self.assertEqual((got.code, len(calls)), (0, 1))

    def test_a_src_file_is_not_a_folder_to_check(self) -> None:
        src = self.dir / "src"
        src.write_text("", encoding="utf-8", newline="\n")
        src.chmod(0o666)
        got, calls = self._health()
        self.assertEqual((got.code, len(calls)), (0, 1))

    def test_a_script_owned_by_someone_else_is_not_run(self) -> None:
        other = self.script.stat().st_uid + 1
        with mock.patch.object(cs_page_health, "_uid", lambda: other):
            got, calls = self._health()
        self.assertEqual(
            (got, calls), (Health("c", 2, _NOT_OWNED_SCRIPT, "crashkeep.py"), [])
        )

    def test_windows_has_no_owners_to_check(self) -> None:
        self.script.chmod(0o666)
        windows = types.SimpleNamespace(platform="win32")
        with mock.patch.object(cs_page_health, "sys", windows):
            got, calls = self._health()
        self.assertEqual(got.code, 0)
        self.assertEqual(len(calls), 1)


class PortableTrustTests(_TempDirCase):
    """Cross-platform checks for `_untrusted` and `sibling_health` trust refusals."""

    def setUp(self) -> None:
        super().setUp()
        self.script = self.dir / "crashkeep.py"
        self.script.write_text("", encoding="utf-8", newline="\n")

    @staticmethod
    def _stat_result(uid: int, mode: int) -> os.stat_result:
        return os.stat_result((mode, 0, 0, 1, uid, 0, 0, 0, 0, 0))

    def _untrusted_with_src(self, outcome: os.stat_result | OSError) -> str | None:
        sr = self._stat_result

        def stat_path(path: Path) -> os.stat_result:
            if path == self.dir / "src":
                if isinstance(outcome, OSError):
                    raise outcome
                return outcome
            if path == self.script:
                return sr(1000, 0o100600)
            self.assertEqual(path, self.dir)
            return sr(1000, 0o040700)

        with (
            mock.patch.object(cs_page_health, "_uid", return_value=1000),
            mock.patch.object(Path, "stat", autospec=True, side_effect=stat_path),
        ):
            return cs_page_health._untrusted(self.script)

    def test_trust_checks_script_owner_mode_and_error(self) -> None:
        sr, h = self._stat_result, cs_page_health
        run, calls = _runner((0, b"ok\n"))
        with mock.patch.object(h, "_uid", return_value=1000):
            with mock.patch.object(Path, "stat", return_value=sr(1001, 0o100600)):
                got = h.sibling_health("c", self.script, python="py", run=run)
            want = Health("c", 2, _NOT_OWNED_SCRIPT, "crashkeep.py")
            self.assertEqual((got, calls), (want, []))
            with mock.patch.object(Path, "stat", return_value=sr(1000, 0o100664)):
                self.assertEqual(h._untrusted(self.script), _WRITABLE_SCRIPT)
            with mock.patch.object(Path, "stat", side_effect=OSError("gone")):
                self.assertEqual(
                    h._untrusted(self.script), "status script cannot be checked"
                )

    def test_src_outcomes(self) -> None:
        sr = self._stat_result
        cases: tuple[tuple[os.stat_result | OSError, str | None], ...] = (
            (sr(1000, 0o040700), None),
            (sr(1000, 0o100666), None),
            (sr(1001, 0o040700), "status script's src folder is not owned by you"),
            (sr(1000, 0o040770), _WRITABLE_SRC),
            (FileNotFoundError("no src"), None),
            (OSError("src gone"), "status script's src folder cannot be checked"),
        )
        for outcome, expected in cases:
            with self.subTest(outcome=outcome):
                self.assertEqual(self._untrusted_with_src(outcome), expected)


class RealRunTests(_TempDirCase):
    """real_run against a throwaway script, with this interpreter: a live boundary test."""

    def _script(self, body: str) -> Path:
        path = self.dir / "s.py"
        path.write_text(body, encoding="utf-8", newline="\n")
        return path

    def test_exit_code_and_stdout_come_back_and_stdin_is_empty(self) -> None:
        path = self._script(
            "import sys\n"
            "sys.stdout.buffer.write((repr(sys.stdin.read()) + '\\n').encode())\n"
            "sys.stderr.write('e')\nsys.exit(1)\n"
        )
        self.assertEqual(
            cs_page_health.real_run([sys.executable, str(path)], 10.0), (1, b"''\n")
        )

    def test_a_timeout_is_raised_as_one(self) -> None:
        path = self._script("import time\ntime.sleep(5)\n")
        with self.assertRaises(subprocess.TimeoutExpired):
            cs_page_health.real_run([sys.executable, str(path)], 0.2)

    def test_a_timeout_kills_a_grandchild_too(self) -> None:
        # A sibling's status runs launchctl; a grandchild holding the stdout pipe must not
        # outlive the bound, or it keeps running after the page has moved on.
        # The child writes the pid before it sleeps, through a rename, so the file is
        # either absent or whole. Only the bound can give a loaded machine time to start
        # the child: a kill that lands first leaves no file however long the test waits.
        pid_file = self.dir / "grandchild.pid"
        part = self.dir / "grandchild.part"
        path = self._script(
            "import os, subprocess, sys, time\n"
            "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
            f"open({str(part)!r}, 'w', newline='\\n').write(str(child.pid))\n"
            f"os.replace({str(part)!r}, {str(pid_file)!r})\n"
            "time.sleep(30)\n"
        )
        argv = [sys.executable, str(path)]
        with self.assertRaises(subprocess.TimeoutExpired):
            cs_page_health.real_run(argv, _GRANDCHILD_BOUND_S)
        self.assertTrue(pid_file.is_file(), "the child was killed before it started")
        pid = int(pid_file.read_text(encoding="utf-8"))
        self.assertTrue(_gone_within(pid, seconds=5.0), f"grandchild {pid} survived")

    def test_output_past_the_limit_returns_none_at_once(self) -> None:
        # The child writes past the limit and then would sleep far past the bound: a
        # return well inside the bound shows the read stopped and killed it, not the clock.
        limit = cs_page_health.STATUS_OUTPUT_LIMIT
        path = self._script(
            "import sys, time\n"
            f"sys.stdout.buffer.write(b'x' * {limit + 1})\n"
            "sys.stdout.flush()\ntime.sleep(30)\n"
        )
        started = time.monotonic()
        self.assertIsNone(cs_page_health.real_run([sys.executable, str(path)], 20.0))
        self.assertLess(time.monotonic() - started, 10.0)

    def test_output_at_the_limit_comes_back_whole(self) -> None:
        limit = cs_page_health.STATUS_OUTPUT_LIMIT
        path = self._script(f"import sys\nsys.stdout.buffer.write(b'x' * {limit})\n")
        self.assertEqual(
            cs_page_health.real_run([sys.executable, str(path)], 10.0),
            (0, b"x" * limit),
        )

    def test_the_output_limit_is_64_kib(self) -> None:
        self.assertEqual(cs_page_health.STATUS_OUTPUT_LIMIT, 64 * 1024)

    def test_an_os_error_returns_none(self) -> None:
        self.assertIsNone(
            cs_page_health.real_run([str(self.dir / "no-such-binary")], 1.0)
        )

    def test_no_shell_reads_the_arguments(self) -> None:
        path = self._script(
            "import sys\nsys.stdout.buffer.write((sys.argv[1] + '\\n').encode())\n"
        )
        argv = [sys.executable, str(path), "$HOME; echo x"]
        self.assertEqual(cs_page_health.real_run(argv, 10.0), (0, b"$HOME; echo x\n"))


class AlertHealthTests(unittest.TestCase):
    """alert_health, from an in-process verdict."""

    def test_the_script_is_crashsieves_own(self) -> None:
        self.assertEqual(cs_page_health.SCRIPT_NAME, "crashsieve.py")

    def test_the_first_verdict_line(self) -> None:
        self.assertEqual(
            cs_page_health.alert_health(Verdict(0, ("healthy: last run x", "second"))),
            Health("crashsieve alerts", 0, "healthy: last run x", "crashsieve.py"),
        )

    def test_no_lines(self) -> None:
        self.assertEqual(
            cs_page_health.alert_health(Verdict(2, ())),
            Health("crashsieve alerts", 2, "", "crashsieve.py"),
        )

    def test_late_reads_alone_give_their_line(self) -> None:
        self.assertEqual(
            cs_page_health.alert_health(Verdict(75, (), late=("slow", "too"))),
            Health("crashsieve alerts", 75, "slow", "crashsieve.py"),
        )

    def test_an_off_verdict_is_an_off_row(self) -> None:
        self.assertEqual(
            cs_page_health.alert_health(OFF),
            Health(
                "crashsieve alerts", 0, "off (switched off)", "crashsieve.py", off=True
            ),
        )


class SiblingScriptsTests(unittest.TestCase):
    """sibling_scripts resolves beside crashsieve's own folder."""

    def test_resolved_beside_crashsieve(self) -> None:
        here = Path("/x/crashwarden/crashsieve")
        self.assertEqual(
            cs_page_health.sibling_scripts(here, "darwin"),
            (
                ("crashkeep", Path("/x/crashwarden/crashkeep/crashkeep.py")),
                ("devicepull", Path("/x/crashwarden/devicepull/devicepull.py")),
            ),
        )

    def test_devicepull_is_not_asked_on_windows_where_it_cannot_run(self) -> None:
        (only,) = cs_page_health.sibling_scripts(Path("/x/crashsieve"), "win32")
        self.assertEqual(only[0], "crashkeep")


if __name__ == "__main__":
    unittest.main()

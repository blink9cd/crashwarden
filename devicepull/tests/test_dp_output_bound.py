"""Tests for the bound on what a device's tool may write: the runner's output cap.

A hostile paired device can expose a huge or endless crash-log tree, and both tools print a
line per file, so the runner reads stdout through `bounded_run.stream_bounded` and stops at
`MAX_OUTPUT_BYTES`. A fake stream stands in for the process in the unit tests; the live
tests run only this interpreter, printing, so no test reaches xcrun or a device.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from collections.abc import Sequence
from pathlib import Path
from types import TracebackType

import dp_devicectl
import dp_idevice

DEVICE = "<udid-one>"
#: A small cap, so a test need not write megabytes to pass it.
LIMIT = 64
#: Seconds a live test's child may take: far above a print's.
LIVE_TIMEOUT_S = 60.0


class FakeStream:
    """A stream over fixed bytes; records the call and how the `with` was left."""

    def __init__(self, stdout: bytes, stderr: bytes, returncode: int | None) -> None:
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = returncode
        self.calls: list[tuple[list[str], float]] = []
        #: The exception type the `with` was left by, or None when it ended normally.
        self.left_by: type[BaseException] | None = None
        self.exited = False

    def __call__(self, argv: Sequence[str], *, timeout: float) -> FakeStream:
        """Stand in for `stream_bounded`: record the call and return this stream."""
        self.calls.append((list(argv), timeout))
        return self

    def __enter__(self) -> FakeStream:
        """Nothing to start."""
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Record how the stream was left; leaving by raising is the tree kill."""
        self.exited = True
        self.left_by = exc_type

    def read(self, size: int) -> bytes:
        """Up to `size` bytes of the fixed stdout."""
        return self.stdout[:size]


def _over_cap(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
    """A runner whose tool wrote past the cap."""
    raise dp_devicectl.OutputTooLarge(dp_devicectl.output_too_large(argv[0], LIMIT))


class BoundedRunnerTest(unittest.TestCase):
    """real_runner, through an injected stream."""

    def test_output_past_the_cap_raises_and_kills_the_tree(self) -> None:
        stream = FakeStream(b"Copy: a.ips\n" * 100, b"", 0)
        with self.assertRaises(dp_devicectl.OutputTooLarge) as caught:
            dp_devicectl.real_runner(["tool"], 5.0, stream=stream, limit=LIMIT)
        self.assertIsInstance(caught.exception, OSError)
        self.assertIn(str(LIMIT), str(caught.exception))
        self.assertIs(stream.left_by, dp_devicectl.OutputTooLarge)

    def test_output_within_the_cap_is_returned_as_text(self) -> None:
        stream = FakeStream("ok é\n".encode(), b"warn\n", 3)
        done = dp_devicectl.real_runner(["tool", "-k"], 7.0, stream=stream, limit=LIMIT)
        self.assertEqual(
            (done.args, done.returncode, done.stdout, done.stderr),
            (["tool", "-k"], 3, "ok é\n", "warn\n"),
        )
        self.assertEqual(stream.calls, [(["tool", "-k"], 7.0)])
        self.assertIsNone(stream.left_by)

    def test_output_exactly_at_the_cap_is_kept(self) -> None:
        stream = FakeStream(b"x" * LIMIT, b"", 0)
        done = dp_devicectl.real_runner(["tool"], 5.0, stream=stream, limit=LIMIT)
        self.assertEqual(len(done.stdout), LIMIT)

    def test_undecodable_bytes_do_not_raise(self) -> None:
        stream = FakeStream(b"\xff\xfe\n", b"\xff\n", 1)
        done = dp_devicectl.real_runner(["tool"], 5.0, stream=stream, limit=LIMIT)
        self.assertTrue(done.stdout)
        self.assertTrue(done.stderr)

    def test_no_exit_status_is_a_timeout(self) -> None:
        stream = FakeStream(b"", b"", None)
        with self.assertRaises(subprocess.TimeoutExpired):
            dp_devicectl.real_runner(["tool"], 5.0, stream=stream, limit=LIMIT)

    def test_the_default_cap_is_the_named_constant(self) -> None:
        self.assertEqual(dp_devicectl.MAX_OUTPUT_BYTES, 16 * 1024 * 1024)


class OverCapReasonTest(unittest.TestCase):
    """An output past the cap fails that device with a reason that says so."""

    def test_a_devicectl_copy_names_the_cap(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            error = dp_devicectl.copy_domain(
                DEVICE,
                Path(tmp),
                json_output=Path(tmp) / "copy.json",
                timeout_seconds=5,
                runner=_over_cap,
            )
        assert error is not None
        self.assertIn("output", error)
        self.assertNotIn("could not start", error)

    def test_an_idevice_copy_names_the_cap_for_both_tries(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            pulled = dp_idevice.copy_reports(
                "/invented/idevicecrashreport",
                DEVICE,
                Path(tmp),
                timeout_seconds=5,
                runner=_over_cap,
            )
        assert pulled.error is not None
        self.assertEqual(pulled.error.count("bytes of output"), 2)
        self.assertNotIn("could not start", pulled.error)


class LiveRunnerTest(unittest.TestCase):
    """real_runner over a real child: this interpreter, printing."""

    def run_python(self, code: str) -> subprocess.CompletedProcess[str]:
        """Run `code` in a child of this interpreter under the small cap."""
        return dp_devicectl.real_runner(
            [sys.executable, "-c", code], LIVE_TIMEOUT_S, limit=LIMIT
        )

    def test_a_child_writing_past_the_cap_is_stopped(self) -> None:
        with self.assertRaises(dp_devicectl.OutputTooLarge):
            self.run_python("import sys\nwhile True: sys.stdout.write('x' * 4096)")

    def test_a_child_within_the_cap_answers(self) -> None:
        done = self.run_python(
            "import sys; print('out'); print('err', file=sys.stderr); sys.exit(2)"
        )
        self.assertEqual((done.returncode, done.stdout.strip()), (2, "out"))
        self.assertEqual(done.stderr.strip(), "err")


if __name__ == "__main__":  # pragma: no cover - run through test_devicepull
    unittest.main()

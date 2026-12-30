"""Tests for dp_lock: a state folder's lock taken at once, after a wait, or not at all."""

from __future__ import annotations

import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import dp_lock

import run_lock  # findable only once dp_lock is imported

NAME = "invented.lock"
BUSY = OSError("held; try again")


class HeldTest(unittest.TestCase):
    """`held` in a temporary state folder."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name) / "state"
        self.sleeps: list[float] = []

    def test_a_free_lock_is_taken_at_once_and_released(self) -> None:
        with dp_lock.held(self.state, NAME, BUSY, self.sleeps.append):
            self.assertTrue(run_lock.is_held(self.state / NAME, private=True))
        self.assertFalse(run_lock.is_held(self.state / NAME, private=True))
        self.assertEqual(self.sleeps, [])
        self.assertEqual(stat.S_IMODE(self.state.stat().st_mode), 0o700)

    def test_a_lock_freed_while_waiting_is_taken(self) -> None:
        holder = run_lock.acquire(self.state / NAME, private=True)
        assert holder is not None

        def sleep(seconds: float) -> None:
            """The holder finishes during the first wait."""
            self.sleeps.append(seconds)
            holder.release()

        with dp_lock.held(self.state, NAME, BUSY, sleep):
            self.assertTrue(run_lock.is_held(self.state / NAME, private=True))
        self.assertEqual(tuple(self.sleeps), dp_lock.LOCK_WAITS[:1])

    def test_a_lock_still_held_after_every_wait_raises_busy(self) -> None:
        holder = run_lock.acquire(self.state / NAME, private=True)
        assert holder is not None
        entered = mock.Mock()
        with holder, self.assertRaises(OSError) as caught:
            with dp_lock.held(self.state, NAME, BUSY, self.sleeps.append):
                entered()
        self.assertIs(caught.exception, BUSY)
        entered.assert_not_called()
        self.assertEqual(tuple(self.sleeps), dp_lock.LOCK_WAITS)


if __name__ == "__main__":
    unittest.main()

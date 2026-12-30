"""Hold one of the state folder's locks for a short read and rewrite, waiting briefly."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import dp_libs

dp_libs.install(Path(__file__).resolve(), ("run_lock",))

import run_lock  # noqa: E402 - found only once dp_libs.install above has run

#: Each wait, in seconds, for a held lock before the next try: escalating, since a holder
#: only reads and rewrites one small file, about 3 s in all.
LOCK_WAITS = (0.05, 0.1, 0.2, 0.4, 0.8, 1.6)
_STATE_DIR_MODE = 0o700


@contextmanager
def held(
    state: Path, name: str, busy: OSError, sleep: Callable[[float], None]
) -> Iterator[None]:
    """Hold the lock `name` in `state`, waiting through `LOCK_WAITS` for a holder.

    :raises OSError: `busy` itself, when it was still held after the last wait; any other
        when the state folder or the lock file cannot be used.
    """
    state.mkdir(parents=True, exist_ok=True, mode=_STATE_DIR_MODE)
    lock = run_lock.acquire(state / name, private=True)
    for wait in LOCK_WAITS:
        if lock is not None:
            break
        # The poll interval of an escalating retry, not a settle delay.
        sleep(wait)
        lock = run_lock.acquire(state / name, private=True)
    if lock is None:
        raise busy
    with lock:
        yield

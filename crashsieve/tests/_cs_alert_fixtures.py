"""Invented stores and sweeps for the alert suites. Every value is made up.

`write_burst` writes the three-report layout the CLI harness uses: two reports of one
signature and a third of another, all one build within the window, so they form one burst
spanning two signatures, which is flagged as possible memory corruption.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import cs_libs

# The modules below import the shared libraries; only cs_libs puts them on sys.path.
cs_libs.install(Path(cs_libs.__file__))

import cs_group  # noqa: E402 - needs the library path installed above
import cs_store  # noqa: E402 - as above
import cs_sweep  # noqa: E402 - as above
from _cs_fixtures import report_bytes, write_report  # noqa: E402 - as above

T0 = "2021-03-04 05:06:07.0000 +0000"
T1 = "2021-03-04 05:07:00.0000 +0000"
T2 = "2021-03-04 05:08:00.0000 +0000"
#: Days later, so a report at T3 starts no burst with the others.
T3 = "2021-03-09 09:00:00.0000 +0000"
OTHER_FRAMES = (("libsample.dylib", "sample_alloc"),)


def entry(slug: str, verdict: str, signatures: Sequence[str]) -> cs_store.Entry:
    """An invented store entry `slug` with `verdict`, covering `signatures`."""
    return cs_store.Entry(
        slug,
        f"an invented {slug}",
        verdict,
        "2021-03-05",
        "an invented finding",
        "",
        tuple(signatures),
    )


def store_of(*entries: cs_store.Entry) -> cs_store.Store:
    """A store holding `entries`, in order."""
    return cs_store.Store(tuple(entries))


def write_burst(folder: Path) -> None:
    """Write a.ips and b.ips (one signature) and c.ips (another) into `folder`."""
    write_report(folder, "a.ips", report_bytes(time=T0))
    write_report(folder, "b.ips", report_bytes(time=T1))
    write_report(
        folder, "c.ips", report_bytes(time=T2, signal="SIGTRAP", frames=OTHER_FRAMES)
    )


def sweep_folder(folder: Path) -> cs_sweep.Sweep:
    """Sweep `folder` with no date filter and the default window."""
    return cs_sweep.sweep([folder], since=None)


def signature_ids(result: cs_sweep.Sweep) -> list[str]:
    """The sweep's signature IDs in first-seen order."""
    return list(cs_group.by_signature(result.rows))


class FakeNotifier:
    """A notifier that records each (title, message) and answers `ok`; never shows one."""

    def __init__(self, ok: bool = True) -> None:
        """Answer `ok` to every notification."""
        self.ok = ok
        self.shown: list[tuple[str, str]] = []

    def __call__(self, title: str, message: str) -> bool:
        """Record the notification and answer."""
        self.shown.append((title, message))
        return self.ok


def write_store(path: Path, *entries: cs_store.Entry) -> None:
    """Write a store file at `path` holding `entries`."""
    path.write_text(
        cs_store.render_store(store_of(*entries)), encoding="utf-8", newline="\n"
    )

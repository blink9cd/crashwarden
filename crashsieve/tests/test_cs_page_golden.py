"""The sweep page's goldens: each sample case rendered and compared byte for byte.

Every case is built from the invented samples in ``samples/page`` (a sweep of its
``reports``, its store and its alert record) with a fixed build time, a relative archive
path and fixed health rows, so a render is the same on every macOS or other POSIX machine.
The goldens hold POSIX paths, so the suite is skipped on Windows. The HTML goldens in
``samples/page/expected`` are the pages html-validate, the browser pass and Lighthouse are
run on, never a real sweep page; ``waiting.json`` there is the all-groups case's waiting
list, built from the same model.

To regenerate them after a deliberate change to the page, run this suite with
``CRASHSIEVE_REGOLD=1`` set, then read each golden by eye before committing it.
"""

from __future__ import annotations

import contextlib
import os
import sys
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from typing import Final
from unittest import mock

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_buckets  # noqa: E402 - needs the library path installed above
import cs_store  # noqa: E402 - as above
from cs_alert_record import AlertRecord, read_alert_record  # noqa: E402 - as above
from cs_page_health import Health  # noqa: E402 - as above
from cs_page_model import (  # noqa: E402 - as above
    REPORTS_PER_SIGNATURE,
    PageModel,
    build_model,
)
from cs_page_cap import render_page  # noqa: E402 - as above
from cs_sweep import Sweep, sweep  # noqa: E402 - as above
from cs_waiting import waiting_document  # noqa: E402 - as above

#: crashsieve's own folder: the sweep runs from here, so every file name is relative.
_HERE: Final = Path(__file__).resolve().parent.parent
_SAMPLES: Final = Path("samples") / "page"
_REPORTS: Final = _SAMPLES / "reports"
_EXPECTED: Final = _HERE / _SAMPLES / "expected"
_BUILT: Final = datetime(2021, 3, 6, 7, 8, tzinfo=timezone.utc)
_ARCHIVE: Final = (str(_REPORTS),)
#: Set to write the goldens instead of comparing against them.
_REGOLD: Final = "CRASHSIEVE_REGOLD"
#: The health rows of a page with every sibling installed: one per verdict code.
_HEALTH: Final = (
    Health(
        "crashkeep",
        0,
        "crashkeep: healthy, an invented last run at 07:00",
        "crashkeep.py",
    ),
    Health(
        "crashsieve alerts",
        1,
        "crashsieve alerts: an invented problem to look at",
        "crashsieve.py",
    ),
    Health(
        "devicepull",
        2,
        "status did not answer within 10 s and 64 KiB",
        "devicepull.py",
    ),
)
#: The health rows of a page whose devicepull is not installed.
_HEALTH_MISSING: Final = (
    *_HEALTH[:2],
    Health("devicepull", 2, "not installed", ""),
)
#: The capped case's reports per signature, and a byte cap that the full page passes, so
#: Simulated's dumps, then Ignored's and Ours' details are dropped, while it fits once
#: those three are gone. The cap moves by exactly the page's growth whenever the page's
#: fixed parts change (the burst mark and its favicon added 356 bytes; the family's
#: small app icon replacing the tile as the favicon added 623 bytes; the pruned-report
#: presence styles added 211 bytes; the access pill, its styles, and the sample's write
#: added 293 bytes; a waiting health row's styles added 109 bytes), so the capped golden
#: keeps dropping the same three and differs from the others only where they do.
_CAPPED_REPORTS: Final = 2
_CAPPED_BYTES: Final = 40251


def _model(
    *, reports_cap: int | None = None, rules: cs_buckets.Rules = cs_buckets.Rules()
) -> PageModel:
    """The model for the sample reports, store and alert record, sorted by `rules`."""
    with contextlib.chdir(_HERE):
        result = sweep([_REPORTS], since=None, rules=rules)
        store = cs_store.load_store(_SAMPLES / "signatures.toml")
        record = read_alert_record(_SAMPLES).record
    cap = REPORTS_PER_SIGNATURE if reports_cap is None else reports_cap
    return build_model(
        result, store, record, built=_BUILT, archive=_ARCHIVE, reports_cap=cap
    )


def _empty_model() -> PageModel:
    """The model for an archive with no reports, an empty store and no record."""
    empty = Sweep((), (), ())
    return build_model(
        empty, cs_store.Store(()), AlertRecord(), built=_BUILT, archive=_ARCHIVE
    )


@unittest.skipIf(
    sys.platform == "win32",
    "the goldens hold the POSIX paths a macOS or Linux sweep shows",
)
class GoldenTests(unittest.TestCase):
    """Each sample case renders to exactly its golden."""

    @classmethod
    def setUpClass(cls) -> None:
        """Pin the local zone to UTC, so no time the page shows can follow the host's."""
        zone = mock.patch.dict(os.environ, {"TZ": "UTC"})
        zone.start()
        # Cleanups run last first: the zone is reloaded after TZ is put back.
        cls.addClassCleanup(_reload_zone)
        cls.addClassCleanup(zone.stop)
        _reload_zone()

    def _check(self, name: str, page: str) -> None:
        """Compare *page* with the golden *name*, or write it when regenerating."""
        golden = _EXPECTED / name
        if (
            os.environ.get(_REGOLD) == "1"
        ):  # pragma: no cover - golden regeneration, run by hand
            golden.parent.mkdir(parents=True, exist_ok=True)
            golden.write_bytes(page.encode("utf-8"))
            return
        self.assertEqual(page.encode("utf-8"), golden.read_bytes())

    def test_all_groups_matches_its_golden(self) -> None:
        """Every group, a burst, a grown lead, an unreadable file, a dump, hostile names."""
        self._check("all-groups.html", render_page(_model(), _HEALTH))

    def test_empty_matches_its_golden(self) -> None:
        """No reports at all, and a sibling that is not installed."""
        self._check("empty.html", render_page(_empty_model(), _HEALTH_MISSING))

    def test_capped_matches_its_golden(self) -> None:
        """Two reports per signature, and a cap dropping Simulated's, Ignored's, Ours' details."""
        model = _model(reports_cap=_CAPPED_REPORTS)
        page = render_page(model, _HEALTH, cap=_CAPPED_BYTES)
        self._check("capped.html", page)

    def test_buckets_matches_its_golden(self) -> None:
        """The sample rules: two quiet buckets listed apart, one silent one only counted."""
        with contextlib.chdir(_HERE):
            rules = cs_buckets.load_buckets(_SAMPLES / "buckets.toml")
        self._check("buckets.html", render_page(_model(rules=rules), _HEALTH))

    def test_waiting_matches_its_golden(self) -> None:
        """The waiting list from the all-groups model: counts, a grown lead, hostile names."""
        self._check("waiting.json", waiting_document(_model(), built=_BUILT))


def _reload_zone() -> None:
    """Reload the local zone from TZ; Windows has no tzset, and reads TZ as it goes."""
    if sys.platform != "win32":  # pragma: no branch - one platform per run
        time.tzset()


if __name__ == "__main__":  # pragma: no cover - run by test_crashsieve.py's discovery
    unittest.main()

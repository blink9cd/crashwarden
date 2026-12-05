"""The sweep page model's value types: reports, signatures, entries, bursts, dumps, groups.

Plain frozen records, holding raw values exactly as the sweep read them; the renderer alone
escapes them. ``cs_page_model`` builds them and re-exports each, so a page module imports
them from there.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from cs_error import OTHER_OS
from cs_presence import ArchivePresence
from cs_row import Unreadable
from cs_size import MEDIUM
from cs_store import Entry


@dataclass(frozen=True)
class ReportView:
    """One report under a signature; `time` is the report's own capture time text."""

    time: str
    file: str
    termination: str
    frames: tuple[str, ...]
    #: A sanitizer report's sidecar fields (`cs_row.Row`), empty for other reports.
    producer: str = ""
    target: str = ""
    link: str = ""
    #: The kind of report it is (`cs_sweep.source_label`), empty when not given.
    source: str = ""
    #: Source presence state (`""`, `"retired"`, or `"deleted"`).
    source_state: str = ""


@dataclass(frozen=True)
class SignatureView:
    """One signature: its newest report's fields, its counts, entry and newest reports."""

    signature: str
    process: str
    path: str
    exception: str
    signal: str
    count: int
    first_seen: str
    last_seen: str
    entry: Entry | None
    #: Newest first, at most the cap.
    reports: tuple[ReportView, ...]
    #: Reports not shown: `count - len(reports)`.
    earlier: int
    #: A grown open lead's report count at its mark (`cs_alert.grown_leads`); None for
    #: every other signature.
    grown_from: int | None = None
    #: The newest report's OS family (`cs_error.os_family`).
    os: str = OTHER_OS
    #: How much the newest report is worth a look (`cs_size.size_of`).
    size: str = MEDIUM
    #: The newest report's error detail (`cs_error.error_detail`), empty when none.
    detail: str = ""
    #: The newest report's sample stack (`cs_error.sample_stack`).
    stack: tuple[str, ...] = ()
    #: The process that launched the newest report's, when another (`cs_error`).
    launched_by: str = ""
    #: The store the page was built with, which the record command names; "" for none.
    record_store: str = ""
    #: The newest report's capture time as an instant, which `last_seen` displays; None when
    #: no report's time parses. Kept so no reader has to parse display text back.
    last_instant: datetime | None = None
    #: Each distinct kind among all its reports, listed or not (`cs_sweep.source_label`),
    #: newest report's first.
    sources: tuple[str, ...] = ()
    #: Its bucket's name (`cs_sweep.bucket_of`), "" when wild or when no rules were given.
    bucket: str = ""
    #: The link a claim lent its bucket, "" for none.
    bucket_link: str = ""
    #: Counts of retired and deleted source reports across all rows of this signature.
    deleted_count: int = 0
    retired_count: int = 0


@dataclass(frozen=True)
class EntryView:
    """One store entry's signatures on one OS: a row of a verdict group.

    Its signatures carry no reports (an entry row lists none), newest last-seen first, at
    most the cap; the rest are counted in `signatures_hidden`.
    """

    entry: Entry
    os: str
    #: The largest size among all its signatures on this OS, listed or not.
    size: str
    #: Reports across all its signatures on this OS.
    count: int
    #: Its newest signature, whose error line and sample stack the row shows.
    newest: SignatureView
    signatures: tuple[SignatureView, ...]
    signatures_hidden: int = 0

    @property
    def signature_count(self) -> int:
        """Every signature the row stands for, listed or not."""
        return len(self.signatures) + self.signatures_hidden

    @property
    def last_seen(self) -> str:
        """When the entry was last seen on this OS: its newest signature's last seen."""
        return self.newest.last_seen


@dataclass(frozen=True)
class BurstView:
    """One suspect burst; `start` and `end` are its first and last reports' time text."""

    burst_id: str
    process: str
    build: str
    start: str
    end: str
    signatures: tuple[str, ...]


@dataclass(frozen=True)
class SimulatedView:
    """One simulated dump: written on purpose without a crash, so in no signature."""

    process: str
    #: The dump's own capture time text.
    time: str
    file: str


@dataclass(frozen=True)
class BucketCount:
    """One silent bucket's unrecorded signatures and their reports, counted, never listed."""

    name: str
    signatures: int
    reports: int


@dataclass(frozen=True)
class Group:
    """One triage group and the rows it holds.

    Waiting and Lab and agent runs hold signatures and bursts; a verdict group holds
    entries; Silent buckets holds bucket counts; Unreadable holds files; Simulated holds
    simulated dumps.
    """

    key: str
    title: str
    signatures: tuple[SignatureView, ...] = ()
    bursts: tuple[BurstView, ...] = ()
    unreadable: tuple[Unreadable, ...] = ()
    unreadable_hidden: int = 0
    #: Rows counted but not listed: past `GROUP_ROWS`, or dropped for size.
    rows_hidden: int = 0
    entries: tuple[EntryView, ...] = ()
    #: Simulated dumps, newest first, at most the cap; the rest are counted.
    simulated: tuple[SimulatedView, ...] = ()
    simulated_hidden: int = 0
    #: Silent buckets' counts, one per bucket, by name.
    bucket_counts: tuple[BucketCount, ...] = ()

    @property
    def count(self) -> int:
        """Every row the group holds: hidden rows, files, dumps and silent signatures too."""
        return (
            len(self.signatures)
            + len(self.bursts)
            + len(self.entries)
            + self.rows_hidden
            + len(self.unreadable)
            + self.unreadable_hidden
            + len(self.simulated)
            + self.simulated_hidden
            + sum(b.signatures for b in self.bucket_counts)
        )


@dataclass(frozen=True)
class PageModel:
    """The whole page: when it was built, what it swept, and its groups."""

    built: str
    archive: tuple[str, ...]
    #: All nine, in GROUPS order; with bucket rules, BUCKET_GROUPS's two follow Waiting.
    groups: tuple[Group, ...]
    #: Swept archive pruning counts from crashkeep's presence.json, or None when absent.
    archive_presence: ArchivePresence | None = None

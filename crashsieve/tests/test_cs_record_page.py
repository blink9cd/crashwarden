"""Tests for `--mode record` rebuilding the sweep page and its waiting list.

A verdict recorded by hand must clear the waiting count the menu-bar app reads at once, so
`record` rebuilds the default page and `waiting.json` after it writes the store, the way an
alert run does, under the same `alert.lock`. It does so only when the recorded store is
the store the alert agent last read (the config's only when there is no alert record), so
verdicts recorded into any other copy of the store never reach the live page, and only
from crashkeep's archive, so `--path` never shrinks it to a subset. The store is written
first, so a failed rebuild is one line and exit 0. Reports, store, config and state are invented under the harness's temporary
folder; no real status runs.
"""

from __future__ import annotations

import json
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_alert_record  # noqa: E402 - needs the library path installed above
import cs_page_build  # noqa: E402 - as above
import cs_page_modes  # noqa: E402 - as above
import cs_store  # noqa: E402 - as above
import launchd_agent  # noqa: E402 - as above
import run_lock  # noqa: E402 - as above
from _cs_cli_harness import CliCase  # noqa: E402 - as above
from _cs_fixtures import write_report  # noqa: E402 - as above
from cs_alert_record import LOCK_NAME, AlertRecord  # noqa: E402 - as above

#: A wait short enough that a held lock fails the test run quickly.
_SHORT_WAIT_S = 0.2


def _no_run(argv: object, timeout: float) -> None:
    """Answer no sibling's status, as if it timed out."""
    del argv, timeout


class RecordPageTest(CliCase):
    """`--mode record` rebuilds the default page when it wrote the agent's store."""

    def setUp(self) -> None:
        """Stub the page's seams, write a store, a config naming it, and an archive."""
        super().setUp()
        self.host = replace(
            self.host, script=self.root / "crashsieve" / "crashsieve.py"
        )
        for target, name, value in (
            (cs_page_build, "real_run", _no_run),
            (
                launchd_agent,
                "print_service",
                lambda ctl, label: launchd_agent.ServicePrint(
                    launchd_agent.AgentState.ABSENT, "", ""
                ),
            ),
            (cs_page_modes, "LOCK_WAIT_S", _SHORT_WAIT_S),
        ):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.write_store()
        self.write_config(f'store = "{self.store.as_posix()}"\n')
        self.write_archive_config(f'archive = "{self.reports.as_posix()}"\n')

    def write_archive_config(self, text: str) -> None:
        """Write crashkeep's config, which names the archive, under the config home."""
        write_report(self.xdg / "crashkeep", "config.toml", text.encode())

    def run_mode(self, mode: str, *extra: str) -> int:
        """Run `mode` over crashkeep's invented archive into this case's state folder."""
        return self.main("--mode", mode, "--state", str(self.state), *extra)

    def last_out(self) -> str:
        """The last line printed on stdout."""
        return self.out.getvalue().splitlines()[-1]

    def record_alert_store(self, store: Path) -> None:
        """Record in the state folder that the last alert run read `store`."""
        cs_alert_record.write_alert_record(self.state, AlertRecord(store=str(store)))

    def record(self, *extra: str) -> int:
        """Record this test's first signature into `sample-overflow`."""
        return self.run_mode(
            "record", "--signature", self.first, "--entry", "sample-overflow", *extra
        )

    def waiting(self) -> list[str]:
        """The signatures the waiting list beside the default page names."""
        document = json.loads((self.state / "waiting.json").read_text("ascii"))
        return [row["signature"] for row in document["waiting"]]

    def recorded(self) -> tuple[str, ...]:
        """The signatures the store's one entry holds."""
        (entry,) = cs_store.load_store(self.store).entries
        return entry.signatures

    def test_record_rebuilds_the_page_without_the_recorded_signature(self) -> None:
        self.assertEqual(self.run_mode("page"), 0, self.err.getvalue())
        self.assertIn(self.first, self.waiting())
        self.assertEqual(self.record(), 0, self.err.getvalue())
        self.assertEqual(self.recorded(), (self.first,))
        self.assertNotIn(self.first, self.waiting())
        self.assertIn(self.second, self.waiting())
        self.assertIn(f"page written: {self.state / 'sweep.html'}", self.out.getvalue())

    def test_the_named_store_counts_when_it_is_the_configured_one(self) -> None:
        self.assertEqual(
            self.record("--store", str(self.store)), 0, self.err.getvalue()
        )
        self.assertNotIn(self.first, self.waiting())

    def test_a_refused_rules_file_is_one_line_and_exit_0(self) -> None:
        self.write_config(
            f'store = "{self.store.as_posix()}"\nbuckets = "buckets.toml"\n'
        )
        rules = self.xdg / "crashwarden" / "buckets.toml"
        rules.write_text("[[rule]]\nbucket = 1\n", encoding="utf-8", newline="\n")
        self.assertEqual(self.record(), 0)
        self.assertEqual(self.recorded(), (self.first,))
        self.assertFalse((self.state / "sweep.html").exists())
        self.assertFalse((self.state / "waiting.json").exists())
        (line,) = self.err.getvalue().splitlines()
        self.assertTrue(line.startswith("crashsieve: recorded, but "), line)
        self.assertIn("`bucket` must be", line)
        self.assertNotIn("BucketsError", line)
        self.assertTrue(line.endswith("; run --mode page"), line)

    def test_another_store_leaves_the_page_alone(self) -> None:
        other = self.root / "copy.toml"
        other.write_bytes(self.store.read_bytes())
        self.assertEqual(self.record("--store", str(other)), 0, self.err.getvalue())
        (entry,) = cs_store.load_store(other).entries
        self.assertEqual(entry.signatures, (self.first,))
        self.assertFalse((self.state / "sweep.html").exists())
        self.assertFalse((self.state / "waiting.json").exists())
        self.assertEqual(
            self.last_out(),
            f"crashsieve: page left as it was: {other} is not the store the alert "
            "agent reads",
        )
        self.assertEqual(self.err.getvalue(), "")

    def test_the_store_the_agent_last_read_wins_over_the_config(self) -> None:
        other = self.root / "installed.toml"
        other.write_bytes(self.store.read_bytes())
        self.record_alert_store(other)
        self.assertEqual(self.record("--store", str(other)), 0, self.err.getvalue())
        self.assertNotIn(self.first, self.waiting())
        self.assertIn(f"page written: {self.state / 'sweep.html'}", self.out.getvalue())

    def test_the_config_store_is_left_alone_when_the_agent_reads_another(
        self,
    ) -> None:
        other = self.root / "installed.toml"
        other.write_bytes(self.store.read_bytes())
        self.record_alert_store(other)
        self.assertEqual(self.record(), 0, self.err.getvalue())
        self.assertEqual(self.recorded(), (self.first,))
        self.assertFalse((self.state / "sweep.html").exists())
        self.assertEqual(
            self.last_out(),
            f"crashsieve: page left as it was: {self.store} is not the store the "
            "alert agent reads",
        )

    def test_a_refused_alert_record_leaves_the_page_alone(self) -> None:
        # Only a missing record lets the config's store stand in: a refused one may hide
        # an agent installed with another --store, so the page is left to its next run.
        self.state.mkdir(parents=True)
        (self.state / cs_alert_record.RECORD_NAME).write_bytes(b"{not json")
        self.assertEqual(self.record(), 0, self.err.getvalue())
        self.assertEqual(self.recorded(), (self.first,))
        self.assertFalse((self.state / "sweep.html").exists())
        self.assertFalse((self.state / "waiting.json").exists())
        self.assertEqual(
            self.last_out(),
            "crashsieve: page left as it was: the alert record is refused, so the "
            "store the alert agent reads is unknown; the next alert run rebuilds it",
        )
        self.assertEqual(self.err.getvalue(), "")

    def test_path_leaves_the_live_page_alone(self) -> None:
        self.assertEqual(
            self.record("--path", str(self.reports)), 0, self.err.getvalue()
        )
        self.assertEqual(self.recorded(), (self.first,))
        self.assertFalse((self.state / "sweep.html").exists())
        self.assertFalse((self.state / "waiting.json").exists())
        self.assertEqual(
            self.last_out(),
            "crashsieve: page left as it was: the live page is built from crashkeep's "
            "archive, not --path",
        )
        self.assertEqual(self.err.getvalue(), "")

    def test_a_store_that_cannot_be_resolved_is_one_line_and_exit_0(self) -> None:
        # A symlink loop makes Path.resolve raise RuntimeError on Python 3.12; later
        # versions return the path, so the error is invented here to hold on every one.
        loop = self.root / "loop.toml"
        self.write_config(f'store = "{loop.as_posix()}"\n')
        real_resolve = Path.resolve

        def resolve(path: Path, strict: bool = False) -> Path:
            if path == loop:
                raise RuntimeError(f"Symlink loop from {loop}")
            return real_resolve(path, strict=strict)

        with mock.patch.object(Path, "resolve", resolve):
            self.assertEqual(self.record("--store", str(self.store)), 0)
        self.assertEqual(self.recorded(), (self.first,))
        self.assertEqual(
            self.err.getvalue(),
            "crashsieve: recorded, but page not written: RuntimeError: Symlink loop "
            f"from {loop}; run --mode page\n",
        )

    def test_no_configured_store_leaves_the_page_alone(self) -> None:
        self.write_config("")
        self.assertEqual(
            self.record("--store", str(self.store)), 0, self.err.getvalue()
        )
        self.assertEqual(self.recorded(), (self.first,))
        self.assertFalse((self.state / "sweep.html").exists())
        # Nothing to compare against, so the line names the fix, not a mismatch.
        self.assertEqual(
            self.last_out(),
            "crashsieve: page left as it was: the config names no store; set its store "
            f"to {self.store} so record refreshes the page, or run --mode page",
        )
        self.assertNotIn("is not the store", self.out.getvalue())

    def test_a_record_that_fails_rebuilds_nothing(self) -> None:
        self.assertEqual(self.record("--entry", "no-such-entry"), 2)
        self.assertFalse((self.state / "sweep.html").exists())

    def test_to_is_ignored_and_the_default_page_is_rebuilt(self) -> None:
        elsewhere = self.root / "elsewhere.html"
        self.assertEqual(self.record("--to", str(elsewhere)), 0, self.err.getvalue())
        self.assertFalse(elsewhere.exists())
        self.assertTrue((self.state / "waiting.json").exists())

    @unittest.skipIf(sys.platform == "win32", "symlinks need a privilege on Windows")
    def test_a_refused_waiting_list_is_one_line_and_exit_0(self) -> None:
        self.state.mkdir(parents=True)
        real = self.root / "someone-elses.json"
        real.write_text("{}\n", encoding="utf-8", newline="\n")
        (self.state / "waiting.json").symlink_to(real)
        self.assertEqual(self.record(), 0)
        self.assertEqual(self.recorded(), (self.first,))
        self.assertEqual(real.read_text("utf-8"), "{}\n")
        self.assertFalse((self.state / "sweep.html").exists())
        lines = self.err.getvalue().splitlines()
        self.assertEqual(len(lines), 1, lines)
        self.assertTrue(
            lines[0].startswith("crashsieve: recorded, but page not written: "), lines
        )
        self.assertIn("--mode page", lines[0])

    def test_an_unexpected_error_is_named_by_type_and_exit_0(self) -> None:
        with mock.patch.object(
            cs_page_modes, "build_page", side_effect=RuntimeError("invented defect")
        ):
            self.assertEqual(self.record(), 0)
        self.assertEqual(self.recorded(), (self.first,))
        self.assertEqual(
            self.err.getvalue(),
            "crashsieve: recorded, but page not written: RuntimeError: invented defect; "
            "run --mode page\n",
        )

    def test_no_archive_skips_the_rebuild_in_one_line(self) -> None:
        self.write_archive_config("")
        self.assertEqual(self.record(), 0, self.err.getvalue())
        self.assertEqual(self.recorded(), (self.first,))
        self.assertFalse((self.state / "sweep.html").exists())
        self.assertEqual(
            self.last_out(),
            "crashsieve: page left as it was: crashkeep's config names no archive to "
            "build it from",
        )
        self.assertEqual(self.err.getvalue(), "")

    def test_a_missing_archive_is_named_without_its_type(self) -> None:
        missing = self.root / "gone"
        self.write_archive_config(f'archive = "{missing.as_posix()}"\n')
        self.assertEqual(self.record(), 0)
        self.assertEqual(self.recorded(), (self.first,))
        self.assertEqual(
            self.err.getvalue(),
            f"crashsieve: recorded, but page not written: {missing} does not exist; "
            "run --mode page\n",
        )

    @unittest.skipIf(sys.platform == "win32", "the alert's private lock is POSIX-only")
    def test_the_rebuild_holds_the_alert_lock(self) -> None:
        held: list[bool] = []
        real_write = cs_page_modes.write_page

        def write_noting_the_lock(path: Path, text: str, *, recheck: bool) -> None:
            held.append(run_lock.is_held(self.state / LOCK_NAME, private=True))
            real_write(path, text, recheck=recheck)

        with mock.patch.object(cs_page_modes, "write_page", write_noting_the_lock):
            self.assertEqual(self.record(), 0, self.err.getvalue())
        self.assertEqual(held, [True])

    @unittest.skipIf(sys.platform == "win32", "the alert's private lock is POSIX-only")
    def test_a_held_lock_keeps_the_record_and_says_so(self) -> None:
        self.state.mkdir(parents=True)
        lock = run_lock.acquire(
            self.state / LOCK_NAME, private=cs_alert_record.PRIVATE_LOCK
        )
        assert lock is not None
        self.addCleanup(lock.release)
        self.assertEqual(self.record(), 0)
        self.assertEqual(self.recorded(), (self.first,))
        self.assertFalse((self.state / "sweep.html").exists())
        self.assertEqual(
            self.err.getvalue(),
            "crashsieve: recorded, but page not written: an alert run is writing the "
            "page; try again when it ends; run --mode page\n",
        )


if __name__ == "__main__":  # pragma: no cover - the suite is run by unittest discovery
    unittest.main()

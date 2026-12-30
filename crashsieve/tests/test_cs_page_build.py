"""Tests for cs_page_build: the page's health rows, the built page, and the alert's writer.

The Host is invented, launchd's answer is stubbed, and the sibling runner is a fake, so no
test runs a real status or reads the real alert agent. Reports are invented in a temporary
folder, and the sibling scripts there are empty files that nothing executes.
"""

from __future__ import annotations

import io
import json
import os
import plistlib
import stat
import sys
import tempfile
import unittest
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_agent  # noqa: E402 - needs the library path installed above
import cs_page_build  # noqa: E402 - as above
import launchd_agent  # noqa: E402 - as above
from _cs_alert_fixtures import store_of, sweep_folder, write_burst  # noqa: E402 - as above
from _cs_schtasks_fixture import ScriptedSchtasks  # noqa: E402 - as above
from cs_alert_record import (  # noqa: E402 - as above
    READ_MISSING,
    READ_OK,
    AlertRecord,
    RecordRead,
)
from cs_config import DEFAULT_DAILY_AT, SieveConfig  # noqa: E402 - as above
from cs_host import Host  # noqa: E402 - as above
from cs_page_health import Health  # noqa: E402 - as above
from cs_page_render import PAGE_OPENING  # noqa: E402 - as above
from cs_page_text import STATUS_CAP, clip  # noqa: E402 - as above
from cs_page_model import build_model  # noqa: E402 - as above
from cs_tray import TRAY_OPENING  # noqa: E402 - as above
from cs_waiting import WAITING_OPENING, waiting_document  # noqa: E402 - as above

NOW = datetime(2021, 3, 6, 7, 8, 9, tzinfo=timezone.utc)
#: An invented interpreter path; the fake runner never runs it.
PYTHON = "/opt/py/bin/python3"
#: The built time as the page shows it.
BUILT_SHOWN = "2021-03-06 07:08 +0000"
#: Each sibling's fake answer, by its script's stem.
ANSWERS = {
    "crashkeep": (0, b"crashkeep: an invented healthy line\nmore\n"),
    "devicepull": (1, b"devicepull: an invented device is late\n"),
}
#: A config that names no store, at the default daily time.
CONFIG = SieveConfig(store=None, ledger=None, evidence_root=None)
#: Windows has no POSIX modes, and root ignores them: either cannot test a 0500 folder.
_SKIP_UNWRITABLE = sys.platform == "win32" or os.geteuid() == 0


def fake_run(argv: Sequence[str], timeout: float) -> tuple[int, bytes] | None:
    """Answer each sibling's status from ANSWERS, by the script's stem."""
    del timeout  # the fake answers at once
    return ANSWERS[Path(argv[1]).stem]


class BuildCase(unittest.TestCase):
    """A temporary crashwarden folder, invented reports, a fake Host and stubbed seams."""

    def setUp(self) -> None:
        """Lay out crashsieve and both siblings, invent reports, and stub the seams."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.here = self.root / "crashsieve"
        self.here.mkdir()
        for name in ANSWERS:
            # Private, whatever the umask: a sibling writable by others is never run.
            (self.root / name).mkdir(mode=0o700)
            script = self.root / name / f"{name}.py"
            script.write_text("", encoding="utf-8", newline="\n")
            script.chmod(0o600)
        self.reports = self.root / "reports"
        write_burst(self.reports)
        self.state = self.root / "state" / "crashwarden"
        self.calls: list[tuple[str, ...]] = []
        self.host = Host(
            env={},
            home=self.root / "home",
            now=lambda: NOW,
            out=io.StringIO(),
            err=io.StringIO(),
            notify=lambda title, text: True,
            launchctl=lambda: mock.sentinel.ctl,
            python=PYTHON,
            script=self.here / "crashsieve.py",
            fstab=None,
            prefix="/opt/py",
            base_prefix="/opt/py",
            platform="darwin",
            scheduler=mock.Mock(side_effect=AssertionError("Task Scheduler")),
            awake_s=lambda: None,
        )
        self.patch(cs_page_build, "real_run", self.recording_run)
        # The Host's launchctl is a sentinel, which has no calls to put a cap on.
        self.patch(launchd_agent, "capped", lambda ctl, _limit: ctl)
        self.patch(
            launchd_agent,
            "print_service",
            lambda ctl, label: launchd_agent.ServicePrint(
                launchd_agent.AgentState.LOADED, "", ""
            ),
        )

    def patch(self, target: object, name: str, value: object) -> None:
        """Replace `target.name` with `value` for this test."""
        patcher = mock.patch.object(target, name, value)
        patcher.start()
        self.addCleanup(patcher.stop)

    def recording_run(
        self, argv: Sequence[str], timeout: float
    ) -> tuple[int, bytes] | None:
        """Record the call, then answer as `fake_run` does."""
        self.calls.append(tuple(argv))
        return fake_run(argv, timeout)

    def health(self, read: RecordRead) -> tuple[Health, ...]:
        """The health rows for `read`, with this case's host, folder and CONFIG."""
        return cs_page_build.page_health(self.host, self.here, read, CONFIG)

    def install_plist(self, daily_at: dict[str, int]) -> None:
        """Install a plist for the alert agent in this case's home, run at `daily_at`."""
        target = cs_agent.plist_path(self.host.home)
        target.parent.mkdir(parents=True)
        plist = {"Label": cs_agent.LABEL, "StartCalendarInterval": daily_at}
        target.write_bytes(plistlib.dumps(plist))

    def switch(self, *, off: bool) -> None:
        """Have launchd's switch for the alert agent read `off`."""
        self.patch(launchd_agent, "is_disabled", lambda ctl, label: off)

    def record(self, *, age: timedelta = timedelta(hours=1)) -> AlertRecord:
        """A record whose last run finished `age` before NOW."""
        return AlertRecord(finished=(NOW - age).isoformat())


class PageHealthTest(BuildCase):
    """`page_health`: crashkeep, then the alert agent, then devicepull."""

    def test_the_rows_come_in_order(self) -> None:
        rows = self.health(RecordRead(self.record(), READ_OK))
        self.assertEqual(
            [row.name for row in rows], ["crashkeep", "crashsieve alerts", "devicepull"]
        )
        self.assertEqual([row.code for row in rows], [0, 0, 1])
        self.assertEqual(rows[0].line, "crashkeep: an invented healthy line")
        self.assertTrue(rows[1].line.startswith("healthy: last run "))

    def test_on_windows_there_is_no_devicepull_row(self) -> None:
        tasks = ScriptedSchtasks(self.host.home, alert="Ready")
        self.host = replace(self.host, platform="win32", scheduler=tasks.scheduler)
        rows = self.health(RecordRead(self.record(), READ_OK))
        self.assertEqual([row.name for row in rows], ["crashkeep", "crashsieve alerts"])
        self.assertEqual(len(self.calls), 1)

    def test_each_sibling_runs_through_the_hosts_interpreter(self) -> None:
        self.health(RecordRead(self.record(), READ_OK))
        self.assertEqual(
            self.calls,
            [
                (PYTHON, str(self.root / name / f"{name}.py"), "--mode", "status")
                for name in ("crashkeep", "devicepull")
            ],
        )

    def test_the_alert_row_judges_against_the_hosts_clock(self) -> None:
        stale = RecordRead(self.record(age=timedelta(days=5)), READ_OK)
        rows = self.health(stale)
        self.assertEqual(rows[1].code, 1)

    def test_the_alert_row_reads_the_record_as_read(self) -> None:
        rows = self.health(RecordRead(AlertRecord(), READ_MISSING))
        self.assertEqual((rows[1].code, rows[1].line), (2, "no recorded alert run yet"))

    def test_an_installed_agent_switched_off_is_off_as_status_says(self) -> None:
        # Disable unloads the agent, so launchd no longer holds it.
        self.install_plist(DEFAULT_DAILY_AT)
        self.switch(off=True)
        self.patch(
            launchd_agent,
            "print_service",
            lambda ctl, label: launchd_agent.ServicePrint(
                launchd_agent.AgentState.ABSENT, "", ""
            ),
        )
        rows = self.health(RecordRead(self.record(age=timedelta(days=9)), READ_OK))
        self.assertTrue(rows[1].off)
        self.assertEqual((rows[1].code, rows[1].line), (0, "off (switched off)"))

    def test_a_switch_left_without_a_plist_is_not_installed(self) -> None:
        self.switch(off=True)
        self.patch(
            launchd_agent,
            "print_service",
            lambda ctl, label: launchd_agent.ServicePrint(
                launchd_agent.AgentState.ABSENT, "", ""
            ),
        )
        rows = self.health(RecordRead(self.record(), READ_OK))
        self.assertFalse(rows[1].off)
        self.assertEqual(
            (rows[1].code, rows[1].line), (2, "the alert agent is not installed")
        )

    def test_a_changed_daily_time_needs_attention_as_status_says(self) -> None:
        self.install_plist({"Hour": 6, "Minute": 30})
        self.switch(off=False)
        rows = self.health(RecordRead(self.record(), READ_OK))
        self.assertEqual(rows[1].code, 1)
        self.assertEqual(
            rows[1].line,
            "the installed agent runs daily at 06:30, the config says 12:15; "
            "reinstall it",
        )

    def test_a_switch_that_cannot_be_read_needs_attention(self) -> None:
        self.install_plist(DEFAULT_DAILY_AT)

        def unread(ctl: object, label: str) -> bool:
            raise launchd_agent.LaunchdError("an invented unread switch")

        self.patch(launchd_agent, "is_disabled", unread)
        rows = self.health(RecordRead(self.record(), READ_OK))
        self.assertEqual(rows[1].code, 1)
        self.assertIn("an invented unread switch", rows[1].line)


class BuildPageTest(BuildCase):
    """`build_page`: the model and the health, rendered."""

    def test_the_page_carries_the_built_time_archive_and_health(self) -> None:
        built = cs_page_build.build_page(
            sweep_folder(self.reports),
            store_of(),
            RecordRead(self.record(), READ_OK),
            host=self.host,
            here=self.here,
            archive=("samples/invented-archive",),
            config=CONFIG,
            store_path=None,
        )
        page = built.page
        self.assertTrue(page.startswith(PAGE_OPENING))
        self.assertIn(BUILT_SHOWN, page)
        self.assertIn("samples/invented-archive", page)
        self.assertIn("an invented device is late", page)

    def test_the_waiting_list_comes_from_the_same_model_and_time(self) -> None:
        built = cs_page_build.build_page(
            sweep_folder(self.reports),
            store_of(),
            RecordRead(self.record(), READ_OK),
            host=self.host,
            here=self.here,
            archive=("samples/invented-archive",),
            config=CONFIG,
            store_path=None,
        )
        model = build_model(
            sweep_folder(self.reports),
            store_of(),
            self.record(),
            built=NOW,
            archive=("samples/invented-archive",),
        )
        self.assertEqual(built.waiting, waiting_document(model, built=NOW))
        waiting = json.loads(built.waiting)
        self.assertEqual(waiting["built"], NOW.isoformat())
        # Every invented report is unrecorded, so a signature waits and is listed.
        self.assertGreater(len(waiting["waiting"]), 0)


class AlertPageWriterTest(BuildCase):
    """`alert_page_writer`: writes the default page, and reports rather than raises."""

    def writer(self) -> cs_page_build.PageWriter:
        """The writer over this case's host, folder and state."""
        return cs_page_build.alert_page_writer(
            self.host,
            self.here,
            self.state,
            ("samples/invented-archive",),
            CONFIG,
            self.root / "store.toml",
        )

    def test_success_writes_the_private_default_page(self) -> None:
        problem = self.writer()(sweep_folder(self.reports), store_of(), self.record())
        self.assertEqual(problem, "")
        page = self.state / "sweep.html"
        self.assertTrue(page.read_text("utf-8").startswith(PAGE_OPENING))
        waiting = self.state / "waiting.json"
        self.assertTrue(waiting.read_text("ascii").startswith(WAITING_OPENING))
        tray_file = self.state / "tray.json"
        self.assertTrue(tray_file.read_text("ascii").startswith(TRAY_OPENING))
        if sys.platform != "win32":
            self.assertEqual(stat.S_IMODE(page.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(self.state.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(waiting.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(tray_file.stat().st_mode), 0o600)

    def test_a_waiting_list_that_cannot_be_written_is_a_problem(self) -> None:
        def refuse(path: Path, text: str, *, recheck: bool = False) -> None:
            raise OSError(f"an invented write failure at {path.name}")

        with mock.patch.object(cs_page_build, "write_waiting", refuse):
            problem = self.writer()(
                sweep_folder(self.reports), store_of(), self.record()
            )
        self.assertEqual(
            problem, "page not written: an invented write failure at waiting.json"
        )
        # The page went first, so it is still written.
        page = self.state / "sweep.html"
        self.assertTrue(page.read_text("utf-8").startswith(PAGE_OPENING))
        self.assertFalse((self.state / "waiting.json").exists())

    def test_a_foreign_waiting_file_is_a_problem_and_left_alone(self) -> None:
        self.state.mkdir(parents=True, mode=0o700)
        foreign = self.state / "waiting.json"
        foreign.write_text("an invented file\n", encoding="utf-8", newline="\n")
        problem = self.writer()(sweep_folder(self.reports), store_of(), self.record())
        self.assertTrue(problem.startswith("page not written: refusing "), problem)
        self.assertEqual(foreign.read_text("utf-8"), "an invented file\n")

    def test_the_record_handed_in_reads_as_ok(self) -> None:
        self.writer()(sweep_folder(self.reports), store_of(), self.record())
        page = (self.state / "sweep.html").read_text("utf-8")
        self.assertIn("healthy: last run ", page)
        self.assertNotIn("no recorded alert run yet", page)

    @unittest.skipIf(_SKIP_UNWRITABLE, "POSIX modes; root writes through a 0500 folder")
    def test_an_unwritable_state_folder_is_a_problem_not_a_raise(self) -> None:
        self.state.mkdir(parents=True)
        self.state.chmod(0o500)
        self.addCleanup(self.state.chmod, 0o700)
        problem = self.writer()(sweep_folder(self.reports), store_of(), self.record())
        self.assertTrue(problem.startswith("page not written: "), problem)
        self.assertFalse((self.state / "sweep.html").exists())

    def test_a_launchd_error_is_a_problem_not_a_raise(self) -> None:
        def refuse() -> launchd_agent.Launchctl:
            raise launchd_agent.LaunchdError("an invented launchd refusal")

        self.host = replace(self.host, launchctl=refuse)
        problem = self.writer()(sweep_folder(self.reports), store_of(), self.record())
        self.assertEqual(problem, "page not written: an invented launchd refusal")
        self.assertFalse((self.state / "sweep.html").exists())

    def test_a_state_folder_inside_a_work_tree_is_a_problem(self) -> None:
        tree = self.root / "tree"
        (tree / ".git").mkdir(parents=True)
        self.state = tree / "state"
        problem = self.writer()(sweep_folder(self.reports), store_of(), self.record())
        # The message leads with the page's path, so a long temporary folder clips its
        # reason off: compare with the whole message clipped the same way instead.
        page = self.state / "sweep.html"
        whole = f"page not written: refusing {page}: it is inside a git work tree"
        self.assertEqual(problem, clip(whole, STATUS_CAP))
        self.assertFalse(self.state.exists())

    def test_any_other_error_is_a_problem_naming_its_type(self) -> None:
        def render_bug(*args: object, **kwargs: object) -> str:
            raise ValueError("an invented render bug")

        with mock.patch.object(cs_page_build, "render_page", render_bug):
            problem = self.writer()(
                sweep_folder(self.reports), store_of(), self.record()
            )
        self.assertEqual(
            problem, f"{cs_page_build.PAGE_FAILED}: ValueError: an invented render bug"
        )
        self.assertFalse((self.state / "sweep.html").exists())


class PageProblemTest(unittest.TestCase):
    """`page_problem`: one line, at most a status line long."""

    def test_only_the_first_line_is_kept(self) -> None:
        problem = cs_page_build.page_problem(OSError("an invented line\nand another"))
        self.assertEqual(problem, "page not written: an invented line")

    def test_a_long_problem_is_clipped_to_a_status_line(self) -> None:
        problem = cs_page_build.page_problem(OSError("x" * 5000))
        self.assertEqual(len(problem), STATUS_CAP)
        self.assertTrue(problem.startswith("page not written: xxx"))

    def test_a_short_problem_is_whole(self) -> None:
        problem = cs_page_build.page_problem(ValueError("an invented bug"))
        self.assertEqual(problem, "page not written: ValueError: an invented bug")


if __name__ == "__main__":  # pragma: no cover - the suite is run by unittest discovery
    unittest.main()

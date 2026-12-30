"""Aggregator for the menu-bar tool's grouped suites in `tests/`, plus the entry point's own.

The real suites live in the sibling `tests/` folder, each named for the module under `src/`
it is about, with the `mb_` prefix so no module stem collides with another folder's.
`load_tests` runs them all under this module, so one coverage run measures `menubar.py`
plus `src/`. The guard below fails when a suite file yields fewer tests than its floor,
so a suite that stops loading cannot pass unseen.

The entry point's tests run `main` against `_mb_fixtures`' fake host: nothing here
reaches the real launchd, the real ~/Library, swift, codesign, or a signing identity.

Entry point assumptions: run bare, or by a test runner from this folder.
"""

from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

_HERE = Path(__file__).resolve().parent
_SUITE_DIR = _HERE / "tests"
# import-alone: tests
sys.path.insert(0, str(_HERE))
sys.path.insert(0, str(_SUITE_DIR))

import menubar  # noqa: E402 - the subject
import _mb_fixtures as fx  # noqa: E402 - the fake host, after the subject
import atomic_write  # noqa: E402 - on sys.path once menubar is imported
import launchd_agent  # noqa: E402 - on sys.path once menubar is imported
import mb_agent  # noqa: E402 - on sys.path once menubar is imported
import mk_agent  # noqa: E402 - on sys.path once menubar is imported

#: The number of test methods each grouped file under tests/ must yield. Restated rather
#: than derived: raise an entry whenever a test is added.
_MIN_GROUPED_TESTS_BY_FILE: dict[str, int] = {
    "test_mb_agent.py": 17,
    "test_mb_agent_env.py": 5,
    "test_mb_bundle.py": 17,
    "test_mb_devices_real.py": 6,
    "test_mb_layout.py": 26,
    "test_mb_libs.py": 7,
    "test_mb_named_files.py": 5,
    "test_mb_portable.py": 13,
    "test_mb_settings.py": 15,
    "test_mb_siblings.py": 6,
    "test_mb_slow.py": 8,
    "test_mb_status.py": 31,
    "test_mb_triage.py": 25,
    "test_mb_triage_agents.py": 12,
    "test_mb_triage_devices.py": 9,
    "test_mb_triage_ops.py": 8,
    "test_mb_triage_setup.py": 4,
    "test_mb_triage_win32.py": 8,
}


def _grouped_suite() -> unittest.TestSuite:
    """Every `test_*.py` under `tests/`, loaded as top-level modules."""
    loader = unittest.TestLoader()
    return loader.discover(str(_SUITE_DIR), top_level_dir=str(_SUITE_DIR))


def _tests_by_module(suite: unittest.TestSuite) -> dict[str, int]:
    """Flatten a nested test suite into a per-module test count."""
    counts: dict[str, int] = {}
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            for module, count in _tests_by_module(item).items():
                counts[module] = counts.get(module, 0) + count
        else:
            filename = f"{type(item).__module__}.py"
            counts[filename] = counts.get(filename, 0) + 1
    return counts


class MainCase(unittest.TestCase):
    """A fresh kit per test, and `main` run against its host."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)

    def run_main(self, *argv: str) -> int:
        """Run `main` with `argv` against the kit's host, with an empty environment."""
        return menubar.main(list(argv), host=self.kit.host, env={})

    def help_text(self, *argv: str) -> str:
        """The `--help` output, whitespace collapsed."""
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            with self.assertRaises(SystemExit):
                menubar.build_parser().parse_args([*argv, "--help"])
        return " ".join(shown.getvalue().split())


class EntryPointTest(MainCase):
    """The entry point puts src/ on the path and documents itself."""

    def test_src_is_on_the_path(self) -> None:
        self.assertIn(str(menubar.SRC_DIR), sys.path)

    def test_the_help_names_the_prerequisites_and_exit_codes(self) -> None:
        text = self.help_text()
        self.assertIn("Prerequisites:", text)
        self.assertIn("Run install from a copy that is not a linked git worktree", text)
        self.assertIn("Exit codes: 0 done or, for status, healthy; 1 ", text)
        self.assertIn("; 2 could not run or refused", text)

    def test_the_help_names_the_signing_setting_the_layout_reads(self) -> None:
        layout = menubar.mb_layout.load_layout(menubar.LAYOUT_FILE)
        self.assertIn(f"~/{layout.signing_config}", self.help_text())

    def test_the_help_shows_the_format_default(self) -> None:
        self.assertIn("(default: table)", self.help_text())

    def test_the_mode_is_required(self) -> None:
        with contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as stop:
                self.run_main()
        self.assertEqual(stop.exception.code, 2)

    def test_version_prints_the_layouts_version(self) -> None:
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            self.assertEqual(self.run_main("--mode", "version"), 0)
        self.assertEqual(shown.getvalue().strip(), self.kit.layout.version)

    def test_the_interpreter_is_this_processs_own(self) -> None:
        self.assertEqual(menubar.INTERPRETER, sys.executable)

    @unittest.skipIf(sys.platform == "win32", "signed_app real_host needs macOS")
    def test_the_real_host_hands_the_seam_the_live_fstab(self) -> None:
        # Construction only, with launchctl's handle faked: nothing is installed or read.
        with mock.patch.object(launchd_agent, "real_launchctl"):
            host = menubar.real_host()
        self.assertEqual(host.fstab, mb_agent.LIVE_FSTAB)


class OptionPairingTest(MainCase):
    """Each option is refused with a mode it does not belong to."""

    def test_out_is_required_for_build(self) -> None:
        self.assertEqual(self.run_main("--mode", "build"), 2)
        self.assertIn("--out", self.kit.err.getvalue())

    def test_build_options_are_refused_elsewhere(self) -> None:
        for extra in (["--sign"], ["--out", "x"]):
            with self.subTest(extra=extra):
                self.assertEqual(self.run_main("--mode", "status", *extra), 2)

    def test_format_json_is_refused_elsewhere(self) -> None:
        self.assertEqual(self.run_main("--mode", "version", "--format", "json"), 2)
        self.assertIn("--format", self.kit.err.getvalue())


class BuildAndInstallTest(MainCase):
    """build, install, and uninstall through main, and their exits."""

    @unittest.skipIf(sys.platform == "win32", "menubar build needs POSIX make_private")
    def test_build_assembles_the_bundle(self) -> None:
        out = self.kit.home.parent / "out"
        out.mkdir()
        self.assertEqual(self.run_main("--mode", "build", "--out", str(out)), 0)
        self.assertTrue((out / self.kit.layout.app_name).is_dir())

    @unittest.skipIf(sys.platform == "win32", "menubar build needs POSIX make_private")
    def test_a_failed_build_is_exit_1_and_one_error_line(self) -> None:
        self.kit.tools.build_rc = 1
        out = self.kit.home.parent / "out"
        self.assertEqual(self.run_main("--mode", "build", "--out", str(out)), 1)
        self.assertTrue(self.kit.err.getvalue().startswith("ERROR: swift build failed"))

    @unittest.skipIf(
        sys.platform == "win32", "menubar install needs POSIX make_private"
    )
    def test_install_writes_settings_under_this_interpreter(self) -> None:
        self.kit.write_identity()
        with mock.patch.object(menubar, "INTERPRETER", str(self.kit.python)):
            self.assertEqual(self.run_main("--mode", "install"), 0)
        settings = json.loads(self.kit.paths.settings_file.read_text(encoding="utf-8"))
        self.assertEqual(settings["python"], str(self.kit.python))

    def test_a_refused_install_is_exit_2_and_one_error_line(self) -> None:
        self.kit.tools.git_dir = ".git/worktrees/lane"
        self.assertEqual(self.run_main("--mode", "install"), 2)
        self.assertEqual(self.kit.err.getvalue().count("\n"), 1)
        self.assertIn("linked git worktree", self.kit.err.getvalue())

    def test_uninstall_is_exit_0(self) -> None:
        self.kit.install_app()
        self.assertEqual(self.run_main("--mode", "uninstall"), 0)
        self.assertFalse(self.kit.paths.launch_agent_plist.exists())


class StatusTest(MainCase):
    """status in its two forms."""

    def test_the_table_form_exits_by_the_report(self) -> None:
        self.assertEqual(self.run_main("--mode", "status"), 2)
        self.assertIn("cannot judge (exit 2)", self.kit.out.getvalue())

    def test_the_json_form_is_one_object_with_the_same_exit(self) -> None:
        cases = (
            ("healthy", 0, self.kit.install_app),
            ("needs attention", 1, self.kit.launchd.loaded.clear),
            ("cannot judge", 2, self.kit.paths.launch_agent_plist.unlink),
        )
        for verdict, code, arrange in cases:
            with self.subTest(verdict=verdict):
                arrange()
                self.kit.out.truncate(0)
                self.kit.out.seek(0)
                rc = self.run_main("--mode", "status", "--format", "json")
                document = json.loads(self.kit.out.getvalue())
                self.assertEqual(rc, code)
                self.assertEqual(document["exit_code"], rc)
                self.assertEqual(document["tool"], "menubar")
                self.assertEqual(document["verdict"], verdict)

    def test_an_untrusted_layout_before_any_host_is_exit_2(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            broken = Path(folder) / "layout.json"
            atomic_write.replace_text(broken, "[]")
            with (
                mock.patch.object(menubar, "LAYOUT_FILE", broken),
                contextlib.redirect_stderr(io.StringIO()) as err,
            ):
                self.assertEqual(menubar.main(["--mode", "version"]), 2)
        self.assertTrue(err.getvalue().startswith("ERROR: "))


class SwitchTest(MainCase):
    """enable and disable: the app's own login agent, switched in launchd's record."""

    def setUp(self) -> None:
        super().setUp()
        self.kit.install_app()
        self.label = self.kit.layout.launchd_label

    def test_disable_switches_the_agent_off_without_unloading_it(self) -> None:
        # The app runs this command on itself: a bootout would kill it before it
        # confirms, so the agent stays loaded and only its switch changes.
        with mock.patch.object(
            launchd_agent, "disable_agent", wraps=launchd_agent.disable_agent
        ) as disable:
            self.assertEqual(self.run_main("--mode", "disable"), 0)
        disable.assert_called_once_with(
            self.kit.host.launchctl, label=self.label, unload=False
        )
        self.assertEqual(self.kit.out.getvalue(), "menubar: switched off\n")
        self.assertIn(self.label, self.kit.disabled)
        self.assertIn(self.label, self.kit.launchd.loaded)
        self.assertNotIn("bootout", self.kit.log)

    def test_enable_switches_the_agent_on_and_loads_it(self) -> None:
        self.kit.disabled.add(self.label)
        self.kit.launchd.loaded.clear()
        with mock.patch.object(
            launchd_agent, "enable_agent", wraps=launchd_agent.enable_agent
        ) as enable:
            self.assertEqual(self.run_main("--mode", "enable"), 0)
        enable.assert_called_once_with(
            self.kit.host.launchctl,
            label=self.label,
            plist_path=self.kit.paths.launch_agent_plist,
        )
        self.assertEqual(self.kit.out.getvalue(), "menubar: switched on\n")
        self.assertNotIn(self.label, self.kit.disabled)
        self.assertIn(self.label, self.kit.launchd.loaded)
        # A fresh load starts the app itself (RunAtLoad): no kickstart.
        self.assertEqual(self.kit.kickstarts, [])

    def test_enable_starts_an_app_that_switched_itself_off_and_quit(self) -> None:
        # Off left the agent loaded (unload=False) and the app exited 0: enable's load
        # is skipped, so only a kickstart brings the app back in this login.
        self.kit.disabled.add(self.label)
        self.kit.print_text = fx.PRINT_QUIT
        self.assertEqual(self.run_main("--mode", "enable"), 0, self.kit.err.getvalue())
        self.assertEqual(
            self.kit.kickstarts,
            [launchd_agent.kickstart_argv(fx.UID, self.label)],
        )
        self.assertEqual(self.kit.print_text, fx.PRINT_RUNNING)
        self.assertEqual(self.kit.out.getvalue(), "menubar: switched on\n")

    def test_enable_of_a_running_app_needs_no_kickstart(self) -> None:
        self.kit.disabled.add(self.label)
        self.assertEqual(self.run_main("--mode", "enable"), 0)
        self.assertEqual(self.kit.kickstarts, [])

    def test_a_kickstart_that_times_out_is_judged_by_the_running_read(self) -> None:
        self.kit.print_text = fx.PRINT_QUIT
        self.kit.kickstart_answer = subprocess.TimeoutExpired(["launchctl"], 10.0)
        self.assertEqual(self.run_main("--mode", "enable"), 2)
        self.assertEqual(len(self.kit.kickstarts), 1)
        self.assertEqual(
            self.kit.out.getvalue(),
            f"menubar: could not switch on: {self.label}: switched on, but the app "
            f"was not confirmed running within {mk_agent.RUNNING_DEADLINE_S:g} s\n",
        )

    def test_an_app_that_never_starts_after_the_kickstart_could_not(self) -> None:
        self.kit.print_text = fx.PRINT_QUIT
        self.kit.kickstart_answer = fx.PRINT_FAILED
        self.assertEqual(self.run_main("--mode", "enable"), 2)
        self.assertIn("not confirmed running", self.kit.out.getvalue())
        self.assertNotIn(self.label, self.kit.disabled)

    def test_a_failed_switch_is_exit_2_with_its_outcome_line(self) -> None:
        for mode, verb in (("disable", "off"), ("enable", "on")):
            with self.subTest(mode=mode):
                self.kit.failing.add(mode)
                self.kit.out.truncate(0)
                self.kit.out.seek(0)
                self.assertEqual(self.run_main("--mode", mode), 2)
                self.assertEqual(
                    self.kit.out.getvalue(),
                    f"menubar: could not switch {verb}: "
                    f"{self.label}: launchctl {mode} failed\n",
                )
                self.assertIn(
                    f"ERROR: {self.label}: launchctl {mode} failed",
                    self.kit.err.getvalue(),
                )

    def test_enable_with_no_installed_plist_could_not(self) -> None:
        self.kit.paths.launch_agent_plist.unlink()
        self.assertEqual(self.run_main("--mode", "enable"), 2)
        self.assertTrue(
            self.kit.out.getvalue().startswith("menubar: could not switch on: ")
        )
        self.assertIn("install it first", self.kit.out.getvalue())
        self.assertNotIn(["enable"], [call[1:2] for call in self.kit.switch_calls])

    def test_an_untrusted_layout_could_not_switch(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            broken = Path(folder) / "layout.json"
            atomic_write.replace_text(broken, "[]")
            with mock.patch.object(menubar, "LAYOUT_FILE", broken):
                self.assertEqual(self.run_main("--mode", "disable"), 2)
        self.assertTrue(
            self.kit.out.getvalue().startswith("menubar: could not switch off: ")
        )
        self.assertEqual(self.kit.switch_calls, [])

    @unittest.skipIf(sys.platform == "win32", "signed_app real_host needs macOS")
    def test_a_launchctl_that_cannot_be_made_could_not_switch(self) -> None:
        # The real host builds launchctl, which can fail before any host exists.
        with (
            mock.patch.object(
                launchd_agent,
                "real_launchctl",
                side_effect=launchd_agent.LaunchdError("invented"),
            ),
            contextlib.redirect_stdout(io.StringIO()) as out,
            contextlib.redirect_stderr(io.StringIO()) as err,
        ):
            self.assertEqual(menubar.main(["--mode", "disable"], env={}), 2)
        self.assertEqual(out.getvalue(), "menubar: could not switch off: invented\n")
        self.assertEqual(err.getvalue(), "ERROR: invented\n")

    def test_an_unbuilt_host_reports_switch_failure_on_process_streams(self) -> None:
        def failing_host() -> menubar.app_host.Host:
            raise launchd_agent.LaunchdError("invented")

        with (
            contextlib.redirect_stdout(io.StringIO()) as out,
            contextlib.redirect_stderr(io.StringIO()) as err,
        ):
            self.assertEqual(menubar._switch(failing_host, on=False), 2)
        self.assertEqual(out.getvalue(), "menubar: could not switch off: invented\n")
        self.assertEqual(err.getvalue(), "ERROR: invented\n")

    def test_a_plist_that_cannot_be_checked_could_not_switch(self) -> None:
        # enable_agent's is_file() raises on a folder it may not search.
        with mock.patch.object(
            Path, "is_file", side_effect=PermissionError("invented denial")
        ):
            self.assertEqual(self.run_main("--mode", "enable"), 2)
        self.assertEqual(
            self.kit.out.getvalue(), "menubar: could not switch on: invented denial\n"
        )
        self.assertEqual(self.kit.switch_calls, [])

    def test_format_is_refused_with_a_switch(self) -> None:
        self.assertEqual(self.run_main("--mode", "enable", "--format", "json"), 2)
        self.assertEqual(self.kit.switch_calls, [])

    def test_triage_action_requires_request_and_runs_bridge(self) -> None:
        self.assertEqual(self.run_main("--mode", "triage-action"), 2)
        self.assertIn("--mode triage-action needs --request", self.kit.err.getvalue())
        req = self.kit.home.parent / "triage-req.json"
        req.write_bytes(json.dumps({"action": "load"}).encode("utf-8"))
        self.assertEqual(self.run_main("--mode", "status", "--request", str(req)), 2)
        self.assertIn(
            "--request is for --mode triage-action only", self.kit.err.getvalue()
        )
        self.kit.out.seek(0)
        self.kit.out.truncate(0)
        self.assertEqual(
            self.run_main("--mode", "triage-action", "--request", str(req)), 0
        )
        reply = json.loads(self.kit.out.getvalue())
        self.assertEqual(reply["schema"], 1)
        self.assertTrue(reply["ok"])


class SamplesTest(MainCase):
    """The hand-check samples say what the tool prints and what the app reads."""

    _SAMPLES = _HERE / "samples"

    def test_each_status_sample_is_what_status_prints(self) -> None:
        for form, name in (("table", "txt"), ("json", "json")):
            with self.subTest(form=form):
                self.kit.out.truncate(0)
                self.kit.out.seek(0)
                self.run_main("--mode", "status", "--format", form)
                expected = self._SAMPLES / "expected" / f"status-not-installed.{name}"
                self.assertEqual(
                    self.kit.out.getvalue(), expected.read_text(encoding="utf-8")
                )

    @unittest.skipIf(
        sys.platform == "win32", "sample settings.json carries POSIX paths"
    )
    def test_the_settings_sample_is_what_install_writes(self) -> None:
        data = (self._SAMPLES / "settings.json").read_bytes()
        named = menubar.mb_layout.parse_settings(data)
        self.assertEqual(json.loads(data), menubar.mb_layout.settings_document(named))
        # Every key install writes beside devicepull is shown.
        self.assertIsNotNone(named.devicepull)
        self.assertIsNotNone(named.menubar)
        self.assertIsNotNone(named.requirement)


class GroupedSuiteDiscoveryTest(unittest.TestCase):
    """Fail loudly when tests/ discovery loses a file or falls below a floor."""

    def test_grouped_suite_meets_its_per_file_floor(self) -> None:
        found_by_file = _tests_by_module(_grouped_suite())
        self.assertEqual(found_by_file.keys(), _MIN_GROUPED_TESTS_BY_FILE.keys())
        for filename, floor in _MIN_GROUPED_TESTS_BY_FILE.items():
            with self.subTest(suite=filename):
                self.assertGreaterEqual(found_by_file[filename], floor)


def load_tests(
    _loader: unittest.TestLoader, tests: unittest.TestSuite, _pattern: str | None
) -> unittest.TestSuite:
    """unittest's hook: run this module's own tests plus every grouped suite."""
    return unittest.TestSuite([tests, _grouped_suite()])


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()

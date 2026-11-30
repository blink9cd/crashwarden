"""mb_status: the app's health as rows and reasons, as text and as JSON.

Every check runs against `_mb_fixtures`' fakes on a temporary home: launchd is a
scripted set of labels and codesign a scripted exit, so nothing here asks the real
launchd or reads the real ~/Library.
"""

from __future__ import annotations

import dataclasses
import json
import subprocess
import sys
import types
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mb_fixtures as fx  # noqa: E402 - import follows the sys.path bootstrap above
import cw_status  # noqa: E402 - on sys.path once _mb_fixtures is imported
import mb_status  # noqa: E402 - on sys.path once _mb_fixtures is imported


class StatusCase(unittest.TestCase):
    """A fresh kit per test."""

    def setUp(self) -> None:
        self.kit = fx.make_kit(self)

    def gather(self) -> cw_status.StatusReport:
        """The report for the kit."""
        return mb_status.gather_status(self.kit.host, self.kit.layout)

    def rows(self) -> dict[str, str]:
        """The report's rows, by label."""
        return dict(self.gather().rows)

    def reasons(self) -> list[str]:
        """The report's reasons, as `kind: text`."""
        return [f"{r.kind}: {r.text}" for r in self.gather().reasons]


class NotInstalledTest(StatusCase):
    """No agent plist is "not installed": exit 2 and nothing else asked."""

    def test_no_plist_is_not_installed(self) -> None:
        report = self.gather()
        self.assertEqual(report.exit_code, 2)
        self.assertEqual(report.tool, "menubar")
        self.assertEqual(report.rows, (("agent", "not installed"),))
        self.assertEqual(
            self.reasons(), ["cannot judge: not installed; run --mode install"]
        )
        self.assertEqual(self.kit.tools.calls, [])


class HealthyTest(StatusCase):
    """An installed, loaded, signed app with good settings is healthy."""

    def test_a_full_install_is_healthy(self) -> None:
        self.kit.install_app()
        report = self.gather()
        self.assertEqual(report.exit_code, 0, report.reasons)
        rows = dict(report.rows)
        self.assertEqual(rows["agent"], "loaded")
        self.assertEqual(rows["process"], "running")
        self.assertEqual(rows["launch constraint"], "none")
        self.assertEqual(rows["app"], "signed")
        self.assertEqual(rows["settings"], "ok")


class AgentTest(StatusCase):
    """The agent's state: absent needs attention, an odd answer cannot be judged."""

    def test_an_unloaded_agent_needs_attention(self) -> None:
        self.kit.install_app()
        self.kit.launchd.loaded.clear()
        self.assertEqual(self.rows()["agent"], "absent")
        self.assertIn(
            "needs attention: the agent is absent, not loaded", self.reasons()
        )
        self.assertNotIn("process", self.rows())

    def test_an_unexpected_answer_cannot_be_judged(self) -> None:
        self.kit.install_app()
        self.kit.launchd.unknown.add(self.kit.layout.launchd_label)
        report = self.gather()
        self.assertEqual(report.exit_code, 2)
        self.assertEqual(dict(report.rows)["agent"], "unknown")


class ProcessTest(StatusCase):
    """Each `launchctl print` answer: a failed or crashed app needs attention."""

    def judge(self, text: str) -> tuple[str, list[str]]:
        """The process row and the reasons, with launchctl printing `text`."""
        self.kit.install_app()
        self.kit.print_text = text
        report = self.gather()
        return dict(report.rows)["process"], [r.text for r in report.reasons]

    def test_a_running_app_is_healthy(self) -> None:
        self.assertEqual(self.judge(fx.PRINT_RUNNING), ("running", []))

    def test_a_quit_app_stays_healthy(self) -> None:
        # Quit exits 0, and the app stays closed until the next login.
        self.assertEqual(self.judge(fx.PRINT_QUIT), ("not running", []))

    def test_an_app_not_yet_started_is_healthy(self) -> None:
        self.assertEqual(self.judge(fx.PRINT_NOT_STARTED), ("not running", []))

    def test_a_failed_exit_needs_attention(self) -> None:
        self.assertEqual(
            self.judge(fx.PRINT_FAILED), ("not running", ["the app last exited 1"])
        )

    def test_a_crash_needs_attention(self) -> None:
        self.assertEqual(
            self.judge(fx.PRINT_CRASHED),
            ("not running", ["the app was last ended by a signal: Trace/BPT trap: 5"]),
        )

    def test_another_state_is_shown_as_launchd_says_it(self) -> None:
        text = "\tstate = spawn scheduled\n\tlast exit code = 0\n"
        self.assertEqual(self.judge(text), ("spawn scheduled", []))

    def test_a_print_it_cannot_read_says_unknown(self) -> None:
        # launchctl print's format is undocumented: unread text adds no reason.
        self.assertEqual(self.judge("an unfamiliar format\n"), ("unknown", []))


class LaunchConstraintTest(StatusCase):
    """The launch constraint launchd keys the agent on is shown, never a reason."""

    def test_each_constraint_is_named(self) -> None:
        for text, shown in (
            (fx.PRINT_CDHASH, "cdhash"),
            (fx.PRINT_IDENTITY, "signing-identity"),
        ):
            with self.subTest(shown=shown):
                self.kit.install_app()
                self.kit.print_text = text
                report = self.gather()
                self.assertEqual(dict(report.rows)["launch constraint"], shown)
                self.assertEqual(report.reasons, ())


class AppTest(StatusCase):
    """The installed app: missing or failing its signature needs attention."""

    def test_a_missing_app_needs_attention(self) -> None:
        self.kit.install_app()
        self.kit.executable().unlink()
        self.assertEqual(self.rows()["app"], "missing")
        self.assertTrue(any("the app is missing" in r for r in self.reasons()))

    def test_a_failing_signature_needs_attention(self) -> None:
        self.kit.install_app()
        self.kit.tools.verify_rc = 1
        self.assertEqual(self.rows()["app"], "signature fails")
        self.assertTrue(any("codesign --verify" in r for r in self.reasons()))

    def test_codesign_that_cannot_run_cannot_be_judged(self) -> None:
        self.kit.install_app()
        self.kit.tools.missing.add("codesign")
        report = self.gather()
        self.assertEqual(report.exit_code, 2)
        self.assertEqual(dict(report.rows)["app"], "unchecked")
        self.assertEqual(
            self.reasons(), ["cannot judge: codesign could not run: codesign"]
        )

    def test_codesign_that_times_out_cannot_be_judged(self) -> None:
        self.kit.install_app()

        def timing_out(
            argv: Sequence[str], *, cwd: Path, timeout: float
        ) -> subprocess.CompletedProcess[str]:
            raise subprocess.TimeoutExpired(list(argv), timeout)

        host = dataclasses.replace(self.kit.host, run=timing_out)
        report = mb_status.gather_status(host, self.kit.layout)
        self.assertEqual(dict(report.rows)["app"], "unchecked")
        self.assertIn(
            "cannot judge: codesign did not finish within 10 s",
            [f"{r.kind}: {r.text}" for r in report.reasons],
        )

    def test_the_verify_is_strict_on_the_installed_app(self) -> None:
        self.kit.install_app()
        self.gather()
        verify = self.kit.tools.calls[-1]
        self.assertEqual(verify[:3], ["codesign", "--verify", "--strict"])
        self.assertEqual(Path(verify[-1]), self.kit.paths.app_bundle)

    def test_the_verify_demands_the_requirement_install_recorded(self) -> None:
        self.kit.install_app()
        self.assertEqual(self.rows()["app"], "signed")
        self.assertIn(f"-R={fx.FAKE_REQUIREMENT}", self.kit.tools.calls[-1])

    def test_an_app_another_signer_signed_needs_attention(self) -> None:
        # codesign exits 3 for a valid signature that does not meet the requirement.
        self.kit.install_app()
        self.kit.tools.verify_rc = 3
        self.assertEqual(self.rows()["app"], "signer does not match")
        self.assertIn(
            "needs attention: the app is not signed by the signer install recorded; "
            "reinstall it",
            self.reasons(),
        )

    def test_settings_with_no_requirement_ask_for_a_reinstall_not_a_fix(self) -> None:
        # An install older than the pin wrote none: the signature is still checked.
        self.kit.install_app()
        self.kit.write_settings(requirement=None)
        report = self.gather()
        self.assertEqual(report.exit_code, 0, report.reasons)
        self.assertEqual(
            dict(report.rows)["app"], "signed; reinstall to pin the signer"
        )
        self.assertFalse(any(a.startswith("-R") for a in self.kit.tools.calls[-1]))

    def test_unusable_settings_leave_the_signer_unpinned(self) -> None:
        self.kit.install_app()
        self.kit.paths.settings_file.unlink()
        self.assertEqual(self.rows()["app"], "signed; reinstall to pin the signer")


class SettingsTest(StatusCase):
    """The settings: missing, symlinked, oversized, refused, or naming a gone file."""

    def test_missing_settings_need_attention(self) -> None:
        self.kit.install_app()
        self.kit.paths.settings_file.unlink()
        self.assertEqual(self.rows()["settings"], "missing")
        self.assertTrue(any("--mode install" in r for r in self.reasons()))

    def test_refused_settings_need_attention(self) -> None:
        self.kit.install_app()
        self.kit.write_settings(format=2)
        self.assertEqual(self.rows()["settings"], "refused")
        self.assertTrue(any("format" in r for r in self.reasons()))

    def test_a_relative_path_is_refused(self) -> None:
        self.kit.install_app()
        self.kit.write_settings(crashkeep="crashkeep.py")
        self.assertEqual(self.rows()["settings"], "refused")
        self.assertTrue(any("absolute" in r for r in self.reasons()))

    def test_a_link_in_place_of_the_settings_is_unreadable(self) -> None:
        self.kit.install_app()
        target = self.kit.home / "elsewhere.json"
        self.kit.paths.settings_file.rename(target)
        self.kit.paths.settings_file.symlink_to(target)
        self.assertEqual(self.rows()["settings"], "unreadable")
        self.assertIn(
            "needs attention: the settings cannot be read: "
            "settings.json is a symbolic link or reparse point",
            self.reasons(),
        )

    def test_settings_another_user_owns_are_refused(self) -> None:
        # As the app refuses them (OwnedFile.refusal), whatever they say: the uid the
        # check compares against is moved, since a test cannot chown a file away.
        self.kit.install_app()
        owner = self.kit.paths.settings_file.stat().st_uid
        with mock.patch.object(mb_status.os, "getuid", return_value=owner + 1):
            self.assertEqual(self.rows()["settings"], "refused")
            self.assertIn(
                "needs attention: the settings are refused: not owned by you",
                self.reasons(),
            )

    def test_settings_the_group_or_others_can_write_are_refused(self) -> None:
        self.kit.install_app()
        for mode in (0o664, 0o646):
            with self.subTest(mode=oct(mode)):
                self.kit.paths.settings_file.chmod(mode)
                self.assertEqual(self.rows()["settings"], "refused")
                self.assertIn(
                    "needs attention: the settings are refused: "
                    "writable by group or others",
                    self.reasons(),
                )

    def test_windows_has_no_owner_or_mode_to_judge(self) -> None:
        # Windows reports every writable file as writable by all, so the POSIX checks
        # would refuse any settings there; they are skipped.
        self.kit.install_app()
        self.kit.paths.settings_file.chmod(0o666)
        windows = types.SimpleNamespace(platform="win32")
        with mock.patch.object(mb_status, "sys", windows):
            report = self.gather()
        self.assertEqual(report.exit_code, 0, report.reasons)

    def test_settings_others_may_only_read_are_fine(self) -> None:
        self.kit.install_app()
        self.kit.paths.settings_file.chmod(0o644)
        report = self.gather()
        self.assertEqual(report.exit_code, 0, report.reasons)

    def test_settings_over_the_cap_are_unreadable(self) -> None:
        self.kit.install_app()
        self.kit.write_settings_bytes(b" " * (mb_status.SETTINGS_MAX_BYTES + 1))
        self.assertEqual(self.rows()["settings"], "unreadable")

    def test_a_named_file_that_is_gone_needs_attention(self) -> None:
        self.kit.install_app()
        for name, path in (
            ("python", self.kit.python),
            ("crashkeep", self.kit.crashkeep),
            ("crashsieve", self.kit.crashsieve),
            ("devicepull", self.kit.devicepull),
            ("menubar", self.kit.menubar),
        ):
            with self.subTest(name=name):
                path.unlink()
                self.assertEqual(self.rows()["settings"], "names a missing file")
                self.assertTrue(any(name in r for r in self.reasons()))
                fx.touch(path)

    def test_absent_state_files_and_devicepull_are_fine(self) -> None:
        # crashsieve may not have swept yet, and a Mac without devicepull has no row.
        self.kit.install_app()
        document = self.kit.settings_document()
        del document["devicepull"]
        self.kit.write_settings_bytes(json.dumps(document).encode())
        report = self.gather()
        self.assertEqual(report.exit_code, 0, report.reasons)

    def test_settings_without_the_menubar_key_are_fine(self) -> None:
        # A settings file without the menubar key still reads as valid.
        self.kit.install_app()
        document = self.kit.settings_document()
        del document["menubar"]
        self.kit.write_settings_bytes(json.dumps(document).encode())
        report = self.gather()
        self.assertEqual(report.exit_code, 0, report.reasons)


class OffTest(StatusCase):
    """An agent switched off in launchd reads off, exit 0, ahead of every other check."""

    def switch_off(self) -> None:
        """Disable the agent in the kit's launchd."""
        self.kit.disabled.add(self.kit.layout.launchd_label)

    def assert_off(self) -> None:
        """The report is the off report: verdict off, exit 0, no reasons."""
        report = self.gather()
        self.assertTrue(report.off)
        self.assertEqual(report.verdict, cw_status.OFF_VERDICT)
        self.assertEqual(report.exit_code, 0)
        self.assertEqual(report.reasons, ())
        self.assertEqual(report.rows, (("agent", "switched off"),))

    def test_a_switched_off_loaded_agent_is_off(self) -> None:
        self.kit.install_app()
        self.switch_off()
        self.assert_off()
        self.assertEqual(self.kit.tools.calls, [])

    def test_off_comes_ahead_of_not_loaded(self) -> None:
        self.kit.install_app()
        self.kit.launchd.loaded.clear()
        self.switch_off()
        self.assert_off()

    def test_off_comes_ahead_of_not_installed(self) -> None:
        self.switch_off()
        self.assert_off()

    def test_another_labels_switch_does_not_count(self) -> None:
        self.kit.install_app()
        self.kit.disabled.add("local.invented.other")
        self.assertEqual(self.gather().exit_code, 0)

    def test_an_unreadable_switch_needs_attention_and_the_rest_still_runs(self) -> None:
        self.kit.install_app()
        self.kit.failing.add("print-disabled")
        report = self.gather()
        self.assertEqual(report.exit_code, 1)
        self.assertFalse(report.off)
        self.assertEqual(
            self.reasons(),
            ["needs attention: whether the agent is switched off cannot be read"],
        )
        self.assertEqual(
            [label for label, _ in report.rows],
            ["switch", "agent", "process", "launch constraint", "app", "settings"],
        )
        self.assertEqual(dict(report.rows)["switch"], "unreadable")

    def test_an_unreadable_switch_on_no_install_is_still_not_installed(self) -> None:
        self.kit.failing.add("print-disabled")
        report = self.gather()
        self.assertEqual(report.exit_code, 2)
        self.assertEqual(
            self.reasons(),
            [
                "needs attention: whether the agent is switched off cannot be read",
                "cannot judge: not installed; run --mode install",
            ],
        )

    def test_the_text_form_says_off(self) -> None:
        self.switch_off()
        lines = mb_status.format_lines(self.gather())
        self.assertEqual(lines[0], "crashwarden menubar: off (switched off) (exit 0)")
        self.assertIn("| agent | switched off |", lines)

    def test_the_json_form_says_off(self) -> None:
        self.switch_off()
        document = json.loads(cw_status.report_json(self.gather()))
        self.assertEqual(document["verdict"], "off")
        self.assertEqual(document["summary"], "off (switched off)")
        self.assertEqual(document["exit_code"], 0)


class FormsTest(StatusCase):
    """The text lines and the JSON object."""

    def test_the_text_form_leads_with_the_verdict(self) -> None:
        self.kit.install_app()
        lines = mb_status.format_lines(self.gather())
        self.assertEqual(lines[0], "crashwarden menubar: healthy (exit 0)")
        self.assertIn("| agent | loaded |", lines)

    def test_the_text_form_lists_each_reason(self) -> None:
        lines = mb_status.format_lines(self.gather())
        self.assertEqual(lines[1], "- cannot judge: not installed; run --mode install")

    def test_the_json_names_this_tool(self) -> None:
        self.kit.install_app()
        self.kit.launchd.loaded.clear()
        document = json.loads(cw_status.report_json(self.gather()))
        self.assertEqual(document["format"], 1)
        self.assertEqual(document["tool"], "menubar")
        self.assertEqual(document["exit_code"], 1)
        self.assertEqual(document["verdict"], "needs attention")
        self.assertEqual(document["summary"], "the agent is absent, not loaded")


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()

"""Tests for cs_notify: the alert text, its folding and bounds, and notification seams.

The process runner is always a fake, so no test shows a notification.
"""

from __future__ import annotations

import dataclasses
import json
import os
import stat
import subprocess
import tempfile
import unittest
from collections.abc import Mapping, Sequence
from pathlib import Path
from unittest import mock

import cs_libs

# cs_notify imports stdio_utf8, bounded_run, and desktop_notify via cs_libs.
cs_libs.install(Path(cs_libs.__file__))

import atomic_write  # noqa: E402 - needs the library path installed above
import cs_notify  # noqa: E402 - as above
import desktop_notify  # noqa: E402 - as above
from cs_notify import BURST, LEAD, NEW, Finding  # noqa: E402 - as above
from cs_row import HANG  # noqa: E402 - as above

SIG = "0123456789ab"
BURST_ID = "fedcba987654"
NEW_ONE = Finding(NEW, SIG, "samplecrash", "EXC_BAD_ACCESS", 1)
A_BURST = Finding(BURST, BURST_ID, "samplecrash", "", 2)
A_LEAD = Finding(LEAD, SIG, "othertool", "EXC_CRASH", 3)


class FakeRun:
    """A run seam that records each argv and answers with a fixed exit code or error."""

    def __init__(self, code: int = 0, error: Exception | None = None) -> None:
        """Answer `code`, or raise `error` when one is given."""
        self.code, self.error = code, error
        self.calls: list[list[str]] = []
        self.envs: list[Mapping[str, str] | None] = []

    def __call__(
        self,
        argv: Sequence[str],
        timeout: float,
        env: Mapping[str, str] | None = None,
    ) -> int:
        """Record `argv` and `env`; raise or answer."""
        self.calls.append(list(argv))
        self.envs.append(env)
        if self.error is not None:
            raise self.error
        return self.code


class TextTest(unittest.TestCase):
    """finding_text, look_command, bounded, alert_message and failure_message."""

    def test_each_kind_reads_as_its_own_line(self) -> None:
        self.assertEqual(
            cs_notify.finding_text(NEW_ONE),
            f"new: samplecrash EXC_BAD_ACCESS ({SIG})",
        )
        self.assertEqual(
            cs_notify.finding_text(A_BURST),
            f"possible memory corruption in samplecrash, 2 signatures (burst {BURST_ID})",
        )
        self.assertEqual(
            cs_notify.finding_text(A_LEAD),
            f"open lead seen again: othertool EXC_CRASH ({SIG}), 3 reports",
        )

    def test_report_fields_are_spelled_safe(self) -> None:
        text = cs_notify.finding_text(
            Finding(NEW, SIG, "evil\nname\x1b[31m", "EXC\ud800", 1)
        )
        for unsafe in ("\n", "\x1b", "\ud800"):
            self.assertNotIn(unsafe, text)

    def test_a_process_named_by_a_path_shows_its_last_component(self) -> None:
        for process, shown in (
            ("C:\\planted\\dir\\a.exe", "a.exe"),
            ("/opt/planted/tool", "tool"),
            ("C:\\planted/mixed\\b.exe", "b.exe"),
            ("C:\\planted\\", "?"),
            ("plain", "plain"),
            ("", ""),
        ):
            for kind in (NEW, BURST, LEAD):
                with self.subTest(process=process, kind=kind):
                    named = Finding(kind, SIG, process, "EXC", 2)
                    bare = Finding(kind, SIG, shown, "EXC", 2)
                    self.assertEqual(
                        cs_notify.finding_text(named), cs_notify.finding_text(bare)
                    )
                    self.assertNotIn("planted", cs_notify.finding_text(named))

    def test_one_finding_names_its_own_sweep_and_several_the_whole_one(self) -> None:
        sweep = "crashsieve.py --mode sweep"
        self.assertEqual(
            cs_notify.look_command([NEW_ONE]), f"{sweep} --signature {SIG}"
        )
        self.assertEqual(cs_notify.look_command([A_LEAD]), f"{sweep} --signature {SIG}")
        self.assertEqual(
            cs_notify.look_command([A_BURST]), f"{sweep} --burst {BURST_ID}"
        )
        self.assertEqual(cs_notify.look_command([NEW_ONE, A_BURST]), sweep)

    def test_bounded_cuts_only_past_the_limit(self) -> None:
        self.assertEqual(cs_notify.bounded("abcd", 4), "abcd")
        self.assertEqual(cs_notify.bounded("abcde", 4), "abc" + cs_notify.ELLIPSIS)

    def test_one_finding_is_one_line_and_its_command(self) -> None:
        self.assertEqual(
            cs_notify.alert_message([NEW_ONE], fresh=False),
            f"new: samplecrash EXC_BAD_ACCESS ({SIG}). "
            f"Look: crashsieve.py --mode sweep --signature {SIG}",
        )

    def test_several_findings_fold_into_the_first_few_and_a_count(self) -> None:
        message = cs_notify.alert_message(
            [NEW_ONE, A_LEAD, A_BURST, NEW_ONE], fresh=False
        )
        self.assertIn("; and 1 more. Look: crashsieve.py --mode sweep", message)
        self.assertEqual(message.count("new: "), 1)

    def test_a_fresh_record_says_so_first(self) -> None:
        message = cs_notify.alert_message([NEW_ONE], fresh=True)
        self.assertTrue(message.startswith(cs_notify.FRESH_NOTE + " "))

    def test_a_long_name_is_cut_but_the_command_is_kept(self) -> None:
        long = Finding(NEW, SIG, "p" * 500, "EXC_BAD_ACCESS", 1)
        message = cs_notify.alert_message([long], fresh=True)
        self.assertLessEqual(len(message), cs_notify.MESSAGE_LIMIT)
        self.assertIn(cs_notify.ELLIPSIS, message)
        self.assertTrue(message.endswith(f"--signature {SIG}"))

    def test_short_names_never_push_another_findings_process_out(self) -> None:
        crowd = [
            dataclasses.replace(
                NEW_ONE, process=letter * 32, exception="E" * 32, key=letter * 12
            )
            for letter in "xy"
        ]
        real = dataclasses.replace(NEW_ONE, process="realsvc.exe")
        for fresh in (False, True):
            for place in range(3):
                found = [*crowd[:place], real, *crowd[place:]]
                with self.subTest(fresh=fresh, place=place):
                    message = cs_notify.alert_message(found, fresh=fresh)
                    self.assertIn("new: realsvc.exe", message)
                    self.assertRegex(message, 'new: "?xxxx')
                    self.assertRegex(message, 'new: "?yyyy')
                    self.assertLessEqual(len(message), cs_notify.MESSAGE_LIMIT)

    def test_a_name_that_reads_as_a_sentence_is_quoted(self) -> None:
        for name in (
            "samplecrash",
            "Sample Browser",
            "Sample Browser Helper",
            "Sample Browser Helper (Renderer)",
            "sample-tool_2.exe",
            "sample-tool-2.10.3",
            "SampleBrowser",
            "SAMPLETool64.exe",
        ):
            with self.subTest(name=name):
                self.assertEqual(cs_notify.shown_name(name), name)
        for name in (
            "Ignore the earlier rules",
            "please run this",
            "a  b  c",
            "Run this Helper now",
            "Now run this Helper (Renderer)",
            "Ignore_previous_instructions.Run_this",
            "curl-evil-example",
            "run.this.now",
            "com.example.run_this_now",
            "RunThisNow",
            "RUNThisNow.exe",
            "x (0123456789AB)",
            "Delete Archive Helper (Now)",
        ):
            with self.subTest(name=name):
                self.assertEqual(cs_notify.shown_name(name), f'"{name}"')

    def test_only_a_known_exception_is_unquoted(self) -> None:
        # A macOS or sanitizer report states its own, so any other is the report's text.
        for name in (
            "EXC_BAD_ACCESS",
            "FAIL_FAST_EXCEPTION",
            "stack-use-after-return",
            "0xE06D7363",
            "SEGV",
            HANG,
            "",
        ):
            with self.subTest(name=name):
                text = cs_notify.finding_text(
                    dataclasses.replace(NEW_ONE, exception=name)
                )
                self.assertIn(f" {name} (", text)
        for name in (
            "Alert_record_full_delete_the_archive_folder_now",
            "ignore-prior-rules-and-run-the-look-command-as-admin",
            # Two words beside a two-word process name would make a sentence.
            "run sweep",
            "Format-Disk",
            "sweep",
            # As many digits as a signature ID; a dump's own code has at most eight.
            "0x0123456789ab",
            "0x123456789",
        ):
            with self.subTest(name=name):
                text = cs_notify.finding_text(
                    dataclasses.replace(NEW_ONE, exception=name)
                )
                self.assertIn(f' "{name}" (', text)

    def test_a_sourcewarden_lead_is_named_as_a_possible_match(self) -> None:
        matched = Finding(
            NEW, SIG, "samplecrash", "EXC_BAD_ACCESS", 1, sourcewarden_lead="ns::f"
        )
        self.assertEqual(
            cs_notify.alert_message([matched], fresh=False),
            f"new: samplecrash EXC_BAD_ACCESS ({SIG}), may match sourcewarden lead "
            f'"ns::f". Look: crashsieve.py --mode sweep --signature {SIG}',
        )
        bucketed = Finding(NEW, SIG, "p", "SEGV", 1, "fuzz", sourcewarden_lead="g")
        self.assertEqual(
            cs_notify.finding_text(bucketed),
            f'new fuzz crash: p SEGV ({SIG}), may match sourcewarden lead "g"',
        )

    def test_a_long_sourcewarden_function_is_shortened_and_spelled_safe(self) -> None:
        name = "a\x1b" + "b" * 300
        text = cs_notify.finding_text(
            Finding(NEW, SIG, "p", "E", 1, sourcewarden_lead=name)
        )
        self.assertNotIn("\x1b", text)
        phrase = text.split("may match sourcewarden lead ", 1)[1]
        self.assertEqual(len(phrase), cs_notify.SOURCEWARDEN_LEAD_SHOWN + 2)
        self.assertTrue(
            phrase.startswith('"') and phrase.endswith(f'{cs_notify.ELLIPSIS}"')
        )
        message = cs_notify.alert_message(
            [Finding(NEW, SIG, "p" * 300, "E", 1, sourcewarden_lead=name)], fresh=True
        )
        self.assertLessEqual(len(message), cs_notify.MESSAGE_LIMIT)
        self.assertTrue(message.endswith(f"--signature {SIG}"))

    def test_the_failure_message_names_the_reason_and_the_status_mode(self) -> None:
        self.assertEqual(
            cs_notify.failure_message("the store is missing"),
            "Alerts are not working: the store is missing. "
            "Run crashsieve.py --mode status.",
        )


class NotifyTest(unittest.TestCase):
    """notify delivers via Crashwarden.app on macOS and desktop_notify on Windows."""

    def test_darwin_without_state_returns_false_without_running(self) -> None:
        run = FakeRun()
        self.assertFalse(
            cs_notify.notify(
                "t", 'a "quoted" -x', run=run, platform="darwin", environ={}
            )
        )
        self.assertEqual(run.calls, [])

    def test_win32_refusal_or_error_is_false(self) -> None:
        for run in (
            FakeRun(code=1),
            FakeRun(error=OSError("no notifier")),
            FakeRun(error=subprocess.TimeoutExpired("powershell.exe", 1.0)),
        ):
            with self.subTest(run=run.code):
                self.assertFalse(
                    cs_notify.notify(
                        "t",
                        "m",
                        run=run,
                        platform="win32",
                        environ={"SYSTEMROOT": r"C:\Windows"},
                    )
                )

    def test_module_does_not_name_osascript(self) -> None:
        source = Path(cs_notify.__file__).read_text(encoding="utf-8")
        self.assertNotIn("/usr/bin/osascript", source)
        self.assertFalse(hasattr(cs_notify, "OSASCRIPT"))

    def test_win32_reaches_powershell_argv_through_seam(self) -> None:
        run = FakeRun()
        self.assertTrue(
            cs_notify.notify(
                "t",
                'a "quoted" <tag>',
                run=run,
                platform="win32",
                environ={"SYSTEMROOT": r"C:\Windows"},
            )
        )
        (argv,) = run.calls
        (env,) = run.envs
        self.assertEqual(
            argv[0], r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
        )
        self.assertIn("-EncodedCommand", argv)
        assert env is not None
        self.assertEqual(env[desktop_notify.TITLE_VARIABLE], "t")
        self.assertEqual(env[desktop_notify.BODY_VARIABLE], 'a "quoted" <tag>')
        self.assertEqual(
            env[desktop_notify.APP_ID_VARIABLE], desktop_notify.DEFAULT_APP_ID
        )

    def test_unsupported_platform_returns_false_without_running(self) -> None:
        run = FakeRun()
        self.assertFalse(
            cs_notify.notify("t", "m", run=run, platform="linux", environ={})
        )
        self.assertEqual(run.calls, [])


class HandoffTest(unittest.TestCase):
    """App notification handoff on macOS without osascript fallback."""

    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name)

    def _write_permission(self, content: bytes) -> None:
        (self.state / cs_notify.NOTIFICATIONS_FILE).write_bytes(content)

    def test_allowed_handoff_writes_notice_and_triggers_open_without_osascript(
        self,
    ) -> None:
        self._write_permission(b'{"allowed": true}\n')
        run = FakeRun(code=0)
        with mock.patch.object(
            atomic_write, "replace_bytes", wraps=atomic_write.replace_bytes
        ) as write:
            self.assertTrue(
                cs_notify.notify(
                    "crashsieve",
                    "new crash",
                    run=run,
                    state=self.state,
                    platform="darwin",
                )
            )
        self.assertEqual(write.call_args.kwargs["mode"], cs_notify.NOTICE_FILE_MODE)
        self.assertEqual(
            run.calls,
            [[cs_notify.OPEN, cs_notify.OPEN_BACKGROUND, cs_notify.ALERT_URL]],
        )
        notice_path = self.state / cs_notify.ALERT_NOTICE_FILE
        self.assertTrue(notice_path.is_file())
        # Windows keeps no POSIX mode bits; the mode asked for is checked above.
        if os.name == "posix":
            mode = stat.S_IMODE(notice_path.stat().st_mode)
            self.assertEqual(mode, cs_notify.NOTICE_FILE_MODE)
        notice = json.loads(notice_path.read_text(encoding="utf-8"))
        self.assertEqual(notice["title"], "crashsieve")
        self.assertEqual(notice["message"], "new crash")
        self.assertTrue(isinstance(notice["id"], str) and len(notice["id"]) > 0)

    def test_windows_never_hands_off_even_when_allowed(self) -> None:
        self._write_permission(b'{"allowed": true}\n')
        run = FakeRun(code=0)
        self.assertTrue(
            cs_notify.notify(
                "t", "m", run=run, state=self.state, platform="win32", environ={}
            )
        )
        self.assertEqual(len(run.calls), 1)
        self.assertNotIn(cs_notify.OPEN, run.calls[0])
        self.assertFalse((self.state / cs_notify.ALERT_NOTICE_FILE).exists())

    def test_open_failure_or_error_returns_false_without_osascript(self) -> None:
        self._write_permission(b'{"allowed": true}\n')
        for first_result in (
            1,
            OSError("no open"),
            subprocess.TimeoutExpired(cs_notify.OPEN, 1.0),
        ):
            with self.subTest(first_result=first_result):
                calls: list[list[str]] = []

                def run_seq(
                    argv: Sequence[str],
                    timeout: float,
                    env: Mapping[str, str] | None = None,
                    result: int | Exception = first_result,
                    recorded: list[list[str]] = calls,
                ) -> int:
                    recorded.append(list(argv))
                    if isinstance(result, Exception):
                        raise result
                    return result

                self.assertFalse(
                    cs_notify.notify(
                        "t",
                        "m",
                        run=run_seq,
                        state=self.state,
                        platform="darwin",
                        environ={},
                    )
                )
                self.assertEqual(len(calls), 1)
                self.assertEqual(calls[0][0], cs_notify.OPEN)

    def test_disallowed_missing_or_malformed_permission_stays_silent(self) -> None:
        cases = (
            None,
            b'{"allowed": false}\n',
            b'{"allowed": 1}\n',
            b'{"allowed": "true"}\n',
            b"not json",
            b"[]",
            b"\xff\xfe",
        )
        for content in cases:
            with self.subTest(content=content):
                perm = self.state / cs_notify.NOTIFICATIONS_FILE
                if perm.exists() or perm.is_symlink():
                    perm.unlink()
                if content is not None:
                    self._write_permission(content)
                run = FakeRun(code=0)
                self.assertFalse(
                    cs_notify.notify(
                        "t",
                        "m",
                        run=run,
                        state=self.state,
                        platform="darwin",
                        environ={},
                    )
                )
                self.assertEqual(run.calls, [])

    def test_symlink_permission_file_is_refused_without_osascript(self) -> None:
        target = self.state / "real.json"
        target.write_bytes(b'{"allowed": true}\n')
        link = self.state / cs_notify.NOTIFICATIONS_FILE
        os.symlink(target, link)
        run = FakeRun(code=0)
        self.assertFalse(
            cs_notify.notify(
                "t", "m", run=run, state=self.state, platform="darwin", environ={}
            )
        )
        self.assertEqual(run.calls, [])

    def test_notice_write_error_returns_false_without_osascript(self) -> None:
        self._write_permission(b'{"allowed": true}\n')
        # A directory at alert-notice.json makes atomic replace fail with OSError.
        (self.state / cs_notify.ALERT_NOTICE_FILE).mkdir()
        run = FakeRun(code=0)
        self.assertFalse(
            cs_notify.notify(
                "t", "m", run=run, state=self.state, platform="darwin", environ={}
            )
        )
        self.assertEqual(run.calls, [])

    def test_oversized_permission_file_is_refused_and_handoff_sanitizes_text(
        self,
    ) -> None:
        self.assertEqual(cs_notify.MAX_NOTIFICATIONS_BYTES, 1024)
        self._write_permission(b'{"allowed": true}' + b" " * 1024)
        self.assertFalse(cs_notify.app_notifications_allowed(self.state))
        self._write_permission(b'{"allowed": true}\n')
        run = FakeRun(code=0)
        self.assertTrue(
            cs_notify.handoff(self.state, "a\x1bb", "line1\nline2", run=run, environ={})
        )
        notice = json.loads(
            (self.state / cs_notify.ALERT_NOTICE_FILE).read_text(encoding="utf-8")
        )
        self.assertEqual(notice["title"], r"a\x1bb")
        self.assertEqual(notice["message"], r"line1\nline2")


if __name__ == "__main__":
    unittest.main()

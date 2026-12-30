"""Grouped suite: the leftover check run on every output and by the exporter (``ips_check``)."""

from __future__ import annotations

import re
import unittest
from typing import Any
from unittest import mock

import _ips_fixture as fx
import ips_check
import ips_redact
from ips_report import REDACTED, Removed, Report


def _body(report: Report) -> dict[str, Any]:
    """The report's body, typed for the nested edits a test makes to it."""
    return report.body


def _clean() -> Report:
    return ips_redact.scrub(Report(fx.raw_head(), fx.raw_body())).report


def _problems(
    report: Report,
    names: tuple[str, ...] = ("nobodyhere",),
    removed: Removed = Removed(),
) -> list[str]:
    return ips_check.leftover_problems(report, names, removed)


class _SearchSpy:
    """A compiled pattern standing in for itself that records each string searched."""

    def __init__(self, pattern: re.Pattern[str]) -> None:
        self.pattern = pattern
        self.searched: list[str] = []

    def search(self, text: str) -> re.Match[str] | None:
        """The real search of *text*, recorded."""
        self.searched.append(text)
        return self.pattern.search(text)


def _with_triage(text: str) -> Report:
    """A clean report whose kept ``ktriageinfo`` string holds *text*."""
    report = _clean()
    _body(report)["ktriageinfo"] = text
    return report


class CleanReportTest(unittest.TestCase):
    """A scrubbed report passes, and a raw one does not."""

    def test_scrubbed_report_passes(self) -> None:
        self.assertEqual(_problems(_clean(), (fx.FAKE_USER,)), [])

    def test_raw_report_fails(self) -> None:
        problems = _problems(Report(fx.raw_head(), fx.raw_body()), (fx.FAKE_USER,))
        self.assertIn(
            "header.incident_id: outside the keep-list and not redacted", problems
        )
        self.assertIn("body.userID: outside the keep-list and not redacted", problems)


class KeepListProblemsTest(unittest.TestCase):
    """Every key outside the keep-list must read as the marker, at any depth."""

    def test_unknown_key_with_a_value_is_a_problem(self) -> None:
        report = _clean()
        _body(report)["brandNew"] = 1
        self.assertEqual(
            _problems(report), ["body.brandNew: outside the keep-list and not redacted"]
        )

    def test_unknown_key_holding_the_marker_passes(self) -> None:
        report = _clean()
        report.head["brandNew"] = REDACTED
        self.assertEqual(_problems(report), [])

    def test_unknown_nested_key_with_a_value_is_a_problem(self) -> None:
        report = _clean()
        _body(report)["osVersion"]["newThing"] = 1
        _body(report)["threads"][0]["frames"][1]["extra"] = REDACTED
        self.assertEqual(
            _problems(report),
            ["body.osVersion.newThing: outside the keep-list and not redacted"],
        )

    def test_an_unknown_key_that_is_not_a_plain_identifier_is_a_problem(
        self,
    ) -> None:
        report = _clean()
        _body(report)["new key"] = REDACTED
        _body(report)["osVersion"]["a.b"] = REDACTED
        _body(report)["<unknown-key-3>"] = REDACTED
        _body(report)["plain_Key9"] = REDACTED
        self.assertEqual(
            _problems(report),
            [
                "body.osVersion.<masked-key>: an unknown key's name is not a plain "
                "identifier",
                "body.<masked-key>: an unknown key's name is not a plain identifier",
            ],
        )

    def test_an_identifying_unknown_key_name_is_masked(self) -> None:
        report = _clean()
        _body(report)["extMods"][fx.FAKE_USER] = 1
        problems = _problems(report, (fx.FAKE_USER,))
        self.assertIn(
            "body.extMods.<masked-key>: outside the keep-list and not redacted",
            problems,
        )
        self.assertNotIn(fx.FAKE_USER, "\n".join(problems))


class PathAndNameProblemsTest(unittest.TestCase):
    """Surviving home paths, temp paths and the account's names are each found."""

    def test_home_path_survives(self) -> None:
        report = _clean()
        _body(report)["threads"][0]["queue"] = fx.FAKE_HOME + "/q"
        self.assertIn("body.threads[0].queue: home path survives", _problems(report))

    def test_any_accounts_home_in_any_spelling_survives(self) -> None:
        # Built from parts, like the fixture's, so a PII scanner finds no path literal here.
        homes = (
            "/" + "users/someoneelse",
            "//Users//x9",
            "/" + "home/abc",
            "~abc/x",
            "/" + "Users/Shared/../" + fx.OTHER_USER,
            "(~" + fx.OTHER_USER + ")",
        )
        for home in homes:
            self.assertIn(
                "body.ktriageinfo: home path survives",
                _problems(_with_triage("at " + home + "/q")),
                home,
            )

    def test_a_json_escaped_home_or_temp_path_survives(self) -> None:
        for text, reason in (
            ("\\/" + "Users\\/x9\\/q", "home path survives"),
            ("\\/var\\/" + "folders\\/zz\\/x", "per-user temp path survives"),
        ):
            self.assertIn(
                f"body.ktriageinfo: {reason}", _problems(_with_triage(text)), text
            )

    def test_temp_path_survives(self) -> None:
        report = _clean()
        _body(report)["vmRegionInfo"] = "mapped " + fx.FAKE_TEMP
        self.assertIn(
            "body.vmRegionInfo: per-user temp path survives", _problems(report)
        )

    def test_user_name_survives_case_insensitively(self) -> None:
        self.assertEqual(
            _problems(_with_triage("seen by FakePerson today"), (fx.FAKE_USER,)),
            ["body.ktriageinfo: the current user name survives"],
        )

    def test_user_name_inside_a_computer_name_survives(self) -> None:
        self.assertEqual(
            _problems(_with_triage("Fakepersons-MacBook-Pro.local"), (fx.FAKE_USER,)),
            ["body.ktriageinfo: the current user name survives"],
        )

    def test_user_name_inside_a_volume_name_survives(self) -> None:
        self.assertEqual(
            _problems(
                _with_triage("/Volumes/Fakepersons Backup/data"), (fx.FAKE_USER,)
            ),
            ["body.ktriageinfo: the current user name survives"],
        )

    def test_a_percent_encoded_home_and_name_survive(self) -> None:
        url = "file:///%2FUsers%2F%66%61%6B%65person%2Fdoc"
        self.assertEqual(
            _problems(_with_triage(url), (fx.FAKE_USER,)),
            [
                "body.ktriageinfo: home path survives",
                "body.ktriageinfo: the current user name survives",
            ],
        )

    def test_a_name_percent_encoded_many_times_survives(self) -> None:
        text = "%66akeperson"
        for _ in range(6):
            text = text.replace("%", "%25")
        self.assertEqual(
            _problems(_with_triage(text), (fx.FAKE_USER,)),
            ["body.ktriageinfo: the current user name survives"],
        )

    def test_percent_decoding_stops_after_a_bounded_number_of_passes(self) -> None:
        text = "%66akeperson"
        for _ in range(ips_check.MAX_DECODE_PASSES):
            text = text.replace("%", "%25")
        self.assertEqual(_problems(_with_triage(text), (fx.FAKE_USER,)), [])

    def test_names_and_text_are_compared_in_one_normal_form(self) -> None:
        composed, decomposed = "fak\u00e9person", "fake\u0301person"
        for name, text in ((composed, decomposed), (decomposed, composed)):
            self.assertEqual(
                _problems(_with_triage("by " + text), (name,)),
                ["body.ktriageinfo: the current user name survives"],
                ascii(name),
            )

    def test_a_short_name_is_matched_only_as_a_whole_word(self) -> None:
        self.assertEqual(
            _problems(_with_triage("by qz today"), ("qz",)),
            ["body.ktriageinfo: the current user name survives"],
        )
        self.assertEqual(_problems(_with_triage("qzx"), ("qz",)), [])

    def test_every_name_given_is_searched(self) -> None:
        self.assertEqual(
            _problems(_with_triage("Fake Person"), ("nobodyhere", "Person")),
            ["body.ktriageinfo: the current user name survives"],
        )

    def test_user_name_in_a_key_is_found_and_masked(self) -> None:
        report = _clean()
        _body(report)["legacyInfo"]["threadTriggered"] = {fx.FAKE_USER: "q"}
        problems = _problems(report, (fx.FAKE_USER,))
        self.assertIn(
            "body.legacyInfo.threadTriggered.<masked-key> (key): "
            "the current user name survives",
            problems,
        )
        self.assertNotIn(fx.FAKE_USER, "\n".join(problems))

    def test_a_one_letter_user_name_is_not_searched(self) -> None:
        self.assertEqual(_problems(_clean(), ("a",)), [])

    def test_key_is_clean(self) -> None:
        self.assertTrue(ips_check.key_is_clean("rollout", (fx.FAKE_USER,)))
        self.assertFalse(ips_check.key_is_clean("by-FakePerson", (fx.FAKE_USER,)))
        self.assertFalse(ips_check.key_is_clean(fx.FAKE_SESSION_UUID, ()))


class ShapeProblemsTest(unittest.TestCase):
    """Identifier-shaped values are allowed only where binaries carry their UUIDs."""

    def test_session_uuid_outside_a_binary_uuid_field_is_a_problem(self) -> None:
        self.assertEqual(
            _problems(_with_triage("boot " + fx.FAKE_SESSION_UUID)),
            ["body.ktriageinfo: a value shaped like a redacted identifier survives"],
        )

    def test_signature_shape_is_a_problem(self) -> None:
        report = _clean()
        _body(report)["legacyInfo"] = {"sig": fx.FAKE_SIGNATURE}
        self.assertIn(
            "body.legacyInfo.sig: a value shaped like a redacted identifier survives",
            _problems(report),
        )

    def test_any_run_of_32_hex_digits_is_a_problem(self) -> None:
        self.assertEqual(
            _problems(_with_triage("key " + "a1" * 16)),
            ["body.ktriageinfo: a value shaped like a redacted identifier survives"],
        )
        self.assertEqual(
            _problems(_with_triage("key " + "-".join(["a1b2c3d4"] * 4))),
            ["body.ktriageinfo: a value shaped like a redacted identifier survives"],
        )
        self.assertEqual(_problems(_with_triage("key " + "a" * 31)), [])
        self.assertEqual(
            _problems(_with_triage("0x" + "a" * 16 + "-0x" + "b" * 16)), []
        )

    def test_binary_uuids_are_allowed_in_either_case(self) -> None:
        report = _clean()
        _body(report)["usedImages"][1]["uuid"] = fx.FAKE_DYLD_UUID.upper()
        self.assertEqual(_problems(report), [])

    def test_a_binary_uuid_field_holding_more_than_one_uuid_is_a_problem(
        self,
    ) -> None:
        shape = "a value shaped like a redacted identifier survives"
        for field, value in (
            ("usedImages", fx.FAKE_DYLD_UUID + " " + fx.FAKE_SESSION_UUID),
            ("sharedCache", "boot " + fx.FAKE_SESSION_UUID),
            ("slice_uuid", fx.FAKE_SESSION_UUID.replace("-", "")),
        ):
            report = _clean()
            if field == "usedImages":
                _body(report)["usedImages"][1]["uuid"] = value
                where = "body.usedImages[1].uuid"
            elif field == "sharedCache":
                _body(report)["sharedCache"]["uuid"] = value
                where = "body.sharedCache.uuid"
            else:
                report.head["slice_uuid"] = value
                where = "header.slice_uuid"
            self.assertEqual(_problems(report), [f"{where}: {shape}"], field)

    def test_a_removed_number_in_a_binary_uuid_field_is_a_problem(self) -> None:
        report = _clean()
        _body(report)["sharedCache"]["uuid"] = "4000"
        self.assertEqual(
            _problems(report, removed=Removed(numbers=(4000,))),
            ["body.sharedCache.uuid: a redacted value survives"],
        )


class OwnPlaceholderTest(unittest.TestCase):
    """The scrub's own placeholders are not a survivor; a name beside one still is."""

    _WRITTEN = "<home>/*/tool <temp-dir> <unknown-key-7> <redacted>"

    def test_a_name_inside_a_placeholder_passes(self) -> None:
        for name in ("home", "temp", "dir", "unknown", "key", "redacted", "acted"):
            self.assertEqual(_problems(_with_triage(self._WRITTEN), (name,)), [], name)

    def test_a_scrub_for_an_account_named_like_a_placeholder_passes(self) -> None:
        # A home folder named "home" made every scrub refuse on its own "<home>".
        report = _clean()
        self.assertTrue(_body(report)["procPath"].startswith(ips_redact.HOME_TOKEN))
        self.assertEqual(_problems(report, ("home",)), [])

    def test_a_name_next_to_a_placeholder_survives(self) -> None:
        for text, name in (
            ("<home>home", "home"),
            ("home<home>", "home"),
            ("<temp-dir>dir", "dir"),
            ("key<unknown-key-7>", "key"),
            ("<HOME>", "home"),
        ):
            self.assertEqual(
                _problems(_with_triage(text), (name,)),
                ["body.ktriageinfo: the current user name survives"],
                text,
            )

    def test_a_removed_value_inside_a_placeholder_passes(self) -> None:
        removed = Removed(strings=("home", "dir"), numbers=(700, 7))
        report = _with_triage(self._WRITTEN + " <unknown-key-700>")
        self.assertEqual(_problems(report, removed=removed), [])
        self.assertEqual(
            _problems(_with_triage("<home> home"), removed=removed),
            ["body.ktriageinfo: a redacted value survives"],
        )


class RemovedValueProblemsTest(unittest.TestCase):
    """In scrub mode, the exact values just redacted must not appear anywhere else."""

    def test_a_removed_value_surviving_elsewhere_is_a_problem(self) -> None:
        self.assertEqual(
            _problems(
                _with_triage("called by fakeparentshell"),
                removed=Removed(strings=("fakeparentshell",)),
            ),
            ["body.ktriageinfo: a redacted value survives"],
        )

    def test_short_removed_values_are_searched_as_whole_words(self) -> None:
        removed = Removed(strings=("sh", "x"))
        self.assertEqual(
            _problems(_with_triage("run by sh"), removed=removed),
            ["body.ktriageinfo: a redacted value survives"],
        )
        self.assertEqual(_problems(_with_triage("shell x"), removed=removed), [])

    def test_removed_numbers_are_searched_as_whole_numbers(self) -> None:
        removed = Removed(numbers=(4000, 42))
        self.assertEqual(
            _problems(_with_triage("parent 4000 exited"), removed=removed),
            ["body.ktriageinfo: a redacted value survives"],
        )
        self.assertEqual(
            _problems(_with_triage("14000 and 42 and 0x4000"), removed=removed), []
        )

    def test_a_process_field_naming_a_removed_process_fails_at_any_length(
        self,
    ) -> None:
        report = _clean()
        _body(report)["termination"]["byProc"] = "q"
        self.assertEqual(
            _problems(report, removed=Removed(processes=("q",))),
            ["body.termination.byProc: a redacted value survives"],
        )
        _body(report)["termination"]["byProc"] = "exc handler"
        self.assertEqual(_problems(report, removed=Removed(processes=("q",))), [])

    def test_a_removed_integer_in_a_pid_field_is_a_problem(self) -> None:
        # The redacted parentPid copied into a kept integer leaf naming a process.
        report = _clean()
        _body(report)["termination"]["byPid"] = 4000
        self.assertEqual(
            _problems(report, removed=Removed(numbers=(4000,))),
            ["body.termination.byPid: a redacted value survives"],
        )
        self.assertEqual(_problems(report, removed=Removed(numbers=(4001,))), [])
        _body(report)["termination"]["code"] = 4000
        _body(report)["termination"]["byPid"] = True
        self.assertEqual(_problems(report, removed=Removed(numbers=(4000, 1))), [])


class KeyLabelTest(unittest.TestCase):
    """A key printed in a finding's location is one the check can vouch for."""

    def test_a_key_with_a_terminal_escape_is_masked_in_its_childrens_locations(
        self,
    ) -> None:
        for key in ("\u001b[2Jkey", "a\nb", "a b"):
            report = _clean()
            _body(report)["exception"][key] = {"x": fx.FAKE_HOME + "/q"}
            problems = _problems(report)
            with self.subTest(key=repr(key)):
                self.assertIn(
                    "body.exception.<masked-key>.x: home path survives", problems
                )
                self.assertFalse(any(key in problem for problem in problems))

    def test_a_kept_key_that_is_not_an_identifier_is_shown(self) -> None:
        # The nested keep-lists hold names like objc-selector: constants, safe to print.
        report = _clean()
        state = {"x": [{"objc-selector": fx.FAKE_HOME + "/q"}]}
        _body(report)["threads"][0]["threadState"] = state
        self.assertIn(
            "body.threads[0].threadState.x[0].objc-selector: home path survives",
            _problems(report),
        )


class CheckCostTest(unittest.TestCase):
    """The leftover check searches a hostile string in linear time."""

    def test_a_megabyte_of_slashes_is_checked_with_the_anchored_patterns(
        self,
    ) -> None:
        # Shown by what the check searches with, not timed: a wall-clock bound measures
        # the machine's load. The path patterns are tried at most once per form of the
        # string (as written, and decoded), and are the scrub's own, which never begin
        # inside a separator run (the quadratic patterns this guards against took hours).
        # The anchor is checked first, so losing it fails rather than hangs.
        home = _SearchSpy(ips_redact.HOME_PATH)
        temp = _SearchSpy(ips_redact.TEMP_PATH)
        self.assertEqual(fx.unanchored((home.pattern, temp.pattern)), [])
        hostile = "/" * 1_000_000
        report = _with_triage(hostile)
        with mock.patch.object(ips_redact, "HOME_PATH", home):
            with mock.patch.object(ips_redact, "TEMP_PATH", temp):
                self.assertEqual(_problems(report), [])
        self.assertEqual(home.searched.count(hostile), 1)
        self.assertEqual(temp.searched.count(hostile), 1)

    def test_a_megabyte_of_slashes_before_a_temp_path_is_found(self) -> None:
        text = "/" * 1_000_000 + "var/" + "folders/zz/x"
        self.assertEqual(
            _problems(_with_triage(text)),
            ["body.ktriageinfo: per-user temp path survives"],
        )

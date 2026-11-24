"""Grouped suite: the keep-list redaction and the path rewriting (``ips_redact``)."""

from __future__ import annotations

import unittest
from typing import Any
from unittest import mock

import _ips_fixture as fx
import ips_nested
import ips_redact
import ips_report
from ips_report import REDACTED, IpsError, Report

#: A hostile string this long must cost linear time: a quadratic pattern or a pass per
#: rewrite takes hours on it, while a linear scan takes milliseconds.
_HOSTILE_LENGTH = 1_000_000
#: The rewrite passes a string needs at most: one to rewrite, one to see nothing left.
_SETTLED_PASSES = 2
#: The patterns a rewrite pass scans the whole string with.
_PATH_PATTERNS = (ips_redact.HOME_PATH, ips_redact.TEMP_PATH)


def _body(report: Report) -> dict[str, Any]:
    """The report's body, typed for the nested edits a test makes to it."""
    return report.body


def _scrubbed(
    head: dict[str, object] | None = None, body: dict[str, object] | None = None
) -> ips_redact.Scrubbed:
    head = fx.raw_head() if head is None else head
    body = fx.raw_body() if body is None else body
    return ips_redact.scrub(Report(head, body))


class KeepListTest(unittest.TestCase):
    """Only the keep-list survives; everything else reads as the redaction marker."""

    def test_kept_keys_keep_their_values(self) -> None:
        out = _scrubbed().report
        self.assertEqual(_body(out)["procName"], "demo_tool")
        self.assertEqual(_body(out)["pid"], 4321)
        self.assertEqual(out.head["slice_uuid"], fx.FAKE_BINARY_UUID)

    def test_roots_installed_is_kept_in_both_parts(self) -> None:
        out = _scrubbed().report
        self.assertEqual(out.head["roots_installed"], 0)
        self.assertEqual(_body(out)["roots_installed"], 0)

    def test_known_identifiers_are_redacted_quietly(self) -> None:
        done = _scrubbed()
        for key in ips_report.BODY_REDACT:
            self.assertEqual(done.report.body[key], REDACTED, key)
        self.assertEqual(done.report.head["incident_id"], REDACTED)
        self.assertEqual(done.unknown, ())

    def test_unknown_keys_are_redacted_and_reported(self) -> None:
        head = fx.raw_head()
        head["newHeaderThing"] = "x"
        body = fx.raw_body()
        body["rollout"] = {"id": "fake"}
        done = _scrubbed(head, body)
        self.assertEqual(done.report.head["newHeaderThing"], REDACTED)
        self.assertEqual(done.report.body["rollout"], REDACTED)
        self.assertEqual(done.unknown, ("header.newHeaderThing", "body.rollout"))

    def test_the_input_is_not_mutated(self) -> None:
        body = fx.raw_body()
        _scrubbed(body=body)
        self.assertEqual(body["userID"], 501)
        self.assertTrue(body["procPath"].startswith(fx.FAKE_HOME))

    def test_removed_collects_every_redacted_string(self) -> None:
        removed = _scrubbed().removed.strings
        self.assertIn("fakeparentshell", removed)
        self.assertIn(fx.FAKE_SESSION_UUID, removed)
        self.assertIn("fake", removed)  # nested inside trialInfo
        self.assertNotIn("demo_tool", removed)

    def test_removed_collects_every_redacted_integer_but_the_own_pid(self) -> None:
        body = fx.raw_body()
        body["responsiblePid"] = body["pid"]
        numbers = _scrubbed(body=body).removed.numbers
        self.assertIn(4000, numbers)  # parentPid
        self.assertIn(501, numbers)  # userID
        self.assertNotIn(1, numbers)  # nested inside trialInfo: bulk, not searched
        self.assertNotIn(body["pid"], numbers)
        # True == 1, so membership cannot tell a bool from the nested 1: check the types.
        body["coalitionID"] = True
        self.assertTrue(
            all(type(n) is int for n in _scrubbed(body=body).removed.numbers)
        )

    def test_removed_names_the_parent_and_responsible_processes(self) -> None:
        self.assertEqual(
            sorted(_scrubbed().removed.processes),
            ["fakeparentshell", "fakeresponsible"],
        )

    def test_the_marker_is_never_a_removed_value(self) -> None:
        # Scrubbing a scrubbed report removes only the marker, which every redacted
        # field holds, so searching for it would refuse the second scrub.
        once = _scrubbed().report
        twice = ips_redact.scrub(once).removed
        self.assertNotIn(REDACTED, twice.strings)

    def test_a_removed_value_naming_the_process_itself_is_not_searched(self) -> None:
        # A service's coalition is often named by its own bundle identifier, which the
        # report states anyway; searching for it would refuse every such report.
        body = fx.raw_body()
        body["coalitionName"] = "demo_tool"
        head = fx.raw_head()
        head["bundleID"] = "com.example.demo"
        body["bundleInfo"] = {"CFBundleIdentifier": "com.example.demo"}
        body["responsibleProc"] = "com.example.demo"
        removed = _scrubbed(head, body).removed
        self.assertNotIn("demo_tool", removed.strings)
        self.assertNotIn("com.example.demo", removed.strings)
        self.assertNotIn("com.example.demo", removed.processes)
        self.assertIn("fakeparentshell", removed.strings)

    def test_a_coalition_named_by_a_loaded_image_is_not_searched(self) -> None:
        # The image's bundle identifier is in the report anyway, in usedImages.
        body = fx.raw_body()
        body["usedImages"][1]["CFBundleIdentifier"] = "com.example.host"
        body["coalitionName"] = "com.example.host"
        body["responsibleProc"] = "com.example.host"
        removed = _scrubbed(body=body).removed
        self.assertEqual(removed.strings.count("com.example.host"), 1)
        self.assertIn("com.example.host", removed.processes)

    def test_an_identifying_unknown_key_name_becomes_a_placeholder(self) -> None:
        body = fx.raw_body()
        body["by-" + fx.FAKE_USER] = 1
        body["<unknown-key-1>"] = 2
        body["rollout"] = 3
        done = ips_redact.scrub(
            Report(fx.raw_head(), body), key_ok=lambda key: fx.FAKE_USER not in key
        )
        self.assertEqual(done.report.body["<unknown-key-2>"], REDACTED)
        self.assertEqual(done.report.body["rollout"], REDACTED)
        self.assertNotIn("by-" + fx.FAKE_USER, done.report.body)
        self.assertEqual(
            done.unknown,
            ("body.<unknown-key-2>", "body.<unknown-key-1>", "body.rollout"),
        )

    def test_an_unknown_key_that_is_not_a_plain_identifier_becomes_a_placeholder(
        self,
    ) -> None:
        body = fx.raw_body()
        for key in ("new key", "new.key", "new-key", "newKey_2"):
            body[key] = 1
        done = _scrubbed(body=body)
        for placeholder in ("<unknown-key-1>", "<unknown-key-2>", "<unknown-key-3>"):
            self.assertEqual(done.report.body[placeholder], REDACTED)
        self.assertEqual(done.report.body["newKey_2"], REDACTED)
        self.assertNotIn("new key", done.report.body)

    def test_an_unknown_key_already_redacted_is_not_reported_again(self) -> None:
        body = fx.raw_body()
        body["rollout"] = REDACTED
        body["<unknown-key-4>"] = REDACTED
        body["osVersion"]["newThing"] = REDACTED
        done = _scrubbed(body=body)
        self.assertEqual(done.unknown, ())
        self.assertEqual(done.report.body["<unknown-key-4>"], REDACTED)
        self.assertNotIn("<unknown-key-1>", done.report.body)


class NestedKeepListTest(unittest.TestCase):
    """Inside a kept object, only its known keys keep their values."""

    def test_an_unknown_nested_key_is_redacted_and_reported(self) -> None:
        body = fx.raw_body()
        body["osVersion"]["newThing"] = "x-value"
        done = _scrubbed(body=body)
        self.assertEqual(_body(done.report)["osVersion"]["newThing"], REDACTED)
        self.assertEqual(_body(done.report)["osVersion"]["train"], "macOS 99.1")
        self.assertEqual(done.unknown, ("body.osVersion.newThing",))
        self.assertIn("x-value", done.removed.strings)

    def test_a_key_repeated_across_list_items_is_reported_once(self) -> None:
        body = fx.raw_body()
        for frame in body["threads"][0]["frames"]:
            frame["extra"] = 7
        done = _scrubbed(body=body)
        self.assertEqual(done.unknown, ("body.threads[].frames[].extra",))
        self.assertEqual(
            _body(done.report)["threads"][0]["frames"][2]["extra"], REDACTED
        )

    def test_registers_share_one_key_set(self) -> None:
        body = fx.raw_body()
        state = body["threads"][0]["threadState"]
        state["pc"]["matchesCrashFrame"] = 1
        state["x"][0]["objc-selector"] = "init"
        state["newRegister"] = {"value": 1}
        state["lr"]["secret"] = "s"
        done = _scrubbed(body=body)
        out = _body(done.report)["threads"][0]["threadState"]
        self.assertEqual(out["pc"]["matchesCrashFrame"], 1)
        self.assertEqual(out["x"][0]["objc-selector"], "init")
        self.assertEqual(out["newRegister"], REDACTED)
        self.assertEqual(out["lr"]["secret"], REDACTED)
        self.assertEqual(
            done.unknown,
            (
                "body.threads[].threadState.lr.secret",
                "body.threads[].threadState.newRegister",
            ),
        )

    def test_the_os_fault_is_kept_with_its_known_keys(self) -> None:
        # The fault's own description is kept, with any other key inside it redacted.
        body = fx.raw_body()
        fault = {"category": "c", "format": "f", "process": "demo_tool"}
        body["os_fault"] = {**fault, "subsystem": "s", "extra": "e"}
        done = _scrubbed(body=body)
        self.assertEqual(
            _body(done.report)["os_fault"],
            {**fault, "subsystem": "s", "extra": REDACTED},
        )
        self.assertEqual(done.unknown, ("body.os_fault.extra",))

    def test_an_object_where_none_is_expected_has_no_known_keys(self) -> None:
        body = fx.raw_body()
        body["procName"] = {"a": "b"}
        done = _scrubbed(body=body)
        self.assertEqual(done.report.body["procName"], {"a": REDACTED})
        self.assertEqual(done.unknown, ("body.procName.a",))

    def test_every_nested_set_names_a_kept_path(self) -> None:
        for path in ips_nested.NESTED_KEEP:
            part, _, rest = path.partition(".")
            top = rest.split(".")[0].split("[")[0]
            self.assertEqual(part, ips_report.BODY, path)
            self.assertIn(top, ips_report.BODY_KEEP, path)

    def test_the_lists_are_disjoint(self) -> None:
        self.assertFalse(ips_report.HEADER_KEEP & ips_report.HEADER_REDACT)
        self.assertFalse(ips_report.BODY_KEEP & ips_report.BODY_REDACT)


class PathRewriteTest(unittest.TestCase):
    """Home and per-user temp paths become placeholders wherever a string holds one."""

    def test_home_path_in_nested_value_is_rewritten(self) -> None:
        out = _scrubbed().report
        self.assertEqual(_body(out)["procPath"], "<home>/*/demo_tool")
        self.assertEqual(_body(out)["usedImages"][0]["path"], "<home>/*/demo_tool")

    def test_temp_path_is_rewritten(self) -> None:
        text = f"opened {fx.FAKE_TEMP}/tmp.x/volume and {fx.FAKE_TEMP[8:]}/y"
        self.assertEqual(
            ips_redact.rewrite_paths(text),
            "opened <temp-dir>/tmp.x/volume and <temp-dir>/y",
        )

    def test_any_accounts_home_in_any_spelling_is_rewritten(self) -> None:
        users = "/" + "Users"
        for home in (
            users.lower() + "/FakePerson",
            "/" + users + "//" + fx.FAKE_USER,
            "/" + "home/" + fx.FAKE_USER,
            "~" + fx.FAKE_USER,
        ):
            self.assertEqual(
                ips_redact.rewrite_paths(f"at {home}/doc"), "at <home>/doc", home
            )

    def test_a_temp_path_in_any_case_is_rewritten(self) -> None:
        self.assertEqual(
            ips_redact.rewrite_paths(fx.FAKE_TEMP.upper() + "/x"), "<temp-dir>/x"
        )

    def test_a_destructor_is_not_a_home(self) -> None:
        for symbol in ("Demo::~Demo()", "~Demo()", "a~b/c"):
            self.assertEqual(ips_redact.rewrite_paths(symbol), symbol)

    def test_shared_folder_is_not_a_home(self) -> None:
        shared = "/" + "Users/Shared/demo"
        self.assertEqual(ips_redact.rewrite_paths(shared), shared)

    def test_a_home_in_a_non_canonical_spelling_is_rewritten(self) -> None:
        # Built from parts, like the fixture's, so a PII scanner finds no path literal here.
        users = "/" + "Users/"
        for home in (
            users + "./" + fx.OTHER_USER,
            users + ".//./" + fx.OTHER_USER,
            users + "Shared/../" + fx.OTHER_USER,
            users + "x/../" + fx.OTHER_USER,
            users + "other " + fx.OTHER_USER,
        ):
            out = ips_redact.rewrite_paths(f"at {home}/a")
            self.assertEqual(out, "at <home>/a", home)

    def test_a_tilde_home_ends_at_any_character_outside_a_name(self) -> None:
        for end in (")", ",", ":", ";", "]", ">"):
            text = "(~" + fx.OTHER_USER + end
            self.assertEqual(ips_redact.rewrite_paths(text), "(<home>" + end, end)

    def test_a_home_relative_remainder_keeps_only_its_last_component(self) -> None:
        # The folders between the home and the file name the person's work: dropped, and
        # marked with macOS's own mask for folders it leaves out.
        text = fx.FAKE_HOME + "/Documents/ClientAcme/Secret Project/notes.txt"
        self.assertEqual(ips_redact.rewrite_paths(text), "<home>/*/notes.txt")

    def test_a_remainder_keeps_an_app_bundle_onward(self) -> None:
        text = fx.FAKE_HOME + "/Documents/ClientAcme/Foo.app/Contents/MacOS/Foo"
        self.assertEqual(
            ips_redact.rewrite_paths(text), "<home>/*/Foo.app/Contents/MacOS/Foo"
        )

    def test_a_bundle_right_under_the_home_is_kept_whole(self) -> None:
        text = fx.FAKE_HOME + "/Foo.app/Contents/MacOS/Foo"
        self.assertEqual(
            ips_redact.rewrite_paths(text), "<home>/Foo.app/Contents/MacOS/Foo"
        )

    def test_a_remainder_macos_already_masked_is_kept(self) -> None:
        text = fx.FAKE_HOME + "/*/a/demo_tool"
        self.assertEqual(ips_redact.rewrite_paths(text), "<home>/*/a/demo_tool")

    def test_a_tilde_homes_remainder_is_reduced_too(self) -> None:
        text = "~" + fx.OTHER_USER + "/Desktop/Client/x.c"
        self.assertEqual(ips_redact.rewrite_paths(text), "<home>/*/x.c")

    def test_a_json_escaped_home_is_rewritten(self) -> None:
        text = "\\/" + "Users\\/" + fx.OTHER_USER + "\\/Documents\\/Client\\/x.c"
        self.assertEqual(ips_redact.rewrite_paths(text), "<home>\\/*\\/x.c")

    def test_a_kept_source_file_loses_its_folders(self) -> None:
        body = fx.raw_body()
        frame = body["threads"][0]["frames"][0]
        frame["sourceFile"] = fx.FAKE_HOME + "/src/ClientAcme/Foo.swift"
        out = _body(_scrubbed(body=body).report)
        self.assertEqual(
            out["threads"][0]["frames"][0]["sourceFile"], "<home>/*/Foo.swift"
        )

    def test_header_strings_are_rewritten(self) -> None:
        head = fx.raw_head()
        head["name"] = fx.FAKE_HOME + "/demo"
        self.assertEqual(_scrubbed(head=head).report.head["name"], "<home>/demo")

    def test_non_strings_pass_through(self) -> None:
        body = fx.raw_body()
        body["exception"]["rawCodes"] = [1, None, True]
        out = _scrubbed(body=body).report
        self.assertEqual(_body(out)["exception"]["rawCodes"], [1, None, True])


class PathRewriteCostTest(unittest.TestCase):
    """A hostile string costs linear time: no quadratic pattern, no pass per rewrite."""

    def _assert_quick(self, text: str) -> str:
        """*text* rewritten, after checking it settled without a pass per rewrite.

        Counted, not timed: a wall-clock bound measures the machine's load, not the
        work. The scan within one pass is linear because no path match can begin inside
        a separator run, checked first so a lost anchor fails rather than hangs.
        """
        self.assertEqual(fx.unanchored(_PATH_PATTERNS), [])
        with mock.patch.object(
            ips_redact, "_rewrite_homes", wraps=ips_redact._rewrite_homes
        ) as one_pass:
            out = ips_redact.rewrite_paths(text)
        self.assertLessEqual(one_pass.call_count, _SETTLED_PASSES)
        return out

    def test_no_path_match_begins_inside_a_separator_run(self) -> None:
        # The anchor that keeps a run linear: a pattern tried from each character of a
        # run scans the rest of the run each time, which took hours on a megabyte.
        self.assertEqual(fx.unanchored(_PATH_PATTERNS), [])

    def test_each_start_of_run_probe_matches_from_the_runs_start(self) -> None:
        # So the anchoring check cannot pass by matching nothing anywhere.
        for text in fx.probe_texts():
            with self.subTest(text=text):
                found = [p.match(text) for p in _PATH_PATTERNS]
                self.assertTrue(any(found))

    def test_a_megabyte_of_slashes_is_rewritten_quickly(self) -> None:
        text = "/" * _HOSTILE_LENGTH
        self.assertEqual(self._assert_quick(text), text)

    def test_a_megabyte_of_slashes_before_a_home_is_rewritten_quickly(self) -> None:
        text = "/" * _HOSTILE_LENGTH + "Users/" + fx.OTHER_USER
        self.assertEqual(self._assert_quick(text), "<home>")

    def test_a_megabyte_of_escaped_slashes_is_rewritten_quickly(self) -> None:
        text = "\\/" * (_HOSTILE_LENGTH // 2)
        self.assertEqual(self._assert_quick(text), text)

    def test_a_megabyte_of_backslashes_is_rewritten_quickly(self) -> None:
        text = "/" + "Users" + "\\" * _HOSTILE_LENGTH
        self.assertEqual(self._assert_quick(text), text)

    def test_a_megabyte_long_remainder_is_rewritten_quickly(self) -> None:
        text = fx.FAKE_HOME + "/a" * (_HOSTILE_LENGTH // 2)
        self.assertEqual(self._assert_quick(text), "<home>/*/a")

    def test_a_megabyte_of_tilde_names_is_rewritten_quickly(self) -> None:
        count = _HOSTILE_LENGTH // 2
        self.assertEqual(self._assert_quick("~a" * count), "<home>" * count)

    def test_chained_tilde_homes_are_rewritten_in_one_pass(self) -> None:
        # One pass to rewrite and one to see nothing left: a chain needs no third.
        with mock.patch.object(ips_redact, "MAX_REWRITE_PASSES", 2):
            out = ips_redact.rewrite_paths("(~a~" + fx.OTHER_USER + "~c)")
        self.assertEqual(out, "(<home><home><home>)")

    def test_a_rewrite_that_does_not_settle_is_refused(self) -> None:
        with mock.patch.object(ips_redact, "MAX_REWRITE_PASSES", 1):
            with self.assertRaises(IpsError) as caught:
                ips_redact.rewrite_paths(fx.FAKE_HOME)
        self.assertIn("did not settle", str(caught.exception))

    def test_rewrites_joining_a_shared_folder_to_a_home_are_refused(self) -> None:
        # Each rewrite eats the slash after a Shared folder, making a new home of it: a
        # pass per folder, so past the bound the string is refused, not rewritten forever.
        shared = "/" + "Users/Shared"
        text = shared * 3 + "/" + "Users/" + fx.OTHER_USER
        with self.assertRaises(IpsError):
            ips_redact.rewrite_paths(text)

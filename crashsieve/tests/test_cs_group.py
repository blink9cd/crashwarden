"""Tests for cs_group: signatures, and bursts that flag possible memory corruption."""

from __future__ import annotations

import dataclasses
import json
import re
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

import _cs_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import cs_libs

# cs_row imports ips_parse, which only cs_libs' bounded search puts on sys.path. The
# aggregator installs it before any suite loads; this suite installs it too, so it also
# imports alone in a fresh interpreter. install adds each folder once.
cs_libs.install(Path(cs_libs.__file__))

import cs_group  # noqa: E402 - needs the library path installed above
import cs_row  # noqa: E402 - as above
from _cs_fixtures import BUILD_A, BUILD_B, report_bytes  # noqa: E402 - as above


def row(name: str, offset: int | None = None, **kwargs: object) -> cs_row.Row:
    """One invented report, built with `report_bytes(**kwargs)`, as a row named `name`.

    `offset`, when given, replaces every frame's image offset, which the fixture fixes.
    """
    data = report_bytes(**kwargs)  # type: ignore[arg-type]  # test builder over typed keywords
    body = json.loads(data.split(b"\n", 1)[1])
    assert isinstance(body, dict)
    if offset is not None:
        for thread in body["threads"]:
            for frame in thread["frames"]:
                frame["imageOffset"] = offset
    return cs_row.row_from_body(name, body)


T0 = "2021-03-04 05:06:07.0000 +0000"
T1 = "2021-03-04 05:08:00.0000 +0000"
T2 = "2021-03-04 05:09:30.0000 +0000"
#: Exactly DEFAULT_WINDOW after T0.
T0_PLUS_WINDOW = "2021-03-04 05:16:07.0000 +0000"
T_LATE = "2021-03-04 07:00:00.0000 +0000"
T_LATE_2 = "2021-03-04 07:01:00.0000 +0000"


class SignatureTest(unittest.TestCase):
    def test_the_exception_reason_is_not_signed(self) -> None:
        plain = row("a")
        reasoned = dataclasses.replace(plain, reason="SampleException: boom")
        self.assertEqual(cs_group.signature_id(plain), cs_group.signature_id(reasoned))

    def test_a_parsed_exception_reason_does_not_change_the_signature(self) -> None:
        body = json.loads(report_bytes().split(b"\n", 1)[1])
        without = cs_row.row_from_body("a.ips", body)
        body["exceptionReason"] = {
            "name": "SampleException",
            "composed_message": "boom",
        }
        reasoned = cs_row.row_from_body("a.ips", body)
        self.assertEqual(without.reason, "")
        self.assertEqual(reasoned.reason, "SampleException: boom")
        self.assertEqual(
            cs_group.signature_id(without), cs_group.signature_id(reasoned)
        )

    def test_the_id_is_twelve_hex_characters_and_stable(self) -> None:
        sig = cs_group.signature_id(row("a"))
        self.assertRegex(sig, re.compile(r"\A[0-9a-f]{12}\Z"))
        self.assertEqual(sig, cs_group.signature_id(row("a")))

    def test_same_top_frames_same_signature_offsets_ignored(self) -> None:
        self.assertEqual(
            cs_group.signature_id(row("a")),
            cs_group.signature_id(row("b", offset=4096, time=T1)),
        )

    def test_a_different_top_frame_or_signal_is_a_different_signature(self) -> None:
        base = cs_group.signature_id(row("a"))
        other = row("b", frames=(("libsample.dylib", "other"),))
        self.assertNotEqual(base, cs_group.signature_id(other))
        self.assertNotEqual(base, cs_group.signature_id(row("c", signal="SIGTRAP")))

    def test_a_different_process_or_exception_is_a_different_signature(self) -> None:
        base = cs_group.signature_id(row("a"))
        self.assertNotEqual(base, cs_group.signature_id(row("b", proc="othercrash")))
        self.assertNotEqual(
            base, cs_group.signature_id(row("c", exception="EXC_CRASH"))
        )

    def test_frames_below_the_top_three_do_not_matter(self) -> None:
        deep = (
            ("libsample.dylib", "sample_free"),
            ("libsample.dylib", "sample_unref"),
            ("samplecrash", "main"),
            ("libother.dylib", "anything"),
        )
        self.assertEqual(
            cs_group.signature_id(row("a")),
            cs_group.signature_id(row("b", frames=deep)),
        )

    def test_by_signature_groups_rows_in_first_seen_order(self) -> None:
        rows = [row("a"), row("b"), row("c", signal="SIGTRAP")]
        groups = cs_group.by_signature(rows)
        self.assertEqual(
            [[r.file for r in v] for v in groups.values()], [["a", "b"], ["c"]]
        )
        self.assertEqual(
            list(groups),
            [cs_group.signature_id(rows[0]), cs_group.signature_id(rows[2])],
        )

    def test_a_lone_surrogate_in_a_field_still_hashes(self) -> None:
        """A JSON escape for U+D800 decodes to a lone surrogate, which strict UTF-8 refuses."""
        hostile = row("a", proc="\ud800")
        self.assertEqual(hostile.process, "\ud800")
        self.assertRegex(
            cs_group.signature_id(hostile), re.compile(r"\A[0-9a-f]{12}\Z")
        )
        self.assertEqual(len(cs_group.by_signature([hostile])), 1)
        (burst,) = cs_group.find_bursts([hostile, row("b", proc="\ud800", time=T1)])
        self.assertRegex(burst.id, re.compile(r"\A[0-9a-f]{12}\Z"))

    def test_moving_a_separator_between_fields_is_a_different_signature(self) -> None:
        base = row("a")
        left = dataclasses.replace(base, process="a\x1fb", exception="c")
        right = dataclasses.replace(base, process="a", exception="b\x1fc")
        self.assertNotEqual(cs_group.signature_id(left), cs_group.signature_id(right))


class BurstTest(unittest.TestCase):
    def test_one_build_in_one_window_with_two_signatures_is_a_suspect_burst(
        self,
    ) -> None:
        rows = [row("a"), row("b", time=T1, signal="SIGTRAP")]
        (burst,) = cs_group.find_bursts(rows)
        self.assertEqual(
            (burst.build, len(burst.files), len(burst.signatures)), (BUILD_A, 2, 2)
        )
        self.assertTrue(burst.suspect)

    def test_several_signatures_from_one_build_are_one_suspect_burst(self) -> None:
        """An invented memory-corruption burst: one build, three crash sites."""
        rows = [
            row("a", time=T0),
            row("b", time=T1, frames=(("libsample.dylib", "sample_alloc"),)),
            row(
                "c",
                time=T2,
                exception="EXC_BREAKPOINT",
                signal="SIGTRAP",
                frames=(("libother.dylib", "other_copy"),),
            ),
        ]
        (burst,) = cs_group.find_bursts(rows)
        self.assertEqual(burst.files, ("a", "b", "c"))
        self.assertEqual(
            burst.signatures, tuple(cs_group.signature_id(r) for r in rows)
        )
        self.assertEqual(
            (burst.process, burst.build, burst.start, burst.end),
            ("samplecrash", BUILD_A, T0, T2),
        )
        self.assertRegex(burst.id, re.compile(r"\A[0-9a-f]{12}\Z"))
        self.assertTrue(burst.suspect)

    def test_reports_out_of_order_are_sorted_by_time(self) -> None:
        (burst,) = cs_group.find_bursts([row("b", time=T1), row("a", time=T0)])
        self.assertEqual((burst.files, burst.start, burst.end), (("a", "b"), T0, T1))

    def test_reports_exactly_one_window_apart_share_a_burst(self) -> None:
        (burst,) = cs_group.find_bursts([row("a"), row("b", time=T0_PLUS_WINDOW)])
        self.assertEqual(burst.files, ("a", "b"))

    def test_equal_times_are_ordered_by_file_whatever_the_input_order(self) -> None:
        rows = [row("b", signal="SIGTRAP"), row("a")]
        forward = cs_group.find_bursts(rows)
        self.assertEqual(forward, cs_group.find_bursts(rows[::-1]))
        self.assertEqual(forward[0].files, ("a", "b"))

    def test_bursts_of_several_builds_come_out_in_time_order(self) -> None:
        later = [row("c", time=T1, build=BUILD_B), row("d", time=T2, build=BUILD_B)]
        earlier = [row("a", time=T0), row("b", time=T1)]
        bursts = cs_group.find_bursts(later + earlier)
        self.assertEqual([b.build for b in bursts], [BUILD_A, BUILD_B])
        self.assertEqual(bursts, cs_group.find_bursts(earlier + later))

    def test_a_gap_longer_than_the_window_splits_bursts_and_singles_are_dropped(
        self,
    ) -> None:
        self.assertEqual(cs_group.find_bursts([row("a"), row("b", time=T_LATE)]), [])

    def test_a_gap_splits_one_build_into_two_bursts(self) -> None:
        rows = [
            row("a"),
            row("b", time=T1),
            row("c", time=T_LATE),
            row("d", time=T_LATE_2),
        ]
        bursts = cs_group.find_bursts(rows)
        self.assertEqual([b.files for b in bursts], [("a", "b"), ("c", "d")])
        self.assertNotEqual(bursts[0].id, bursts[1].id)

    def test_different_builds_never_share_a_burst(self) -> None:
        rows = [row("a"), row("b", time=T1, build=BUILD_B)]
        self.assertEqual(cs_group.find_bursts(rows), [])

    def test_one_signature_bursts_are_not_suspect(self) -> None:
        (burst,) = cs_group.find_bursts([row("a"), row("b", time=T1)])
        self.assertFalse(burst.suspect)
        self.assertEqual(len(burst.signatures), 1)

    def test_rows_without_a_time_are_left_out(self) -> None:
        rows = [row("a", time="soon"), row("b", time="soon")]
        self.assertEqual(cs_group.find_bursts(rows), [])

    def test_rows_without_a_build_are_left_out(self) -> None:
        rows = [row("a", build=""), row("b", time=T1, build="")]
        self.assertEqual(cs_group.find_bursts(rows), [])

    def test_no_rows_no_bursts(self) -> None:
        self.assertEqual(cs_group.find_bursts([]), [])

    def test_the_window_is_configurable(self) -> None:
        rows = [row("a"), row("b", time=T1)]
        self.assertEqual(cs_group.find_bursts(rows, timedelta(seconds=30)), [])
        self.assertEqual(cs_group.DEFAULT_WINDOW, timedelta(minutes=10))


#: Every code point, lone surrogates included: a JSON `\\ud800` escape decodes to one.
_ANY_CHAR = st.characters(exclude_categories=())
#: Surrogates alone, so the derandomized run is sure to reach them, not merely able to.
_SURROGATE = st.characters(
    min_codepoint=0xD800, max_codepoint=0xDFFF, exclude_categories=()
)
_ANY_TEXT = st.text(_ANY_CHAR, max_size=12) | st.text(
    _SURROGATE, min_size=1, max_size=3
)
_TIMES = _ANY_TEXT | st.datetimes(timezones=st.just(timezone.utc)).map(
    lambda when: datetime.strftime(when, "%Y-%m-%d %H:%M:%S.%f %z")
)
_ROWS = st.builds(
    cs_row.Row,
    file=_ANY_TEXT,
    time=_TIMES,
    process=_ANY_TEXT,
    path=_ANY_TEXT,
    parent=_ANY_TEXT,
    responsible=_ANY_TEXT,
    exception=_ANY_TEXT,
    signal=_ANY_TEXT,
    subtype=_ANY_TEXT,
    termination=_ANY_TEXT,
    abort=st.tuples(_ANY_TEXT),
    thread=_ANY_TEXT,
    frames=st.lists(_ANY_TEXT, max_size=5).map(tuple),
    build=st.sampled_from([BUILD_A, BUILD_B, ""]) | _ANY_TEXT,
)


class PropertyTest(unittest.TestCase):
    @given(st.lists(_ROWS, max_size=8))
    def test_fuzz_find_bursts(self, rows: list[cs_row.Row]) -> None:
        """Any text, lone surrogates included, yields IDs and well-formed bursts."""
        for one in rows:
            self.assertRegex(
                cs_group.signature_id(one), re.compile(r"\A[0-9a-f]{12}\Z")
            )
        groups = cs_group.by_signature(rows)
        self.assertEqual(sum(len(v) for v in groups.values()), len(rows))
        for burst in cs_group.find_bursts(rows):
            self.assertGreater(len(burst.files), 1)


if __name__ == "__main__":
    unittest.main()

"""Tests for the alert's access: named in a finding's phrase, and ranked.

Reports are invented, in temporary folders.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_alert  # noqa: E402 - needs the library path installed above
import cs_notify  # noqa: E402 - as above
from _cs_alert_fixtures import store_of, sweep_folder  # noqa: E402 - as above
from _cs_fixtures import BUILD_B, report_bytes, write_report  # noqa: E402 - as above
from cs_access import READ, UNKNOWN, WRITE  # noqa: E402 - as above
from cs_alert_record import AlertRecord  # noqa: E402 - as above
from cs_notify import LEAD, NEW, Finding  # noqa: E402 - as above

SIG = "0123456789ab"


def _esr(direction: str, value: int) -> dict[str, object]:
    """An invented data-abort syndrome in *direction*."""
    return {"value": value, "description": f"(Data Abort) byte {direction} fault"}


class PhraseTest(unittest.TestCase):
    def test_a_known_access_follows_the_exception(self) -> None:
        finding = Finding(NEW, SIG, "proc", "EXC_BAD_ACCESS", 1, access=WRITE)
        self.assertEqual(
            cs_notify.finding_text(finding), f"new: proc EXC_BAD_ACCESS write ({SIG})"
        )

    def test_an_unknown_or_absent_access_adds_nothing(self) -> None:
        for access in (UNKNOWN, ""):
            with self.subTest(access=access):
                finding = Finding(NEW, SIG, "proc", "EXC_CRASH", 1, access=access)
                self.assertEqual(
                    cs_notify.finding_text(finding), f"new: proc EXC_CRASH ({SIG})"
                )

    def test_a_string_outside_the_access_classes_adds_nothing(self) -> None:
        finding = Finding(NEW, SIG, "proc", "EXC_CRASH", 1, access='x" onload')
        self.assertEqual(
            cs_notify.finding_text(finding), f"new: proc EXC_CRASH ({SIG})"
        )

    def test_a_bucket_and_a_lead_name_it_too(self) -> None:
        bucketed = Finding(NEW, SIG, "proc", "EXC_BAD_ACCESS", 1, "fuzz", access=READ)
        self.assertEqual(
            cs_notify.finding_text(bucketed),
            f"new fuzz crash: proc EXC_BAD_ACCESS read ({SIG})",
        )
        lead = Finding(LEAD, SIG, "proc", "EXC_BAD_ACCESS", 3, access=WRITE)
        self.assertEqual(
            cs_notify.finding_text(lead),
            f"open lead seen again: proc EXC_BAD_ACCESS write ({SIG}), 3 reports",
        )


class RankTest(unittest.TestCase):
    def test_a_write_is_announced_before_a_read_of_the_same_size(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            write_report(
                folder,
                "aproc-2021-03-04-050607.ips",
                report_bytes("aproc", esr=_esr("read", 0x92000006)),
            )
            write_report(
                folder,
                "bproc-2021-03-04-050607.ips",
                report_bytes("bproc", build=BUILD_B, esr=_esr("write", 0x92000046)),
            )
            result = sweep_folder(folder)
        decision = cs_alert.decide(result, store_of(), AlertRecord())
        new = [
            (f.process, f.size, f.access) for f in decision.findings if f.kind == NEW
        ]
        self.assertEqual(new, [("bproc", "Medium", WRITE), ("aproc", "Medium", READ)])


if __name__ == "__main__":
    unittest.main()

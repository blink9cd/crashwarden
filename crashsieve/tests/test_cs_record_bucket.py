"""Tests for `--mode record --bucket`: one verdict for every new signature of a bucket.

A batch attaches each unrecorded signature of the bucket to one entry, in a single write of
the store, and never moves a signature another entry already holds. Reports, rules, store
and config are invented under the harness's temporary folder (`_cs_cli_harness`); the
process names are made up, with the `lab_` prefix the fixture rules bucket as lab.
"""

from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_page_modes  # noqa: E402 - needs the library path installed above
import cs_record_modes  # noqa: E402 - as above
import cs_store  # noqa: E402 - as above
from _cs_bucket_fixtures import RULES_TEXT  # noqa: E402 - as above
from _cs_cli_harness import HOME_PATH, CliCase, signature_of  # noqa: E402 - as above
from _cs_fixtures import report_bytes, write_report  # noqa: E402 - as above

OLD = "2021-03-01 05:06:07.0000 +0000"
NEW = "2021-03-04 05:06:07.0000 +0000"
#: Three lab processes, each its own signature.
LAB_PROCS = ("lab_alpha", "lab_beta", "lab_gamma")
ENTRY = "lab-session"


def _lab_signature(proc: str) -> str:
    """The signature ID of a lab report from `proc`, as `_write_lab` writes it."""
    return signature_of(proc=proc, time=NEW)


class RecordBucketTest(CliCase):
    """A rules file, three new lab signatures and one wild one under `--path`."""

    def setUp(self) -> None:
        """Write the rules, the lab and wild reports, an empty-entry store and a config."""
        super().setUp()
        self.archive = self.root / "archive"
        for index, proc in enumerate(LAB_PROCS):
            write_report(self.archive, f"lab{index}.ips", report_bytes(proc, time=NEW))
        write_report(self.archive, "wild.ips", report_bytes(time=NEW))
        self.lab = [_lab_signature(proc) for proc in LAB_PROCS]
        self.wild = signature_of(time=NEW)
        self.write_store()
        self.config = self.write_config(
            f'store = "{self.store.as_posix()}"\nbuckets = "buckets.toml"\n'
        )
        rules = self.config.parent / "buckets.toml"
        rules.write_text(RULES_TEXT, encoding="utf-8", newline="\n")

    def batch(self, *extra: str) -> int:
        """Run `record --bucket` over the invented archive with `extra` options."""
        return self.main("--mode", "record", "--path", str(self.archive), *extra)

    def new_entry(self, summary: str = "lab reproducers") -> tuple[str, ...]:
        """The options that create the lab entry."""
        return (
            "--entry",
            ENTRY,
            "--verdict",
            "ours",
            "--label",
            "a lab session",
            "--summary",
            summary,
        )

    def entries(self) -> dict[str, tuple[str, ...]]:
        """Each store entry's slug and the signatures it holds."""
        store = cs_store.load_store(self.store)
        return {entry.slug: entry.signatures for entry in store.entries}

    def test_the_lab_bucket_goes_into_a_new_entry_and_wild_stays_new(self) -> None:
        self.assertEqual(
            self.batch("--bucket", "lab", *self.new_entry()), 0, self.err.getvalue()
        )
        self.assertEqual(sorted(self.entries()[ENTRY]), sorted(self.lab))
        store = cs_store.load_store(self.store)
        self.assertIsNone(store.lookup(self.wild))
        lines = self.out.getvalue().splitlines()
        self.assertEqual(lines[0], f"crashsieve: added {ENTRY} (ours)")
        recorded = sorted(lines[1 : 1 + len(self.lab)])
        self.assertEqual(
            recorded,
            sorted(f"crashsieve: recorded {s} in {ENTRY}" for s in self.lab),
        )

    def test_an_existing_entry_takes_the_batch_without_a_verdict(self) -> None:
        code = self.batch("--bucket", "lab", "--entry", "sample-overflow")
        self.assertEqual(code, 0, self.err.getvalue())
        self.assertEqual(sorted(self.entries()["sample-overflow"]), sorted(self.lab))
        self.assertNotIn("added", self.out.getvalue())

    def test_the_store_is_written_once(self) -> None:
        with mock.patch.object(
            cs_record_modes, "write_readable", wraps=cs_record_modes.write_readable
        ) as written:
            self.assertEqual(self.batch("--bucket", "lab", *self.new_entry()), 0)
        written.assert_called_once()

    def test_since_keeps_out_a_signature_whose_reports_are_older(self) -> None:
        old = signature_of(proc="lab_old", time=OLD)
        write_report(self.archive, "old.ips", report_bytes("lab_old", time=OLD))
        code = self.batch("--bucket", "lab", "--since", "2021-03-02", *self.new_entry())
        self.assertEqual(code, 0, self.err.getvalue())
        self.assertEqual(sorted(self.entries()[ENTRY]), sorted(self.lab))
        self.assertIsNone(cs_store.load_store(self.store).lookup(old))

    def test_a_signature_another_entry_holds_stays_there(self) -> None:
        self.write_store((self.lab[0],))
        self.assertEqual(
            self.batch("--bucket", "lab", *self.new_entry()), 0, self.err.getvalue()
        )
        entries = self.entries()
        self.assertEqual(entries["sample-overflow"], (self.lab[0],))
        self.assertEqual(sorted(entries[ENTRY]), sorted(self.lab[1:]))

    def test_nothing_unrecorded_exits_0_and_touches_neither_store_nor_page(
        self,
    ) -> None:
        self.write_store(tuple(self.lab))
        before = self.store.read_bytes()
        with (
            mock.patch.object(cs_record_modes, "write_readable") as written,
            mock.patch.object(cs_page_modes, "refresh_after_record") as refreshed,
        ):
            code = self.batch("--bucket", "lab", *self.new_entry())
        self.assertEqual(code, 0, self.err.getvalue())
        self.assertEqual(self.out.getvalue(), "crashsieve: nothing to record in lab\n")
        self.assertEqual(self.err.getvalue(), "")
        self.assertEqual(self.store.read_bytes(), before)
        written.assert_not_called()
        refreshed.assert_not_called()

    def test_a_missing_path_is_refused_and_the_store_untouched(self) -> None:
        before = self.store.read_bytes()
        absent = self.root / "absent"
        code = self.main(
            "--mode",
            "record",
            "--path",
            str(absent),
            "--bucket",
            "lab",
            *self.new_entry(),
        )
        self.assertEqual(code, 2)
        self.assertIn(f"{absent} does not exist", self.err.getvalue())
        self.assertEqual(self.store.read_bytes(), before)

    def test_an_unknown_bucket_is_refused_and_the_store_untouched(self) -> None:
        before = self.store.read_bytes()
        self.assertEqual(self.batch("--bucket", "nope", *self.new_entry()), 2)
        self.assertIn("unknown bucket `nope`", self.err.getvalue())
        self.assertEqual(self.store.read_bytes(), before)

    def test_bucket_with_signature_is_a_usage_error(self) -> None:
        before = self.store.read_bytes()
        code = self.batch(
            "--bucket", "lab", "--signature", self.lab[0], *self.new_entry()
        )
        self.assertEqual(code, 2)
        self.assertIn("not both", self.err.getvalue())
        self.assertEqual(self.store.read_bytes(), before)

    def test_bucket_needs_an_entry(self) -> None:
        self.assertEqual(self.batch("--bucket", "lab"), 2)
        self.assertIn("record --bucket needs --entry", self.err.getvalue())

    def test_a_verdict_without_a_summary_is_refused(self) -> None:
        code = self.batch("--bucket", "lab", "--entry", ENTRY, "--verdict", "ours")
        self.assertEqual(code, 2)
        self.assertIn("needs --label and --summary", self.err.getvalue())

    def test_a_home_folder_path_in_the_entry_is_refused(self) -> None:
        before = self.store.read_bytes()
        code = self.batch("--bucket", "lab", *self.new_entry(f"see {HOME_PATH}"))
        self.assertEqual(code, 2)
        self.assertEqual(self.store.read_bytes(), before)

    def test_wild_without_a_rules_file_takes_every_new_signature(self) -> None:
        self.write_config(f'store = "{self.store.as_posix()}"\n')
        self.assertEqual(
            self.batch("--bucket", "wild", *self.new_entry()), 0, self.err.getvalue()
        )
        self.assertEqual(sorted(self.entries()[ENTRY]), sorted([*self.lab, self.wild]))

    def test_no_archive_and_no_path_is_refused(self) -> None:
        code = self.main("--mode", "record", "--bucket", "lab", *self.new_entry())
        self.assertEqual(code, 2)
        self.assertIn("give --path, or install crashkeep", self.err.getvalue())

    def test_the_page_refresh_runs_as_after_a_single_record(self) -> None:
        with mock.patch.object(cs_page_modes, "refresh_after_record") as refresh:
            self.assertEqual(self.batch("--bucket", "lab", *self.new_entry()), 0)
        refresh.assert_called_once()
        self.assertEqual(refresh.call_args.args[3], self.store)

    def test_path_leaves_the_live_page_alone_as_a_single_record_does(self) -> None:
        self.assertEqual(
            self.batch("--bucket", "lab", *self.new_entry()), 0, self.err.getvalue()
        )
        self.assertEqual(
            self.out.getvalue().splitlines()[-1],
            "crashsieve: page left as it was: the live page is built from crashkeep's "
            "archive, not --path",
        )


class SingleRecordUnchangedTest(CliCase):
    """`record --signature` without `--bucket` prints and writes exactly as before."""

    def test_a_single_record_prints_one_line_and_writes_one_signature(self) -> None:
        self.write_store()
        code = self.main(
            "--mode",
            "record",
            "--store",
            str(self.store),
            "--path",
            str(self.reports),
            "--signature",
            self.first,
            "--entry",
            "sample-overflow",
        )
        self.assertEqual(code, 0, self.err.getvalue())
        (entry,) = cs_store.load_store(self.store).entries
        self.assertEqual(entry.signatures, (self.first,))
        self.assertEqual(
            self.out.getvalue().splitlines()[0],
            f"crashsieve: recorded {self.first} in sample-overflow",
        )


if __name__ == "__main__":  # pragma: no cover - the suite's direct entry point
    unittest.main()

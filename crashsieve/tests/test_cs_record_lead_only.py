"""Tests for `--mode record --lead-only`: an open lead with no crash signature.

A finding that is not a crash (a hang, a slow input) leaves no report to sign, so its entry
holds `signatures = []`. Each reader of the store is checked with such an entry here: it
must cover no crash, never read as grown or unrecorded, and still be named as a lead
awaiting a decision until it takes a signature or another verdict. Reports, store, config
and state are invented under the harness's temporary folder; the notifier is a fake.
"""

from __future__ import annotations

import json
import unittest
from unittest import mock
from pathlib import Path

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_alert_record  # noqa: E402 - needs the library path installed above
import cs_store  # noqa: E402 - as above
from _cs_cli_harness import HOME_PATH, INTRO, OUTRO  # noqa: E402 - as above
from _cs_fixtures import report_bytes, write_report  # noqa: E402 - as above
from cs_ledger import BEGIN, END  # noqa: E402 - as above
from test_cs_alert_modes import PageStubbedCase  # noqa: E402 - as above

SLUG = "sample-hang"
LABEL = "an invented decoder hang"
T3 = "2021-03-04 05:09:00.0000 +0000"
AWAITING = f"1 lead awaiting a decision: {SLUG}"


class LeadOnlyCase(PageStubbedCase):
    """A store with one unrelated entry, a config naming it, and crashkeep's archive."""

    def setUp(self) -> None:
        """Write the store and both configs, over the harness's three reports."""
        super().setUp()
        self.write_store()
        self.write_config(f'store = "{self.store.as_posix()}"\n')
        archive = f'archive = "{self.reports.as_posix()}"\n'
        write_report(self.xdg / "crashkeep", "config.toml", archive.encode())

    def lead(self, *extra: str, verdict: str = "open-lead", slug: str = SLUG) -> int:
        """Run `record --lead-only` for the invented hang, with `extra` options."""
        return self.main(
            *("--mode", "record", "--lead-only", "--entry", slug),
            *("--verdict", verdict, "--label", LABEL),
            *("--summary", "an invented input that never finishes", *extra),
        )

    def attach(self, signature: str) -> int:
        """Record `signature` in the lead, as a plain `record` does."""
        return self.main("--mode", "record", "--signature", signature, "--entry", SLUG)

    def entries(self) -> dict[str, cs_store.Entry]:
        """The store file's entries, by slug."""
        return {e.slug: e for e in cs_store.load_store(self.store).entries}

    def output_of(self, *argv: str) -> str:
        """What one successful run of `argv` prints on stdout."""
        self.out.seek(0)
        self.out.truncate()
        self.assertEqual(self.main(*argv), 0, self.err.getvalue())
        return self.out.getvalue()

    def assert_refused(self, code: int, reason: str, before: bytes) -> None:
        """Exit 2, `reason` on stderr, and the store byte for byte as it was."""
        self.assertEqual(code, 2)
        self.assertIn(reason, self.err.getvalue())
        self.assertEqual(self.store.read_bytes(), before)


class RecordLeadOnlyTest(LeadOnlyCase):
    """What `--lead-only` writes, and what it refuses."""

    def test_lead_only_adds_an_entry_with_no_signatures(self) -> None:
        self.assertEqual(self.lead("--link", "open.md"), 0, self.err.getvalue())
        self.assertEqual(
            self.entries()[SLUG],
            cs_store.Entry(
                SLUG,
                LABEL,
                "open-lead",
                "2021-03-06",
                "an invented input that never finishes",
                "open.md",
                (),
            ),
        )
        self.assertIn("signatures = []", self.store.read_text(encoding="utf-8"))
        self.assertIn(
            f"added {SLUG} (open-lead), a lead with no signature", self.out.getvalue()
        )

    def test_lead_only_refuses_an_existing_slug(self) -> None:
        before = self.store.read_bytes()
        code = self.lead(slug="sample-overflow")
        self.assert_refused(code, "already exists", before)

    def test_lead_only_refuses_a_signature_too(self) -> None:
        before = self.store.read_bytes()
        code = self.lead("--signature", self.first)
        self.assert_refused(code, "--lead-only takes no --signature", before)

    def test_lead_only_refuses_a_bucket_too(self) -> None:
        before = self.store.read_bytes()
        code = self.lead("--bucket", "wild")
        self.assert_refused(code, "--lead-only takes no --signature", before)

    def test_lead_only_refuses_an_empty_signature_or_bucket(self) -> None:
        before = self.store.read_bytes()
        for option in ("--signature", "--bucket"):
            with self.subTest(option=option):
                code = self.lead(option, "")
                self.assert_refused(code, "--lead-only takes no --signature", before)

    def test_lead_only_refuses_any_verdict_but_open_lead(self) -> None:
        before = self.store.read_bytes()
        for verdict in cs_store.VERDICTS:
            if verdict != "open-lead":
                with self.subTest(verdict=verdict):
                    code = self.lead(verdict=verdict)
                    self.assert_refused(code, "--verdict open-lead", before)

    def test_lead_only_needs_an_entry_a_verdict_and_its_fields(self) -> None:
        before = self.store.read_bytes()
        named = ("--entry", SLUG)
        for argv, reason in (
            ((), "needs --entry"),
            (named, "--verdict open-lead"),
            ((*named, "--verdict", "open-lead"), "--label and --summary"),
        ):
            with self.subTest(argv=argv):
                code = self.main("--mode", "record", "--lead-only", *argv)
                self.assert_refused(code, reason, before)

    def test_lead_only_refuses_what_the_store_could_not_hold(self) -> None:
        before = self.store.read_bytes()
        self.assert_refused(self.lead(slug="Bad Slug"), "slug", before)
        code = self.lead("--link", HOME_PATH)
        self.assert_refused(code, "home-folder path", before)

    def test_lead_only_refreshes_the_page_as_record_does(self) -> None:
        self.assertEqual(self.lead(), 0, self.err.getvalue())
        page = (self.state / "sweep.html").read_text(encoding="utf-8")
        self.assertIn(LABEL, page)
        self.assertIn(f"page written: {self.state / 'sweep.html'}", self.out.getvalue())

    def test_lead_only_into_another_store_leaves_the_page_alone(self) -> None:
        other = self.root / "copy.toml"
        self.assertEqual(self.lead("--store", str(other)), 0, self.err.getvalue())
        (only,) = cs_store.load_store(other).entries
        self.assertEqual(only.slug, SLUG)
        self.assertNotIn(SLUG, self.entries())
        self.assertFalse((self.state / "sweep.html").exists())

    def test_store_lock_retries_and_refuses_when_held(self) -> None:
        import cs_record_modes

        with (
            mock.patch.object(cs_record_modes.run_lock, "acquire", return_value=None),
            mock.patch.object(cs_record_modes, "_sleep"),
        ):
            code = self.lead()
        self.assertEqual(code, 2)
        self.assertIn("updating the store", self.err.getvalue())


class ReadersTest(LeadOnlyCase):
    """Every reader of the store, over an entry with no signatures."""

    def setUp(self) -> None:
        """File the lead over the harness's two unrecorded signatures."""
        super().setUp()
        self.assertEqual(self.lead(), 0, self.err.getvalue())

    def session_line(self) -> str:
        """The session line, marks read from the state folder."""
        return self.output_of("--mode", "session-check", "--store", str(self.store))

    def waiting(self) -> list[str]:
        """The signatures the waiting list names."""
        document = json.loads((self.state / "waiting.json").read_text("ascii"))
        return [row["signature"] for row in document["waiting"]]

    def test_the_sweep_matches_no_crash_to_it(self) -> None:
        found = json.loads(self.output_of("--mode", "sweep", "--format", "json"))
        self.assertEqual([s["known"] for s in found["signatures"]], [None, None])
        self.assertNotIn(SLUG, self.output_of("--mode", "sweep"))

    def test_alerts_announce_the_crashes_and_never_the_lead(self) -> None:
        self.output_of("--mode", "alert")
        self.output_of("--mode", "alert")
        ((_, message),) = self.notifier.shown
        self.assertNotIn(SLUG, message)
        record = cs_alert_record.read_alert_record(self.state).record
        self.assertEqual(record.signatures, {self.first, self.second})
        self.assertEqual((record.leads, record.lead_marks), ({}, {}))

    def test_the_session_line_names_it_as_awaiting_and_never_grown(self) -> None:
        self.output_of("--mode", "alert")
        line = self.session_line()
        self.assertIn("2 unrecorded signatures: ", line)
        self.assertIn(AWAITING, line)
        self.assertNotIn("grown", line)

    def test_the_waiting_list_holds_the_crashes_alone(self) -> None:
        self.assertEqual(set(self.waiting()), {self.first, self.second})

    def test_the_waiting_files_investigating_count_mirrors_the_page(self) -> None:
        text = (self.state / "waiting.json").read_text("ascii")
        self.assertEqual(json.loads(text)["groups"]["investigating"], 1)
        page = (self.state / "sweep.html").read_text(encoding="utf-8")
        self.assertIn('Investigating</span> <span class="count">1</span></label>', page)

    def test_a_signature_no_kept_report_has_leaves_it_on_the_page(self) -> None:
        self.assertEqual(self.attach("0123456789ab"), 0, self.err.getvalue())
        page = (self.state / "sweep.html").read_text(encoding="utf-8")
        self.assertEqual(page.count(LABEL), 1)
        self.assertIn("no kept report", page)

    def test_the_ledger_lists_it_among_the_open_leads(self) -> None:
        ledger = self.root / "ledger.md"
        text = f"{INTRO}{BEGIN}\n{END}\n{OUTRO}"
        ledger.write_text(text, encoding="utf-8", newline="\n")
        self.output_of("--mode", "ledger", "--ledger", str(ledger))
        leads = ledger.read_text(encoding="utf-8").split("### Open leads", 1)[1]
        self.assertIn(f"| {LABEL} | 2021-03-06 |", leads)

    def test_a_signature_recorded_later_joins_it_and_grows_from_there(self) -> None:
        self.assertEqual(self.attach(self.first), 0, self.err.getvalue())
        self.assertEqual(self.entries()[SLUG].signatures, (self.first,))
        self.assertEqual(self.waiting(), [self.second])
        self.output_of("--mode", "alert")
        line = self.session_line()
        self.assertIn(AWAITING, line)
        self.assertNotIn("grown", line)
        write_report(self.reports, "d.ips", report_bytes(time=T3))
        self.output_of("--mode", "alert")
        self.assertIn("1 open lead grown", self.session_line())

    def test_a_bucket_recorded_later_joins_it(self) -> None:
        code = self.main("--mode", "record", "--bucket", "wild", "--entry", SLUG)
        self.assertEqual(code, 0, self.err.getvalue())
        self.assertEqual(self.entries()[SLUG].signatures, (self.first, self.second))

    def test_a_signature_another_entry_holds_is_still_refused(self) -> None:
        self.write_store((self.first,))
        self.assertEqual(self.lead(), 0, self.err.getvalue())
        before = self.store.read_bytes()
        code = self.attach(self.first)
        self.assert_refused(code, "is already in 'sample-overflow'", before)

    def test_a_second_lead_with_no_signature_is_no_duplicate(self) -> None:
        self.assertEqual(self.lead(slug="other-hang"), 0, self.err.getvalue())
        self.assertIn(
            f"2 leads awaiting a decision: {SLUG}, other-hang", self.session_line()
        )


if __name__ == "__main__":
    unittest.main()

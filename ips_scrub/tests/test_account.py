"""Grouped suite: the account names the leftover check searches for (``ips_account``)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

import _ips_fixture  # noqa: F401 - puts the tool's src/ on sys.path
import ips_account

_HOME = Path("/") / "Users" / "fakehome"


class AccountNamesTest(unittest.TestCase):
    """The union of the account database, the home folder and the environment."""

    def test_every_source_is_unioned_once_in_order(self) -> None:
        names = ips_account.account_names(
            ("fakeperson", "Fake Q. Personson,,,"),
            {"LOGNAME": "fakeperson", "USER": "envname", "HOME": "ignored"},
            _HOME,
        )
        self.assertEqual(
            names, ("fakeperson", "fakehome", "envname", "Fake", "Personson")
        )

    def test_two_and_three_letter_words_of_the_full_name_are_kept(self) -> None:
        # The check matches them as whole words; an initial alone matches too much.
        names = ips_account.account_names(("fp", "Al Bo Cyd J."), {}, _HOME)
        self.assertEqual(names, ("fp", "fakehome", "Al", "Bo", "Cyd"))

    def test_no_account_entry_leaves_the_other_sources(self) -> None:
        names = ips_account.account_names(None, {"USERNAME": "winname"}, _HOME)
        self.assertEqual(names, ("fakehome", "winname"))

    def test_empty_values_are_dropped(self) -> None:
        names = ips_account.account_names(("", ""), {"USER": ""}, Path("/"))
        self.assertEqual(names, ())


class PasswdEntryTest(unittest.TestCase):
    """The account database is read for the process's own user id."""

    @unittest.skipIf(sys.platform == "win32", "POSIX account database")
    def test_reads_this_process_account(self) -> None:
        entry = ips_account.passwd_entry()
        assert entry is not None
        self.assertTrue(entry[0])

    @unittest.skipIf(sys.platform == "win32", "POSIX account database")
    def test_an_id_with_no_entry_gives_none(self) -> None:
        with mock.patch("pwd.getpwuid", side_effect=KeyError(0)):
            self.assertIsNone(ips_account.passwd_entry())

    def test_windows_has_no_passwd_entry(self) -> None:
        with mock.patch.object(sys, "platform", "win32"):
            self.assertIsNone(ips_account.passwd_entry())

    def test_current_names_include_the_account_database_name(self) -> None:
        with mock.patch.object(
            ips_account, "passwd_entry", return_value=("fakeperson", "")
        ):
            self.assertIn("fakeperson", ips_account.current_account_names())

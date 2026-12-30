"""Tests for dp_switch and `--mode set-device`: one device's `enabled` line, edited in place.

The editor is pure text in, text out, checked by re-parsing; the writer is atomic at mode
0600. Every config is invented and written under a temporary folder, never the real one.
"""

from __future__ import annotations

import dataclasses
import os
import re
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _dp_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import dp_config
import dp_edit
import dp_lock
import dp_switch
from _dp_cli_case import CliCase
from hypothesis import given
from hypothesis import strategies as st

import run_lock  # findable only once dp_lock is imported

BEFORE = """# my devices
stale_days = 7

[[devices]]
id = "AAAA"          # the TV
route = "devicectl"
destination = "~/in/tv"

[[devices]]
id = "BBBB"
enabled = true
route = "idevicecrashreport"
destination = "~/in/phone"
"""


def _parse(text: str) -> dp_config.Config:
    """Parse `text` against an invented home and config folder."""
    return dp_config.parse_config(
        text, home=Path("/nonexistent-home"), base=Path("/nonexistent-conf")
    )


class SetEnabledTest(unittest.TestCase):
    """set_enabled: the one line changed or inserted, everything else kept."""

    def test_inserts_after_the_id_line_keeping_comments(self) -> None:
        after = dp_switch.set_enabled(BEFORE, "AAAA", False)
        self.assertIn('id = "AAAA"          # the TV\nenabled = false\n', after)
        self.assertIn("# my devices", after)
        self.assertEqual(after.replace("enabled = false\n", "", 1), BEFORE)

    def test_rewrites_an_existing_line_in_that_table_only(self) -> None:
        after = dp_switch.set_enabled(BEFORE, "BBBB", False)
        self.assertEqual(1, after.count("enabled = false"))
        self.assertNotIn("enabled = true", after)
        self.assertEqual(after.replace("enabled = false", "enabled = true"), BEFORE)

    def test_a_name_is_kept_untouched(self) -> None:
        named = BEFORE.replace(
            'route = "devicectl"', 'name = "Living room"\nroute = "devicectl"'
        )
        after = dp_switch.set_enabled(named, "AAAA", False)
        self.assertEqual(_parse(after).devices[0].name, "Living room")
        self.assertEqual(after.replace("enabled = false\n", "", 1), named)

    def test_switching_on_reads_back_on(self) -> None:
        off = dp_switch.set_enabled(BEFORE, "AAAA", False)
        on = dp_switch.set_enabled(off, "AAAA", True)
        self.assertTrue(_parse(on).devices[0].enabled)

    def test_an_id_line_with_no_newline_at_the_end_still_takes_the_line(self) -> None:
        text = '[[devices]]\ndestination = "~/in"\nid = "CCCC"'
        after = dp_switch.set_enabled(text, "CCCC", False)
        self.assertEqual(
            after, '[[devices]]\ndestination = "~/in"\nid = "CCCC"\nenabled = false\n'
        )

    def test_only_the_value_token_of_an_existing_line_changes(self) -> None:
        text = (
            '[[devices]]\r\n  id = "AAAA"\r\n\tenabled  =  true   # on purpose\r\n'
            'destination = "~/in"\r\n'
        )
        after = dp_switch.set_enabled(text, "AAAA", False)
        self.assertEqual(after, text.replace("=  true   #", "=  false   #"))

    def test_an_inserted_line_copies_the_id_line_s_indent_and_ending(self) -> None:
        text = '[[devices]]\r\n  id = "AAAA"  # the TV\r\ndestination = "~/in"\r\n'
        after = dp_switch.set_enabled(text, "AAAA", False)
        self.assertEqual(
            after,
            '[[devices]]\r\n  id = "AAAA"  # the TV\r\n  enabled = false\r\n'
            'destination = "~/in"\r\n',
        )

    def test_an_id_line_ending_a_crlf_file_takes_the_file_s_ending(self) -> None:
        text = '[[devices]]\r\ndestination = "~/in"\r\nid = "CCCC"'
        after = dp_switch.set_enabled(text, "CCCC", False)
        self.assertEqual(
            after,
            '[[devices]]\r\ndestination = "~/in"\r\nid = "CCCC"\r\nenabled = false\r\n',
        )

    def test_a_unicode_separator_in_a_comment_is_no_line_break(self) -> None:
        # str.splitlines breaks at U+2028; TOML does not, so the edit must not either.
        text = '[[devices]]\nid = "AAAA"  # tv room\ndestination = "~/in"\n'
        after = dp_switch.set_enabled(text, "AAAA", False)
        self.assertEqual(
            after,
            '[[devices]]\nid = "AAAA"  # tv room\nenabled = false\n'
            'destination = "~/in"\n',
        )

    def test_unknown_id_raises(self) -> None:
        with self.assertRaisesRegex(dp_switch.SwitchError, "no device has id CCCC"):
            dp_switch.set_enabled(BEFORE, "CCCC", False)

    def test_a_value_that_will_not_parse_back_raises(self) -> None:
        broken = BEFORE.replace(
            'id = "BBBB"', 'id = "BBBB"\nenabled = true\nenabled = true'
        )
        with self.assertRaisesRegex(dp_switch.SwitchError, "does not parse"):
            dp_switch.set_enabled(broken, "BBBB", False)

    def test_an_edit_that_parses_but_reads_back_wrong_raises(self) -> None:
        # The config's own checks leave no text that edits wrongly yet parses (every
        # string refuses a line break, every id is unique), so the parse is stood in for.
        unchanged = _parse(BEFORE)
        with (
            mock.patch.object(dp_config, "parse_config", return_value=unchanged),
            self.assertRaisesRegex(dp_switch.SwitchError, "does not read back"),
        ):
            dp_switch.set_enabled(BEFORE, "AAAA", False)


@st.composite
def _configs(draw: st.DrawFn) -> tuple[str, list[dict[str, object]]]:
    """A generated config: 1 to 5 devices, comments and `enabled` lines here and there."""
    ids = draw(
        st.lists(
            st.text(alphabet="ABCDEF0123456789", min_size=4, max_size=8),
            min_size=1,
            max_size=5,
            unique=True,
        )
    )
    eol = draw(st.sampled_from(["\n", "\r\n"]))
    indents = st.sampled_from(["", "  ", "\t"])
    # U+2028 and U+0085 are legal in a TOML comment, and are no line break to TOML.
    comments = st.sampled_from(["", "  # a device", " #x", " # a b", " #\x85"])
    lines = ["# devices"] if draw(st.booleans()) else []
    devices: list[dict[str, object]] = []
    for index, device_id in enumerate(ids):
        lines.append("[[devices]]")
        lines.append(f'{draw(indents)}id = "{device_id}"{draw(comments)}')
        # A hand-added `name`, before or after `enabled`, which set-device never touches;
        # its text may look like the lines the edit looks for.
        name = draw(
            st.sampled_from([None, "TV", "enabled = true", 'id = \\"x\\"', "a # b"])
        )
        name_line = f'{draw(indents)}name = "{name}"{draw(comments)}'
        name_first = draw(st.booleans())
        if name is not None and name_first:
            lines.append(name_line)
        enabled = draw(st.sampled_from([None, True, False]))
        if enabled is not None:
            spacing = draw(st.sampled_from([" = ", "=", "  =  "]))
            word = "true" if enabled else "false"
            lines.append(f"{draw(indents)}enabled{spacing}{word}{draw(comments)}")
        if name is not None and not name_first:
            lines.append(name_line)
        lines.append(f'destination = "~/in/{index}"')
        if draw(st.booleans()):
            lines.append("# trailing note")
        devices.append({"id": device_id, "enabled": enabled is not False})
    text = eol.join(lines) + ("" if draw(st.booleans()) else eol)
    return text, devices


def _toml_lines(text: str) -> list[str]:
    """`text`'s lines with their endings, broken only at CR LF, LF or CR, as TOML breaks."""
    return re.findall(r"[^\r\n]*(?:\r\n|\n|\r)|[^\r\n]+\Z", text)


def _same_but_a_gained_break(kept: list[str], old: list[str]) -> bool:
    """`kept` is `old`, except that `old`'s last line may have gained a line break."""
    if kept == old:
        return True
    unbroken = not old[-1].endswith(("\n", "\r"))
    return unbroken and kept[:-1] == old[:-1] and kept[-1].rstrip("\r\n") == old[-1]


def _one_changed_line(before: str, after: str) -> tuple[str | None, str]:
    """(the old line or None when inserted, the new line): the edit's only line.

    Every other line must be byte-identical; an `id` line that ended the file without a
    line break may gain one, and only that.
    """
    old, new = _toml_lines(before), _toml_lines(after)
    if len(new) == len(old):
        pairs = [(o, n) for o, n in zip(old, new) if o != n]
        assert len(pairs) == 1, pairs
        return pairs[0]
    assert len(new) == len(old) + 1, (old, new)
    for index, line in enumerate(new):
        if _same_but_a_gained_break(new[:index] + new[index + 1 :], old):
            return None, line
    raise AssertionError(f"more than one line changed: {old!r} -> {new!r}")


class SetEnabledPropertyTest(unittest.TestCase):
    """set_enabled over generated configs: only the chosen `enabled` changes."""

    def assert_only_the_switch_changed(
        self, text: str, edited: str, value: bool
    ) -> None:
        """Every line but the one `enabled` line edited or inserted is byte-identical.

        A line already holding the value may come back unchanged, which is no edit at all.
        """
        if edited == text:
            return
        word, other = ("true", "false") if value else ("false", "true")
        old_line, new_line = _one_changed_line(text, edited)
        if old_line is None:
            self.assertRegex(new_line, rf"^\s*enabled = {word}(\r\n|\n)$")
        else:
            # Only the value token changed: the indent, spacing, comment and ending stay.
            self.assertEqual(new_line, old_line.replace(other, word, 1))

    @given(_configs(), st.data(), st.booleans())
    def test_fuzz_set_enabled(
        self,
        made: tuple[str, list[dict[str, object]]],
        data: st.DataObject,
        value: bool,
    ) -> None:
        text, devices = made
        chosen = data.draw(st.sampled_from([str(device["id"]) for device in devices]))
        edited = dp_switch.set_enabled(text, chosen, value)
        self.assert_only_the_switch_changed(text, edited, value)
        after = _parse(edited)
        before = _parse(text)
        self.assertEqual(len(after.devices), len(before.devices))
        for old, new in zip(before.devices, after.devices):
            wanted = value if old.id == chosen else old.enabled
            # Only `enabled` may change: the name, and everything else, reads back as before.
            self.assertEqual(new, dataclasses.replace(old, enabled=wanted))
        self.assertEqual(after.stale_days, before.stale_days)


class WriteConfigTest(unittest.TestCase):
    """write_config: atomic, at mode 0600, and nothing left behind."""

    def setUp(self) -> None:
        """An existing config file in a temporary folder."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.path = self.folder / "devicepull.toml"
        self.path.write_text(BEFORE, encoding="utf-8", newline="\n")
        self.path.chmod(0o644)

    def test_the_new_text_lands_at_0600_with_no_temporary_file(self) -> None:
        dp_switch.write_config(self.path, "new\n")
        self.assertEqual(self.path.read_text(encoding="utf-8"), "new\n")
        self.assertEqual(stat.S_IMODE(self.path.stat().st_mode), 0o600)
        self.assertEqual(
            sorted(p.name for p in self.folder.iterdir()), [self.path.name]
        )

    def test_the_text_is_on_disk_before_it_is_renamed_into_place(self) -> None:
        order = mock.Mock()
        with (
            mock.patch.object(os, "fsync", order.fsync),
            mock.patch.object(os, "replace", order.replace),
        ):
            dp_switch.write_config(self.path, "new\n")
        self.assertEqual([call[0] for call in order.mock_calls], ["fsync", "replace"])

    def test_a_link_in_the_configs_place_is_refused(self) -> None:
        link = self.folder / "link.toml"
        link.symlink_to(self.path)
        with self.assertRaisesRegex(OSError, "is a link"):
            dp_switch.write_config(link, "new\n")
        self.assertTrue(link.is_symlink())
        self.assertEqual(self.path.read_text(encoding="utf-8"), BEFORE)

    def test_a_write_failing_before_the_replace_leaves_the_old_file_whole(self) -> None:
        with (
            mock.patch.object(os, "replace", side_effect=OSError("disk full")),
            self.assertRaises(OSError),
        ):
            dp_switch.write_config(self.path, "new\n")
        self.assertEqual(self.path.read_text(encoding="utf-8"), BEFORE)
        self.assertEqual(
            sorted(p.name for p in self.folder.iterdir()), [self.path.name]
        )


class SetDeviceCliTest(CliCase):
    """`--mode set-device`: one stdout line either way; exit 0 written, 2 refused."""

    def config_text(self) -> str:
        """The config file's text now."""
        return self.config.read_text(encoding="utf-8")

    def test_switches_one_device_and_confirms_it(self) -> None:
        self.write_config()
        self.config.chmod(0o600)
        code = self.main(
            "--mode", "set-device", "--id", "device-one", "--enabled", "false"
        )
        self.assertEqual(code, 0, self.err.getvalue())
        self.assertEqual(self.out.getvalue(), "device-one: off\n")
        self.assertIn('id = "device-one"\nenabled = false\n', self.config_text())
        self.assertEqual(stat.S_IMODE(self.config.stat().st_mode), 0o600)
        code = self.main(
            "--mode", "set-device", "--id", "device-one", "--enabled", "true"
        )
        self.assertEqual(code, 0)
        self.assertTrue(self.out.getvalue().endswith("device-one: on\n"))

    def test_a_destination_that_is_not_a_folder_does_not_block_the_switch(self) -> None:
        self.write_config(make_dest=False)
        code = self.main(
            "--mode", "set-device", "--id", "device-one", "--enabled", "false"
        )
        self.assertEqual(code, 0, self.err.getvalue())

    def test_an_unknown_id_writes_nothing(self) -> None:
        self.write_config()
        before = self.config_text()
        code = self.main(
            "--mode", "set-device", "--id", "device-nine", "--enabled", "false"
        )
        self.assertEqual(code, 2)
        self.assertEqual(
            self.out.getvalue(), "set-device: no device has id device-nine\n"
        )
        self.assertIn("no device has id device-nine", self.err.getvalue())
        self.assertEqual(self.config_text(), before)

    def test_a_missing_config_is_refused(self) -> None:
        self.config.parent.mkdir()
        code = self.main(
            "--mode", "set-device", "--id", "device-one", "--enabled", "true"
        )
        self.assertEqual(code, 2)
        self.assertEqual(
            self.out.getvalue(),
            f"set-device: cannot read {self.config}: [Errno 2] No such file or "
            f"directory: '{self.config}'\n",
        )
        self.assertFalse(self.config.exists())

    def test_an_invalid_config_is_refused_and_kept(self) -> None:
        self.write_config(extra="surprise = 1\n")
        before = self.config_text()
        code = self.main(
            "--mode", "set-device", "--id", "device-one", "--enabled", "true"
        )
        self.assertEqual(code, 2)
        self.assertIn("does not parse", self.out.getvalue())
        self.assertEqual(self.config_text(), before)

    def test_a_read_back_that_disagrees_is_refused(self) -> None:
        self.write_config()
        with mock.patch.object(
            dp_config, "load_config", side_effect=dp_config.ConfigError("vanished")
        ):
            code = self.main(
                "--mode", "set-device", "--id", "device-one", "--enabled", "false"
            )
        self.assertEqual(code, 2)
        self.assertEqual(
            self.out.getvalue(), "set-device: the config did not read back: vanished\n"
        )

    def test_a_write_that_fails_is_refused(self) -> None:
        self.write_config()
        with mock.patch.object(os, "replace", side_effect=OSError("disk full")):
            code = self.main(
                "--mode", "set-device", "--id", "device-one", "--enabled", "false"
            )
        self.assertEqual(code, 2)
        self.assertEqual(self.out.getvalue(), "set-device: cannot write: disk full\n")

    def test_a_config_another_edit_holds_is_refused(self) -> None:
        self.write_config()
        before = self.config_text()
        held = run_lock.acquire(self.state / dp_edit.CONFIG_LOCK_NAME, private=True)
        assert held is not None
        with held, mock.patch.object(dp_lock, "LOCK_WAITS", ()):
            code = self.main(
                "--mode", "set-device", "--id", "device-one", "--enabled", "false"
            )
        self.assertEqual(code, 2)
        self.assertEqual(
            self.out.getvalue(),
            "set-device: another devicepull is changing the config; try again\n",
        )
        self.assertEqual(self.config_text(), before)

    def test_set_device_needs_both_its_options(self) -> None:
        for argv in (("--id", "device-one"), ("--enabled", "true")):
            with self.subTest(argv=argv):
                self.out.seek(0)
                self.out.truncate()
                self.assertEqual(self.main("--mode", "set-device", *argv), 2)
                self.assertIn("needs --id and --enabled", self.out.getvalue())

    def test_id_and_enabled_are_refused_outside_set_device(self) -> None:
        self.write_config()
        code = self.main("--mode", "run", "--id", "device-one")
        self.assertEqual(code, 2)
        self.assertIn(
            "--id is for --mode set-device, snooze, unsnooze, add-device",
            self.err.getvalue(),
        )
        self.assertFalse(self.state.exists())

    def test_enabled_is_refused_outside_set_device(self) -> None:
        self.write_config()
        code = self.main("--mode", "snooze", "--id", "device-one", "--enabled", "true")
        self.assertEqual(code, 2)
        self.assertIn("--enabled is for --mode set-device only", self.err.getvalue())
        self.assertFalse(self.state.exists())

    def test_an_enabled_word_other_than_true_or_false_is_refused(self) -> None:
        self.write_config()
        before = self.config_text()
        code = self.main(
            "--mode", "set-device", "--id", "device-one", "--enabled", "no"
        )
        self.assertEqual(code, 2)
        self.assertEqual(
            self.out.getvalue(), "set-device: --enabled takes true or false\n"
        )
        self.assertEqual(self.config_text(), before)

    def test_a_symlinked_config_keeps_its_link_and_edits_its_target(self) -> None:
        self.write_config()
        target = self.config.with_name("real.toml")
        self.config.rename(target)
        self.config.symlink_to(target.name)
        code = self.main(
            "--mode", "set-device", "--id", "device-one", "--enabled", "false"
        )
        self.assertEqual(code, 0, self.err.getvalue())
        self.assertTrue(self.config.is_symlink())
        self.assertIn("enabled = false", target.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()

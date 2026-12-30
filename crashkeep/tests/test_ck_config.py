"""Tests for ck_config: locations, parsing, rendering."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from hypothesis import given
from hypothesis import strategies as st

import _ck_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import ck_config
from _ck_fixtures import toml_path
from ck_config import ConfigError

#: Paths that exist nowhere. The parser joins them and resolves the results, which reads
#: the disk only to find that nothing is there, so no real folder is ever involved.
HOME = Path("/nonexistent-home")
BASE = Path("/nonexistent-config-dir")


def _temp_folder(case: unittest.TestCase) -> Path:
    """A temporary folder removed when `case` finishes."""
    tmp = tempfile.TemporaryDirectory()
    case.addCleanup(tmp.cleanup)
    return Path(tmp.name)


class LocationsTest(unittest.TestCase):
    """Where the config file and the state folder live by default."""

    def test_config_path_uses_xdg_when_set(self) -> None:
        xdg = Path("/x").resolve()
        got = ck_config.default_config_path({"XDG_CONFIG_HOME": str(xdg)}, HOME)
        self.assertEqual(got, xdg / "crashkeep" / "config.toml")

    def test_config_path_falls_back_to_dot_config(self) -> None:
        got = ck_config.default_config_path({}, HOME)
        self.assertEqual(got, HOME / ".config" / "crashkeep" / "config.toml")

    def test_state_dir_uses_xdg_when_set_else_local_state(self) -> None:
        xdg = Path("/s").resolve()
        self.assertEqual(
            ck_config.default_state_dir({"XDG_STATE_HOME": str(xdg)}, HOME),
            xdg / "crashkeep",
        )
        self.assertEqual(
            ck_config.default_state_dir({}, HOME),
            HOME / ".local" / "state" / "crashkeep",
        )

    def test_relative_xdg_is_ignored(self) -> None:
        self.assertEqual(
            ck_config.default_config_path({"XDG_CONFIG_HOME": "relative/cfg"}, HOME),
            HOME / ".config" / "crashkeep" / "config.toml",
        )
        self.assertEqual(
            ck_config.default_state_dir({"XDG_STATE_HOME": "relative/state"}, HOME),
            HOME / ".local" / "state" / "crashkeep",
        )


class ParseTest(unittest.TestCase):
    """parse_config: defaults, path resolution, and every refusal."""

    def parse(self, text: str) -> ck_config.Config:
        """Parse `text` against the invented home and config folder."""
        return ck_config.parse_config(text, home=HOME, base=BASE)

    def test_archive_alone_takes_the_default_sources_and_warning(self) -> None:
        config = self.parse('archive = "/a"\n')
        self.assertEqual(config.archive, Path("/a"))
        self.assertEqual(
            config.sources[0], HOME / "Library" / "Logs" / "DiagnosticReports"
        )
        self.assertEqual(len(config.sources), len(ck_config.DEFAULT_SOURCES))
        self.assertEqual(config.warn_size_mb, ck_config.DEFAULT_WARN_SIZE_MB)

    def test_relative_paths_resolve_against_the_config_folder_and_tilde_against_home(
        self,
    ) -> None:
        config = self.parse(
            'archive = "out"\nsources = ["~/r", "/abs", "~"]\nwarn_size_mb = 7\n'
        )
        self.assertEqual(config.archive, BASE / "out")
        self.assertEqual(config.sources, (HOME / "r", Path("/abs"), HOME))
        self.assertEqual(config.warn_size_mb, 7)

    def test_each_invalid_config_raises_config_error(self) -> None:
        for text in (
            "archive = ",  # not TOML
            "",  # no archive
            'archive = ""',
            "archive = 3",
            'archive = "/a"\nsources = []',
            'archive = "/a"\nsources = [1]',
            'archive = "/a"\nwarn_size_mb = 0',
            'archive = "/a"\nwarn_size_mb = true',
            'archive = "/a"\nextra = 1',
            'archive = "/r/archive"\nsources = ["/r"]',  # archive inside a source
            'archive = "/r"\nsources = ["/r"]',  # archive is a source
            'archive = "/a\\u0000"',  # a NUL, which resolve() refuses with ValueError
            'archive = "/a\\n"',  # control char in archive
            'archive = "/a"\nsources = ["/s\\u0000"]',
            'archive = "/a"\nsources = ["/s\\n"]',
            'archive = "/a"\nextra_sources = "str"',
            'archive = "/a"\nextra_sources = [1]',
            'archive = "/a"\nextra_sources = [""]',
            'archive = "/a"\nextra_sources = ["/e\\u0000"]',
            'archive = "/a"\nextra_sources = ["/e\\u007f"]',
            'archive = "/e/archive"\nextra_sources = ["/e"]',  # archive inside extra source
            'archive = "/e"\nextra_sources = ["/e"]',  # archive is an extra source
            'archive = "/a"\ninbox = "/e"\nextra_sources = ["/e"]',  # inbox is an extra source
            "a=" + "[" * 1000,  # nests past tomllib's recursion limit: RecursionError
        ):
            with self.subTest(text=text), self.assertRaises(ConfigError):
                self.parse(text)

    def test_extra_sources_appends_to_default_sources(self) -> None:
        defaults = self.parse('archive = "/a"\n').sources
        config = self.parse(
            'archive = "/a"\nextra_sources = ["~/extra", "rel", "/abs"]\n'
        )
        self.assertEqual(
            config.sources,
            (*defaults, HOME / "extra", BASE / "rel", Path("/abs")),
        )

    def test_extra_sources_combines_with_explicit_sources(self) -> None:
        config = self.parse(
            'archive = "/a"\nsources = ["/s1"]\nextra_sources = ["/s2", "~/s3"]\n'
        )
        self.assertEqual(
            config.sources,
            (Path("/s1"), Path("/s2"), HOME / "s3"),
        )

    def test_extra_sources_deduplicates_resolved_paths_preserving_order(self) -> None:
        config = self.parse(
            'archive = "/a"\n'
            'sources = ["~/r", "/abs"]\n'
            f"extra_sources = [{toml_path(HOME / 'r')}, "
            '"/new", "/abs", "/new"]\n'
        )
        self.assertEqual(config.sources, (HOME / "r", Path("/abs"), Path("/new")))

    def test_extra_sources_allows_empty_list(self) -> None:
        config = self.parse('archive = "/a"\nextra_sources = []\n')
        self.assertEqual(len(config.sources), len(ck_config.DEFAULT_SOURCES))

    def test_discover_crashpad_defaults_on(self) -> None:
        self.assertTrue(self.parse('archive = "a"').discover_crashpad)

    def test_discover_crashpad_can_be_turned_off(self) -> None:
        config = self.parse('archive = "a"\ndiscover_crashpad = false')
        self.assertFalse(config.discover_crashpad)

    def test_discover_crashpad_must_be_a_boolean(self) -> None:
        with self.assertRaisesRegex(
            ConfigError, "`discover_crashpad` must be true or false"
        ):
            self.parse('archive = "a"\ndiscover_crashpad = 1')

    def test_daily_at_parses_to_a_calendar_interval(self) -> None:
        config = self.parse('archive = "a"\ndaily_at = "06:30"')
        self.assertEqual(config.daily_at, {"Hour": 6, "Minute": 30})

    def test_daily_at_defaults_to_noon(self) -> None:
        self.assertEqual(
            self.parse('archive = "a"').daily_at, {"Hour": 12, "Minute": 0}
        )
        self.assertEqual(ck_config.DEFAULT_DAILY_AT, {"Hour": 12, "Minute": 0})

    def test_each_malformed_daily_at_raises_config_error(self) -> None:
        for value in ('"6:30"', "630", '"24:00"', '"06:60"', "true"):
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(ConfigError, "daily_at"),
            ):
                self.parse(f'archive = "a"\ndaily_at = {value}')

    def test_the_default_daily_at_is_a_fresh_copy_each_time(self) -> None:
        first = self.parse('archive = "a"')
        first.daily_at["Hour"] = 3
        self.assertEqual(self.parse('archive = "a"').daily_at["Hour"], 12)
        self.assertEqual(ck_config.DEFAULT_DAILY_AT["Hour"], 12)

    # Property: whatever the text, parsing either returns a Config or raises ConfigError.
    @given(st.text(max_size=300))
    def test_fuzz_parse_config(self, text: str) -> None:
        try:
            self.parse(text)
        except ConfigError:
            pass


#: Strings TOML text is built from: any text, NUL and other control characters included.
_STRINGS = st.text(max_size=40)


def _toml_string(text: str) -> str:
    """`text` as a TOML basic string; json escapes every control character as `\\uXXXX`."""
    return json.dumps(text, ensure_ascii=False)


@st.composite
def _toml_configs(draw: st.DrawFn) -> str:
    """Config text that is (nearly always) valid TOML, so the checks after tomllib run."""
    lines = [f"archive = {_toml_string(draw(_STRINGS))}"]
    sources = draw(st.none() | st.lists(_STRINGS, max_size=3))
    if sources is not None:
        lines.append(f"sources = [{', '.join(_toml_string(s) for s in sources)}]")
    extra_sources = draw(st.none() | st.lists(_STRINGS, max_size=3))
    if extra_sources is not None:
        lines.append(
            f"extra_sources = [{', '.join(_toml_string(s) for s in extra_sources)}]"
        )
    warn = draw(st.none() | st.integers(min_value=-2, max_value=2**70))
    if warn is not None:
        lines.append(f"warn_size_mb = {warn}")
    return "\n".join(lines) + "\n"


class ParseShapedTest(unittest.TestCase):
    """parse_config against TOML-shaped text, which reaches the validation and resolve."""

    # Property: a TOML-shaped config either parses or raises ConfigError, nothing else.
    @given(_toml_configs())
    def test_toml_shaped_text_parses_or_raises_config_error(self, text: str) -> None:
        try:
            ck_config.parse_config(text, home=HOME, base=BASE)
        except ConfigError:
            pass


class RenderAndLoadTest(unittest.TestCase):
    """render_config writes what load_config reads back; load_config's refusals."""

    def test_render_then_load_round_trips_the_archive(self) -> None:
        folder = _temp_folder(self)
        path = folder / "config.toml"
        archive = folder / "my archive é \U0001f680"
        path.write_text(
            ck_config.render_config(archive), encoding="utf-8", newline="\n"
        )
        self.assertEqual(ck_config.load_config(path, home=HOME).archive, archive)

    def test_render_refuses_a_control_character(self) -> None:
        for text in ("/a\nb", "/a\x7fb", "/a\udcffb"):  # the last: a non-UTF-8 name
            with self.subTest(text=text), self.assertRaises(ConfigError):
                ck_config.render_config(Path(text))

    def test_load_names_the_install_step_when_the_file_is_missing(self) -> None:
        with self.assertRaisesRegex(ConfigError, "--mode install"):
            ck_config.load_config(_temp_folder(self) / "none.toml", home=HOME)

    def test_load_reports_an_unreadable_file(self) -> None:
        folder = _temp_folder(self)
        with self.assertRaisesRegex(ConfigError, "cannot read"):
            ck_config.load_config(folder, home=HOME)  # a directory, not a file

    def test_load_reports_a_file_that_is_not_utf8(self) -> None:
        path = _temp_folder(self) / "config.toml"
        path.write_bytes(b'archive = "\xff"\n')
        with self.assertRaisesRegex(ConfigError, "cannot read"):
            ck_config.load_config(path, home=HOME)

    def test_load_refuses_an_oversized_file(self) -> None:
        path = _temp_folder(self) / "big.toml"
        path.write_bytes(b"#" * (ck_config.MAX_CONFIG_BYTES + 1))
        with self.assertRaisesRegex(ConfigError, "cannot read"):
            ck_config.load_config(path, home=HOME)

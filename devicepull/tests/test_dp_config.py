"""Tests for dp_config: where the config lives, how it is parsed, and its destinations.

Every device identifier here is an invented `<placeholder>`-style token, never a real one.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _dp_fuzz_profile  # noqa: F401 - loads the deterministic profile before any @given
import dp_config
from hypothesis import given
from hypothesis import strategies as st

HOME = Path("/nonexistent-home")
BASE = Path("/nonexistent-conf")
ONE_DEVICE = '[[devices]]\nid = "device-one"\ndestination = "~/pulled"\n'


def _parse(text: str) -> dp_config.Config:
    """Parse `text` against the invented home and config folder."""
    return dp_config.parse_config(text, home=HOME, base=BASE)


class DefaultPathsTest(unittest.TestCase):
    """default_config_path and default_state_dir, with and without XDG variables."""

    def test_the_config_is_under_the_suite_folder_of_dot_config(self) -> None:
        self.assertEqual(
            dp_config.default_config_path({}, HOME),
            HOME / ".config" / "crashwarden" / "devicepull.toml",
        )

    def test_the_config_follows_xdg_config_home(self) -> None:
        xdg = Path("/xdg").resolve()
        env = {"XDG_CONFIG_HOME": str(xdg)}
        self.assertEqual(
            dp_config.default_config_path(env, HOME),
            xdg / "crashwarden" / "devicepull.toml",
        )

    def test_the_state_is_under_local_state(self) -> None:
        self.assertEqual(
            dp_config.default_state_dir({}, HOME),
            HOME / ".local" / "state" / "devicepull",
        )

    def test_the_state_follows_xdg_state_home(self) -> None:
        xdg = Path("/xdgs").resolve()
        env = {"XDG_STATE_HOME": str(xdg)}
        self.assertEqual(dp_config.default_state_dir(env, HOME), xdg / "devicepull")

    def test_relative_xdg_is_ignored(self) -> None:
        self.assertEqual(
            dp_config.default_config_path({"XDG_CONFIG_HOME": "relative/cfg"}, HOME),
            HOME / ".config" / "crashwarden" / "devicepull.toml",
        )
        self.assertEqual(
            dp_config.default_state_dir({"XDG_STATE_HOME": "relative/state"}, HOME),
            HOME / ".local" / "state" / "devicepull",
        )


class ParseConfigTest(unittest.TestCase):
    """parse_config: the keys, their defaults, and every refusal."""

    def test_one_device_with_the_defaults(self) -> None:
        config = _parse(ONE_DEVICE)
        self.assertEqual(config.stale_days, 7)
        self.assertEqual(config.timeout_seconds, 90)
        self.assertEqual(
            config.devices, (dp_config.Device("device-one", HOME / "pulled"),)
        )

    def test_the_two_settings_and_two_devices(self) -> None:
        text = (
            "stale_days = 3\ntimeout_seconds = 20\n"
            '[[devices]]\nid = "a"\ndestination = "/abs/a"\n'
            '[[devices]]\nid = "b"\ndestination = "rel/b"\n'
        )
        config = _parse(text)
        self.assertEqual((config.stale_days, config.timeout_seconds), (3, 20))
        self.assertEqual(
            config.devices,
            (
                dp_config.Device("a", Path("/abs/a")),
                dp_config.Device("b", BASE / "rel" / "b"),
            ),
        )

    def test_no_device_yet_is_a_config(self) -> None:
        for text in ("stale_days = 7\n", "devices = []\n", ""):
            with self.subTest(text):
                self.assertEqual(_parse(text).devices, ())

    def test_a_bare_tilde_is_the_home_folder(self) -> None:
        config = _parse('[[devices]]\nid = "a"\ndestination = "~"\n')
        self.assertEqual(config.devices[0].destination, HOME)

    def test_each_refusal_names_its_cause(self) -> None:
        cases = {
            "not toml": ("= nope", "not valid TOML"),
            "deep": ("a = " + "[" * 5000 + "]" * 5000, "not valid TOML"),
            "unknown key": ("color = 1\n" + ONE_DEVICE, "unknown key"),
            "devices not a list": ("devices = 3\n", "`devices`"),
            "devices not tables": ("devices = [1]\n", "`devices`"),
            "bad stale": ("stale_days = 0\n" + ONE_DEVICE, "`stale_days`"),
            "bool stale": ("stale_days = true\n" + ONE_DEVICE, "`stale_days`"),
            "huge stale": ("stale_days = 99999\n" + ONE_DEVICE, "`stale_days`"),
            "bad timeout": ("timeout_seconds = -1\n" + ONE_DEVICE, "`timeout_seconds`"),
            "str timeout": (
                'timeout_seconds = "9"\n' + ONE_DEVICE,
                "`timeout_seconds`",
            ),
            "huge timeout": (
                "timeout_seconds = 99999\n" + ONE_DEVICE,
                "`timeout_seconds`",
            ),
            "device key": (
                '[[devices]]\nid = "a"\ndestination = "x"\nnickname = "n"\n',
                "unknown key",
            ),
            "no id": ('[[devices]]\ndestination = "x"\n', "`id`"),
            "empty id": ('[[devices]]\nid = ""\ndestination = "x"\n', "`id`"),
            "control id": ('[[devices]]\nid = "a\\tb"\ndestination = "x"\n', "`id`"),
            "long id": (
                f'[[devices]]\nid = "{"a" * 300}"\ndestination = "x"\n',
                "`id`",
            ),
            "no destination": ('[[devices]]\nid = "a"\n', "`destination`"),
            "int destination": (
                '[[devices]]\nid = "a"\ndestination = 3\n',
                "`destination`",
            ),
            "control destination": (
                '[[devices]]\nid = "a"\ndestination = "x\\u0000y"\n',
                "`destination`",
            ),
            "duplicate": (ONE_DEVICE + ONE_DEVICE, "more than once"),
        }
        for label, (text, needle) in cases.items():
            with (
                self.subTest(label),
                self.assertRaisesRegex(dp_config.ConfigError, needle),
            ):
                _parse(text)

    def test_the_route_defaults_to_devicectl(self) -> None:
        config = _parse(ONE_DEVICE)
        self.assertEqual(config.devices[0].route, dp_config.ROUTE_DEVICECTL)
        self.assertIsNone(config.idevicecrashreport)

    def test_each_route_can_be_named(self) -> None:
        for route in (dp_config.ROUTE_DEVICECTL, dp_config.ROUTE_IDEVICECRASHREPORT):
            with self.subTest(route):
                config = _parse(ONE_DEVICE + f'route = "{route}"\n')
                self.assertEqual(config.devices[0].route, route)

    def test_an_unknown_route_is_refused(self) -> None:
        for value in ('"finder"', "3", '""'):
            with (
                self.subTest(value),
                self.assertRaisesRegex(dp_config.ConfigError, "`route`"),
            ):
                _parse(ONE_DEVICE + f"route = {value}\n")

    def test_the_idevicecrashreport_path_is_absolute_or_under_home(self) -> None:
        config = _parse('idevicecrashreport = "/opt/x/bin/tool"\n' + ONE_DEVICE)
        self.assertEqual(config.idevicecrashreport, Path("/opt/x/bin/tool"))
        config = _parse('idevicecrashreport = "~/bin/tool"\n' + ONE_DEVICE)
        self.assertEqual(config.idevicecrashreport, HOME / "bin" / "tool")

    def test_a_relative_or_mistyped_idevicecrashreport_path_is_refused(self) -> None:
        for value in ('"bin/tool"', '""', "1", '"/a\\u0000b"'):
            with (
                self.subTest(value),
                self.assertRaisesRegex(dp_config.ConfigError, "`idevicecrashreport`"),
            ):
                _parse(f"idevicecrashreport = {value}\n" + ONE_DEVICE)

    def test_a_device_id_starting_with_a_dash_is_refused(self) -> None:
        # devicectl would read it as an option, not as the identifier.
        with self.assertRaisesRegex(dp_config.ConfigError, "may not start with"):
            _parse('[[devices]]\nid = "-x"\ndestination = "x"\n')

    def test_a_device_is_on_unless_switched_off(self) -> None:
        self.assertTrue(_parse(ONE_DEVICE).devices[0].enabled)
        self.assertTrue(_parse(ONE_DEVICE + "enabled = true\n").devices[0].enabled)
        self.assertFalse(_parse(ONE_DEVICE + "enabled = false\n").devices[0].enabled)

    def test_an_enabled_that_is_not_a_boolean_is_refused(self) -> None:
        for value in ('"no"', "0", '"false"'):
            with (
                self.subTest(value),
                self.assertRaisesRegex(dp_config.ConfigError, "`enabled`"),
            ):
                _parse(ONE_DEVICE + f"enabled = {value}\n")

    def test_a_device_has_no_name_unless_given_one(self) -> None:
        self.assertIsNone(_parse(ONE_DEVICE).devices[0].name)
        for name in ("a", "Living room TV", "x" * 40):
            with self.subTest(name):
                parsed = _parse(ONE_DEVICE + f'name = "{name}"\n').devices[0]
                self.assertEqual(parsed.name, name)

    def test_a_name_that_is_not_1_to_40_plain_characters_names_the_device(self) -> None:
        for value in ('""', f'"{"x" * 41}"', '"a\\tb"', '"a\\u007fb"', "3", "true"):
            with (
                self.subTest(value),
                self.assertRaisesRegex(
                    dp_config.ConfigError, "device 'device-one': `name` must be"
                ),
            ):
                _parse(ONE_DEVICE + f"name = {value}\n")

    def test_daily_at_parses_to_a_calendar_interval(self) -> None:
        config = _parse('daily_at = "06:30"\n' + ONE_DEVICE)
        self.assertEqual(config.daily_at, {"Hour": 6, "Minute": 30})

    def test_daily_at_defaults_to_twelve_forty(self) -> None:
        self.assertEqual(_parse(ONE_DEVICE).daily_at, {"Hour": 12, "Minute": 40})
        self.assertEqual(dp_config.DEFAULT_DAILY_AT, {"Hour": 12, "Minute": 40})

    def test_a_malformed_or_mistyped_daily_at_is_refused(self) -> None:
        for value in ('"6:30"', "630", '"24:00"', '""'):
            with (
                self.subTest(value),
                self.assertRaisesRegex(dp_config.ConfigError, "`daily_at`"),
            ):
                _parse(f"daily_at = {value}\n" + ONE_DEVICE)

    @given(st.text(max_size=300))
    def test_fuzz_parse_config(self, text: str) -> None:
        """Any text parses to a config or raises ConfigError, never anything else."""
        try:
            config = _parse(text)
        except dp_config.ConfigError:
            return
        for device in config.devices:
            self.assertTrue(device.destination.is_absolute())


class LoadConfigTest(unittest.TestCase):
    """load_config and check_destinations against a temporary folder."""

    def setUp(self) -> None:
        """A temporary folder for the config file."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "devicepull.toml"

    def test_a_missing_config_names_the_file(self) -> None:
        with self.assertRaisesRegex(dp_config.ConfigError, "no config at"):
            dp_config.load_config(self.path, home=HOME)

    def test_a_dangling_symlink_config_is_a_config_error(self) -> None:
        with (
            mock.patch.object(
                Path,
                "is_symlink",
                autospec=True,
                side_effect=lambda p: p == self.path,
            ),
            self.assertRaisesRegex(dp_config.ConfigError, "broken symbolic link"),
        ):
            dp_config.load_config(self.path, home=HOME)

    def test_a_symlink_loop_is_a_config_error(self) -> None:
        with (
            mock.patch.object(
                Path, "resolve", side_effect=RuntimeError("Symlink loop")
            ),
            self.assertRaisesRegex(dp_config.ConfigError, "cannot read.*Symlink loop"),
        ):
            dp_config.load_config(self.path, home=HOME)

    def test_an_unreadable_config_is_a_config_error(self) -> None:
        self.path.write_bytes(b"\xff\xfe")
        with self.assertRaisesRegex(dp_config.ConfigError, "cannot read"):
            dp_config.load_config(self.path, home=HOME)

    def test_an_oversized_config_is_refused(self) -> None:
        self.path.write_text(ONE_DEVICE, encoding="utf-8", newline="\n")
        with (
            mock.patch.object(dp_config, "MAX_CONFIG_BYTES", 8),
            self.assertRaisesRegex(dp_config.ConfigError, "cannot read"),
        ):
            dp_config.load_config(self.path, home=HOME)

    def test_a_symlink_config_is_followed_when_loading(self) -> None:
        real = self.root / "real.toml"
        real.write_text(ONE_DEVICE, encoding="utf-8", newline="\n")
        self.path.symlink_to(real)
        config = dp_config.load_config(self.path, home=HOME)
        self.assertEqual(config.devices[0].id, "device-one")

    def test_relative_destinations_resolve_against_the_config_folder(self) -> None:
        self.path.write_text(
            '[[devices]]\nid = "a"\ndestination = "out"\n',
            encoding="utf-8",
            newline="\n",
        )
        config = dp_config.load_config(self.path, home=HOME)
        self.assertEqual(config.devices[0].destination, self.root / "out")

    def test_check_destinations_accepts_folders(self) -> None:
        (self.root / "out").mkdir()
        self.path.write_text(
            '[[devices]]\nid = "a"\ndestination = "out"\n',
            encoding="utf-8",
            newline="\n",
        )
        config = dp_config.load_config(self.path, home=HOME)
        self.assertEqual(dp_config.bad_destinations(config), ())
        dp_config.check_destinations(config)

    def test_check_destinations_refuses_a_missing_folder_or_a_file(self) -> None:
        (self.root / "afile").write_text("x", encoding="utf-8", newline="\n")
        self.path.write_text(
            '[[devices]]\nid = "a"\ndestination = "missing"\n'
            '[[devices]]\nid = "b"\ndestination = "afile"\n',
            encoding="utf-8",
            newline="\n",
        )
        config = dp_config.load_config(self.path, home=HOME)
        self.assertEqual(len(dp_config.bad_destinations(config)), 2)
        with self.assertRaisesRegex(dp_config.ConfigError, "not a folder"):
            dp_config.check_destinations(config)

    def test_a_switched_off_device_s_destination_is_not_checked(self) -> None:
        self.path.write_text(
            '[[devices]]\nid = "a"\nenabled = false\ndestination = "missing"\n',
            encoding="utf-8",
            newline="\n",
        )
        config = dp_config.load_config(self.path, home=HOME)
        self.assertEqual(dp_config.bad_destinations(config), ())
        dp_config.check_destinations(config)

    def test_a_link_to_a_folder_is_a_destination(self) -> None:
        # The configured path is resolved as given; a link the user made is honored.
        (self.root / "real").mkdir()
        (self.root / "link").symlink_to(self.root / "real")
        self.path.write_text(
            '[[devices]]\nid = "a"\ndestination = "link"\n',
            encoding="utf-8",
            newline="\n",
        )
        config = dp_config.load_config(self.path, home=HOME)
        self.assertEqual(dp_config.bad_destinations(config), ())


if __name__ == "__main__":
    unittest.main()

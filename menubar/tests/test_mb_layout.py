"""mb_layout: the layout file read and refused, and the settings written and read.

Every path is derived under an invented home, never the real one, and every refusal is
read from an invented layout file in a temporary folder.
"""

from __future__ import annotations

import json
import sys
import tomllib
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from hypothesis import given
from hypothesis import strategies as st

sys.path.insert(0, str(Path(__file__).resolve().parent))

import _mb_fixtures  # noqa: E402, F401 - puts the tool's modules on sys.path
import _mb_fuzz_profile  # noqa: E402, F401 - loads the deterministic profile before any @given
import atomic_write  # noqa: E402 - on sys.path once _mb_fixtures is imported
import mb_layout  # noqa: E402 - on sys.path once _mb_fixtures is imported

#: Every key the layout file holds, restated so a dropped key fails a test.
_KEYS = frozenset(
    {
        "version",
        "bundle_id",
        "launchd_label",
        "display_name",
        "app_name",
        "executable",
        "data_dir",
        "settings_file",
        "signing_config",
        "launch_agents_dir",
        "alert_label",
        "devicepull_label",
    }
)
#: An invented home; nothing is ever made under it.
_HOME = Path("/invented/home")
#: The settings keys that hold a path, each of which must be absolute.
_PATH_KEYS = (
    "python",
    "crashkeep",
    "crashsieve",
    "devicepull",
    "waiting_file",
    "page_file",
    "menubar",
)
#: The menu-bar tool's own entry script, invented.
_MENUBAR = Path("/opt/sample/menubar.py")
#: An invented designated requirement, as install records it.
_REQUIREMENT = 'identifier "local.sample.app" and cdhash H"00000000"'
#: The settings vectors the app's suite reads too.
_VECTORS = Path(__file__).resolve().parent / "settings_vectors.json"


def _real_document() -> dict[str, str]:
    """The committed layout file's own JSON object."""
    document: dict[str, str] = json.loads(
        mb_layout.LAYOUT_FILE.read_text(encoding="utf-8")
    )
    return document


class LayoutFileTest(unittest.TestCase):
    """The committed file holds the app's values, which the loader reads."""

    def test_the_layout_keys_are_the_files(self) -> None:
        self.assertEqual(mb_layout.layout_keys(), _KEYS)
        self.assertEqual(frozenset(_real_document()), _KEYS)

    def test_the_version_is_the_projects(self) -> None:
        # The app ships with crashwarden, so its version is the project's, read from the
        # nearest pyproject.toml above the layout file.
        found = (folder / "pyproject.toml" for folder in mb_layout.LAYOUT_FILE.parents)
        pyproject = next(path for path in found if path.is_file())
        project = tomllib.loads(pyproject.read_text(encoding="utf-8"))["project"]
        self.assertEqual(_real_document()["version"], project["version"])

    def test_the_committed_layout_loads(self) -> None:
        layout = mb_layout.load_layout()
        self.assertEqual(layout.bundle_id, "local.crashwarden.menubar")
        self.assertEqual(layout.launchd_label, "local.crashwarden.menubar")
        self.assertEqual(layout.display_name, "Crashwarden")
        self.assertEqual(layout.executable, "crashwarden-menubar")
        self.assertEqual(layout.alert_label, "local.crashsieve.alert")
        self.assertEqual(layout.devicepull_label, "local.devicepull")

    def test_every_path_is_under_the_home(self) -> None:
        paths = mb_layout.load_layout().paths(_HOME)
        data = _HOME / "Library/Application Support/crashwarden/menubar"
        self.assertEqual(paths.data_dir, data)
        self.assertEqual(paths.settings_file, data / "settings.json")
        self.assertEqual(paths.app_bundle, data / "Crashwarden.app")
        self.assertEqual(paths.logs_dir, data / "logs")
        self.assertEqual(paths.out_log, data / "logs" / "out.log")
        self.assertEqual(paths.err_log, data / "logs" / "err.log")
        self.assertEqual(
            paths.signing_config, _HOME / ".config/swift_gate/signing.toml"
        )
        self.assertEqual(paths.launch_agents_dir, _HOME / "Library/LaunchAgents")
        self.assertEqual(
            paths.launch_agent_plist,
            _HOME / "Library/LaunchAgents/local.crashwarden.menubar.plist",
        )


class LayoutRefusalTest(unittest.TestCase):
    """A layout file the loader cannot trust is a LayoutError, never a partial layout."""

    def load(self, content: str) -> mb_layout.Layout:
        """Load `content` written to a temporary layout file."""
        with TemporaryDirectory() as folder:
            path = Path(folder) / "layout.json"
            atomic_write.replace_text(path, content)
            return mb_layout.load_layout(path)

    def refused(self, document: object) -> str:
        """The LayoutError's text for `document`."""
        with self.assertRaises(mb_layout.LayoutError) as caught:
            self.load(json.dumps(document))
        return str(caught.exception)

    def test_an_unreadable_file(self) -> None:
        with self.assertRaises(mb_layout.LayoutError) as caught:
            mb_layout.load_layout(Path("/invented/missing/layout.json"))
        self.assertIn("cannot read", str(caught.exception))

    def test_not_json(self) -> None:
        with self.assertRaises(mb_layout.LayoutError) as caught:
            self.load("{")
        self.assertIn("not JSON", str(caught.exception))

    def test_not_an_object(self) -> None:
        self.assertIn("one JSON object", self.refused([]))

    def test_a_missing_key(self) -> None:
        document = _real_document()
        del document["version"]
        self.assertIn("missing key(s): version", self.refused(document))

    def test_an_unknown_key(self) -> None:
        document = {**_real_document(), "invented": "x"}
        self.assertIn("unknown key(s): invented", self.refused(document))

    def test_a_value_that_is_not_a_string(self) -> None:
        self.assertIn(
            "must be a string", self.refused({**_real_document(), "version": 1})
        )

    def test_an_empty_value(self) -> None:
        self.assertIn("is empty", self.refused({**_real_document(), "version": ""}))

    def test_an_absolute_or_tilde_path(self) -> None:
        for value in ("/etc/invented", "~/invented"):
            with self.subTest(value=value):
                text = self.refused({**_real_document(), "data_dir": value})
                self.assertIn("relative to the home folder", text)

    def test_a_dot_dot_path(self) -> None:
        text = self.refused({**_real_document(), "settings_file": "a/../../b"})
        self.assertIn("must not hold a .. part", text)

    def test_a_name_that_is_not_one_part(self) -> None:
        for key in ("app_name", "alert_label", "devicepull_label"):
            for value in ("a/b", ".", ".."):
                with self.subTest(key=key, value=value):
                    text = self.refused({**_real_document(), key: value})
                    self.assertIn("one path part", text)


def _sample_named(
    devicepull: Path | None, menubar: Path | None = _MENUBAR
) -> mb_layout.NamedFiles:
    """Invented named files, with or without devicepull and the tool's own script."""
    return mb_layout.NamedFiles(
        python=Path("/opt/sample/bin/python3"),
        crashkeep=Path("/opt/sample/crashkeep.py"),
        crashsieve=Path("/opt/sample/crashsieve.py"),
        devicepull=devicepull,
        waiting_file=Path("/opt/sample/state/waiting.json"),
        page_file=Path("/opt/sample/state/sweep.html"),
        menubar=menubar,
    )


class SettingsDocumentTest(unittest.TestCase):
    """install's settings hold exactly the keys the app decodes."""

    def test_the_document_names_each_path(self) -> None:
        document = mb_layout.settings_document(
            _sample_named(Path("/opt/sample/devicepull.py"))
        )
        self.assertEqual(
            document,
            {
                "format": 1,
                "python": "/opt/sample/bin/python3",
                "crashkeep": "/opt/sample/crashkeep.py",
                "crashsieve": "/opt/sample/crashsieve.py",
                "devicepull": "/opt/sample/devicepull.py",
                "waiting_file": "/opt/sample/state/waiting.json",
                "page_file": "/opt/sample/state/sweep.html",
                "menubar": "/opt/sample/menubar.py",
            },
        )

    def test_no_devicepull_leaves_its_key_out(self) -> None:
        document = mb_layout.settings_document(_sample_named(None))
        self.assertNotIn("devicepull", document)
        self.assertEqual(document["format"], 1)

    def test_no_menubar_leaves_its_key_out(self) -> None:
        document = mb_layout.settings_document(_sample_named(None, menubar=None))
        self.assertNotIn("menubar", document)

    def test_the_document_reads_back_as_written(self) -> None:
        for optional in (None, Path("/opt/sample/optional.py")):
            with self.subTest(optional=optional):
                named = _sample_named(optional, menubar=optional)
                data = json.dumps(mb_layout.settings_document(named)).encode()
                self.assertEqual(mb_layout.parse_settings(data), named)

    @given(
        st.lists(
            # Install's paths come from the file system, which holds no NUL in a name.
            st.text(min_size=1, max_size=20).filter(
                lambda part: "/" not in part and "\x00" not in part
            ),
            min_size=7,
            max_size=7,
        ),
        st.booleans(),
        st.booleans(),
    )
    def test_fuzz_settings_document(
        self, parts: list[str], with_devicepull: bool, with_menubar: bool
    ) -> None:
        # Any absolute paths install names read back unchanged, as the app reads them.
        paths = [Path("/opt/sample") / part for part in parts]
        named = mb_layout.NamedFiles(
            python=paths[0],
            crashkeep=paths[1],
            crashsieve=paths[2],
            devicepull=paths[3] if with_devicepull else None,
            waiting_file=paths[4],
            page_file=paths[5],
            menubar=paths[6] if with_menubar else None,
        )
        data = json.dumps(mb_layout.settings_document(named)).encode()
        self.assertEqual(mb_layout.parse_settings(data), named)


class ParseSettingsTest(unittest.TestCase):
    """The status's reading of settings.json: the app's own checks, in Python."""

    def good(self, **changed: object) -> bytes:
        """A valid settings file's bytes, with `changed` keys replaced."""
        document = {
            **mb_layout.settings_document(
                _sample_named(Path("/opt/sample/devicepull.py"))
            ),
            **changed,
        }
        return json.dumps(document).encode()

    def refused(self, data: bytes) -> str:
        """The SettingsError's text for `data`."""
        with self.assertRaises(mb_layout.SettingsError) as caught:
            mb_layout.parse_settings(data)
        return str(caught.exception)

    def test_a_good_file_is_read(self) -> None:
        read = mb_layout.parse_settings(self.good())
        self.assertEqual(read.python, Path("/opt/sample/bin/python3"))
        self.assertEqual(read.devicepull, Path("/opt/sample/devicepull.py"))
        self.assertEqual(read.page_file, Path("/opt/sample/state/sweep.html"))
        self.assertEqual(read.menubar, _MENUBAR)

    def test_not_json_or_not_utf8(self) -> None:
        for data in (b"{", b"\xff\xfe", b"[" * 100_000):
            with self.subTest(data=data[:8]):
                self.assertIn("not JSON", self.refused(data))

    def test_not_an_object(self) -> None:
        self.assertIn("not a JSON object", self.refused(b"[]"))

    def test_another_format(self) -> None:
        for value in (2, "1", True, None):
            with self.subTest(value=value):
                self.assertIn("format", self.refused(self.good(format=value)))

    def test_a_missing_or_non_string_field(self) -> None:
        document = json.loads(self.good())
        del document["python"]
        self.assertIn("python", self.refused(json.dumps(document).encode()))
        self.assertIn("crashkeep", self.refused(self.good(crashkeep=3)))
        self.assertIn("page_file", self.refused(self.good(page_file="")))
        for key in ("devicepull", "menubar"):
            for value in (3, ""):
                with self.subTest(key=key, value=value):
                    text = self.refused(self.good(**{key: value}))
                    self.assertEqual(text, f"{key} is not a path")

    def test_an_absent_or_null_optional_key_is_none(self) -> None:
        # devicepull and menubar are optional; null reads as absent, as the app's
        # decoder reads it.
        for key in ("devicepull", "menubar"):
            with self.subTest(key=key):
                document = json.loads(self.good())
                del document[key]
                absent = mb_layout.parse_settings(json.dumps(document).encode())
                self.assertIsNone(getattr(absent, key))
                null = mb_layout.parse_settings(self.good(**{key: None}))
                self.assertIsNone(getattr(null, key))

    def test_a_relative_path_is_refused(self) -> None:
        # The app refuses one too: it would resolve against its own working folder.
        for key in _PATH_KEYS:
            with self.subTest(key=key):
                text = self.refused(self.good(**{key: "relative/file"}))
                self.assertEqual(text, f"{key} is not an absolute path")

    def test_a_key_given_twice_is_refused_at_any_depth(self) -> None:
        # JSON readers disagree on which copy wins: the app's keeps the first.
        twice = self.good()[:-1] + b', "pyth\\u006fn": "/opt/other/python3"}'
        self.assertEqual(self.refused(twice), "the settings name a key twice")
        nested = self.good(later=[{}])[:-4] + b'{"a": 1, "a": 2}]}'
        self.assertEqual(self.refused(nested), "the settings name a key twice")

    def test_a_nul_in_a_path_is_refused(self) -> None:
        # The app hands each path to posix_spawn, which would stop at the NUL.
        for key in _PATH_KEYS:
            with self.subTest(key=key):
                text = self.refused(self.good(**{key: "/opt/sample/x\x00y"}))
                self.assertEqual(text, f"{key} holds a NUL character")

    def test_format_must_be_the_integer_token(self) -> None:
        for token in (b"1.0", b"1e0", b"-0"):
            with self.subTest(token=token):
                data = self.good().replace(b'"format": 1', b'"format": ' + token)
                self.assertIn("format", self.refused(data))

    def test_the_requirement_is_optional_text(self) -> None:
        self.assertIsNone(mb_layout.parse_settings(self.good()).requirement)
        self.assertIsNone(
            mb_layout.parse_settings(self.good(requirement=None)).requirement
        )
        read = mb_layout.parse_settings(self.good(requirement=_REQUIREMENT))
        self.assertEqual(read.requirement, _REQUIREMENT)
        for value in ("", 3):
            with self.subTest(value=value):
                text = self.refused(self.good(requirement=value))
                self.assertEqual(text, "requirement is not text")
        text = self.refused(self.good(requirement="identifier \x00"))
        self.assertEqual(text, "requirement holds a NUL character")

    def test_the_shared_vectors(self) -> None:
        # The same file the app's SettingsTests reads, so both readers agree on each.
        document = json.loads(_VECTORS.read_text(encoding="utf-8"))
        self.assertGreater(len(document["vectors"]), 10)
        for vector in document["vectors"]:
            with self.subTest(vector=vector["name"]):
                data = vector["text"].encode("utf-8")
                if vector["accepted"]:
                    self.assertIsInstance(
                        mb_layout.parse_settings(data), mb_layout.NamedFiles
                    )
                else:
                    self.refused(data)

    @given(st.binary(max_size=256))
    def test_fuzz_parse_settings(self, data: bytes) -> None:
        # Never anything but NamedFiles or a SettingsError, whatever the bytes.
        try:
            read = mb_layout.parse_settings(data)
        except mb_layout.SettingsError:
            return
        self.assertIsInstance(read, mb_layout.NamedFiles)


if __name__ == "__main__":  # pragma: no cover - direct entry
    unittest.main()

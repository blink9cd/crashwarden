"""Tests for devicepull's `--mode init` (auto UDID discovery) and `--mode doctor`."""

from __future__ import annotations

import dataclasses
import json
import subprocess
import sys
import unittest
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

import dp_config
import dp_discover
import dp_edit
import dp_lock
import dp_setup
from _dp_cli_case import CliCase

import cw_devices  # findable only once dp_edit is imported
import run_lock


#: A CoreDevice identifier, which a device may be known by when no UDID is given.
_CORE = "00000000-0000-0000-0000-000000000001"


def _write_utf8(path: Path, text: str) -> None:
    """Write UTF-8 `text` to `path` via `write_bytes`."""
    path.write_bytes(text.encode("utf-8"))


def _devicectl_list_payload(devices: list[dict[str, object]]) -> bytes:
    """Build a synthetic `devicectl list devices --json-output` document."""
    return json.dumps({"result": {"devices": devices}}).encode("utf-8")


class DevicepullSetupTest(CliCase):
    """Auto UDID discovery (`init`) and prerequisite diagnostics (`doctor`)."""

    def _install_discovery_runner(
        self,
        *,
        devicectl_devices: list[dict[str, object]] | None = None,
        devicectl_rc: int = 0,
        idevice_udids: list[str] | None = None,
        idevice_rc: int = 0,
    ) -> None:
        """Install a fake runner answering `devicectl list devices` and `idevice_id -l`."""

        def fake_runner(
            argv: Sequence[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            del timeout
            args = list(argv)
            if len(args) >= 4 and args[1] == "devicectl" and args[2] == "list":
                if devicectl_rc != 0:
                    return subprocess.CompletedProcess(
                        args, devicectl_rc, "", "devicectl failed\n"
                    )
                out_path = Path(args[args.index("--json-output") + 1])
                out_path.write_bytes(_devicectl_list_payload(devicectl_devices or []))
                return subprocess.CompletedProcess(args, 0, "", "")
            if args and Path(args[0]).name == "idevice_id":
                if idevice_rc != 0:
                    return subprocess.CompletedProcess(
                        args, idevice_rc, "", "idevice_id failed\n"
                    )
                return subprocess.CompletedProcess(
                    args, 0, "\n".join(idevice_udids or []) + "\n", ""
                )
            return subprocess.CompletedProcess(args, 0, "", "")

        self.host = dataclasses.replace(self.host, runner=fake_runner)

    def test_init_discovers_udids_and_writes_valid_devicepull_toml(self) -> None:
        self._install_discovery_runner(
            devicectl_devices=[
                {
                    "identifier": "CORE-DEV-0001",
                    "hardwareProperties": {
                        "udid": "00008110-0011223344556677",
                        "marketingName": "iPhone 15",
                    },
                    "deviceProperties": {"developerModeStatus": "disabled"},
                },
                {
                    "identifier": "CORE-DEV-0002",
                    "hardwareProperties": {
                        "udid": "00008120-AABBCCDDEEFF0011",
                        "marketingName": "Apple TV 4K",
                    },
                    "deviceProperties": {"developerModeStatus": "enabled"},
                },
            ],
            idevice_udids=["00008110-0011223344556677", "00008130-1122334455667788"],
        )
        idevice_bin = self.root / "bin" / "idevicecrashreport"
        idevice_id_bin = self.root / "bin" / "idevice_id"
        idevice_bin.parent.mkdir(parents=True)
        _write_utf8(idevice_bin, "#!/bin/sh\n")
        _write_utf8(idevice_id_bin, "#!/bin/sh\n")
        idevice_bin.chmod(0o755)
        idevice_id_bin.chmod(0o755)
        self.host = dataclasses.replace(self.host, locate=lambda _cfg: str(idevice_bin))

        cfg_path = self.root / "cfg" / "devicepull.toml"
        code = self.main(
            "--mode", "init", "--config", str(cfg_path), "--format", "json"
        )
        self.assertEqual(code, 0, self.err.getvalue())
        doc = json.loads(self.out.getvalue())
        self.assertTrue(doc["ok"])
        self.assertTrue(doc["created"])
        self.assertEqual(len(doc["discovered"]), 3)
        by_udid = {d["udid"]: d for d in doc["discovered"]}
        self.assertEqual(by_udid["00008110-0011223344556677"]["route"], "auto")
        self.assertEqual(by_udid["00008120-AABBCCDDEEFF0011"]["route"], "devicectl")
        self.assertEqual(by_udid["00008130-1122334455667788"]["route"], "auto")

        # Generated config must load cleanly, be 0600, and have existing destinations.
        if sys.platform != "win32":
            self.assertEqual(cfg_path.stat().st_mode & 0o777, 0o600)
        parsed = dp_config.load_config(cfg_path, home=self.home)
        self.assertEqual(len(parsed.devices), 3)
        self.assertEqual(dp_config.bad_destinations(parsed), ())

        # Re-running without --force keeps existing config.
        self.out.seek(0)
        self.out.truncate()
        code2 = self.main(
            "--mode", "init", "--config", str(cfg_path), "--format", "json"
        )
        self.assertEqual(code2, 0)
        doc2 = json.loads(self.out.getvalue())
        self.assertFalse(doc2["created"])
        self.assertTrue(doc2["kept"])

        # Re-running with --force overwrites it.
        self.out.seek(0)
        self.out.truncate()
        code3 = self.main("--mode", "init", "--config", str(cfg_path), "--force")
        self.assertEqual(code3, 0)
        self.assertIn("devicepull:", self.out.getvalue())

    def test_init_with_no_devices_discovered_does_not_write_invalid_config(
        self,
    ) -> None:
        self._install_discovery_runner(devicectl_devices=[])
        self.host = dataclasses.replace(self.host, locate=lambda _cfg: None)
        cfg_path = self.root / "empty" / "devicepull.toml"
        code = self.main(
            "--mode", "init", "--config", str(cfg_path), "--format", "json"
        )
        self.assertEqual(code, 0, self.err.getvalue())
        doc = json.loads(self.out.getvalue())
        self.assertTrue(doc["ok"])
        self.assertFalse(doc["created"])
        self.assertEqual(doc["discovered"], [])
        self.assertFalse(cfg_path.exists())

    @unittest.skipIf(sys.platform == "win32", "symlinks require POSIX")
    def test_init_refuses_symlink_config(self) -> None:
        self._install_discovery_runner(
            devicectl_devices=[
                {
                    "identifier": "CORE-1",
                    "hardwareProperties": {"udid": "00008110-0011223344556677"},
                }
            ]
        )
        real = self.root / "real.toml"
        _write_utf8(real, "")
        link = self.root / "link.toml"
        link.symlink_to(real)
        code = self.main("--mode", "init", "--config", str(link), "--force")
        self.assertEqual(code, 2)
        self.assertIn("symlink", self.err.getvalue().lower())

    def test_init_holds_the_configs_lock_and_refuses_while_another_does(self) -> None:
        device: dict[str, object] = {"identifier": _CORE}
        self._install_discovery_runner(devicectl_devices=[device])
        held = run_lock.acquire(self.state / dp_edit.CONFIG_LOCK_NAME, private=True)
        assert held is not None
        with held, mock.patch.object(dp_lock, "LOCK_WAITS", ()):
            for extra in ((), ("--force",)):
                with self.subTest(extra):
                    self.assertEqual(self.main("--mode", "init", *extra), 2)
                    self.assertIn("is changing the config", self.err.getvalue())
                    self.assertFalse(self.config.exists())
        self.assertEqual(self.main("--mode", "init"), 0)
        self.assertTrue(self.config.exists())

    def test_init_makes_the_folders_before_the_config(self) -> None:
        self._install_discovery_runner(devicectl_devices=[{"identifier": _CORE}])
        root = cw_devices.devices_root(self.home)
        root.mkdir(parents=True)
        root.chmod(0o755)
        (root / _CORE).write_bytes(b"a file in the folder's place")
        self.assertEqual(self.main("--mode", "init"), 2)
        self.assertFalse(self.config.exists())
        (root / _CORE).unlink()
        self.assertEqual(self.main("--mode", "init"), 0, self.err.getvalue())
        self.assertEqual(root.stat().st_mode & 0o777, 0o700)
        self.assertEqual((root / _CORE).stat().st_mode & 0o777, 0o700)
        (root / _CORE).rmdir()
        self.assertEqual(self.main("--mode", "init"), 0)
        self.assertFalse((root / _CORE).exists(), "a kept config makes no folder")

    def test_a_config_saved_while_init_makes_the_folders_is_kept(self) -> None:
        self._install_discovery_runner(devicectl_devices=[{"identifier": _CORE}])

        def ensure_root(home: Path) -> Path:
            root = cw_devices.devices_root(home)
            root.mkdir(parents=True)
            self.config.parent.mkdir(parents=True)
            _write_utf8(self.config, "devices = []\n")
            return root

        with mock.patch.object(cw_devices, "ensure_root", ensure_root):
            self.assertEqual(self.main("--mode", "init"), 0, self.err.getvalue())
        self.assertIn("kept existing", self.out.getvalue())
        self.assertEqual(self.config.read_text(encoding="utf-8"), "devices = []\n")

    def test_doctor_with_no_config_names_the_app_and_the_command(self) -> None:
        check = dp_setup._check_config(self.root / "none.toml", home=self.home)
        self.assertEqual(
            (check.status, check.detail),
            (
                "warn",
                "No devices are set up yet. Add one in the app's Devices panel, or "
                "with --mode add-device.",
            ),
        )

    def test_init_cleans_a_hostile_model_before_naming_a_device(self) -> None:
        model = 'x"\n\x1b[2J\u202e' + "y" * 60
        self._install_discovery_runner(
            devicectl_devices=[
                {"identifier": _CORE, "hardwareProperties": {"marketingName": model}}
            ]
        )
        self.assertEqual(self.main("--mode", "init"), 0, self.err.getvalue())
        device = dp_config.load_config(self.config, home=self.home).devices[0]
        self.assertEqual(device.name, ('x"[2J' + "y" * 60)[:40])

    def test_a_phone_seen_by_both_tools_is_one_device_named_by_its_udid(self) -> None:
        # A CoreDevice identifier is hexadecimal too, and here sorts ahead of the UDID.
        core, udid = "00000000-0000-0000-0000-000000000001", "00008110-0011223344556677"
        self._install_discovery_runner(
            devicectl_devices=[
                {"identifier": core, "hardwareProperties": {"udid": udid}}
            ],
            idevice_udids=[udid],
        )
        with mock.patch.object(
            dp_discover, "find_idevice_id", return_value="/x/idevice_id"
        ):
            found, _ok, _tool, _list_tool = dp_discover.discover_devices(
                runner=self.host.runner, locate=lambda _c: None, path_env=""
            )
        self.assertEqual([d.udid for d in found], [udid])
        self.assertEqual(set(found[0].identifiers), {core, udid})

    def test_doctor_reports_prerequisites_and_discovered_devices(self) -> None:
        self._install_discovery_runner(
            devicectl_devices=[
                {
                    "identifier": "CORE-1",
                    "hardwareProperties": {
                        "udid": "00008110-0011223344556677",
                        "marketingName": "iPhone 15",
                    },
                    "deviceProperties": {"developerModeStatus": "enabled"},
                }
            ]
        )
        self.host = dataclasses.replace(
            self.host, locate=lambda _cfg: "/opt/homebrew/bin/idevicecrashreport"
        )
        code = self.main("--mode", "doctor", "--format", "json")
        self.assertEqual(code, 0, self.err.getvalue())
        doc = json.loads(self.out.getvalue())
        self.assertTrue(doc["ok"])
        self.assertEqual(len(doc["discovered"]), 1)
        by_name = {c["name"]: c["status"] for c in doc["checks"]}
        self.assertEqual(by_name["python"], "ok")
        self.assertEqual(by_name["idevicecrashreport"], "ok")
        self.assertEqual(by_name["config"], "warn")

        # Table mode prints human-readable lines.
        self.out.seek(0)
        self.out.truncate()
        code_table = self.main("--mode", "doctor")
        self.assertEqual(code_table, 0)
        self.assertIn("[ok] python:", self.out.getvalue())

    def test_doctor_fails_on_invalid_config(self) -> None:
        self._install_discovery_runner(devicectl_rc=1)
        self.host = dataclasses.replace(self.host, locate=lambda _cfg: None)
        bad_cfg = self.root / "bad-dp.toml"
        _write_utf8(bad_cfg, "bad = toml =\n")
        code = self.main(
            "--mode", "doctor", "--config", str(bad_cfg), "--format", "json"
        )
        self.assertEqual(code, 1)
        doc = json.loads(self.out.getvalue())
        self.assertFalse(doc["ok"])
        by_name = {c["name"]: c["status"] for c in doc["checks"]}
        self.assertEqual(by_name["config"], "fail")

    def test_force_flag_refused_outside_init(self) -> None:
        code = self.main("--mode", "doctor", "--force")
        self.assertEqual(code, 2)
        self.assertIn("--force", self.err.getvalue())

    def test_setup_edge_cases_cover_all_branches(self) -> None:
        # Empty identifiers, one of no known shape, unknown model route, idevice_id error/OSError,
        # and case-insensitive UDID dedup.
        self.assertIsNone(dp_discover.preferred_udid(frozenset()))
        self.assertIsNone(dp_discover.preferred_udid(frozenset({"dev-name"})))
        for model, route in (
            (None, "auto"),
            ("iPhone 16", "auto"),
            ("Apple TV 4K", "devicectl"),
            ("AppleTV0,0", "devicectl"),
        ):
            self.assertEqual(dp_discover.recommended_route(model), route)
        self.assertIsNone(
            dp_discover.find_idevice_id(
                str(self.root / "nonexistent" / "idevicecrashreport"),
                path_env="",
                extra_dirs=(),
            )
        )

        # idevice_id failing and raising OSError both return [].
        self._install_discovery_runner(idevice_rc=1)
        self.assertEqual(
            dp_discover._discover_idevice_id("/opt/bin/idevice_id", self.host.runner),
            [],
        )

        def boom_runner(
            argv: Sequence[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            del argv, timeout
            raise OSError("missing binary")

        self.assertEqual(
            dp_discover._discover_idevice_id("/opt/bin/idevice_id", boom_runner), []
        )

        # devicectl returning an entry with empty identifiers and a duplicate UDID.
        self._install_discovery_runner(
            devicectl_devices=[
                {"identifier": "", "hardwareProperties": {}},
                {
                    "identifier": "00008110-0011223344556677",
                    "hardwareProperties": {"udid": "00008110-0011223344556677"},
                },
                {
                    "identifier": "00008110-0011223344556677",
                    "hardwareProperties": {"udid": "00008110-0011223344556677".lower()},
                },
            ]
        )
        found, ok, _, _ = dp_discover.discover_devices(
            runner=self.host.runner,
            locate=lambda _c: None,
            path_env="",
            extra_dirs=(),
        )
        self.assertTrue(ok)
        self.assertEqual(len(found), 1)

        # Doctor with valid config (good destination and missing destination).
        good_dest = self.root / "good-dest"
        good_dest.mkdir()
        good_cfg = self.root / "good-dp.toml"
        _write_utf8(
            good_cfg,
            f'[[devices]]\nid = "00008110-0011223344556677"\ndestination = "{good_dest}"\n',
        )
        self.assertEqual(dp_setup._check_config(good_cfg, home=self.home).status, "ok")
        bad_dest_cfg = self.root / "bad-dest-dp.toml"
        _write_utf8(
            bad_dest_cfg,
            f'[[devices]]\nid = "00008110-0011223344556677"\ndestination = "{self.root / "nope"}"\n',
        )
        self.assertEqual(
            dp_setup._check_config(bad_dest_cfg, home=self.home).status, "warn"
        )

    @unittest.skipIf(sys.platform == "win32", "symlinks require POSIX")
    def test_init_refuses_symlink_parent_dir(self) -> None:
        real_dir = self.root / "real_dir"
        real_dir.mkdir()
        sym_dir = self.root / "sym_dir"
        sym_dir.symlink_to(real_dir)
        code = self.main("--mode", "init", "--config", str(sym_dir / "devicepull.toml"))
        self.assertEqual(code, 2)
        self.assertIn("symlink", self.err.getvalue().lower())

        # Symlinked destination root is also refused before creating device folders.
        self._install_discovery_runner(
            devicectl_devices=[
                {
                    "identifier": "CORE-1",
                    "hardwareProperties": {"udid": "00008110-0011223344556677"},
                }
            ]
        )
        dest_root = (
            self.home / "Library" / "Application Support" / "crashwarden" / "devices"
        )
        dest_root.parent.mkdir(parents=True, exist_ok=True)
        dest_root.symlink_to(real_dir)
        code2 = self.main("--mode", "init", "--config", str(self.root / "fresh.toml"))
        self.assertEqual(code2, 2)
        self.assertIn("symlink", self.err.getvalue().lower())

        # Existing config kept even when zero devices are discovered.
        dest_root.unlink()
        self._install_discovery_runner(devicectl_devices=[])
        existing = self.root / "existing.toml"
        _write_utf8(existing, "# kept\n")
        self.out.seek(0)
        self.out.truncate()
        code3 = self.main(
            "--mode", "init", "--config", str(existing), "--format", "json"
        )
        self.assertEqual(code3, 0)
        self.assertTrue(json.loads(self.out.getvalue())["kept"])


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()

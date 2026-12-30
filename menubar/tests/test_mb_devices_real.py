"""The Devices panel's bridge run against the real devicepull, held to what the page expects.

`test_mb_triage_devices.py` answers the bridge from fakes, so it cannot see devicepull change
an option or an answer. Here each command the bridge builds goes to the real `devicepull.py`'s
own `main`, option parser included, on an invented config in a temporary home.

It runs in this process, not as a child: devicepull calls launchctl by its absolute path, so
no fake on a child's `PATH` could stand in for it. launchd is devicepull's own scripted double,
and a call to any device tool fails the test. `device-add` and `device-pull` are left out,
since both can install an agent.

Entry point assumptions: run under `test_menubar.py`'s loader, from any folder; it reads the
sibling devicepull folder relative to this file, never the real home.
"""

from __future__ import annotations

import io
import subprocess
import sys
import unittest
from collections.abc import Sequence
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_mb_triage import TriageCase, _cp  # noqa: E402 - puts src/ on sys.path too

_DEVICEPULL = Path(__file__).resolve().parents[2] / "devicepull"
for _folder in ("src", "tests"):
    sys.path.insert(0, str(_DEVICEPULL / _folder))

import dp_agent  # noqa: E402 - findable once devicepull's src/ is on sys.path
from _dp_cli_case import SCRIPT, devicepull  # noqa: E402 - as above, for its tests/
from _dp_launchctl import ScriptedLaunchctl  # noqa: E402 - as above

PHONE = "00000000-00000000000000AA"
TABLET = "00000000-00000000000000BB"
CONFIG = f"""\
# The living room one.
[[devices]]
id = "{PHONE}"
destination = "~/phone"
name = "Phone"

[[devices]]
id = "{TABLET}"
destination = "~/tablet"
route = "auto"
"""


class RealDevicepullTest(TriageCase):
    """Each action's answer, as the page gets it, from the real tool."""

    def setUp(self) -> None:
        """Name the real script in the settings, and answer its command line in process."""
        super().setUp()
        self.kit.write_settings(devicepull=str(SCRIPT))
        self.config = self.kit.devicepull_config
        self.write(CONFIG)
        for folder in ("phone", "tablet"):
            (self.kit.home / folder).mkdir()
        self.launchd = ScriptedLaunchctl(dp_agent.LABEL, loaded=False)
        self.exits: list[int] = []
        self.set_runner(self.run_devicepull)

    def write(self, text: str) -> None:
        """Make `text` devicepull's config."""
        self.config.write_text(text, encoding="utf-8", newline="\n")

    def no_device_tool(
        self, argv: Sequence[str], timeout: float
    ) -> subprocess.CompletedProcess[str]:
        """Refuse a device tool: none of these actions may run one."""
        raise AssertionError(f"ran a device tool within {timeout:g}s: {list(argv)}")

    def run_devicepull(self, argv: list[str]) -> subprocess.CompletedProcess[str]:
        """Run the bridge's command through the real `main`, on the temporary home."""
        self.assertEqual(argv[:2], [str(self.kit.python), str(SCRIPT)])
        out, err = io.StringIO(), io.StringIO()
        host = devicepull.Host(
            env={},
            home=self.kit.home,
            launchctl=self.launchd.ctl,
            runner=self.no_device_tool,
            locate=lambda _configured: None,
            now=lambda: datetime(2021, 3, 4, 5, 6, 7, tzinfo=timezone.utc),
            python=str(self.kit.python),
            script=SCRIPT,
            out=out,
            err=err,
            fstab=None,
            prefix="/opt/py",
            base_prefix="/opt/py",
        )
        code = devicepull.main(argv[2:], host)
        self.exits.append(code)
        return _cp(argv, code, out.getvalue(), err.getvalue())

    def act(self, action: str, **fields: object) -> dict[str, object]:
        """The page's reply to one action."""
        return self.run_action({"action": action, **fields})[1]

    def rows(self) -> list[dict[str, object]]:
        """The devices as the page is told of them."""
        rows = self.act("devices")["devices"]
        assert isinstance(rows, list)
        return rows

    def test_devices_answers_every_field_the_page_reads(self) -> None:
        reply = self.act("devices")
        rows = reply.pop("devices")
        self.assertEqual(
            reply,
            {
                "schema": 1,
                "ok": True,
                "running": False,
                "agent": "absent",
                "archiving": False,
            },
        )
        assert isinstance(rows, list)
        untried = {
            "enabled": True,
            "last_attempt": None,
            "last_success": None,
            "files_added": 0,
            "problem": None,
            "detail": None,
        }
        phone = {
            "id": PHONE,
            "label": "Phone",
            "route": "devicectl",
            "destination": str(self.kit.home / "phone"),
        }
        tablet = {
            "id": TABLET,
            "label": "Device ending 00BB",
            "route": "auto",
            "destination": str(self.kit.home / "tablet"),
        }
        self.assertEqual(rows, [phone | untried, tablet | untried])

    def test_a_broken_config_reaches_the_page_as_the_error(self) -> None:
        self.write("[[devices]\n")
        reply = self.act("devices")
        self.assertEqual(self.exits, [2])
        self.assertEqual((reply["ok"], reply["outcome"]), (False, "refused"))
        self.assertIn("not valid TOML", str(reply["message"]))
        self.assertEqual(reply["error"], reply["message"])

    def test_a_rename_shows_in_the_next_answer(self) -> None:
        for name, label in (("--mode=run", "--mode=run"), ("", "Device ending 00AA")):
            with self.subTest(name):
                reply = self.act("device-rename", id=PHONE, name=name)
                self.assertEqual(reply, {"schema": 1, "ok": True})
                self.assertEqual(self.rows()[0]["label"], label)

    def test_a_switch_shows_in_the_next_answer(self) -> None:
        for enabled in (False, True):
            with self.subTest(enabled=enabled):
                reply = self.act("device-switch", id=PHONE, enabled=enabled)
                self.assertEqual(reply, {"schema": 1, "ok": True})
                self.assertIs(self.rows()[0]["enabled"], enabled)

    def test_a_removed_device_is_gone_and_its_files_are_kept(self) -> None:
        report = self.kit.home / "phone" / "a.ips"
        report.write_bytes(b"invented")
        reply = self.act("device-remove", id=PHONE)
        self.assertEqual(reply, {"schema": 1, "ok": True})
        self.assertEqual([row["id"] for row in self.rows()], [TABLET])
        self.assertEqual(report.read_bytes(), b"invented")

    def test_an_id_no_device_has_is_refused_with_the_tools_own_reason(self) -> None:
        for action, fields in (
            ("device-rename", {"name": "a"}),
            ("device-switch", {"enabled": False}),
            ("device-remove", {}),
        ):
            with self.subTest(action):
                self.exits.clear()
                reply = self.act(action, id="unknown-one", **fields)
                self.assertEqual(self.exits, [2])
                self.assertIs(reply["ok"], False)
                error = str(reply["error"])
                self.assertIn("unknown-one", error)
                # The reason alone, without the tool or mode name its line leads with.
                self.assertFalse(error.startswith(("devicepull", action, "set-device")))
        self.assertEqual(self.config.read_text(encoding="utf-8"), CONFIG)


if __name__ == "__main__":  # pragma: no cover - direct test run
    unittest.main()

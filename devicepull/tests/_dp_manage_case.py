"""The fixture the device-mode suites share: fake discovery and a scripted launchd.

`ManageCase` holds no tests of its own. Discovery answers from invented lists, launchd from
`ScriptedLaunchctl`, and every path is a temporary folder, so no test reaches a device, runs
a device tool, or touches the real launchd or home folder.
"""

from __future__ import annotations

import dataclasses
import json
import subprocess
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import dp_agent  # puts the shared libraries on sys.path, so it comes first
import dp_config
from _dp_cli_case import CliCase
from _dp_launchctl import ScriptedLaunchctl

PHONE = "00000000-00000000000000AA"
TABLET = "00000000-00000000000000BB"
#: A CoreDevice identifier: hexadecimal, as a UDID is, but in a UUID's own shape.
CORE = "00000000-0000-0000-0000-000000000001"
LISTED: dict[str, object] = {
    "identifier": CORE,
    "hardwareProperties": {"udid": PHONE, "marketingName": "iPhone 12 mini"},
    "deviceProperties": {"developerModeStatus": "disabled"},
}


class ManageCase(CliCase):
    """CliCase with a discovery runner and a scripted launchd; no agent at first."""

    def setUp(self) -> None:
        super().setUp()
        self.launchd = ScriptedLaunchctl(dp_agent.LABEL, loaded=False)
        self.host = dataclasses.replace(self.host, launchctl=self.launchd.ctl)

    def found(
        self,
        devices: Sequence[object] | None = (),
        udids: Sequence[str] = (),
        *,
        usb_tool: bool = True,
    ) -> None:
        """Have devicectl list `devices` (None: fail) and idevice_id list `udids`."""
        tool = self.root / "bin" / "idevicecrashreport"
        tool.parent.mkdir(exist_ok=True)
        for path in (tool, tool.with_name("idevice_id")):
            path.write_bytes(b"")
            path.chmod(0o755)

        def run(
            argv: Sequence[str], timeout: float
        ) -> subprocess.CompletedProcess[str]:
            del timeout
            args = list(argv)
            if "list" not in args:
                return subprocess.CompletedProcess(args, 0, "\n".join(udids) + "\n", "")
            if devices is None:
                return subprocess.CompletedProcess(args, 1, "", "no devicectl\n")
            answer = json.dumps({"result": {"devices": list(devices)}})
            Path(args[args.index("--json-output") + 1]).write_text(
                answer, encoding="utf-8", newline="\n"
            )
            return subprocess.CompletedProcess(args, 0, "", "")

        self.host = dataclasses.replace(
            self.host,
            runner=run,
            locate=lambda _configured: str(tool) if usb_tool else None,
        )

    def loaded(self, **facts: Any) -> None:
        """Script an installed agent; `facts` are ScriptedLaunchctl's own."""
        self.use(ScriptedLaunchctl(dp_agent.LABEL, **facts))

    def use(self, scripted: ScriptedLaunchctl) -> None:
        """Answer launchctl from `scripted`, the agent's plist being installed."""
        self.install_agent_plist()
        self.disabled.return_value = scripted.disabled
        self.launchd = scripted
        self.host = dataclasses.replace(self.host, launchctl=scripted.ctl)

    def said(self, *argv: str) -> tuple[int, str]:
        """Run main afresh: its exit code and what it printed on stdout."""
        for stream in (self.out, self.err):
            stream.seek(0)
            stream.truncate()
        code = self.main(*argv)
        return code, self.out.getvalue()

    def answer(self, *argv: str) -> tuple[int, dict[str, Any]]:
        """Run main with `--format json`: its exit code and its one object."""
        code, text = self.said(*argv, "--format", "json")
        self.assertEqual(text.count("\n"), 1, text)
        reply: dict[str, Any] = json.loads(text)
        return code, reply

    def text(self) -> str:
        """The config as it stands."""
        return self.config.read_text(encoding="utf-8")

    def devices(self) -> tuple[dp_config.Device, ...]:
        """The configured devices."""
        return dp_config.load_config(self.config, home=self.home).devices

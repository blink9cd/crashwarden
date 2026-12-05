"""Tests for --mode install's choice of form: through the signed launcher, or direct.

The tree's launcher client is replaced by a fake at ``cw_launcher.launcher_client``, and its
``locate`` call answered through a fake ``launchd_agent`` run seam, so no test loads a real
client, runs the launcher's CLI or touches the real launchd; every path is under the
harness's temporary folder.
"""

from __future__ import annotations

import dataclasses
import plistlib
import subprocess
from collections.abc import Sequence
from pathlib import Path
from unittest import mock

import cs_libs

cs_libs.install(Path(cs_libs.__file__))

import cs_agent  # noqa: E402 - needs the library path installed above
import cw_launcher  # noqa: E402 - as above
import launchd_agent  # noqa: E402 - as above
from _cs_alert_fixtures import write_store  # noqa: E402 - as above
from _cs_cli_harness import PYTHON, SCRIPT, CliCase  # noqa: E402 - as above

#: An invented launcher executable, as a healthy launcher reports it.
LAUNCHER = str(
    Path("/").resolve()
    / "opt"
    / "example"
    / "Example Launcher.app"
    / "Contents"
    / "MacOS"
    / "launcher"
)


class FakeClient:
    """A stand-in launcher client: answers ``launcher_program`` as told, asking ``run``.

    ``answer`` None is no launcher; a string is the launcher's path; an exception is raised
    as the client's refusal. Each call's arguments and what ``run`` answered are recorded.
    """

    class LauncherRefused(Exception):
        """The client's refusal; ``str()`` is the sentence a consumer prints."""

    def __init__(self, answer: str | Exception | None) -> None:
        self.answer = answer
        self.calls: list[tuple[str, list[str], str, str]] = []

    @staticmethod
    def venv_python(executable: str, prefix: str, base_prefix: str) -> str:
        """The real client's rule: a venv's bin/python, else the executable."""
        return executable if prefix == base_prefix else f"{prefix}/bin/python"

    def launcher_program(
        self,
        script: str,
        script_args: Sequence[str],
        *,
        run: cw_launcher.LocateRun,
        python: str,
        platform: str,
        profile: str,
    ) -> list[str] | None:
        """Ask ``run`` once, as the real client asks ``locate``, then answer."""
        code, out, _ = run(["locate"], 10.0)
        self.calls.append((script, list(script_args), python, f"{code}:{out}"))
        if isinstance(self.answer, Exception):
            raise self.answer
        if self.answer is None:
            return None
        return [self.answer, "--python", python, "--script", script, "--", *script_args]


def fake_launchctl() -> launchd_agent.Launchctl:
    """A Launchctl whose run answers every call exit 0 with the launcher's path."""
    return launchd_agent.Launchctl(
        run=lambda argv, timeout: subprocess.CompletedProcess(argv, 0, LAUNCHER, ""),
        uid=501,
        clock=lambda: 0.0,
        sleep=lambda _: None,
    )


class LauncherInstallTest(CliCase):
    """--mode install against a launcher that is healthy, absent, or present but unhealthy."""

    def install_with(self, client: FakeClient) -> tuple[int, mock.MagicMock]:
        """Install with a valid store and crashkeep set up, *client* as the tree's client."""
        write_store(self.store)
        config = self.xdg / "crashkeep" / "config.toml"
        config.parent.mkdir(parents=True)
        config.write_text(
            f'archive = "{self.reports.as_posix()}"\n', encoding="utf-8", newline="\n"
        )
        record = self.state_home / "crashkeep" / "last.json"
        record.parent.mkdir(parents=True)
        record.write_text("{}\n", encoding="utf-8", newline="\n")
        self.host = dataclasses.replace(self.host, launchctl=fake_launchctl)
        with (
            mock.patch.object(cw_launcher, "launcher_client", return_value=client),
            mock.patch.object(cw_launcher, "_PLATFORM", "darwin"),
            mock.patch.object(launchd_agent, "install_agent") as install,
        ):
            code = self.main("--mode", "install", "--store", str(self.store))
        return code, install

    def script_args(self) -> list[str]:
        """The arguments the agent runs crashsieve with."""
        return cs_agent.script_args(self.store.absolute(), self.state)

    def test_a_healthy_launcher_installs_the_launcher_form(self) -> None:
        client = FakeClient(LAUNCHER)
        code, install = self.install_with(client)
        self.assertEqual(code, 0, self.err.getvalue())
        plist = plistlib.loads(install.call_args.kwargs["plist"])
        args = self.script_args()
        self.assertEqual(
            plist["ProgramArguments"],
            [LAUNCHER, "--python", PYTHON, "--script", str(SCRIPT), "--", *args],
        )
        # locate went through launchd_agent's run seam, shaped as the client's.
        self.assertEqual(client.calls, [(str(SCRIPT), args, PYTHON, f"0:{LAUNCHER}")])

    def test_the_launcher_form_keeps_the_xdg_homes(self) -> None:
        code, install = self.install_with(FakeClient(LAUNCHER))
        self.assertEqual(code, 0, self.err.getvalue())
        plist = plistlib.loads(install.call_args.kwargs["plist"])
        self.assertEqual(
            plist["EnvironmentVariables"],
            {"XDG_CONFIG_HOME": str(self.xdg), "XDG_STATE_HOME": str(self.state_home)},
        )

    def test_a_venv_install_registers_its_bin_python(self) -> None:
        venv = str(Path("/").resolve() / "opt" / "venv")
        self.host = dataclasses.replace(self.host, prefix=venv)
        code, install = self.install_with(FakeClient(LAUNCHER))
        self.assertEqual(code, 0, self.err.getvalue())
        plist = plistlib.loads(install.call_args.kwargs["plist"])
        self.assertEqual(plist["ProgramArguments"][2], f"{venv}/bin/python")

    def test_no_launcher_answered_installs_the_direct_form(self) -> None:
        code, install = self.install_with(FakeClient(None))
        self.assertEqual(code, 0, self.err.getvalue())
        plist = plistlib.loads(install.call_args.kwargs["plist"])
        self.assertEqual(
            plist["ProgramArguments"], [PYTHON, str(SCRIPT), *self.script_args()]
        )

    def test_an_unhealthy_launcher_refuses_and_writes_nothing(self) -> None:
        refusal = FakeClient.LauncherRefused("The launcher is present but not healthy")
        code, install = self.install_with(FakeClient(refusal))
        self.assertEqual(code, 2)
        self.assertEqual(
            self.err.getvalue(), "ERROR: The launcher is present but not healthy\n"
        )
        install.assert_not_called()
        self.assertFalse(self.state.exists())

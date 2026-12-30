#!/usr/bin/env python3
"""Tests for cw_launcher: what the loaded client may run beyond its judged source.

A ``.pyc`` planted in the client's bytecode cache never runs, whatever the cache folder's
mode, because the loader compiles the source it judged rather than importing; and the
launcher CLI the client runs is judged as the client is, when it is there. The throwaway
checkout and the stub and trap clients are ``test_cw_launcher``'s.

Entry point assumptions: standalone, or folded into ``test_cw_launcher``'s run by its
``load_tests``. The insert below reaches the subject and that suite in the folder above
this file, never the working directory.
"""

from __future__ import annotations

import importlib
import importlib.util
import os
import py_compile
import stat
import subprocess
import sys
import unittest
from collections.abc import Callable, Sequence
from pathlib import Path
from unittest import mock

_FOLDER = Path(__file__).resolve().parents[1]
# import-alone: ..
sys.path.insert(0, str(_FOLDER))

import cw_launcher  # noqa: E402 - import follows the sys.path bootstrap above
from test_cw_launcher import (  # noqa: E402 - as above
    CLIENT,
    CLIENT_DIR,
    GROUP_WRITE,
    LAUNCHER,
    OTHER_WRITE,
    PYTHON,
    SCRIPT,
    TRAP_SOURCE,
    CheckoutCase,
    FakeRun,
    fresh_imports,
)


class CliTrustTest(CheckoutCase):
    """The launcher CLI the client runs is judged with the client's test, when present."""

    def assert_refused(self) -> None:
        """The loader answers None, and the client never reached ``sys.modules``."""
        self.assertIsNone(cw_launcher.launcher_client())
        self.assertNotIn(CLIENT, sys.modules)

    def plant_cli(self) -> Path:
        """Write an empty launcher CLI where the client runs it; return its path."""
        cli = self.root / CLIENT_DIR.parent / "stable_launcher.py"
        cli.write_text("", encoding="utf-8", newline="\n")
        return cli

    def test_a_trusted_launcher_cli_is_loaded(self) -> None:
        self.plant()
        self.plant_cli()
        self.assertIsNotNone(cw_launcher.launcher_client())

    def test_a_launcher_cli_writable_by_others_is_refused(self) -> None:
        self.plant(TRAP_SOURCE)
        cli = self.plant_cli()
        with self.writable_by(cli, GROUP_WRITE):
            self.assert_refused()

    def test_a_symlinked_launcher_cli_is_refused(self) -> None:
        self.plant(TRAP_SOURCE)
        target = self.root.parent / "stable_launcher.py"
        target.write_text("", encoding="utf-8", newline="\n")
        (self.root / CLIENT_DIR.parent / "stable_launcher.py").symlink_to(target)
        self.assert_refused()

    def test_a_client_that_is_not_a_regular_file_is_refused(self) -> None:
        (self.root / CLIENT_DIR / f"{CLIENT}.py").mkdir(parents=True)
        self.assert_refused()

    def test_fstat_oserror_during_read_source_returns_none(self) -> None:
        client = self.plant() / f"{CLIENT}.py"
        with mock.patch.object(cw_launcher, "_fstat", side_effect=OSError("io")):
            self.assertIsNone(
                cw_launcher._read_source(
                    client, os.getuid() if hasattr(os, "getuid") else 0
                )
            )


#: The cache folder modes a planted ``.pyc`` is tried under: an attacker's world-writable
#: one, and the victim's own private one; neither may matter.
CACHE_MODES = (0o777, 0o700)


class BytecodeTest(CheckoutCase):
    """A ``.pyc`` planted beside the judged client never runs: only the source is read."""

    def plant_bytecode(self, folder: Path, cache_mode: int) -> None:
        """Cache a trap's bytecode as the client's, valid for the stub source in place.

        The import system takes a cached ``.pyc`` whose recorded source mtime and size
        match the source file's, so the trap is padded to the stub's size, compiled at
        the client's path, and the stub then put back with the trap's mtime.
        """
        client = folder / f"{CLIENT}.py"
        stub = client.read_bytes()
        trap = TRAP_SOURCE.encode()
        trap += b"#" * (len(stub) - len(trap) - 1) + b"\n"
        client.write_bytes(trap)
        cached = Path(importlib.util.cache_from_source(str(client)))
        py_compile.compile(str(client), cfile=str(cached), doraise=True)
        mtime = client.stat().st_mtime_ns
        client.write_bytes(stub)
        os.utime(client, ns=(mtime, mtime))
        cached.parent.chmod(cache_mode)
        self.addCleanup(cached.parent.chmod, 0o700)

    def assert_plain_import_runs_the_trap(self, folder: Path) -> None:
        """The plant is live: an ordinary import of the client runs the cached trap."""
        with fresh_imports():
            sys.path.insert(0, str(folder))
            with self.assertRaisesRegex(RuntimeError, "untrusted client"):
                importlib.import_module(CLIENT)

    def test_a_planted_pyc_never_runs_whatever_the_cache_s_mode(self) -> None:
        for mode in CACHE_MODES:
            with self.subTest(mode=oct(mode)), fresh_imports():
                folder = self.plant()
                self.plant_bytecode(folder, mode)
                self.assert_plain_import_runs_the_trap(folder)
                client = cw_launcher.launcher_client()
                assert client is not None
                self.assertTrue(callable(client.launcher_program))

    def test_loading_reads_no_bytecode_and_writes_none(self) -> None:
        # Bytecode writing on, as a default interpreter has it, whatever this run's is.
        folder = self.plant()
        with mock.patch.object(sys, "dont_write_bytecode", False):
            cw_launcher.launcher_client()
        self.assertFalse((folder / "__pycache__").exists())

    def test_a_client_that_fails_to_load_is_not_left_registered(self) -> None:
        self.plant('raise ValueError("a broken client")\n')
        with self.assertRaisesRegex(ValueError, "a broken client"):
            cw_launcher.launcher_client()
        self.assertNotIn(CLIENT, sys.modules)


class OpenedFileTest(CheckoutCase):
    """The bytes compiled are the file judged: the opened descriptor is judged again."""

    def assert_refused(self) -> None:
        """The loader answers None, and the client never reached ``sys.modules``."""
        self.assertIsNone(cw_launcher.launcher_client())
        self.assertNotIn(CLIENT, sys.modules)

    def test_a_client_swapped_after_judgment_is_refused(self) -> None:
        client = self.plant() / f"{CLIENT}.py"
        judge = cw_launcher._trusted_client

        def judge_then_swap(*args: object) -> bool:
            """Judge the planted stub, then swap in a trap writable by others."""
            verdict = judge(*args)  # type: ignore[arg-type]
            client.unlink()
            client.write_text(TRAP_SOURCE, encoding="utf-8", newline="\n")
            if sys.platform == "win32":
                info = os.lstat(client)
                self._extra_modes[(info.st_dev, info.st_ino)] = OTHER_WRITE
            else:
                client.chmod(client.stat().st_mode | OTHER_WRITE)
            return verdict

        with mock.patch.object(cw_launcher, "_trusted_client", judge_then_swap):
            self.assert_refused()

    def test_an_opened_client_owned_by_another_account_is_refused(self) -> None:
        self.plant(TRAP_SOURCE)
        real_fstat = os.fstat

        def foreign(descriptor: int) -> os.stat_result:
            """The real fstat, but owned by another account."""
            fields = list(real_fstat(descriptor))
            fields[stat.ST_UID] += 1
            return os.stat_result(fields)

        with mock.patch.object(cw_launcher, "_fstat", foreign):
            self.assert_refused()

    def swap_after_judgment(self, swap: Callable[[Path], None]) -> None:
        """Judge the planted stub, apply *swap* to its path, and expect a refusal."""
        client = self.plant() / f"{CLIENT}.py"
        judge = cw_launcher._trusted_client

        def judge_then_swap(*args: object) -> bool:
            """Judge, then replace the judged client with whatever *swap* puts there."""
            verdict = judge(*args)  # type: ignore[arg-type]
            client.unlink()
            swap(client)
            return verdict

        with mock.patch.object(cw_launcher, "_trusted_client", judge_then_swap):
            self.assert_refused()

    @unittest.skipUnless(hasattr(os, "O_NOFOLLOW"), "needs O_NOFOLLOW")
    def test_a_client_swapped_for_a_link_is_refused_not_raised(self) -> None:
        trap = self.root / "trap.py"
        trap.write_text(TRAP_SOURCE, encoding="utf-8", newline="\n")
        self.swap_after_judgment(lambda client: client.symlink_to(trap))

    def test_a_client_swapped_for_a_folder_is_refused_not_raised(self) -> None:
        self.swap_after_judgment(lambda client: client.mkdir())


def plant_trap_pyc(module: Path, trap: str) -> Path:
    """Cache *trap*'s bytecode as *module*'s, valid for *module*'s source in place.

    The cache file is named for this interpreter's tag beside the source, where an
    ordinary import looks, whatever this run's own ``pycache_prefix``; the trap is padded
    to the source's size and the source put back with the trap's mtime, so the recorded
    fields match. Returns the cache file.
    """
    real = module.read_bytes()
    padded = trap.encode()
    padded += b"#" * (len(real) - len(padded) - 1) + b"\n"
    module.write_bytes(padded)
    tag = sys.implementation.cache_tag
    cached = module.parent / "__pycache__" / f"{module.stem}.{tag}.pyc"
    py_compile.compile(
        str(module),
        cfile=str(cached),
        doraise=True,
        invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP,
    )
    mtime = module.stat().st_mtime_ns
    module.write_bytes(real)
    os.utime(module, ns=(mtime, mtime))
    return cached


#: A client that runs the launcher CLI beside its folder as the real one does:
#: ``[python, stable_launcher.py, "locate"]`` through the run seam, healthy on exit 0.
CLI_CLIENT_SOURCE = '''"""A client that runs the stand-in launcher CLI, for the CLI cache tests."""
from pathlib import Path


class LauncherRefused(Exception):
    pass


def venv_python(executable, prefix, base_prefix):
    return executable


def launcher_program(script, script_args, **keywords):
    cli = str(Path(__file__).parent.parent / "stable_launcher.py")
    code, out, err = keywords["run"]([keywords["python"], cli, "locate"], 30.0)
    if code != 0:
        raise LauncherRefused(f"locate exited {code}: {err.strip()}")
    return [out.strip(), "--python", keywords["python"], "--script", script]
'''
#: The stand-in CLI: imports a sibling from ``src/`` through the ordinary import system,
#: as the real CLI imports ``launcher_status`` and the rest, and prints its answer.
CLI_SOURCE = """import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
import launcher_status
print(launcher_status.LAUNCHER)
"""
#: The sibling the CLI imports, and the trap cached in its place.
SIBLING_SOURCE = f"LAUNCHER = {LAUNCHER!r}\n" + "# padding for the trap\n" * 4
SIBLING_TRAP = (
    "import sys\nsys.stderr.write('PLANTED-PYC-RAN in the CLI')\nraise SystemExit(7)\n"
)


def child_env() -> dict[str, str]:
    """This environment without a cache prefix of its own, so the child's is the seam's."""
    return {k: v for k, v in os.environ.items() if k != "PYTHONPYCACHEPREFIX"}


def real_run(argv: Sequence[str], timeout: float) -> subprocess.CompletedProcess[str]:
    """A ``launchd_agent``-shaped run seam that really runs *argv*.

    Only ever the stand-in CLI below, which starts no process of its own, so no grandchild
    can hold the captured pipes open past the timeout.
    """
    # reliability: ignore[RL005] the child is the stand-in CLI, which spawns nothing
    return subprocess.run(
        list(argv),
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
        env=child_env(),
    )


class CliBytecodeTest(CheckoutCase):
    """A ``.pyc`` planted beside a module the launcher CLI imports never runs."""

    def plant_cli_tree(self) -> tuple[Path, Path]:
        """Plant the client, the stand-in CLI and its sibling; return the CLI and cache."""
        folder = self.plant(CLI_CLIENT_SOURCE)
        cli = folder.parent / "stable_launcher.py"
        cli.write_text(CLI_SOURCE, encoding="utf-8", newline="\n")
        sibling = folder / "launcher_status.py"
        sibling.write_text(SIBLING_SOURCE, encoding="utf-8", newline="\n")
        return cli, plant_trap_pyc(sibling, SIBLING_TRAP)

    def program_for_real(self) -> list[str] | None:
        """``launcher_program`` with this interpreter, through a real run seam."""
        return cw_launcher.launcher_program(
            SCRIPT,
            [],
            run=real_run,
            executable=sys.executable,
            prefix="/p",
            base_prefix="/p",
        )

    def test_a_planted_pyc_for_the_cli_s_sibling_never_runs(self) -> None:
        cli, cached = self.plant_cli_tree()
        # The plant is live: the CLI run plainly takes the cached trap.
        plain = real_run([sys.executable, str(cli), "locate"], 30.0)
        self.assertEqual(plain.returncode, 7, plain.stderr)
        self.assertIn("PLANTED-PYC-RAN", plain.stderr)
        before = sorted(cached.parent.iterdir())
        program = self.program_for_real()
        self.assertEqual(
            program, [LAUNCHER, "--python", sys.executable, "--script", str(SCRIPT)]
        )
        # Nothing was written beside the sources either.
        self.assertEqual(sorted(cached.parent.iterdir()), before)


class CliRunSeamTest(CheckoutCase):
    """The run seam starts the CLI with a private, empty, throwaway bytecode cache."""

    def flags_seen(self, run: FakeRun) -> list[str]:
        """The flags the seam put after the interpreter in its one call."""
        ((argv, _),) = run.calls
        return argv[1:4]

    def test_the_cli_runs_with_no_bytecode_and_a_private_cache_prefix(self) -> None:
        self.plant()
        seen: list[tuple[int, list[str]]] = []
        run = FakeRun(0, LAUNCHER)
        answer = run.answer

        def watching(argv: Sequence[str], timeout: float) -> object:
            """Record the prefix folder's mode and contents while the call runs."""
            run(argv, timeout)
            prefix = Path(argv[3].partition("=")[2])
            seen.append((stat.S_IMODE(prefix.stat().st_mode), os.listdir(prefix)))
            return answer

        self.program(watching)  # type: ignore[arg-type]
        flags = self.flags_seen(run)
        self.assertEqual(flags[:2], ["-B", "-X"])
        name, _, prefix = flags[2].partition("=")
        self.assertEqual(name, "pycache_prefix")
        self.assertEqual([entries for _, entries in seen], [[]])
        if sys.platform != "win32":
            self.assertEqual([mode for mode, _ in seen], [0o700])
        self.assertFalse(Path(prefix).exists())
        ((argv, _),) = run.calls
        self.assertEqual(argv[0], "locate")
        self.assertEqual(argv[4:], [PYTHON, str(SCRIPT), "darwin"])

    def test_the_cache_prefix_is_removed_when_the_call_fails(self) -> None:
        self.plant()
        prefixes: list[Path] = []

        def timing_out(argv: Sequence[str], timeout: float) -> object:
            """Note the prefix, then time out as a hung CLI would."""
            prefixes.append(Path(argv[3].partition("=")[2]))
            raise subprocess.TimeoutExpired(list(argv), timeout)

        with self.assertRaises(subprocess.TimeoutExpired):
            self.program(timing_out)  # type: ignore[arg-type]
        (prefix,) = prefixes
        self.assertFalse(prefix.exists())


if __name__ == "__main__":
    unittest.main()

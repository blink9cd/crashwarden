"""Self-contained example plugin demonstrating crashwarden's plugin API.

Registers one custom report parser (`example-crash`) for `.example-crash` key=value crash
reports. Load it with:

    python crashsieve.py --mode plugins --plugin-dir samples/example_plugin
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final

from cs_read import OverCap, read_capped
from cs_row import Row, Unreadable

#: Header line required at the start of `.example-crash` files.
HEADER: Final = "EXAMPLE-CRASH-V1"
#: Maximum byte size accepted for one `.example-crash` report (64 KiB).
MAX_REPORT_BYTES: Final = 64 * 1024


def _parse_fields(text: str) -> dict[str, str]:
    """Parse `key=value` lines following `HEADER` into a dictionary."""
    fields: dict[str, str] = {}
    for line in text.splitlines()[1:]:
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        fields[key.strip().lower()] = value.strip()
    return fields


@dataclass(frozen=True)
class ExampleCrashParser:
    """Example custom `ReportParserPlugin` for `.example-crash` files."""

    name: str = "example-crash"
    platform: str = "any"
    extensions: tuple[str, ...] = (".example-crash",)
    description: str = "Example key=value crash report parser (.example-crash)"

    def sniff(self, head: bytes) -> bool:
        """Return True when `head` begins with the `EXAMPLE-CRASH-V1` header line."""
        return head.startswith(f"{HEADER}\n".encode())

    def parse(self, path: Path) -> Row | Unreadable:
        """Read and parse `path` without following symlinks, returning a `Row`."""
        try:
            data = read_capped(path, MAX_REPORT_BYTES).data
        except OverCap:
            return Unreadable(str(path), f"report over {MAX_REPORT_BYTES} bytes")
        except OSError as exc:
            return Unreadable(str(path), str(exc))
        text = data.decode("utf-8", errors="replace")
        first_line = text.splitlines()[0] if text else ""
        if first_line != HEADER:
            return Unreadable(str(path), f"missing {HEADER} header")
        fields = _parse_fields(text)
        process = fields.get("process", "")
        if not process:
            return Unreadable(str(path), "missing process field")
        frame = fields.get("frame", "?")
        symbol = frame.split(":", 1)[1] if ":" in frame else ""
        return Row(
            file=str(path),
            time=fields.get("time", ""),
            process=process,
            path=fields.get("path", ""),
            parent="",
            responsible="",
            exception=fields.get("exception", "EXC_EXAMPLE"),
            signal=fields.get("signal", ""),
            subtype="",
            termination="",
            abort=(),
            thread=fields.get("thread", "0"),
            frames=(frame,),
            build=fields.get("build", ""),
            os_version=fields.get("os_version", ""),
            symbols=(symbol,),
        )


@dataclass(frozen=True)
class ExamplePlugin:
    """Example crashwarden plugin registering `ExampleCrashParser`."""

    name: str = "example-plugin"
    platform: str = "any"
    version: str = "0.1.0"
    description: str = "Example plugin registering a custom .example-crash parser"
    parsers: tuple[ExampleCrashParser, ...] = (ExampleCrashParser(),)
    classifiers: tuple[object, ...] = ()
    collectors: tuple[object, ...] = ()


PLUGIN = ExamplePlugin()


def register() -> ExamplePlugin:
    """Entry point invoked by `cs_plugins.load_plugin_dir`."""
    return PLUGIN

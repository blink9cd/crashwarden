"""Built-in macOS crash report plugin for crashwarden.

Exposes the four built-in report parsers (`ips`, `hang`, `minidump`, and `sanitizer`)
delegating to `cs_row`, `cs_dump_row`, and `cs_sanitizer`, plus the built-in
`macos-diagnostic-reports` source collector describing macOS DiagnosticReports folders.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Final

import cs_dump_row
import cs_row
import cs_sanitizer
import cs_sanitizer_text
from cs_row import Row, Unreadable

#: Built-in parser names owned by `MacOSCrashPlugin`.
BUILTIN_PARSER_NAMES: Final = frozenset({"ips", "hang", "minidump", "sanitizer"})


@dataclass(frozen=True)
class IpsReportParser:
    """Built-in parser for Apple JSON crash reports (`.ips`)."""

    name: str = "ips"
    platform: str = "darwin"
    extensions: tuple[str, ...] = (".ips",)
    description: str = "Apple JSON crash report (.ips)"

    def sniff(self, head: bytes) -> bool:
        """Return True when `head` begins with a JSON object."""
        return head.lstrip().startswith(b"{")

    def parse(self, path: Path) -> Row | Unreadable:
        """Parse `path` through `cs_row.read_row`."""
        return cs_row.read_row(path)


@dataclass(frozen=True)
class HangReportParser:
    """Built-in parser for macOS hang reports (`.hang`)."""

    name: str = "hang"
    platform: str = "darwin"
    extensions: tuple[str, ...] = (".hang",)
    description: str = "macOS hang report header (.hang)"

    def sniff(self, head: bytes) -> bool:
        """Return True when `head` contains macOS hang header fields."""
        return b"Date/Time:" in head and b"Command:" in head

    def parse(self, path: Path) -> Row | Unreadable:
        """Parse `path` through `cs_row.hang_row`, converting OS errors to `Unreadable`."""
        try:
            return cs_row.hang_row(path)
        except OSError as exc:
            return Unreadable(str(path), str(exc))


@dataclass(frozen=True)
class MinidumpReportParser:
    """Built-in parser for Crashpad and Breakpad minidumps (`.dmp`)."""

    name: str = "minidump"
    platform: str = "darwin"
    extensions: tuple[str, ...] = (".dmp",)
    description: str = "Crashpad/Breakpad binary minidump (.dmp)"

    def sniff(self, head: bytes) -> bool:
        """Return True when `head` starts with the `MDMP` minidump magic."""
        return head.startswith(b"MDMP")

    def parse(self, path: Path) -> Row | Unreadable:
        """Parse `path` through `cs_dump_row.dump_row`."""
        return cs_dump_row.dump_row(path)


@dataclass(frozen=True)
class SanitizerReportParser:
    """Built-in parser for sanitizer and libFuzzer reports (`.sanitizer`)."""

    name: str = "sanitizer"
    platform: str = "darwin"
    extensions: tuple[str, ...] = (cs_sanitizer.REPORT_SUFFIX,)
    description: str = "AddressSanitizer, UBSan, and libFuzzer report (.sanitizer)"

    def sniff(self, head: bytes) -> bool:
        """Return True when `head` holds a sanitizer report start line."""
        return cs_sanitizer_text.holds_start_line(
            head.decode("utf-8", errors="replace")
        )

    def parse(self, path: Path) -> Row | Unreadable:
        """Parse `path` through `cs_sanitizer.sanitizer_row`."""
        return cs_sanitizer.sanitizer_row(path)


@dataclass(frozen=True)
class MacOSDiagnosticReportsCollector:
    """Built-in source collector for macOS DiagnosticReports directories."""

    name: str = "macos-diagnostic-reports"
    platform: str = "darwin"
    description: str = "macOS DiagnosticReports and Crashpad report directories"

    def discover_dirs(self, home: Path) -> tuple[Path, ...]:
        """Return the four standard macOS DiagnosticReports folders for `home`."""
        user_reports = home / "Library" / "Logs" / "DiagnosticReports"
        system_reports = Path("/Library/Logs/DiagnosticReports")
        return (
            user_reports,
            user_reports / "Retired",
            system_reports,
            system_reports / "Retired",
        )


_BUILTIN_PARSERS: tuple[
    IpsReportParser | HangReportParser | MinidumpReportParser | SanitizerReportParser,
    ...,
] = (
    IpsReportParser(),
    HangReportParser(),
    MinidumpReportParser(),
    SanitizerReportParser(),
)


@dataclass(frozen=True)
class MacOSCrashPlugin:
    """Built-in crashwarden plugin bundling macOS parsers and source collector."""

    name: str = "macos-crash"
    platform: str = "darwin"
    version: str = "1.0.0"
    description: str = (
        "Built-in macOS crash, hang, minidump, and sanitizer parsers and collector"
    )
    parsers: tuple[
        IpsReportParser
        | HangReportParser
        | MinidumpReportParser
        | SanitizerReportParser,
        ...,
    ] = _BUILTIN_PARSERS
    classifiers: tuple[object, ...] = ()
    collectors: tuple[MacOSDiagnosticReportsCollector, ...] = (
        MacOSDiagnosticReportsCollector(),
    )

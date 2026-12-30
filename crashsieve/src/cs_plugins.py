"""Plugin protocols, registry, symlink-safe directory loader, and entry-point discovery.

Third-party extensions (custom report parsers, crash classifiers, or source collectors
for macOS, Linux, or Windows crash formats) implement `CrashwardenPlugin` and expose
either a `register()` callable or a `PLUGIN` attribute. Built-in `MacOSCrashPlugin` is
always registered first.
"""

from __future__ import annotations

import argparse
import importlib.metadata
import itertools
import json
import os
import re
import stat
import sys
import types
from collections.abc import Callable, Iterable, Sequence
from pathlib import Path
from typing import Final, Protocol, TextIO, TypeGuard, TypeVar, runtime_checkable

import atomic_write
import cs_plugin_macos
import stdio_utf8
from cs_row import Row, Unreadable

#: Entry-point group searched by `load_entry_points`.
ENTRY_POINT_GROUP: Final = "crashwarden.plugins"
#: Maximum accepted byte size for a single plugin `.py` file (256 KiB).
MAX_PLUGIN_BYTES: Final = 256 * 1024
_MODULE_COUNTER = itertools.count(1)
_NON_IDENT_RE: Final = re.compile(r"[^A-Za-z0-9_]")
#: Built-in report suffixes reserved for the built-in macOS plugin.
_BUILTIN_EXTENSIONS: Final = frozenset(
    {".ips", ".hang", ".dmp", ".panic", ".sanitizer"}
)
#: Sidecar suffix always reserved (never a standalone report extension).
_SIDECAR_EXTENSION: Final = ".json"
_O_DIR: Final = getattr(os, "O_DIRECTORY", 0)
_O_NOFOLLOW: Final = getattr(os, "O_NOFOLLOW", 0)
#: POSIX directory no-follow open flags (0 where unavailable, e.g. Windows).
_DIR_NOFOLLOW_FLAGS: Final = (_O_DIR | _O_NOFOLLOW) if (_O_DIR and _O_NOFOLLOW) else 0


class PluginError(ValueError):
    """A plugin failed validation, loading, or duplicate-name checks."""


@runtime_checkable
class ReportParserPlugin(Protocol):
    """Protocol for a crash report parser plugin."""

    name: str
    platform: str
    extensions: tuple[str, ...]
    description: str

    def sniff(self, head: bytes) -> bool:
        """Return True when `head` looks like a report handled by this parser."""
        ...

    def parse(self, path: Path) -> Row | Unreadable:
        """Parse the report at `path` into a `Row` or return `Unreadable`."""
        ...


@runtime_checkable
class ClassifierPlugin(Protocol):
    """Protocol for a report classifier plugin."""

    name: str
    platform: str
    description: str

    def classify(self, name: str, prefix: bytes) -> tuple[str, str] | None:
        """Classify a file by `name` and `prefix`, or return None when unknown."""
        ...


@runtime_checkable
class SourceCollectorPlugin(Protocol):
    """Protocol for a crash source directory collector plugin."""

    name: str
    platform: str
    description: str

    def discover_dirs(self, home: Path) -> tuple[Path, ...]:
        """Return candidate crash report directories under or beside `home`."""
        ...


@runtime_checkable
class CrashwardenPlugin(Protocol):
    """Protocol for a top-level crashwarden plugin bundle.

    Optional attributes (`parsers`, `classifiers`, and `collectors`) are validated when
    present and default to empty tuples when omitted.
    """

    name: str
    platform: str
    version: str
    description: str


class _EntryPointLike(Protocol):
    """Minimal subset of `importlib.metadata.EntryPoint` used by `load_entry_points`."""

    name: str

    def load(self) -> object:
        """Load and return the entry point's target object."""
        ...


EntryPointsFn = Callable[..., Iterable[_EntryPointLike]]
_T = TypeVar("_T")


def _require_non_empty(kind: str, name: object) -> str:
    """Validate that `name` is a non-empty string."""
    if not isinstance(name, str) or not name.strip():
        raise PluginError(f"{kind} name must be a non-empty string")
    return name


def _require_str_fields(kind: str, item: object, fields: tuple[str, ...]) -> None:
    """Validate that each named `field` on `item` is a `str`."""
    for field in fields:
        if not isinstance(getattr(item, field, None), str):
            raise PluginError(f"{kind} {field} must be a string")


def _validate_extensions(parser_name: str, raw: object, *, allow_builtin: bool) -> None:
    """Validate a parser's `extensions` sequence before mutating the registry."""
    if (
        isinstance(raw, (str, bytes, bytearray))
        or not isinstance(raw, Sequence)
        or not raw
    ):
        raise PluginError(
            f"parser {parser_name!r} extensions must be a non-empty sequence of strings"
        )
    for ext in raw:
        if (
            not isinstance(ext, str)
            or len(ext) < 2
            or not ext.startswith(".")
            or "/" in ext
            or "\\" in ext
            or any(ch.isspace() for ch in ext)
            or stdio_utf8.spell_unsafe(ext) != ext
        ):
            raise PluginError(f"parser {parser_name!r} has invalid extension: {ext!r}")
        lowered = ext.lower()
        if lowered == _SIDECAR_EXTENSION or (
            not allow_builtin and lowered in _BUILTIN_EXTENSIONS
        ):
            raise PluginError(
                f"parser {parser_name!r} cannot register reserved extension: {ext!r}"
            )


def _is_parser(item: object) -> TypeGuard[ReportParserPlugin]:
    """Return True when `item` conforms to `ReportParserPlugin`."""
    return isinstance(item, ReportParserPlugin)


def _is_classifier(item: object) -> TypeGuard[ClassifierPlugin]:
    """Return True when `item` conforms to `ClassifierPlugin`."""
    return isinstance(item, ClassifierPlugin)


def _is_collector(item: object) -> TypeGuard[SourceCollectorPlugin]:
    """Return True when `item` conforms to `SourceCollectorPlugin`."""
    return isinstance(item, SourceCollectorPlugin)


def _validate_items(
    raw: object,
    *,
    kind: str,
    type_label: str,
    checker: Callable[[object], TypeGuard[_T]],
    existing: dict[str, _T],
) -> list[tuple[str, _T]]:
    """Validate a plugin's optional sequence of items before mutating the registry."""
    if isinstance(raw, (str, bytes, bytearray)) or not isinstance(raw, Sequence):
        raise PluginError(f"{kind} collection must be a tuple or list")
    validated: list[tuple[str, _T]] = []
    seen: set[str] = set()
    for item in raw:
        if not checker(item):
            raise PluginError(f"{kind} entry {item!r} does not conform to {type_label}")
        item_name = _require_non_empty(kind, getattr(item, "name", None))
        _require_str_fields(kind, item, ("platform", "description"))
        if item_name in existing or item_name in seen:
            raise PluginError(f"duplicate {kind} name: {item_name!r}")
        seen.add(item_name)
        validated.append((item_name, item))
    return validated


class PluginRegistry:
    """Validated registry of crashwarden plugins, parsers, classifiers, and collectors."""

    def __init__(self) -> None:
        """Initialize an empty plugin registry."""
        self.plugins: dict[str, CrashwardenPlugin] = {}
        self.parsers: dict[str, ReportParserPlugin] = {}
        self.classifiers: dict[str, ClassifierPlugin] = {}
        self.collectors: dict[str, SourceCollectorPlugin] = {}

    def register(
        self, plugin: object, *, allow_builtin_extensions: bool = False
    ) -> None:
        """Validate `plugin` and register its contributions atomically."""
        if not isinstance(plugin, CrashwardenPlugin):
            raise PluginError(f"{plugin!r} does not conform to CrashwardenPlugin")
        plugin_name = _require_non_empty("plugin", plugin.name)
        _require_str_fields("plugin", plugin, ("platform", "version", "description"))
        if plugin_name in self.plugins:
            raise PluginError(f"duplicate plugin name: {plugin_name!r}")

        parsers = _validate_items(
            getattr(plugin, "parsers", ()),
            kind="parser",
            type_label="ReportParserPlugin",
            checker=_is_parser,
            existing=self.parsers,
        )
        for parser_name, parser in parsers:
            _validate_extensions(
                parser_name, parser.extensions, allow_builtin=allow_builtin_extensions
            )
        classifiers = _validate_items(
            getattr(plugin, "classifiers", ()),
            kind="classifier",
            type_label="ClassifierPlugin",
            checker=_is_classifier,
            existing=self.classifiers,
        )
        collectors = _validate_items(
            getattr(plugin, "collectors", ()),
            kind="collector",
            type_label="SourceCollectorPlugin",
            checker=_is_collector,
            existing=self.collectors,
        )

        self.plugins[plugin_name] = plugin
        self.parsers.update(parsers)
        self.classifiers.update(classifiers)
        self.collectors.update(collectors)

    def to_dict(self) -> dict[str, object]:
        """Return a JSON-serializable summary of all registered components."""
        return {
            "plugins": {
                name: {
                    "platform": plug.platform,
                    "version": plug.version,
                    "description": plug.description,
                }
                for name, plug in sorted(self.plugins.items())
            },
            "parsers": {
                name: {
                    "platform": parser.platform,
                    "extensions": list(parser.extensions),
                    "description": parser.description,
                }
                for name, parser in sorted(self.parsers.items())
            },
            "classifiers": {
                name: {
                    "platform": cls.platform,
                    "description": cls.description,
                }
                for name, cls in sorted(self.classifiers.items())
            },
            "collectors": {
                name: {
                    "platform": col.platform,
                    "description": col.description,
                }
                for name, col in sorted(self.collectors.items())
            },
        }


def _extract_plugin(module: types.ModuleType, path: Path) -> CrashwardenPlugin:
    """Resolve `register()` or `PLUGIN` on `module` and verify `CrashwardenPlugin`."""
    register_fn = getattr(module, "register", None)
    if callable(register_fn):
        try:
            candidate: object = register_fn()
        except Exception as error:  # noqa: BLE001 - wrap arbitrary plugin errors
            raise PluginError(f"plugin {path} register() failed: {error}") from error
    elif hasattr(module, "PLUGIN"):
        candidate = module.PLUGIN
    else:
        raise PluginError(
            f"plugin {path} must define a register() callable or PLUGIN attribute"
        )
    if not isinstance(candidate, CrashwardenPlugin):
        raise PluginError(f"plugin {path} did not return a CrashwardenPlugin")
    return candidate


def _load_plugin_file(path: Path) -> CrashwardenPlugin:
    """Load and validate one regular `.py` plugin file under `MAX_PLUGIN_BYTES`."""
    try:
        # Enforce regular file, no symlink/reparse point, and 256 KiB cap atomically.
        source = atomic_write.read_bytes_nofollow(path, max_bytes=MAX_PLUGIN_BYTES).data
    except (OSError, atomic_write.ReadRefused) as error:
        raise PluginError(f"cannot read plugin {path}: {error}") from error

    safe_stem = _NON_IDENT_RE.sub("_", path.stem)
    module_name = f"_cw_plugin_{next(_MODULE_COUNTER)}_{safe_stem}"
    module = types.ModuleType(module_name)
    module.__file__ = str(path)
    # Register in sys.modules before exec so @dataclass + postponed annotations
    # can resolve cls.__module__ during class creation.
    sys.modules[module_name] = module
    try:
        try:
            code = compile(source, str(path), "exec")
            exec(code, module.__dict__)  # noqa: S102 - execute validated plugin bytes
        except Exception as error:  # noqa: BLE001 - wrap arbitrary plugin load failures
            raise PluginError(f"failed loading plugin {path}: {error}") from error
        return _extract_plugin(module, path)
    except BaseException:
        sys.modules.pop(module_name, None)
        raise


def _open_plugin_dir_names(directory: Path) -> list[str]:
    """List sorted entry names in `directory`, refusing symlinks and reparse points."""
    try:
        info = directory.lstat()
    except OSError as error:
        raise PluginError(f"plugin directory does not exist: {directory}") from error
    if atomic_write.is_link_like(info.st_mode, getattr(info, "st_file_attributes", 0)):
        raise PluginError(f"refusing symlinked plugin directory: {directory}")
    if not stat.S_ISDIR(info.st_mode):
        raise PluginError(f"plugin directory is not a directory: {directory}")
    if sys.platform != "win32" and _DIR_NOFOLLOW_FLAGS:
        flags = os.O_RDONLY | _DIR_NOFOLLOW_FLAGS | getattr(os, "O_CLOEXEC", 0)
        try:
            dir_fd = os.open(directory, flags)
        except OSError as error:
            raise PluginError(
                f"cannot open plugin directory {directory}: {error}"
            ) from error
        try:
            return sorted(os.listdir(dir_fd))
        finally:
            os.close(dir_fd)
    return sorted(os.listdir(directory))


def load_plugin_dir(directory: Path) -> tuple[CrashwardenPlugin, ...]:
    """Discover and load plugins from `directory`, refusing symlinks and oversized files."""
    loaded: list[CrashwardenPlugin] = []
    for name in _open_plugin_dir_names(directory):
        entry = directory / name
        if (
            entry.name.startswith("_")
            or entry.name.startswith("test_")
            or entry.suffix != ".py"
        ):
            continue
        loaded.append(_load_plugin_file(entry))
    return tuple(loaded)


def load_entry_points(
    group: str = ENTRY_POINT_GROUP,
    *,
    entry_points_fn: EntryPointsFn | None = None,
) -> tuple[CrashwardenPlugin, ...]:
    """Load plugins advertised under Python entry-point `group`."""
    finder: EntryPointsFn = (
        importlib.metadata.entry_points if entry_points_fn is None else entry_points_fn
    )
    loaded: list[CrashwardenPlugin] = []
    for ep in sorted(finder(group=group), key=lambda ep: ep.name):
        try:
            obj = ep.load()
            candidate = obj() if callable(obj) else obj
        except Exception as error:  # noqa: BLE001 - wrap arbitrary entry-point errors
            raise PluginError(f"entry point {ep.name!r} failed: {error}") from error
        if not isinstance(candidate, CrashwardenPlugin):
            raise PluginError(
                f"entry point {ep.name!r} did not return a CrashwardenPlugin"
            )
        loaded.append(candidate)
    return tuple(loaded)


def build_registry(
    *,
    plugin_dirs: Sequence[Path] = (),
    include_entry_points: bool = True,
    entry_points_fn: EntryPointsFn | None = None,
) -> PluginRegistry:
    """Build a `PluginRegistry` with the built-in macOS plugin, entry points, and dirs."""
    registry = PluginRegistry()
    registry.register(cs_plugin_macos.MacOSCrashPlugin(), allow_builtin_extensions=True)
    if include_entry_points:
        for plugin in load_entry_points(entry_points_fn=entry_points_fn):
            registry.register(plugin)
    for directory in plugin_dirs:
        for plugin in load_plugin_dir(directory):
            registry.register(plugin)
    return registry


def _shown(text: str) -> str:
    """Escape terminal control sequences and lone surrogates for safe display."""
    return stdio_utf8.spell_unsafe(stdio_utf8.printable(text))


def format_plugins_text(registry: PluginRegistry) -> str:
    """Render `registry` as a concise human-readable text report."""
    lines = ["Plugins:"]
    for name, plug in sorted(registry.plugins.items()):
        lines.append(f"  {name} ({plug.version}, {plug.platform}): {plug.description}")
    lines.append("Parsers:")
    for name, parser in sorted(registry.parsers.items()):
        exts = ", ".join(parser.extensions)
        lines.append(f"  {name} [{parser.platform}] ({exts}): {parser.description}")
    if registry.classifiers:
        lines.append("Classifiers:")
        for name, cls in sorted(registry.classifiers.items()):
            lines.append(f"  {name} [{cls.platform}]: {cls.description}")
    lines.append("Collectors:")
    for name, col in sorted(registry.collectors.items()):
        lines.append(f"  {name} [{col.platform}]: {col.description}")
    return "".join(_shown(line) + "\n" for line in lines)


def format_plugins_json(registry: PluginRegistry) -> str:
    """Render `registry` as sorted, indented JSON ending in a newline."""
    return json.dumps(registry.to_dict(), indent=2, sort_keys=True) + "\n"


def normalize_plugin_dirs(raw: object) -> tuple[Path, ...]:
    """Normalize a `--plugin-dir` CLI value (None, Path, or sequence) to a Path tuple."""
    if raw is None:
        return ()
    if isinstance(raw, Path):
        return (raw,)
    if isinstance(raw, Sequence) and not isinstance(raw, (str, bytes)):
        return tuple(Path(item) for item in raw)
    raise PluginError(
        f"invalid plugin_dir value: {raw!r}"
    )  # pragma: no cover - CLI typing guard


def run_plugins_cli(
    args: argparse.Namespace,
    *,
    out: TextIO | None = None,
    err: TextIO | None = None,
    entry_points_fn: EntryPointsFn | None = None,
) -> int:
    """Execute `--mode plugins [--plugin-dir <dir>] [--format text|json]`."""
    stdout = sys.stdout if out is None else out
    stderr = sys.stderr if err is None else err
    try:
        plugin_dirs = normalize_plugin_dirs(getattr(args, "plugin_dir", None))
        registry = build_registry(
            plugin_dirs=plugin_dirs,
            entry_points_fn=entry_points_fn,
        )
    except PluginError as error:
        stdio_utf8.print_escaped(
            stdio_utf8.spell_unsafe(f"crashsieve: {error}"), stderr
        )
        return 2
    fmt = getattr(args, "format", "text")
    rendered = (
        format_plugins_json(registry)
        if fmt == "json"
        else format_plugins_text(registry)
    )
    stdout.write(rendered)
    return 0

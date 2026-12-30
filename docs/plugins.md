# crashwarden: plugin architecture and extension guide

`crashsieve` uses typed, runtime-checkable plugin protocols (`crashsieve/src/cs_plugins.py`) so
third-party report parsers, crash classifiers, and source collectors (such as custom crash
formats, Linux coredumps, or Windows WER dumps) can be added without modifying the core triage
engine.

## Plugin protocols

Every plugin bundle implements `CrashwardenPlugin` and may contribute any subset of `parsers`,
`classifiers`, and `collectors`. Omitted collections default to empty tuples. All protocols are
`@runtime_checkable` in `crashsieve/src/cs_plugins.py` and validated atomically by
`PluginRegistry.register` before any component is added.

| Protocol | Required attributes and methods | Role |
| --- | --- | --- |
| `CrashwardenPlugin` | `name`, `platform`, `version`, `description` (plus optional `parsers`, `classifiers`, `collectors`) | Top-level bundle registered once by unique name. |
| `ReportParserPlugin` | `name`, `platform`, `extensions`, `description`, `sniff(head) -> bool`, `parse(path) -> Row \| Unreadable` | Recognizes and parses a crash report format into a `cs_row.Row` or `Unreadable`. |
| `ClassifierPlugin` | `name`, `platform`, `description`, `classify(name, prefix) -> tuple[str, str] \| None` | Classifies a report file by filename and leading bytes. |
| `SourceCollectorPlugin` | `name`, `platform`, `description`, `discover_dirs(home) -> tuple[Path, ...]` | Declares candidate crash report directories for a platform or runtime. |

Duplicate names across plugins, parsers, classifiers, or collectors raise `PluginError` without
partially mutating the registry.

## Built-in `macos-crash` plugin

`crashsieve/src/cs_plugin_macos.py` provides `MacOSCrashPlugin` (`name = "macos-crash"`,
`platform = "darwin"`, `version = "1.0.0"`), which `build_registry` always registers first:

- **Parsers:**
  - `ips` (`.ips`): Apple JSON crash report (`cs_row.read_row`).
  - `hang` (`.hang`): macOS hang report header (`cs_row.hang_row`).
  - `minidump` (`.dmp`): Crashpad/Breakpad binary minidump (`cs_dump_row.dump_row`).
  - `sanitizer` (`.sanitizer`): AddressSanitizer, UBSan, and libFuzzer report
    (`cs_sanitizer.sanitizer_row`).
- **Source collector:**
  - `macos-diagnostic-reports`: user and system `DiagnosticReports` and `Retired` folders.

## Discovery and safety bounds

`crashsieve` discovers plugins from two sources in deterministic order:

1. **Python entry points (`crashwarden.plugins`):** Installed packages can advertise a plugin
   object or zero-argument factory callable under the `crashwarden.plugins` entry-point group
   in `pyproject.toml`:

   ```toml
   [project.entry-points."crashwarden.plugins"]
   my-parser = "my_package.plugin:register"
   ```

2. **Plugin directories (`--plugin-dir <dir>`):** Pass `--plugin-dir` (repeatable) to
   `--mode plugins` or `--mode sweep`. `load_plugin_dir` sorts `.py` files alphabetically,
   skips filenames starting with `_` or `test_`, refuses symlinked directories or symlinked
   files, and enforces a 256 KiB per-file limit (`MAX_PLUGIN_BYTES`) via
   `atomic_write.read_bytes_nofollow` before importing. Each module must expose either a
   `register()` callable returning a `CrashwardenPlugin` or a module-level `PLUGIN` attribute.

## Runtime sweep integration

When `--mode sweep` runs with `--plugin-dir <dir>` (or with third-party `crashwarden.plugins`
entry points installed), built-in `.ips`, `.hang`, `.dmp`, `.panic`, and `.sanitizer` handling remains
unchanged. Any custom `ReportParserPlugin` contributes:

- **Directory discovery:** its declared `extensions` are included alongside the five built-in
  suffixes when walking `--path` folders.
- **Direct file sniffing:** a directly named file with an unrecognized suffix is matched
  against custom parser extensions first, then sniffed via `sniff(head)` (read safely without
  following symlinks) before falling back to `.ips`.
- **Safe file reads in parsers:** custom `ReportParserPlugin.parse(path)` implementations must
  read report bytes through `cs_read.read_capped` or `atomic_write.read_bytes_nofollow` so
  symlinks, reparse points, non-regular files, and oversized inputs are refused atomically.
  `cs_sweep` also guards each file with `lstat` and converts unexpected parser or sniffer
  exceptions into `Unreadable` entries rather than aborting the sweep.

## Bundled example plugin walkthrough

`crashsieve/samples/example_plugin/cw_example_plugin.py` is a self-contained plugin that
registers `example-plugin` with one custom parser (`example-crash` for `.example-crash`
reports).

Inspect the built-in and example plugins in text or JSON format:

```bash
python crashsieve/crashsieve.py --mode plugins --plugin-dir crashsieve/samples/example_plugin
python crashsieve/crashsieve.py --mode plugins --plugin-dir crashsieve/samples/example_plugin --format json
```

Run a sweep with the example plugin loaded:

```bash
python crashsieve/crashsieve.py --mode sweep \
  --path "<reports-folder>" \
  --plugin-dir crashsieve/samples/example_plugin
```

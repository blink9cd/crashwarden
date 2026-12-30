# Example crashwarden plugin

This directory contains a self-contained example plugin (`cw_example_plugin.py`) that
demonstrates how custom crash report parsers plug into `crashsieve`.

## What it registers

- **Plugin:** `example-plugin` (version `0.1.0`, platform `any`)
- **Parser:** `example-crash` (`.example-crash`, parses `EXAMPLE-CRASH-V1` key-value reports)

## How to verify it

List built-in and example plugins in text or JSON format:

```bash
python crashsieve.py --mode plugins --plugin-dir samples/example_plugin
python crashsieve.py --mode plugins --plugin-dir samples/example_plugin --format json
```

Create a small `.example-crash` file and sweep it with the plugin loaded:

```bash
mkdir -p /tmp/cw-plugin-demo
cat <<'EOF' > /tmp/cw-plugin-demo/demo.example-crash
EXAMPLE-CRASH-V1
process=demo
time=2026-01-15 10:00:00.0000 +0000
exception=EXC_BAD_ACCESS
signal=SIGSEGV
frame=demo:crash_here
EOF
python crashsieve.py --mode sweep --path /tmp/cw-plugin-demo --plugin-dir samples/example_plugin
```

## Writing your own plugin

1. Create a `.py` file (not starting with `_` or `test_`, at most 256 KiB, and not a
   symlink) inside a plugin directory, or publish a Python package with a
   `crashwarden.plugins` entry point.
2. Expose either a `register()` function returning a `CrashwardenPlugin` object or a
   module-level `PLUGIN` attribute.
3. Implement any subset of `parsers`, `classifiers`, and `collectors` conforming to the
   protocols in `src/cs_plugins.py`.

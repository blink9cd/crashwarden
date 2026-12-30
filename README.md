# crashwarden

**crashwarden** is a 100% local, zero-telemetry macOS crash preservation, deduplication, PII
scrubbing, iOS/tvOS log pull, and native menu-bar triage suite. macOS keeps only a few crash
reports per process and prunes the oldest without notice; crashwarden archives every real crash
before it disappears, groups reports into signatures and bursts, scrubs identifying data before
sharing, and lets you triage everything from a native menu-bar app or local browser page. On
Windows, `crashkeep` and `crashsieve` archive, group, and announce crash dumps ([Windows](#windows)).

![Crashwarden interactive triage window](docs/triage-window.png)

![Crashwarden static sweep report page](docs/sweep-report.png)

## How it works

crashwarden is a suite of six commands, one folder each:

| Command | What it does | Reference |
| --- | --- | --- |
| `crashkeep` | Copies macOS crash reports (`.ips`, `.hang`, `.dmp`) and optional sanitizer inbox logs to an archive via a LaunchAgent before macOS prunes them | [crashkeep/crashkeep.md](crashkeep/crashkeep.md) |
| `devicepull` | Pulls crash logs from paired iPhones, iPads (`idevicecrashreport`, no Developer Mode), and Apple TVs (`xcrun devicectl`) into a folder `crashkeep` watches | [devicepull/devicepull.md](devicepull/devicepull.md) |
| `crashsieve` | Deduplicates crash reports, minidumps, and sanitizer reports into signatures and bursts, tracks verdicts, alerts on new causes, and generates a local `sweep.html` page | [crashsieve/crashsieve.md](crashsieve/crashsieve.md) |
| `ips_scrub` | Strips identifying data from `.ips` reports for bug filing, checks scrubbed files, and writes plain-text bug-report excerpts | [ips_scrub/ips_scrub.md](ips_scrub/ips_scrub.md) |
| `menubar` | Builds, signs, and installs `Crashwarden.app`, a native macOS menu-bar app with an interactive triage window, native notifications, and agent health status | [menubar/menubar.md](menubar/menubar.md) |
| `tray` | Installs and manages the Windows taskbar tray and interactive triage window via `tray_kit` | [tray/tray.md](tray/tray.md) |

Every CLI argument is a named option, and each command's `--help` lists its options with their
defaults.

## Quick start (60-second dry run, zero install)

Try crashwarden right now with Python 3.12 or newer (no LaunchAgents, no Inkscape, no
codesigning setup, and no external packages required).

Sweep the shipped sample reports in your terminal:

```bash
python3.12 crashsieve/crashsieve.py --mode sweep --path crashsieve/samples/reports
```

Or sweep your Mac's current crash reports directly (read-only):

```bash
python3.12 crashsieve/crashsieve.py --mode sweep --path ~/Library/Logs/DiagnosticReports
```

Render a local `sweep.html` triage page outside the repository and open it in your browser:

```bash
mkdir -p /tmp/crashwarden-demo
python3.12 crashsieve/crashsieve.py --mode page --path crashsieve/samples/reports --to /tmp/crashwarden-demo/sweep.html
open /tmp/crashwarden-demo/sweep.html
```

`--mode page` refuses a target inside a git checkout and also writes `waiting.json` beside the
page file.

## Requirements

- **Python 3.12 or newer** (standard library only at run time).
- **macOS** for `devicepull` and `menubar`; **macOS or Windows** for `crashkeep` and for
  `crashsieve`'s agent and notification modes (`install`, `uninstall`, `status`, `enable`,
  `disable`, `alert`, `page`). `crashsieve`'s offline sweep and triage modes and `ips_scrub`
  operate on ordinary files on any platform.
- **For `devicepull`**: `libimobiledevice` (`brew install libimobiledevice`) for iPhone or iPad
  via `idevicecrashreport` (no Developer Mode required); Xcode with a paired device for Apple TV
  via `xcrun devicectl`.
- **For `menubar`**: macOS 14 or newer, the Swift toolchain (Xcode or Command Line Tools),
  `codesign` (included with macOS), and `git` (used to verify signing config and checkout
  location). `menubar/icon/AppIcon.icns` is shipped prebuilt; Inkscape 1.x (along with macOS's
  `sips` and `iconutil`) is only needed if you regenerate the icon from the SVG sources.

## Install

A bare `python3` on macOS is often older than 3.12 (macOS's system Python is 3.9). Check your
interpreter first:

```bash
python3.12 --version
```

Create a virtual environment and install the package metadata (Homebrew and Debian Python
refuse a system-wide `pip install`):

```bash
python3.12 -m venv .venv
.venv/bin/pip install .
```

Run commands with `.venv/bin/python`, or activate the environment in your shell
(`. .venv/bin/activate`) to use bare `python` as shown below. Each script resolves its own
modules from its own location, so commands work from the repository root or any other folder.
All agents share a JSON status contract via `--mode status --format json`
([cw_status/cw_status.md](cw_status/cw_status.md)), which `Crashwarden.app` and any external
client can read.

## Full setup

### 1. Archive macOS crashes (`crashkeep`)

Install `crashkeep`'s LaunchAgent to copy every new crash report into an archive folder you
choose:

```bash
python crashkeep/crashkeep.py --mode install --archive "<archive-folder>"
python crashkeep/crashkeep.py --mode status
```

`install` bakes the script's resolved path and interpreter into the LaunchAgent, so install from
a copy of crashwarden that stays in place. Installed from Homebrew, it uses the formula's stable
`opt` path, so the agent keeps working after `brew upgrade`.

### 2. Track verdicts and alerts (`crashsieve`)

Create a signature store (an empty file is valid; every signature reads as new until you record
a verdict) and run a sweep over your archive:

```bash
mkdir -p "<triage-folder>"
touch "<triage-folder>/signatures.toml"
python crashsieve/crashsieve.py --mode sweep --store "<triage-folder>/signatures.toml"
```

Point `~/.config/crashwarden/crashsieve.toml` at your store so recording a verdict refreshes
the sweep page and menu-bar count immediately:

```bash
mkdir -p ~/.config/crashwarden
```

```toml
store = "<triage-folder>/signatures.toml"
```

Install `crashsieve`'s alert agent so you are notified whenever a new signature, suspect burst,
or grown `open-lead` appears (requires `crashkeep` installed and run at least once):

```bash
python crashsieve/crashsieve.py --mode install --store "<triage-folder>/signatures.toml"
python crashsieve/crashsieve.py --mode status
```

### 3. Pull iPhone, iPad, or Apple TV crashes (`devicepull`)

Connect an iPhone or iPad with a cable, unlock it, and tap Trust (pair an Apple TV in Xcode
instead). Then choose **Add device…** below **Settings** in the menu-bar app (step 4), or run:

```bash
python devicepull/devicepull.py --mode add-device
```

Either one finds the device, adds it to `devicepull`'s config, installs its daily LaunchAgent
when it is not installed, and starts the first pull. `crashkeep` needs no change for a new
device: its LaunchAgent already watches the folder these reports land in. (One installed
before `crashkeep` watched that folder needs a single reinstall, which its `--mode status`
asks for.)

To rename, remove, or pull devices, use the app's Devices panel or the modes in
[devicepull/devicepull.md](devicepull/devicepull.md), which also covers copying into a folder
of your own.

### 4. Menu-bar app (`Crashwarden.app`)

Install `Crashwarden.app` after `crashkeep` and `crashsieve` so it monitors their agents:

```bash
python menubar/menubar.py --mode install
python menubar/menubar.py --mode status
```

`install` builds `Crashwarden.app` from `menubar/app/`, signs and verifies it, installs it into
`~/Applications/`, writes settings in `~/Library/Application Support/crashwarden/menubar/`, and
loads LaunchAgent `local.crashwarden.menubar` to start it at login.

What `Crashwarden.app` provides:

- **Menu-bar status**: shows the count of signatures waiting for triage and the health of
  `crashkeep`, `crashsieve`, and `devicepull` (once a device is added), plus toggles to switch
  each agent or device off and on.
- **Interactive triage window**: open waiting reports directly inside `Crashwarden.app` to
  record verdicts into your signature store, scrub and copy bug-report excerpts, and approve
  newly discovered Crashpad folders into `crashkeep`.
- **Devices**: add, rename, remove, and pull iPhones, iPads, and Apple TVs in the window's
  Devices panel, which says in plain words what to do when a copy fails.
- **Native notifications**: alerts are delivered via `Crashwarden.app` using
  `UNUserNotificationCenter` once notification permission is granted; clicking a notification
  opens the in-app triage window directly.

The app opens no network connections itself; its "Check for new crashes now" action triggers
`devicepull`'s agent. Use `--mode disable` / `--mode enable` to toggle login startup, and
`--mode uninstall` to unload the agent while keeping the app and its settings. See
[menubar/menubar.md](menubar/menubar.md) for every mode and setting.

#### Signing identity (optional)

When `~/.config/swift_gate/signing.toml` is absent, `menubar` automatically falls back to an
ad-hoc signature (`-`), so local builds and installs work out of the box with no certificate
setup.

Because an ad-hoc signature ties macOS launch constraints to the exact binary bytes, macOS may
treat a future rebuild as a new program (`install` warns when this applies). For a persistent
signing identity across rebuilds (using a free Apple Development certificate from Xcode, a
Developer ID certificate, or a trusted self-made certificate from Keychain Access), list your
identities and create `~/.config/swift_gate/signing.toml` outside any git checkout:

```bash
mkdir -p ~/.config/swift_gate
security find-identity -v -p codesigning
```

```toml
identity = "Apple Development: Example (ABCDE12345)"
```

To build and sign into a staging folder without installing, pass `--out` and `--sign`:

```bash
python menubar/menubar.py --mode build --out "<build-folder>" --sign
```

See [swift_gate/swift_gate.md](swift_gate/swift_gate.md) for the full signing rules.

### 5. Keep sanitizer reports (optional)

Set `inbox` in `~/.config/crashkeep/config.toml` and reinstall `crashkeep`, then point your
sanitizer's `log_path` into that folder:

```bash
ASAN_OPTIONS="log_path=$HOME/sanitizer_inbox/mytool" ./mytool
```

`crashsieve` computes deterministic signatures for AddressSanitizer, UndefinedBehaviorSanitizer,
and libFuzzer reports ([crashsieve/sanitizer-reports.md](crashsieve/sanitizer-reports.md)).
`crashsieve --mode capture` refuses sanitizer reports because they contain home-folder paths and
no sanitizer scrubber exists yet.

### 6. Scrub before sharing (`ips_scrub`)

Before attaching an `.ips` report to a bug report, scrub it and verify the result:

```bash
python ips_scrub/ips_scrub.py --mode scrub --ips "<report>.ips" --out "<scrubbed>.ips"
python ips_scrub/ips_scrub.py --mode check --ips "<scrubbed>.ips"
```

Review the scrubbed file before filing: free-text fields that are kept (such as exception
messages or thread names) remain as written.

## Windows

`crashkeep` and `crashsieve` run as two Task Scheduler tasks, as you, with no administrator
rights. In PowerShell, from a copy of crashwarden that stays in place:

```powershell
py -3 crashkeep\crashkeep.py --mode install
New-Item -ItemType Directory "<triage-folder>"
New-Item -ItemType File "<triage-folder>\signatures.toml"
py -3 crashsieve\crashsieve.py --mode install --store "<triage-folder>\signatures.toml"
```

Both start a first run. After that `crashkeep` collects every hour, and `crashsieve` sorts and
announces what is new once a day and after every run that kept something. Copies go to
`%LOCALAPPDATA%\crashwarden\archive` unless you name another folder inside your profile with
`--archive`. Nothing there is ever deleted for you.

Windows saves few crash dumps until it is told to. This writes a script that tells it, and one
that undoes it, and prints how to run them as administrator. crashwarden never runs either:

```powershell
py -3 crashkeep\crashkeep.py --mode windows-setup
```

Check on both tasks with `--mode status`, and remove one with `--mode uninstall`, which keeps the
archive. Run the undo script first if you ran the setup script.

What to know:

- Only dumps (`.dmp`) are collected, whole up to 64 MiB: user-mode crash dumps, plus kernel
  minidumps and live kernel dumps (`%SystemRoot%\Minidump` and `%SystemRoot%\LiveKernelReports`)
  once `windows-setup` grants read access. Full kernel memory dumps (`%SystemRoot%\MEMORY.DMP`)
  are excluded. A larger user-mode dump gives an excerpt with the exception, the modules, and the
  crashing thread; hangs and programs that turn Windows Error Reporting off are not covered.
- A dump holds memory of the program that crashed, and `ips_scrub` does not read dumps. Treat each
  one as private.

[crashkeep/crashkeep.md](crashkeep/crashkeep.md) (*On Windows*),
[crashsieve/crashsieve.md](crashsieve/crashsieve.md) (*Alerts on Windows*), and
[tray/tray.md](tray/tray.md) say the rest.

## Samples

Five of the six commands ship a `samples/` folder of invented inputs (never real reports) with
runnable walkthroughs and expected output (`tray` manages Windows Task Scheduler registration
and settings rather than transforming inputs; see
[tray_kit/samples/README.md](tray_kit/samples/README.md) for the tray contract samples):

- [crashkeep/samples/README.md](crashkeep/samples/README.md): archives sample crash and
  sanitizer reports without touching system folders or launchd.
- [devicepull/samples/README.md](devicepull/samples/README.md): flattens nested sample device
  logs and toggles device entries without a real device or launchd.
- [crashsieve/samples/README.md](crashsieve/samples/README.md): sweeps sample `.ips`, `.hang`,
  `.dmp`, and sanitizer reports, builds a ledger, and renders the sample sweep page.
- [crashsieve/samples/example_plugin/README.md](crashsieve/samples/example_plugin/README.md):
  loads a custom `.example-crash` report parser via `--mode plugins` and `--mode sweep --plugin-dir`
  (see [docs/plugins.md](docs/plugins.md)).
- [ips_scrub/samples/README.md](ips_scrub/samples/README.md): scrubs a sample report, writes a
  plain-text excerpt, and checks the unscrubbed original.
- [menubar/samples/README.md](menubar/samples/README.md): runs `menubar` status against sample
  settings and waiting lists without building or loading an agent.

## Tests

Install the `test` extra into your virtual environment to add Hypothesis and `mypy`:

```bash
.venv/bin/pip install '.[test]'
```

Run every Python test suite from the repository root:

```bash
failed=""
for suite in */test_*.py; do
  python "$suite" || failed="$failed $suite"
done
echo "failed:${failed:- none}"
```

Tests run against temporary folders with launchd and notification seams mocked, so they never
read your crash reports, load an agent, or post notifications. On macOS, `swift_gate`'s test
builds a small temporary Swift package (using SwiftPM caches under `~/.swiftpm` and
`~/Library/Caches/org.swift.swiftpm`), and `signed_app`'s icon test runs only when Inkscape,
`sips`, and `iconutil` are installed.

Run the Swift test suites on macOS:

```bash
(cd menubar/app && swift test)
(cd menubar_kit/swift && swift test)
(cd page_app_kit/app && swift test)
```

Or run them through `swift_gate` with coverage verification:

```bash
python swift_gate/swift_gate.py --path menubar/app
python swift_gate/swift_gate.py --path menubar_kit/swift
python swift_gate/swift_gate.py --path page_app_kit/app
```

Run `mypy` one top-level folder at a time (running over the repository root fails on duplicate
test helper module names):

```bash
failed=""
for suite in */test_*.py; do
  folder="${suite%%/*}"
  python -m mypy "$folder" || failed="$failed $folder"
done
echo "failed:${failed:- none}"
```

Generated directories (`build/`, `crashwarden.egg-info/`, `.hypothesis/`, `.mypy_cache/`,
`menubar/app/.build/`, `menubar_kit/swift/.build/`, and `page_app_kit/app/.build/`) are safe to
delete at any time.

## License

GNU Affero General Public License v3.0 or later; see `LICENSE`. The release version is defined
in `pyproject.toml`, and `export-record.json` records the version and SHA-256 checksum of every
shipped file.

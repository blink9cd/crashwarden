# crashwarden

crashwarden keeps, triages, and scrubs macOS crash reports. macOS keeps only a few reports
per process and deletes the oldest without notice; crashwarden copies each real crash out
before that happens, groups the copies into known and new causes, and removes identifying
data from a report before it is shared. Everything runs on your own Mac, and nothing it
reads or writes is sent anywhere.

It is a suite of five commands, one folder each:

| Command | What it does | Its reference |
| --- | --- | --- |
| `crashkeep` | Copies each real crash report to an archive folder before macOS prunes it, from a LaunchAgent that runs whenever a report folder changes; also keeps the AddressSanitizer, UndefinedBehaviorSanitizer, and libFuzzer reports written into an optional inbox folder | [crashkeep/crashkeep.md](crashkeep/crashkeep.md) |
| `devicepull` | Copies each configured device's crash logs, flat, into a folder crashkeep watches; an iPhone or iPad needs no Developer Mode with `route = "idevicecrashreport"` (libimobiledevice), and an Apple TV works when paired | [devicepull/devicepull.md](devicepull/devicepull.md) |
| `crashsieve` | Reads crash reports, minidumps, and sanitizer reports; prints one row per report, grouped into signatures and bursts, marks the signatures your store already knows, records each verdict, freezes a signature's reports as evidence, notifies you about new signatures, and writes a local sweep page to read them in a browser | [crashsieve/crashsieve.md](crashsieve/crashsieve.md) |
| `ips_scrub` | Scrubs an `.ips` report so it can be attached to a bug report, checks a scrubbed one, and writes a plain-text excerpt of it | [ips_scrub/ips_scrub.md](ips_scrub/ips_scrub.md) |
| `menubar` | Builds, signs, and installs Crashwarden.app, a menu-bar app that shows how many crashes wait for a look and the health of crashkeep's, crashsieve's, and devicepull's agents, and starts it at login from a LaunchAgent; also checks it, and switches it off and on | [menubar/menubar.md](menubar/menubar.md) |

This page is the front door. Each command's reference covers its every option, file, and
exit code.

## Requirements

- Python 3.12 or newer.
- macOS for crashkeep, and for crashsieve's `install`, `uninstall`, `status`, `enable`,
  `disable`, `alert`, and `page` modes, which load, switch, and read LaunchAgents through
  `launchctl` and post notifications through `osascript`. crashsieve's other modes read
  reports from any folder you name with `--path`, and ips_scrub reads and writes ordinary
  files.
- For devicepull, macOS, and each device's route: an iPhone or iPad copied through
  `idevicecrashreport` needs libimobiledevice (`brew install libimobiledevice`) and no
  Developer Mode; an Apple TV, copied through `xcrun devicectl`, needs Xcode installed and
  the device paired with this Mac in Xcode.
- For menubar, macOS 14 or newer and the Swift toolchain, from Xcode or its Command Line
  Tools, which builds the app and runs its Swift tests. Its `install`, and
  `build --sign`, also need `codesign`, which is part of macOS itself, and a codesign
  identity (*The signing identity*, below).
- For menubar's `build` and `install`, Inkscape 1.x, which renders Crashwarden.app's
  icon, found through the `INKSCAPE` variable, then `PATH`, then the standard app bundle;
  `sips` and `iconutil` are part of macOS.
- git, for menubar's `install` and `build --sign`. Both ask git whether the signing file
  sits inside a git checkout, and refuse one (*The signing identity*, below); `install`
  also asks whether its own folder is a linked git worktree, and refuses one. A copy that
  is not a git checkout at all, an unpacked archive for example, may run `install`: git's
  own "not a git repository" answer counts as outside. Without git, both refuse.
- Nothing else at run time: the commands use the standard library only.

## Install

A bare `python3` is often older than 3.12 (macOS's own is 3.9). Check the interpreter you
will use first:

```bash
python3.12 --version
```

If that command is missing, or prints a release older than 3.12, install a newer Python
(from python.org, or your package manager's `python3.12` or later) and use its name in
place of `python3.12` below. Install into a virtual environment, because Homebrew and
Debian Python refuse a system-wide `pip install`:

```bash
python3.12 -m venv .venv
# shellcheck source=/dev/null # the activate script exists only once the line above has run
source .venv/bin/activate
pip install .
```

The `# shellcheck source=/dev/null` line is read only by ShellCheck, when it checks this
page's shell snippets: it says the `activate` script cannot be followed before it exists.
In your shell it is an ordinary comment, so copying it does nothing.

Inside the active virtual environment, `python` is that interpreter, which is the one every
command below, and every command in each command's reference, uses. In a new shell, run
`source .venv/bin/activate` again first. Installing adds no code to the environment and no
command named after the suite: run each command by its script's path, such as
`python crashsieve/crashsieve.py`.
Each script finds its own modules and the shared libraries from its own location, so the
commands below work from the repository's root folder, or from any other.

The commands import a few small libraries, each vendored whole at the top of this
repository with its own tests and doc: `stdio_utf8`, `help_formatter`, `atomic_write`,
`run_lock`, `bounded_run`, `os_schedule_gen`, and `launchd_agent`. `live_pid_guard` ships
for `bounded_run`'s tests. Each has its reference beside it, for example
[bounded_run/bounded_run.md](bounded_run/bounded_run.md) and
[launchd_agent/launchd_agent.md](launchd_agent/launchd_agent.md). Beside the commands,
`cw_launcher` decides how crashkeep's, crashsieve's, and devicepull's agents are started; a
published copy always installs the direct form, in which the interpreter that ran install
runs the script ([cw_launcher/cw_launcher.md](cw_launcher/cw_launcher.md)). `cw_status`,
also beside the commands, is the shared status JSON that crashkeep, crashsieve, and
devicepull print with `--mode status --format json`, and menubar prints in the same shape
through `menubar_kit` ([cw_status/cw_status.md](cw_status/cw_status.md)). That JSON,
crashsieve's `waiting.json`, and devicepull's `--mode set-device` are what the menu-bar app
reads and runs, and any other client program may use them the same way.

menubar builds its app with `signed_app`, which holds the steps to bundle, sign, verify,
and install an app, and ships whole so the build runs here as it does at its source.
`signed_app` imports the signing-setting reader and redaction from `swift_gate`, so
`swift_gate` ships whole too; it is also the gate that runs the app's Swift tests at their
coverage bar (*Tests*, below). With it come the libraries its modules import:
`pyproject_config`, which reads its settings from `pyproject.toml`; `venv_prune`, which
tells a virtual environment's folder apart from source; and `nested_checkout`, which
finds the top of another git checkout. `tool_subdirs` ships because `pyproject_config`'s
suite imports it. `inkscape_locate` ships because `signed_app`'s icon step imports it,
and menubar's build runs Inkscape to render Crashwarden.app's icon. Each has its reference
beside it, for example [signed_app/signed_app.md](signed_app/signed_app.md).

menubar runs its build, install, status, and switch steps through `menubar_kit`, a small
kit for a menu-bar app's command line, which ships whole with its tests, its doc, and its
own Swift package, `menubar_kit/swift`, that the app's package depends on for its process
runner, file watch, clock, and window fit
([menubar_kit/menubar_kit.md](menubar_kit/menubar_kit.md)).

### The signing identity

menubar's `install`, and its `build` mode with `--sign`, sign Crashwarden.app with a
codesign identity named in `~/.config/swift_gate/signing.toml`. `build` requires `--out`,
the folder it assembles the app in, which must not already hold a Crashwarden.app:

```bash
python menubar/menubar.py --mode build --out "<build-folder>" --sign
```

The only other reader is swift_gate run with `--sign`, which, after a passing run, signs
and verifies a copy of each executable the run built:

```bash
python swift_gate/swift_gate.py --path menubar/app --sign
```

The other commands, the samples, the tests (run as *Tests* below shows), and `build`
without `--sign` need no identity. Without the file, `install` refuses and names the file
to write.

Any identity `codesign --sign` accepts works, and two need no paid Apple Developer
membership: an Apple Development certificate, which Xcode makes for a free Apple
account, and a self-made code-signing certificate, which Keychain Access's Certificate
Assistant can create. A self-made certificate is not trusted until you say so: open it
in Keychain Access, and under Trust set Code Signing to Always Trust, or the list below
leaves it out (`-v` lists valid identities only). Make the folder, and list the
identities in your keychain:

```bash
mkdir -p ~/.config/swift_gate
security find-identity -v -p codesigning
```

Then write the file with one key, the identity's name as that list quotes it, or its
40-character SHA-1 hash:

```toml
identity = "Apple Development: Example (ABCDE12345)"
```

`identity = "-"`, codesign's ad hoc signature, needs no certificate at all, but it ties
the app to its exact bytes rather than to a certificate, so macOS may treat every
rebuilt app as a new program. When launchd keys the login agent's launch constraint on
the app's bytes rather than on its signing identity and team, `install` prints a warning
that the next rebuild's app may not launch, and names the cure: a team signing identity,
an Apple Development or Developer ID certificate, set before running `install` again. An
ad hoc signature leaves the constraint keyed that way, and so may a self-made
certificate, which carries no team. A one-word identity is never shown, so for `"-"` too
`build --sign` reports `signed and verified with <identity>…`; to confirm an ad hoc
signature, run `codesign -dv` on the bundle, which prints `Signature=adhoc` for one.

The file must sit outside every git checkout: if your home folder or `~/.config` is
itself one (a dotfiles repository, say), `install` refuses it. The identity is never
printed in full. [swift_gate/swift_gate.md](swift_gate/swift_gate.md), *Signing*, has
the file's full rules.

## Quick start

Keep every crash report from now on, in an archive folder you choose:

```bash
python crashkeep/crashkeep.py --mode install --archive "<archive-folder>"
python crashkeep/crashkeep.py --mode status
```

Install bakes the script's resolved path and the interpreter that ran it into the agent,
so install from a copy of crashwarden that stays where it is. Then triage what the archive
holds, against a store of known signatures. An empty file is a valid store with no
entries, so every signature reads as new until you record a verdict:

```bash
mkdir -p "<triage-folder>"
touch "<triage-folder>/signatures.toml"
python crashsieve/crashsieve.py --mode sweep --store "<triage-folder>/signatures.toml"
```

Name that store in crashsieve's config, `~/.config/crashwarden/crashsieve.toml`, so that
recording a verdict refreshes the sweep page and the menu bar's count at once. Without it,
`record` writes the store, leaves the page as it was, and says how to set this. Make the
folder:

```bash
mkdir -p ~/.config/crashwarden
```

Then write the file with one key, the store's full path:

```toml
store = "<triage-folder>/signatures.toml"
```

Without `--path`, a sweep reads crashkeep's archive. To sweep reports before crashkeep is
installed, or any others, name a report file or folder with `--path`, once for each:

```bash
python crashsieve/crashsieve.py --mode sweep --path ~/Library/Logs/DiagnosticReports --store "<triage-folder>/signatures.toml"
```

To be notified when a new signature, a suspect burst, or an open lead (a signature you
marked `open-lead`) with new reports appears, install crashsieve's alert agent. It needs
the store file above to exist and crashkeep to be installed with its default state folder
and to have run once (its agent runs at load), since it runs each time crashkeep finishes a
run; like crashkeep's, install it from a copy that stays where it is:

```bash
python crashsieve/crashsieve.py --mode install --store "<triage-folder>/signatures.toml"
python crashsieve/crashsieve.py --mode status
```

To take in the crash logs of an iPhone, an iPad, or an Apple TV that never syncs with
Finder, write devicepull's config (its reference gives the format: each device's identifier
and the folder its logs land in, its `destination`, which must already exist, since
devicepull never creates it). Then name each of those folders under `sources` in crashkeep's
config, `~/.config/crashkeep/config.toml`, which its install wrote. That key replaces
crashkeep's four default report folders rather than adding to them, so list those four
again beside yours, as crashkeep's reference shows ("Reports from an iPhone or an Apple
TV"), and run crashkeep's `--mode install` again, which needs no `--archive` now, so its
agent watches the new list.
Last, install devicepull's daily agent, again from a copy that stays where it is:

```bash
python devicepull/devicepull.py --mode install
python devicepull/devicepull.py --mode status
```

To see the count of crashes waiting for a look, and each agent's health, in the menu bar,
install the menu-bar app once the signing identity above is set. It shows the health of
the agents above, so install them first:

```bash
python menubar/menubar.py --mode install
python menubar/menubar.py --mode status
```

`install` builds Crashwarden.app from the Swift package under `menubar/app/`, signs and
verifies it, puts it in `~/Library/Application Support/crashwarden/menubar/`, writes its
settings beside it, and loads a LaunchAgent, labeled `local.crashwarden.menubar`, with its
plist in `~/Library/LaunchAgents/`, that starts it at once and at every login. SwiftPM
keeps its own caches in your user account, in `~/.swiftpm` and
`~/Library/Caches/org.swift.swiftpm`, whatever `HOME` is set to, so a build reads and
writes there too. It refuses to run unless crashkeep's and crashsieve's folders sit
beside menubar's, as they do here, and it refuses a linked git worktree. Run it with the
virtual environment active, from a copy that stays where it is: the app runs each
agent's `--mode status --format json` under the interpreter `install` ran under, and its
settings name each script by path. devicepull gets a health row only when its config exists at
install. Quit keeps the app closed until the next login; `--mode disable` and
`--mode enable` switch its login agent off and on, and `--mode uninstall` unloads the
agent and keeps the app and its settings. The app itself opens no network connection;
its "Check for new crashes now" action starts devicepull's agent, which reaches your
devices as its daily run does.
[menubar/menubar.md](menubar/menubar.md) covers every mode, the settings, and what the
app shows.

To keep sanitizer reports too, name an `inbox` folder in crashkeep's config and install
again; a sanitized program then needs no code of its own, only its sanitizer's `log_path`
option pointing into the inbox, here for a program `mytool` and an inbox at
`~/sanitizer_inbox`:

```bash
ASAN_OPTIONS="log_path=$HOME/sanitizer_inbox/mytool" ./mytool
```

crashsieve signs each report by a published rule
([crashsieve/sanitizer-reports.md](crashsieve/sanitizer-reports.md)), so a producer that
deduplicates its own findings can compute the same signature without this code.
`crashsieve --mode capture` refuses a sanitizer report: it carries home-folder paths, and no
scrubber reads it yet.

Before attaching a report to a bug report, scrub it and check the result:

```bash
python ips_scrub/ips_scrub.py --mode scrub --ips "<report>.ips" --out "<scrubbed>.ips"
python ips_scrub/ips_scrub.py --mode check --ips "<scrubbed>.ips"
```

Read the scrubbed output before filing it: free text in the fields the scrub keeps, such as
an exception message or a thread name, is kept as it was written.

Every argument is a named option, and each command's `--help` lists its options with their
defaults.

## Samples

Each command ships a `samples/` folder of invented inputs, never real reports, with the
commands to run on them from that command's folder and what they must print:

- [crashkeep/samples/README.md](crashkeep/samples/README.md) runs crashkeep over six
  reports and a five-file sanitizer inbox, keeping seven files and skipping four, without
  touching the system's report folders or launchd.
- [devicepull/samples/README.md](devicepull/samples/README.md) flattens an invented nested
  copy of a device's crash logs into a folder, as a run does, without a device, `devicectl`,
  or launchd, and switches two invented devices off in a copy of a config with
  `--mode set-device`, keeping its comments.
- [crashsieve/samples/README.md](crashsieve/samples/README.md) sweeps five reports and an
  unreadable file against a one-entry store, regenerates a sample ledger, and runs the
  session check. Its optional alert command posts one real macOS notification. It also
  sweeps two minidumps it writes, reads a sanitizer report with its sidecar, and writes
  the sweep page for invented inputs to a file you open in a browser.
- [ips_scrub/samples/README.md](ips_scrub/samples/README.md) scrubs a demo report, writes
  its excerpt, and checks the unscrubbed original.
- [menubar/samples/README.md](menubar/samples/README.md) runs menubar's `status`, in both
  forms, as a user who has never installed the app, without building, signing, or loading
  anything, beside invented settings and waiting lists of the kind the app reads.

## Tests

Install the `test` extra into the same virtual environment, which adds the test-only
tools: Hypothesis and the `mypy` type checker.

```bash
pip install '.[test]'
```

Each command's folder, and each vendored library's folder, has one test file that runs
that folder's whole suite. This loop, run from the repository's root folder, runs them all
and lists any that failed:

```bash
failed=""
for suite in */test_*.py; do
  python "$suite" || failed="$failed $suite"
done
echo "failed:${failed:- none}"
```

Temporary folders stand in for the report folders, the archive, and the state, and
launchd and the notifier are replaced, so no test reads your reports, loads an agent, or
shows a notification. The few live tests that do are skipped unless you opt in, as each
command's reference describes. Two other live tests run by default wherever their tools
are found, each in a temporary folder: swift_gate's, skipped off macOS or without `swift`
on `PATH`, builds and tests a small Swift package for real, so it reads and writes
SwiftPM's caches (*Quick start*, above); and signed_app's icon test, skipped unless
Inkscape (found as `inkscape_locate` finds it: the `INKSCAPE` variable, `PATH`, or
`/Applications/Inkscape.app`), `sips`, and `iconutil` are all present, renders an icon
with them, and Inkscape writes its own folders under `~/Library` as it runs.

`pip install .` leaves `build/` and `crashwarden.egg-info/` beside the sources, and the
tests and type checks on this page leave `.hypothesis/`, `.mypy_cache/`,
`menubar/app/.build/`, and `menubar_kit/swift/.build/`. Each is safe to delete, and none
changes what the test loop above or the mypy loop below reports.

Some comments are markers read by the author's own linters and coverage setup, which do not
ship here: `# reliability: ignore[...]`, `# pragma: only-on win32` or `posix`,
`# fuzz-target`, and `# import-alone:`. Nothing in this repository reads them; the
`# shellcheck source=/dev/null` line in the install steps is one too (*Install*, above).
`.swiftlint.yml`, at the top, is the same kind of file: the SwiftLint rule set the author's
Swift linter applies to menubar's app and the kit's package, which no command on this page
runs.

menubar's app and the kit each have their own tests, in Swift, run from their packages on
macOS:

```bash
(cd menubar/app && swift test)
(cd menubar_kit/swift && swift test)
```

`swift_gate` runs them with the bar the repository holds them to, 100% region coverage of
the app's tested core, apart from its live layer and its executable:

```bash
python swift_gate/swift_gate.py --path menubar/app
```

and the kit's package to the same bar, apart from its views and live seams:

```bash
python swift_gate/swift_gate.py --path menubar_kit/swift
```

To type-check, run mypy, which the `test` extra installs, over one top-level folder at a
time from the repository's root folder. Never run it over the root itself: several
vendored libraries ship test files of the same name, such as `_fixtures.py` and
`test_cli.py`, so a run over the root refuses them as duplicate modules. Each folder with
Python code has a `test_*.py` at its top, so this loop runs it over every one:

```bash
failed=""
for suite in */test_*.py; do
  folder="${suite%%/*}"
  python -m mypy "$folder" || failed="$failed $folder"
done
echo "failed:${failed:- none}"
```

## The export record

`export-record.json` is written by the export tool that built this repository from its
author's source tree. It records the name, the version, the source commit, and the SHA-256
of every file, so the files here can be checked against what was built. Nothing reads it
when a command runs. This command, run from the repository's root folder, names every file
the record lists that is missing or differs from it:

```bash
python -c 'import hashlib, json, pathlib; files = json.loads(pathlib.Path("export-record.json").read_text())["files"]; bad = [n for n, h in files.items() if not pathlib.Path(n).is_file() or "sha256:" + hashlib.sha256(pathlib.Path(n).read_bytes()).hexdigest() != h]; print("files that differ:", " ".join(bad) or "none")'
```

## License

GNU Affero General Public License v3.0 or later; see `LICENSE`. The version is the one
`pyproject.toml` names.

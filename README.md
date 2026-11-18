# crashwarden

crashwarden keeps, triages, and scrubs macOS crash reports. macOS keeps only a few reports
per process and deletes the oldest without notice; crashwarden copies each real crash out
before that happens, groups the copies into known and new causes, and removes identifying
data from a report before it is shared. Everything runs on your own Mac, and nothing it
reads or writes is sent anywhere.

It is a suite of three commands, one folder each:

| Command | What it does | Its reference |
| --- | --- | --- |
| `crashkeep` | Copies each real crash report to an archive folder before macOS prunes it, from a LaunchAgent that runs whenever a report folder changes | [crashkeep/crashkeep.md](crashkeep/crashkeep.md) |
| `crashsieve` | Prints one row per report, grouped into signatures and bursts, marks the signatures your store already knows, records each verdict, freezes a signature's reports as evidence, and notifies you about new signatures | [crashsieve/crashsieve.md](crashsieve/crashsieve.md) |
| `ips_scrub` | Scrubs an `.ips` report so it can be attached to a bug report, checks a scrubbed one, and writes a plain-text excerpt of it | [ips_scrub/ips_scrub.md](ips_scrub/ips_scrub.md) |

This page is the front door. Each command's reference covers its every option, file, and
exit code.

## Requirements

- Python 3.12 or newer.
- macOS for crashkeep, and for crashsieve's `install`, `uninstall`, `status`, and `alert`
  modes, which load and read LaunchAgents through `launchctl` and post notifications
  through `osascript`. crashsieve's other modes read reports from any folder you name with
  `--path`, and ips_scrub reads and writes ordinary files.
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
[launchd_agent/launchd_agent.md](launchd_agent/launchd_agent.md).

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

To be notified when a new signature, a suspect burst, or an open lead (a signature you
marked `open-lead`) with new reports appears, install crashsieve's alert agent. It needs
the store file above to exist and crashkeep to be installed with its default state folder
and to have run once (its agent runs at load), since it runs each time crashkeep finishes a
run; like crashkeep's, install it from a copy that stays where it is:

```bash
python crashsieve/crashsieve.py --mode install --store "<triage-folder>/signatures.toml"
python crashsieve/crashsieve.py --mode status
```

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

Each command ships a `samples/` folder of invented reports, never real ones, with the
commands to run on them from that command's folder and what they must print:

- [crashkeep/samples/README.md](crashkeep/samples/README.md) runs crashkeep over five
  reports, keeping two and skipping three, without touching the system's report folders or
  launchd.
- [crashsieve/samples/README.md](crashsieve/samples/README.md) sweeps five reports and an
  unreadable file against a one-entry store, regenerates a sample ledger, and runs the
  session check. Its last, optional command runs an alert, which posts one real macOS
  notification.
- [ips_scrub/samples/README.md](ips_scrub/samples/README.md) scrubs a demo report, writes
  its excerpt, and checks the unscrubbed original.

## Tests

Install the `test` extra into the same virtual environment, which adds the test-only
tools, Hypothesis and the `mypy` type checker:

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
command's reference describes.

Some comments are markers read by the author's own linters and coverage setup, which do not
ship here: `# reliability: ignore[...]`, `# pragma: only-on win32` or `posix`,
`# fuzz-target`, and `# import-alone:`. Nothing in this repository reads them.

To type-check, run mypy, which the `test` extra installs, from the repository's root
folder:

```bash
python -m mypy .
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

GNU Affero General Public License v3.0 or later; see `LICENSE`. This is version 0.1.0.

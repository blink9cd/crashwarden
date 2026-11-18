# crashkeep

Copy macOS crash reports to an archive folder before the system prunes them.

## Why it exists

macOS keeps a limited number of crash reports per process name and deletes the oldest when
new ones arrive, with no notice and no copy kept anywhere. A crash reproduced a few times in a
row can remove the very reports that showed it first. crashkeep copies each real crash report
out of the system's folders within seconds of it being written, and keeps every copy until you
delete it yourself.

## What it watches

By default, the four folders macOS writes crash reports to:

| Folder | Holds |
| --- | --- |
| `~/Library/Logs/DiagnosticReports` | your own processes' reports |
| `~/Library/Logs/DiagnosticReports/Retired` | those already submitted to Apple |
| `/Library/Logs/DiagnosticReports` | system-wide reports |
| `/Library/Logs/DiagnosticReports/Retired` | system-wide reports already submitted |

The system folder is readable without root on an administrator account. A folder that does
not exist is treated as empty; one that exists but cannot be read is recorded, never fatal,
and `--mode status` reports it. The `sources` key in the config replaces the list.

### Reports from an iPhone or an Apple TV

crashkeep reads only regular files directly inside a source, never its subfolders, so a
device's reports must first land flat in a folder on the Mac. Name that folder in `sources`
beside the four defaults, which the key replaces rather than extends:

```toml
archive = "~/<archive folder>"
sources = [
  "~/Library/Logs/DiagnosticReports",
  "~/Library/Logs/DiagnosticReports/Retired",
  "/Library/Logs/DiagnosticReports",
  "/Library/Logs/DiagnosticReports/Retired",
  "~/Library/Logs/CrashReporter/MobileDevice/<device name>",
  "~/<device crash logs folder>",
]
```

- **iPhone or iPad:** syncing the device with Finder copies its reports, flat, into
  `~/Library/Logs/CrashReporter/MobileDevice/<device name>/`. Name that folder as a source;
  each sync then brings new reports in.
- **Apple TV, or a device that does not sync:** with Xcode installed and the device paired,
  copy its crash-log domain into a folder of your own by hand:

  ```bash
  xcrun devicectl list devices
  xcrun devicectl device copy from --device "<device identifier>" --domain-type systemCrashLogs --source . --destination "$HOME/<device crash logs folder>"
  ```

  The first command prints each paired device's identifier; use the identifier rather than
  the name when two devices share a name. The Mac must reach the device on the network, which
  a VPN can prevent. Nothing schedules this copy: run it again when you want newer reports.

Install again after changing `sources` so the agent watches the new list.

## What counts as a real crash

- An `.ips` file whose first-line JSON header has `bug_type` `309` and whose body does not
  set `isSimulated`. That leaves out memory-pressure records (`JetsamEvent`, `bug_type` `298`)
  and simulated faults (`ExcUserFault_*`), which share the extension.
- A `.hang` file: a frozen app. It has no `.ips` header, so it is matched by its extension.
- Nothing else. `.diag` resource telemetry and anything unparsable are skipped and counted.

Only a bounded prefix of each `.ips` is read, enough for the header and the `isSimulated`
key, so a huge or hostile file cannot make a run read without limit. A file whose name alone
decides it is never opened. Every read, the prefix and the copy, refuses a symbolic link or
anything but a regular file at the name, even one put there after the folder was listed, and
never waits on a named pipe; the copy reads at most 64 MiB, failing a larger file. Each refusal
fails that file only.

## Where copies go

Each copy goes to `<archive folder>/<YYYY-MM>/<original name>`, where the month comes from
the report's modification time. A copy is written to a temporary file beside its destination
and renamed into place, keeping the report's modification time, with mode `0600` because
reports carry personal data. It is then read back and its SHA-256 compared with the source's;
a mismatch removes the copy, counts a failure, and the next run tries again.

A same-named copy with the same content is counted as already kept. One with different
content is left alone, and the new copy takes a numeric suffix (`<name>.1.ips`), so nothing is
ever overwritten.

**Nothing is ever deleted**: not a source report, not an archived copy. A growing archive is
reported by `--mode status` past `warn_size_mb`, which is also how a crash loop gets noticed.

## When it runs

`--mode install` loads a user LaunchAgent (label `local.crashkeep`) that runs `--mode run`:

- whenever a watched folder changes (`WatchPaths`, set to each source that exists at install);
- when it is loaded, at install and at each login (`RunAtLoad`);
- once a day at noon, for anything a sleeping Mac's missed trigger left behind.

A `ThrottleInterval` of 30 seconds bounds how often a crash loop can start it. A run holds a
lock in the state folder, so two runs never copy at once; a run that finds the lock held exits
`0`: the holder takes the new report if it lists the folders after this trigger fired, and
otherwise the next trigger picks the report up. Every trigger is a full run, and a run with
nothing new copies nothing, so there is no "only if due" option.

Install bakes the absolute path of the interpreter running it into the agent, so launchd's
minimal `PATH` cannot pick another Python. The agent's own output goes to `agent.log` in the
state folder.

## Options

| Option | Default | Meaning |
| --- | --- | --- |
| `--mode` | required | `run`, `status`, `install`, or `uninstall` |
| `--config` | `$XDG_CONFIG_HOME/crashkeep/config.toml`, else `$HOME/.config/crashkeep/config.toml` | the config file |
| `--state` | `$XDG_STATE_HOME/crashkeep`, else `$HOME/.local/state/crashkeep` | the state folder: the last run's record and the lock |
| `--archive` | none | install only: the folder copies go to, written into a new config |

`--archive` with any other mode is a usage error (exit `2`).

## The config file

TOML, with three keys. A path starting `~/` is under your home folder; any other relative path
is relative to the config file's own folder.

| Key | Required | Meaning |
| --- | --- | --- |
| `archive` | yes | the folder copies go to; it may not be a source or inside one |
| `sources` | no | the folders to watch, replacing the four defaults above |
| `warn_size_mb` | no | the archive size, in MB, past which status needs attention; default 500 |

No folder on any one machine is a default for `archive`: you choose it at install.

## Install, check and remove

`python` in the commands below is Python 3.12 or later, such as the virtual environment the
suite's README sets up; run them from this folder. Install once, naming the archive folder:

```bash
python crashkeep.py --mode install --archive "<archive folder>"
```

This writes the config (mode `0600`) when there is none, creates the archive and state
folders, and loads the agent, which runs at once to take in the reports present now. The
archive is checked before the config is written, so a refused one (inside a source, or a name
with a control character) leaves no config behind. With a config already present,
`--archive` may be left out; given, it must name the config's own archive, and changing it is
an edit to the config. Install refuses when none of the sources exists, since there would be
nothing to watch. Running install again replaces the loaded agent, which is how to pick up a
changed source list or a moved interpreter.

Check health:

```bash
python crashkeep.py --mode status
```

Status judges the agent by its label, `local.crashkeep`, which is the same for every copy,
so a user account has one installed copy: installing a second copy replaces the first's
agent and plist, and status then reports on the second.

Remove the agent:

```bash
python crashkeep.py --mode uninstall
```

Uninstall removes the agent and its plist only: the config, the state, and every archived
copy are kept. Delete them by hand when you no longer want them.

## Exit codes

`--mode run`:

- `0`: every report found was kept, already kept or skipped, or another run held the lock.
- `1`: at least one report failed to copy; each failure is one line on stderr, with any
  control character in a file name spelled out (`\x1b`), and the next run tries it again.
- `2`: no config or an invalid one, or the state folder could not be written.

`--mode status`:

- `0`: installed, the last run kept everything, every source was readable, and the archive
  is at or under `warn_size_mb`.
- `1`: needs attention, one line per reason: the last run failed to keep a report, a source
  could not be read, the archive is over `warn_size_mb`, launchd's answer was unknown, the
  config is invalid, the last-run record cannot be read or is malformed (the next run
  replaces it), or the last run's finish time is older than three days or cannot be read as
  a time. A run that fails before it records (its interpreter gone, its state folder
  unwritable, or one hung holding the lock) leaves the old record standing, so its age is
  how status sees runs failing. Every line has its control characters spelled out
  (`\x1b`), a record an earlier version wrote included.
- `2`: not installed (no config, or no loaded agent) or no recorded run yet: no `last.json`
  at all, as opposed to a malformed one.

`--mode install` and `--mode uninstall`:

- `0`: done, confirmed by launchd.
- `2`: refused or failed: no archive for a new config, an archive the config refuses or
  that differs from the config's, nothing to watch, launchd not settling, or a write that
  failed. The reason is one line on stderr.

## Files

| Path | What |
| --- | --- |
| `$HOME/Library/LaunchAgents/local.crashkeep.plist` | the agent, written by install, removed by uninstall |
| `<state folder>/last.json` | the last run's counts and failure lines, read by status |
| `<state folder>/run.lock` | the run lock |
| `<state folder>/agent.log` | the agent's output |

## Personal data

Crash reports carry personal data: paths, process names, sometimes more. crashkeep copies
them as they are, privately (mode `0600`; folders it creates are `0700`, while an archive
folder that already exists keeps its mode), and never sends them anywhere.
Scrubbing a report before sharing it is the job of the suite's `ips_scrub` command, not this
one.

## Samples

`samples/` runs crashkeep over five invented reports; [samples/README.md](samples/README.md)
gives the command and [samples/expected.md](samples/expected.md) the result.

## Tests

```bash
python -m unittest -v test_crashkeep
```

Run from this folder. Temporary folders stand in for the report folders and the archive, and
launchd's calls are replaced, so no test reads the real report folders. One opt-in live test
(`CRASHKEEP_LIVE=1`, macOS only) installs a throwaway agent watching a temporary folder and
always removes it; without that variable it is skipped, and no test touches the real launchd.

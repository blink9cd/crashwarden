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

### Crashpad folders, found on every run

Apps built on Chromium or Electron carry Crashpad, a crash reporter that writes its own
minidumps (`.dmp`) into a folder named `Crashpad` wherever the app chooses, and macOS records
some of those crashes nowhere else. Each app picks its own place, so crashkeep does not list
them: every run and every install looks under `~/Library/Application Support` for a folder
named `Crashpad` (in any case) up to three levels down, so
`<vendor>/<app>/<version>/Crashpad` is found and one level deeper is not. Of each one found,
its `completed` and `pending` folders, those that exist, are added to the sources after the
configured ones; `new` holds dumps still being written and is never a source. No link is
followed: a linked `Library` or `Application Support` finds nothing, and neither does a linked
folder below them or a `completed` or `pending` that is itself a link. Apple's own data
stores are passed over before anything else, by name alone: neither listed, looked into,
nor recorded. They are Contacts, call history, FaceTime, usage history, device backups and
similar stores at fixed paths below Application Support (`APPLE_DATA_STORES` in
`ck_discover.py`), plus any data vault (a folder whose name ends `.dv`) at any level. macOS
closes them to the agent, none holds crash reports, and skipping them keeps them unsearched
whatever grants the agent is later given. An app's own folder of the same name at another
path is searched as usual. Any other folder this user cannot list is passed over, since
it belongs to another program, but not silently: the run records its path, relative to
Application Support, in `last.json`'s `unlisted`, and status names it in the discovery
note (*Exit codes*, below). Only the path is recorded; nothing inside such a folder is read,
and nothing read from inside any discovered folder is ever recorded. A folder that
vanishes between being found and being listed is not recorded.
Each run also records every crash folder it found, in `discovered`. A crash folder whose name
below Application Support holds a control character (NUL included) or DEL is dropped, neither
kept from nor recorded: the record and the agent's plist both refuse such a name, and any
process running as you could create one to make every record read back malformed.
The record's size is bounded for the same reason: a crash folder that cannot be listed
(mode 000, say) is one line on stderr and in the record, and any process running as you
could plant thousands of them. A record keeps a capped number of unreadable-source lines
and of failure lines, each with an exact count of the rest, and a capped number of folder
names. Each entry is bounded by size as well, at 1 KiB as JSON: a longer line is clipped
and ends `[clipped]`, and a longer folder name (a name near the 255-byte limit costs six
JSON bytes per control character or two-byte character) is left out of the record and
counted in `discovered_more` or `unlisted_more`, as are the names past the cap. A folder
left out of `discovered` is still a source, so its dumps are still kept. The caps times the
entry bound stay under the 1 MiB the reader accepts, which a test derives; a record that
would still pass it is not written, as a backstop: the run says so and exits `2`, and the
previous record stays.

Every discovered folder keeps only `.dmp` files. Anything else in it, a `.ips`, a `.hang`,
Firefox's `.extra` sidecar (which can hold URLs), or any other file, is skipped unread and
counted as skipped. A folder named in `sources` keeps its usual behavior, even when discovery
would also have found it, and a source you configure by hand is taken as configured even
inside a browser's folder.

A browser's folder is never searched like an app's, because its profiles hold browsing data.
Its crash dumps are kept, though, for the crashes alone, under this privacy rule, which the
suite holds itself to:

> crashkeep may copy the `.dmp` files from a browser's own crash folders, and crashsieve may
> read their header, exception record, and module list to sign them. Nothing else in the
> suite reads, opens, or uses them, in the browser's folder or in the archive.

Skipping browsers outright was the rejected alternative: it would lose browser crashes that
macOS records nowhere else.

A folder is a browser's when its path under Application Support is in `BROWSER_FOLDERS`,
when its own name, at any level, contains one of the words in `BROWSER_MARKER_WORDS`, or when
it holds, directly inside it, one of the names in `BROWSER_LAYOUT_NAMES` (all three in
`src/ck_discover.py`): `Profiles` or `profiles.ini`, as Firefox and the browsers built on it
keep, or `Local State` or `User Data`, as Chromium and the browsers built on it keep. The
layout is checked by looking each name up before the folder is listed, so a fork or a new
browser whose name holds no marker word is still never searched. All three err on purpose
toward treating a folder as a browser's, since searching a browser's profile is what the
rule forbids; a browser with none of these names and none of that layout is searched like
an app, so it is not caught until it is added. Inside a browser's folder crashkeep looks only at
the crash folders in `BROWSER_CRASH_FOLDERS`: `Crashpad/completed`, `Crashpad/pending`, and
Firefox's `Crash Reports/pending`. It checks them in the browser's folder itself and, only when
that holds none of them, in each of its immediate subfolders (Brave keeps its under
`Brave-Browser`, Arc under `User Data`). A browser folder whose `Crashpad` holds neither
`completed` nor `pending` counts as having none of its own, an accepted edge: its immediate
subfolders' fixed crash paths are then checked, by `lstat`, never listed. It never goes further
down, never lists a profile folder, and follows no link. An archived browser dump is an
ordinary copy: private at mode `0600`, and backed up wherever the archive is backed up.

The agent's `WatchPaths` holds the configured folders that existed at install, the folders
install's own discovery found, and every folder the last run recorded as `discovered`. A
recorded folder is watched without checking it exists: the run that recorded it ran as the
agent, with the agent's privacy grants, while install, run from a terminal, may not even be
allowed to look, and launchd watches with its own rights. A Crashpad folder an app creates
later is still kept by the daily run (each run discovers afresh), but changes in it start no
run until the next install; until then status names it as one needs-attention line (*The
config file*, below). A last-run record that is malformed or cannot be read is one warning
line on stderr, and install then watches the configured and discovered folders only. A
recorded `discovered` name holding a control character (NUL included) or DEL makes the
record malformed, since the plist could not carry it. Set `discover_crashpad = false` in the
config to turn discovery off; install then watches no recorded folder either.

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
  a VPN can prevent. To make this copy daily and unattended, use `devicepull`
  ([devicepull.md](../devicepull/devicepull.md)), which also flattens the device's
  subfolders; it copies an iPhone or iPad through `idevicecrashreport`, with no Developer Mode.

Install again after changing `sources` so the agent watches the new list.

### Sanitizer reports from an inbox

A program built with AddressSanitizer, UndefinedBehaviorSanitizer, or libFuzzer prints its
report and leaves no macOS crash report, so crashkeep can keep such reports only when they
are written into a folder of their own: the inbox, named by the optional `inbox` key. With
no `inbox` crashkeep behaves exactly as without this section. The inbox is not a `sources`
entry, since a source keeps only `.ips`, `.hang`, and `.dmp` files; it may not be the
archive, inside it, or a source. Install creates it (mode `0700`) when missing and watches
it, and status reports an edit to `inbox` since install as it reports one to `sources`.

**Writing into it.** A sanitized program needs no code: start it with
`ASAN_OPTIONS=log_path=<inbox>/<program name>` (or `UBSAN_OPTIONS`), and the sanitizer
writes `<program name>.<pid>` there. A producer writing reports deliberately names each
`<name>.sanitizer`, with an optional JSON sidecar `<name>.sanitizer.json`; it writes the
sidecar first and the report second, each through a temporary file renamed into place, so
the report's arrival is the commit. A producer stages each temporary file under a name
starting `.` in the inbox, as the shared `atomic_write` does (`.<name>.<token>.partial`),
and crashkeep never reads or counts a file so named, Finder's `.DS_Store` included. The
report format, the sidecar's keys, and how a report is signed are crashsieve's contract,
`sanitizer-reports.md` in crashsieve's folder; crashkeep reads neither the frames nor the
sidecar.

**What a run keeps.** The regular files directly inside the inbox, but for dot-named ones,
read as every source file is read (no link followed, no named pipe waited on), and never
deleted:

| File | Kept when | Archived as |
| --- | --- | --- |
| a report: any file not ending `.json` | its text, read whole, holds a start line and, after it, a line starting `SUMMARY:` | `<name>.sanitizer`, or `<name>` when it already ends `.sanitizer` |
| a sidecar: `<report name>.json` | its report is kept, or already kept, in this run | the report's archived name plus `.json` |
| a claim: `<name>.claim.json` | on first sight, as it is (it is never parsed), never deleted, and never taken for a sidecar; its format is crashsieve's, in the "Claims" section of crashsieve's companion doc | its own name, in the month folder of its own modification time |

- A start line is one holding `ERROR: <tool>Sanitizer:`, `ERROR: libFuzzer:`, or
  `runtime error:`. crashkeep looks for a start line and a `SUMMARY:` line only, over the
  bytes it read for the copy, and the copy is those bytes unchanged.
- **A report still being written waits.** `log_path` writes as the program prints, and a
  change event can start a run mid-write. A file with a start line and no `SUMMARY:` line
  yet is counted as **waiting**, not failed, and the event its last write raises starts the
  run that keeps it. One still waiting 24 hours after its last change is kept as it is, so
  a producer killed mid-report is not lost.
- A file with no start line is skipped and counted, as an `.ips` that is not a crash is.
- **A sidecar follows its report**: into the report's month folder (the month of the
  report's modification time), named after the report's archived name, numeric suffix
  included (`<stem>.1.sanitizer.json`), so the pair can never split. A sidecar whose report
  waits waits with it; one whose report is absent or skipped is skipped; a sidecar is never
  kept alone.
- **A rewritten sidecar or claim is skipped.** A different file already at a sidecar's or
  claim's archived name (a producer wrote it again after it was kept, say) stays as it is,
  and the new one is skipped and counted: never overwritten, never given a suffix of its
  own, and never a failure, which would fail every later run. A claim over the sidecar cap
  fails, as below.
- A report over 4 MiB or over 65,536 lines, or a sidecar or claim over 64 KiB, fails loudly (exit
  `1`, status needs attention) until it is moved, as an over-cap minidump does. Both report
  caps are the contract's, so crashkeep never keeps a report crashsieve would refuse for
  its size, and the line count is taken from the bytes before any line is split out.
- Copies are written as every copy is: temporary file, rename, read-back SHA-256, mode
  `0600`, and a numeric suffix rather than overwriting a different same-named copy.
- An inbox file gone before it is read counts as pruned, as a source file does, though
  nothing in macOS prunes the inbox: there "pruned" means only that it was gone before it
  was read.

## What counts as a real crash

- An `.ips` file whose first-line JSON header has `bug_type` `309` and whose body does not
  set `isSimulated`. That leaves out memory-pressure records (`JetsamEvent`, `bug_type` `298`)
  and simulated faults (`ExcUserFault_*`), which share the extension.
- A `.hang` file: a frozen app. It has no `.ips` header, so it is matched by its extension.
- A `.dmp` file: a minidump, written by Crashpad, Breakpad, or another reporter. It is kept
  by its name alone and never read, so a simulated or test dump is kept too: crashkeep stays a
  copier with no binary parser in it, and crashsieve sets such dumps apart when it reads the
  archive.
- In the inbox only, a sanitizer report: a start line and a `SUMMARY:` line, or a start line
  left unfinished for 24 hours (*Sanitizer reports from an inbox*, above).
- Nothing else. `.diag` resource telemetry and anything unparsable are skipped and counted.

Only a bounded prefix of each `.ips` is read, enough for the header and the `isSimulated`
key, so a huge or hostile file cannot make a run read without limit. A file whose name alone
decides it is never opened. Every read, the prefix and the copy, refuses a symbolic link or
anything but a regular file at the name, even one put there after the folder was listed, and
never waits on a named pipe; the copy reads at most 64 MiB, failing a larger file. Each refusal
fails that file only.

A known limit: a minidump over that 64 MiB cap is never kept, and fails loudly on every run
(exit `1`, and status needs attention) until it is moved or the cap is raised. No minidump
seen in testing came near it; the largest was under 3 MB.

### Crashes no system report records

crashkeep can keep only what macOS writes, and an app's own embedded crash reporter can stop
macOS writing anything. ReportCrash writes the report when it is told about the crash through
the `EXC_CORPSE_NOTIFY` exception, so a reporter hides crashes when it claims that exception, or
when it catches the fault and ends the process with a clean exit instead of letting the signal
kill it. Read from each library's source (default branches, 2026-11-23):

| Library | What it does after a crash | Hides crashes |
| --- | --- | --- |
| Crashpad (Chromium, Electron apps) | claims `EXC_CRASH`, which arrives after the signal; forwards to ReportCrash by default | only when an app turns forwarding off (Electron's `ignoreSystemCrashHandler: true`) |
| sentry-cocoa | replies `KERN_FAILURE`, then re-raises the signal | no |
| PLCrashReporter, App Center | replies `KERN_FAILURE`, then re-raises the signal | no |
| Breakpad.framework | `_exit` after writing its minidump, while `BreakpadSendAndExit` keeps its default | **yes** |

None of them claims `EXC_CORPSE_NOTIFY`. An app that bundles Breakpad.framework with that
default leaves no system report, only its own minidump (`.dmp`); VLC is one. crashkeep keeps
those minidumps once the folder they are written to is a configured source, so name VLC's
crash folder in `sources` to keep its crashes. A Crashpad app's dumps need no configuration:
its folders are discovered (*Crashpad folders, found on every run*, above). A reporter that is
not one of these stock libraries is unclassified.

Each copy goes to `<archive folder>/<YYYY-MM>/<original name>`, where the month comes from
the report's modification time. A modification time no calendar month holds (past year 9999,
or not a number, which a volume other than APFS can carry) fails that report alone, naming
the error, and the run goes on. A copy is written to a temporary file beside its destination
and renamed into place, keeping the report's modification time, with mode `0600` because
reports carry personal data. It is then read back and its SHA-256 compared with the source's;
a mismatch removes the copy, counts a failure, and the next run tries again.

A same-named copy with the same content is counted as already kept. One with different
content is left alone, and the new copy takes a numeric suffix (`<name>.1.ips`), so nothing is
ever overwritten.

macOS prunes old reports on its own schedule, so a file the run listed can be gone by the time
it is read, at the prefix read or the copy's. That file is counted as **pruned**, not failed:
it adds no failure line, does not make the run exit `1`, and does not make `--mode status`
need attention. Any other error reading it is still a failure. A report already read is kept
whole even if macOS prunes it during the copy, because the copy is written from the bytes
already read, through the temporary file renamed into place.

**Nothing is ever deleted**: not a source report, not an archived copy. A growing archive is
reported by `--mode status` past `warn_size_mb`, which is also how a crash loop gets noticed.

## When it runs

`--mode install` loads a user LaunchAgent (label `local.crashkeep`) that runs `--mode run`:

- whenever a watched folder changes (`WatchPaths`, set to each source that exists at install,
  the inbox when one is configured, and each folder the last run discovered);
- when it is loaded, at install and at each login (`RunAtLoad`);
- once a day, at noon unless the config's `daily_at` names another time, for anything a
  sleeping Mac's missed trigger left behind.

A `ThrottleInterval` of 30 seconds bounds how often a crash loop can start it. A run holds a
lock in the state folder, so two runs never copy at once; a run that finds the lock held exits
`0`: the holder takes the new report if it lists the folders after this trigger fired, and
otherwise the next trigger picks the report up. Every trigger is a full run, and a run with
nothing new copies nothing, so there is no "only if due" option.

Install bakes the absolute path of the interpreter running it into the agent, so launchd's
minimal `PATH` cannot pick another Python. The agent's own output goes to `agent.log` in the
state folder. When the tree also holds the stable launcher (the author's source tree does; a
published copy does not), install starts the agent through it instead, or refuses at exit
`2` while it is unhealthy ([cw_launcher.md](../cw_launcher/cw_launcher.md)); a published
copy always installs the direct form. The plist, in either form, names Crashwarden.app (`local.crashwarden.menubar`) through `AssociatedBundleIdentifiers`, so System Settings' Login Items lists the agent under that app.

## Options

| Option | Default | Meaning |
| --- | --- | --- |
| `--mode` | required | `run`, `status`, `install`, `uninstall`, `enable`, or `disable` |
| `--config` | `$XDG_CONFIG_HOME/crashkeep/config.toml`, else `$HOME/.config/crashkeep/config.toml` | the config file |
| `--state` | `$XDG_STATE_HOME/crashkeep`, else `$HOME/.local/state/crashkeep` | the state folder: the last run's record and the lock |
| `--archive` | none | install only: the folder copies go to, written into a new config |
| `--format` | `table` | status only: `table`, lines for a person, or `json`, one JSON object for a program |

`--archive` with any other mode is a usage error (exit `2`), and so is `--format json` with
any mode but `status`.

## The config file

TOML, with six keys. A path starting `~/` is under your home folder; any other relative path
is relative to the config file's own folder.

| Key | Required | Meaning |
| --- | --- | --- |
| `archive` | yes | the folder copies go to; it may not be a source or inside one |
| `sources` | no | the folders to watch, replacing the four defaults above |
| `warn_size_mb` | no | the archive size, in MB, past which status needs attention; default 500 |
| `discover_crashpad` | no | `true` or `false`: whether each run and install also finds the Crashpad folders under Application Support; default `true` |
| `daily_at` | no | the daily run's time, `"HH:MM"` on a 24-hour clock with two digits each, such as `"06:30"`; default `"12:00"`. Anything else fails the config load |
| `inbox` | no | the folder sanitizer reports are written into (*Sanitizer reports from an inbox*); it may not be the archive, inside it, or a source. Unset means no inbox |

`archive` has no default: you choose it at install.

`sources`, `inbox`, and `daily_at` are baked into the agent's plist at install, so an edit
to any of them takes effect only when install runs again. Until then `--mode status` needs
attention, with one line naming the time, the watched folders, or the inbox. The time is
compared with the installed plist. The folders cannot be: the plist watches only the folders
that existed at install, plus the discovered Crashpad ones, so it cannot tell an edit from a
folder appearing. Install therefore also writes an install record, `installed.json` in the
state folder, once the agent is installed: the config's `sources` exactly as configured
(resolved, before discovery and before dropping missing folders), the `daily_at` it
installed, and the `inbox` as resolved, or `null` for none. Status compares the config's
`sources` with that record, and any difference, an added, removed, or reordered entry, is
the folder line. So a folder created after install, by macOS or an app, is never drift,
while one created and then added to `sources` is. The `inbox` is compared the same way: one
added, removed, or changed since install is one line; a record written before the key
existed reads as no inbox, which no earlier install watched. An agent installed before the
record existed has none: status then compares the time only and says nothing about folders,
and the first reinstall writes the record. A record that cannot be read is one
needs-attention line.

The install record also names, as `discovered`, every discovered folder install put in
`WatchPaths` (its own discovery's first, then the last run's), relative to Application
Support, at most `MAX_DISCOVERY_KEPT` of them, a name over the 1 KiB entry bound left out
(the run record's own caps, so a folder that record leaves out is never reported missing). Status
compares the last run record's `discovered` with it, never a discovery of its own: a folder a
run found that the install record lacks is one needs-attention line naming each such folder
(`a run discovered N crash folder(s) the installed agent does not watch: ...; reinstall it`),
until a reinstall watches it. A discovered folder gone since install is no line, and an install
record written before this key existed (no `discovered`) compares nothing until the next
reinstall writes one.

## Install, check, and remove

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
an edit to the config. With an `inbox` configured, install creates it (mode `0700`) when it
is missing; one that exists keeps its mode. Install refuses when none of the sources exists
and no inbox is configured, since there would be nothing to watch. Running install again
replaces the loaded agent, which is how to pick up a changed source list or a moved
interpreter. An install also switches the agent back on.

Check health:

```bash
python crashkeep.py --mode status
```

For a program, such as a menu-bar app, `--format json` prints the same verdict as one line
of JSON instead, built by the shared `cw_status` report, with the same exit code:
each line a healthy status shows becomes a `status` row, and each line of a failing one a
reason, `needs attention` for exit `1` and `cannot judge` for exit `2`. The discovery note,
when there is one, is a `discovery` row whatever the exit code. When `last.json` records at
least one archived source report (`archive_total > 0`), a `saved` row carries the pruning
summary (`D deleted, R retired of T`, or `R retired of T` after an incomplete run), including
when the agent is switched off (read best-effort without writing). The object's keys are those
[cw_status.md](../cw_status/cw_status.md) lists.

```bash
python crashkeep.py --mode status --format json
```

Status judges the agent by its label, `local.crashkeep`, which is the same for every copy,
so a user account has one installed copy: installing a second copy replaces the first's
agent and plist, and status then reports on the second.

Status only reads, and must never write: crashsieve's sweep page runs it on every alert
run, and the alert agent wakes on crashkeep's `last.json`, so a status that rewrote it
would loop. `test_ck_status.py` pins this, in both formats: every file status can see
comes out byte-identical, with the same mtime.

Remove the agent:

```bash
python crashkeep.py --mode uninstall
```

Uninstall removes the agent and its plist only: the config, the state, and every archived
copy are kept. Delete them by hand when you no longer want them.

Switch the installed agent off, and back on, without a reinstall:

```bash
python crashkeep.py --mode disable
python crashkeep.py --mode enable
```

Disable writes launchd's own override record (`launchctl disable`), which survives a login,
then unloads the agent and waits for launchd to confirm both; the plist stays where install
put it. Enable clears the record and loads that plist again. Enabling or disabling an agent
that was never installed, or was uninstalled, is refused before launchctl runs: there is no
agent to switch, and enabling one is an install. Neither reads the config, so
a config that would not load never blocks a switch. Each prints one outcome line on
stdout, on failure too (`crashkeep: switched off`, `crashkeep: switched on`, or
`crashkeep: could not switch off: <reason>`), since a client such as a menu-bar app may
show stdout alone; a failure also prints its reason on stderr.

While the agent is switched off, `--mode status` exits `0` with the one line
`off (switched off)`, and `--format json` gives the verdict `off` with that summary and no
reasons. launchd's switch is read before anything else, so a deliberate off never reads as a
missing agent or a stale record. Off needs the plist installed: uninstall removes the plist
but leaves launchd's switch as it was, so after an uninstall status says not installed, not
off.

## Exit codes

`--mode run`:

- `0`: every report found was kept, already kept, skipped, pruned before it was read, or
  waiting in the inbox for its `SUMMARY:` line, or another run held the lock. The run
  prints one line of counts: new, already kept, skipped, pruned, and failed, then waiting
  when any report waits.
- `1`: at least one report failed to copy, an inbox report over 4 MiB or 65,536 lines or
  a sidecar over 64 KiB included; each failure is one line on stderr, with any
  control character in a file name spelled out (`\x1b`), and the next run tries it again.
- `2`: no config or an invalid one, or the state folder could not be written, a record
  that would pass the reader's 1 MiB cap included (the previous record stays).

`--mode status`:

- `0`: installed, the last run kept everything, every source was readable, and the archive
  is at or under `warn_size_mb`. Files the last run found gone before it read them are named on
  the healthy line (`N gone before read`) for information only: source files macOS pruned,
  and inbox files gone before they were read, which macOS did not prune; so are inbox reports
  still waiting for their `SUMMARY:` line (`N waiting in the inbox`). When `archive_total` is
  greater than 0, the healthy line appends `(D deleted, R retired of T)` (or
  `(R retired of T)` if a source was unreadable or failed to read) after the archive size.
  Also `0`: the installed agent is switched off (`off (switched off)`).
- `1`: needs attention, one line per reason: the last run failed to keep a report, a source
  could not be read, the archive is over `warn_size_mb`, launchd's answer was unknown, the
  config was edited since install (the daily time, the sources, or the inbox, as above), the
  installed plist or the install record cannot be read, launchd's switch for the agent
  cannot be read (judging goes on, as if it were on), the config is invalid, the last-run record
  cannot be read or is malformed (the next run replaces it), or the last run's finish time
  is older than three days or cannot be read as a time. A run that fails before it records
  (its interpreter gone, its state folder unwritable, or one hung holding the lock) leaves
  the old record standing, so its age is how status sees runs failing. Every line has its
  control characters spelled out (`\x1b`), a record an earlier version wrote included.
- `2`: not installed (no config, or no loaded agent), or no recorded run yet (no `last.json`
  at all, as opposed to a malformed one). Any attention line found as well (an unread
  switch, say) is printed ahead of it.

`1` also covers a folder the last run discovered that the installed agent does not watch.
After its lines, status prints the discovery note when the last run recorded any folder:
`discovered N crash folders; listed every folder`, or `...; could not list M: <names>`, each
name relative to Application Support (Application Support itself, when it cannot be listed,
is named as such). The counts include folders the record does not name (over its cap or its
entry bound): `discovered N crash folders (K not named)`, and `K not named` after the
unlisted names. The note is information only and never changes the exit code; a record
from before discovery was recorded has no note.

`--mode enable` and `--mode disable`:

- `0`: switched, confirmed by launchd.
- `2`: refused or failed: no installed plist to switch, or launchd not settling. The
  outcome is one line on stdout and the reason one line on stderr.

`--mode install` and `--mode uninstall`:

- `0`: done, confirmed by launchd.
- `2`: refused or failed: no archive for a new config, an archive the config refuses or
  that differs from the config's, nothing to watch, a launcher present but not healthy,
  launchd not settling, or a write that failed. The reason is one line on stderr.

## Files

| Path | What |
| --- | --- |
| `$HOME/Library/LaunchAgents/local.crashkeep.plist` | the agent, written by install, removed by uninstall |
| `<state folder>/last.json` | the last run's finish time, counts (`copied`, `present`, `skipped`, `failed`, `pruned`, and `waiting`, `unreadable_more`, `discovered_more` and `unlisted_more` when not 0), optional archive pruning counts (`archive_total`, `archive_retired`, and `archive_deleted`, omitted when unset; `archive_deleted` is omitted when a source was unreadable or failed), its unreadable-source and failure lines (capped in number, each clipped to 1 KiB as JSON), and the folder names `discovered` and `unlisted` (capped in number, each at most 1 KiB as JSON), read by status and install; a record without `pruned` or one of the counts written only when not 0, from an earlier version or a run with nothing to count, reads it as 0, and one without the names reads them as empty |
| `<state folder>/presence.json` | format-1 presence snapshot (mode `0600`, 4 MiB cap) recording `finished`, the resolved `archive` path, whether the source scan was `complete`, and sorted disjoint lists of archive-relative POSIX paths for watched source reports (`.ips`, `.hang`, `.dmp`) currently matched in `active` vs `Retired` source folders; if serialized bytes exceed 4 MiB, any stale file is removed and a warning is printed to stderr without failing the run |
| `<state folder>/installed.json` | the install record: the configured `sources`, `daily_at`, `inbox`, and `discovered` folders the last install baked in, read by status |
| `<state folder>/run.lock` | the run lock |
| `<state folder>/agent.log` | the agent's output |

## Personal data

Crash reports carry personal data: paths, process names, sometimes more. crashkeep copies
them as they are, privately (mode `0600`; folders it creates are `0700`, while an archive
folder that already exists keeps its mode), and never sends them anywhere.
Scrubbing a report before sharing it is the job of the suite's `ips_scrub` command, not this
one.

## Samples

`samples/` runs crashkeep over six invented crash reports and an inbox holding five invented
files; [samples/README.md](samples/README.md) gives the command and
[samples/expected.md](samples/expected.md) the result.

## Tests

```bash
python -m unittest -v test_crashkeep
```

Run from this folder. Temporary folders stand in for the report folders and the archive, and
launchd's calls are replaced, so no test reads the real report folders. One opt-in live test
(`CRASHKEEP_LIVE=1`, macOS only) installs a throwaway agent watching a temporary folder and
always removes it; without that variable it is skipped, and no test touches the real launchd.

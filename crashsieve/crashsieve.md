# crashsieve

crashsieve is crashwarden's triage command. It reads macOS crash reports, prints one row per
report grouped into signatures and bursts, marks which signatures are already known, records
each verdict in a store file, regenerates an optional triage ledger's tables from that store,
and freezes one signature's or one burst's reports as evidence.

**Prerequisites:** Python 3.12 or later, and nothing to install: the script finds the shared
libraries it uses (the ones `src/cs_libs.py` lists) by a bounded search upward
from its own folder. Reading crashkeep's archive by default needs crashkeep installed;
`--path` works without it.

## Why it exists

Triaging a run of crashes by hand means summarizing each report, grouping the reports into
causes by eye, rereading the ledger to learn which causes are already known, and copying the
evidence before macOS prunes it. crashsieve does the mechanical part of each step. Finding a
root cause, reproducing a crash, and proving a fix stay manual: they are judgment.

## Input

By default crashsieve reads every report in crashkeep's archive, whose folder it takes from
the `archive` key of crashkeep's own config (`$XDG_CONFIG_HOME/crashkeep/config.toml`, else
`~/.config/crashkeep/config.toml`). `--path` names files or folders instead, and may be
repeated: a Mac without crashkeep, or one bug's evidence folder.

- A **folder** is searched recursively for `.ips` and `.hang` files; every other file in it
  is skipped.
- A **file named directly** is read whatever its name, because it was asked for. A file that
  is not a crash report is listed as unreadable rather than skipped.
- `.ips` reports are parsed in full. A `.hang` report is read from the header at its top,
  its `Key:   value` lines within the first 16 KiB, the first of each key counting:
  `Command` is the process, `Path` the path, `Parent` the parent (its trailing process ID
  in brackets dropped), and `Date/Time` the time when it parses. Without a usable
  `Date/Time` the time is the file's modification time. Without a `Command` the process
  comes from the file name, which macOS writes as
  `<process>_<YYYY-MM-DD-HHMMSS>_<host name>.hang`: everything from the timestamp on is
  dropped, so one process's hangs share a signature and no row names the machine. A name of
  any other shape is the process as it is.
- `--since YYYY-MM-DD` drops reports captured before that day. A report whose capture time
  does not parse is kept, since nothing else would date it.

A report that cannot be read or parsed (truncated, removed mid-sweep, not a report at all) is
listed as unreadable with the reason; it never stops the sweep. crashsieve never modifies or
deletes a report.

## One row per report

| Field | What it holds |
| --- | --- |
| `file` | The report's path |
| `time` | The capture time, as the report writes it; for a `.hang` report, its `Date/Time`, else its modification time |
| `process` | The process name; for a `.hang` report, its `Command`, else its file name before the timestamp |
| `path` | The process's executable path |
| `parent` | The parent process |
| `responsible` | The responsible process |
| `exception` | The exception type (`hang` for a `.hang` report) |
| `signal` | The signal |
| `subtype` | The exception subtype |
| `termination` | The termination indicator; without one (an iOS kill), the namespace, the code in hex, and the first reason, such as `RUNNINGBOARD 0xdead10cc` |
| `abort` | Each malloc or abort message in the report's `asi`, as `image: message` |
| `thread` | The crashed thread's name |
| `frames` | The crashed thread's top frames as `image:symbol`; an unknown half is `?` |
| `build` | The main binary's build ID |

A field the report lacks, or holds in the wrong type, is empty rather than an error: the
report is untrusted input.

## Signatures and bursts

A **signature** is the process name, exception type, signal, and the crashed thread's top
three frames, hashed to a 12-character ID. Offsets and addresses are left out, so the same
crash in two runs has one signature.

A **burst** is two or more reports from one binary build where no gap between consecutive
reports exceeds the window (`--window-minutes`, 10 by default). Memory corruption crashes
wherever the damaged memory is next touched, so one bug can show up as several signatures;
the burst ties them together. A burst spanning two or more signatures is therefore flagged as
`possible memory corruption`. A report without a build or a parsable time is in no burst.

## The known-signature store

A TOML file named by `--store` or the config's `store` key, often `signatures.toml` kept
under version control beside a triage ledger. Each finding is one `[[entry]]` table:

| Key | Meaning |
| --- | --- |
| `slug` | Short name, lowercase letters, digits, and hyphens, unique in the file |
| `label` | How the ledger's "Signature" column names the finding |
| `verdict` | One of `candidate`, `filed`, `ours`, `not-worth-reporting`, `fixed-upstream`, `open-lead` |
| `first_seen` | The day the finding was triaged, `YYYY-MM-DD` |
| `summary` | One line, as the ledger shows it |
| `link` | Optional: where the finding is tracked: an issue, a bug-report folder, or an upstream report |
| `signatures` | The signature IDs this finding covers; each ID is in at most one entry |

A signature in no entry is new. The store is read strictly: an unknown key, a malformed
value, a repeated slug or signature, or a home-folder path anywhere is refused, so a
store kept under version control cannot leak one.

To start a store, create an empty file and name it with `--store`: an empty file is a valid
store with no entries, so every signature reads as new until the first `record` adds one.

The triage ledger is optional. Only `--mode ledger` reads one: a Markdown file of your own
holding the two marker lines between which crashsieve writes its tables, as
`samples/ledger.md` shows. Every other mode works from the store alone.

## Modes

| Mode | What it does |
| --- | --- |
| `sweep` | Print the table: new signatures first, each with its reports, then each known signature on one line with its slug and verdict, then bursts, then unreadable files. `--format json` prints every row, signature, burst, and unreadable file instead. With `--signature` or `--burst` (not both), only that signature's or burst's reports, below |
| `record` | Attach `--signature` to the entry `--entry`. With `--verdict`, `--label`, and `--summary` (and optionally `--link`) the entry is created first, its `first_seen` today |
| `ledger` | Regenerate the tables between the ledger's two marker lines from the store; every line outside the markers stays as it is |
| `capture` | Copy every report of one `--signature` or one `--burst`, with a `SHA256SUMS` file, into an evidence folder |
| `alert` | Sweep the archive (or `--path`) against the store, compare with the alert record, notify about anything newly worth it, and update the record; reads the store, never writes it. See *Alerts* |
| `session-check` | Print one line naming every signature the store does not know and every open lead grown since its store entry last changed, or nothing; always exits 0, and prints one `could not run` line when it cannot run. See *Alerts* |
| `install` | Load the alert agent `local.crashsieve.alert`, which runs `alert` with `--store` resolved now. Needs a store that exists and loads, and crashkeep configured and run once with its default state folder. Run it from a copy of crashsieve that stays where it is. See *The agent* |
| `uninstall` | Remove the agent; keep the alert record |
| `status` | Judge the agent: exit 0 healthy, 1 needs attention (each reason on its own line), 2 not installed or never run |

### Options

Every option is named. A mode ignores the options it does not use.

| Option | Modes | Default | Meaning |
| --- | --- | --- | --- |
| `--mode` | all | required | `sweep`, `record`, `ledger`, `capture`, `alert`, `session-check`, `install`, `uninstall`, or `status` |
| `--path` | sweep, capture, alert, session-check | crashkeep's archive | A report file or folder; repeatable |
| `--since` | sweep, capture | unset | `YYYY-MM-DD`; drop reports captured before that day |
| `--window-minutes` | sweep, capture, alert, session-check | 10 | The burst window, a positive integer |
| `--format` | sweep | table | `table` or `json` |
| `--config` | all | the default location | The config file (below) |
| `--store` | sweep, record, ledger, alert, session-check, install | the config's `store` | The store file; a sweep without one treats every signature as new |
| `--ledger` | ledger | the config's `ledger` | The ledger file |
| `--signature` | sweep, record, capture | unset | A 12-character signature ID |
| `--burst` | sweep, capture | unset | A burst ID, instead of `--signature` |
| `--entry` | record, capture | unset | The store entry's slug; capture names the evidence folder with it |
| `--verdict` | record | unset | Create the entry with this verdict |
| `--label` | record | unset | A new entry's label |
| `--summary` | record | unset | A new entry's one-line summary |
| `--link` | record | unset | A new entry's reference link |
| `--to` | capture | `<evidence_root>/<entry>/evidence/crash-reports` | The destination folder |
| `--state` | alert, session-check, install, status | `$XDG_STATE_HOME/crashwarden`, else `~/.local/state/crashwarden` | crashsieve's state folder: the alert record and its lock |

`record` re-checks the whole store it is about to write against every rule above, and writes
nothing when one fails. The store and the ledger are each replaced in one step, readable by
everyone (`0644`), since both are committed. A store or ledger given as a symbolic link is
replaced by a regular file holding the new text; the link's target is left as it was.

### One signature or one burst in full

`sweep --signature <id>` or `sweep --burst <id>` shows only that group's reports, every field
of each, to read one cause without opening its reports. Giving both, or an ID no report in
the sweep has, is a usage error (`no reports for <id>`).

- The table starts with one header line. For a signature it is `SIGNATURE`, the ID, the
  process, the report count, and `KNOWN <slug> (<verdict>)` from the store or `NEW`; for a
  burst it is the burst's line from the full table.
- One block per report follows, after a blank line: each field of the row on its own labeled
  line, every abort message on its own `abort` line, and each kept frame as `frame 0`,
  `frame 1`, and so on, top first. A field the report lacks is left out rather than printed
  blank.
- `--format json` prints the usual document cut down to the chosen reports: their rows,
  their signatures counted afresh, the bursts holding any of them, and no unreadable files.

### Capture never overwrites

Each report is copied with its modification time kept, readable by its owner only (`0600`),
and `SHA256SUMS` is rewritten over every regular file in the folder, in GNU `sha256sum`'s
format. Verify a folder from inside it with `shasum -a 256 -c SHA256SUMS` (macOS) or GNU
`sha256sum -c SHA256SUMS`; the BSD `sha256sum` macOS also ships skips escaped lines with
a warning, so do not use it.

- A name holding a backslash or a line break gets GNU's escaped line (a leading `\`, the
  name's `\` and line break written `\\` and `\n`), which both checkers above read, so a
  name can never forge a second line.
- A file already in the folder whose name holds any other control character has no escape
  either checker reads: it is left out of `SHA256SUMS` and named on stderr as a conflict,
  escaped, and the run exits 1.
- A same-named regular file with identical bytes is already present, and is counted so.
- Anything else already at a name (a file with different bytes, a symbolic link, a folder)
  is a conflict: it is left as it is, named on stderr, and the run exits 1.
- A source is refused the same way, named on stderr with its reason, when its name holds a
  control character (a line break there would forge a `SHA256SUMS` line; the name prints
  with the character spelled out), when it is a symbolic link or not a regular file, or
  when it is larger than 16 MiB, the bound the report parser holds every report to.
- A destination folder, or a `SHA256SUMS` in it, that is a symbolic link is refused.
- Without `--to`, the destination is `<evidence_root>/<entry>/evidence/crash-reports`, and
  `--entry` must be a store slug (lowercase letters, digits, and hyphens), so it can never
  name a folder outside the root. When the evidence root does not exist (its volume is not
  mounted, most often) capture refuses rather than writing the evidence somewhere nobody
  will look.

## Alerts

crashkeep keeps every crash as it happens; `alert` is what announces when one needs a
look. Each run sweeps the archive against the store and compares the result with the alert
record, then announces, in one macOS notification:

- **A new signature**, once, the first time a sweep sees it unrecorded. Later reports of it
  stay quiet; the session line keeps listing it until a verdict is recorded.
- **A suspect burst**, once per burst ID, whether or not its signatures are known.
- **An open lead**, each time its report count grows past the count last seen. A lead the
  record has not seen before is recorded at its current count without a notification.

Several findings fold into one notification: the first three, a count of the rest, and the
command to look (`crashsieve.py --mode sweep --signature <id>` for one finding). The text holds
process names, exception types, and IDs only, never a file path. Each run drops from the
record every signature the store now knows, so a verdict later removed is announced again.

### The alert record

`alerts.json` in the state folder, written atomically under `alert.lock`, both private. It
holds the signature and burst IDs already announced, each open lead's last report count,
each open lead's mark (its report count when its store entry's verdict, summary, or link
last changed), the store the last run read, the last run's finish time and problem, and the
day a failure notification was last shown. A record that is missing, oversized, or
malformed reads as empty: the next run announces
everything currently new once, and its notification starts by saying so. A run that fails
before notifying on such a record marks it `reset_pending`, so the run that does notify
still starts by saying so.

### When alerting cannot work

| Case | Behavior |
| --- | --- |
| Store missing or invalid | Nothing announced; the record names the store; one notification that alerting is not working, at most once a day; `alert` exits 1 |
| Archive missing | As above, naming the archive |
| Record would pass 1 MiB | As above: the record is never written past the size its reader accepts, so nothing new is announced until recording signatures in the store shrinks it |
| Lock held | Exit 0 at once, the record untouched; the next trigger runs again |
| Notification not shown | The record keeps what it held, so the next run announces the same findings; `alert` exits 1 |

A notification counts as shown when `osascript` accepts it, not when a banner appears: Focus
or the notification settings can hide it, and new signatures stay on the session line
regardless.

### The session line

`session-check` prints `crashsieve: 1 unrecorded signature: <process> (<id>)`, listing every
unrecorded signature, and then, after a semicolon, `1 open lead grown: <process> (<id>) 3
reports, 2 at its last update` for every open lead with more reports than its mark, or
nothing when there is neither. A missed notification about a lead is therefore not lost,
and updating the lead's store entry after looking resets its mark. It reads the alert
record every time for those marks; a missing or refused record has none, so no lead is
listed until an alert run sets them.

Its store is `--store`, else the config's `store`, else the store the last alert run read.
It is silent in two cases: crashkeep is not configured and no `--path` is given, or no
store is known (no `--store`, no `store` in the config, and no alert run has recorded
one). Any other failure, an unreadable alert record included, is one `could not run` line.

To see the line at the start of each working session, run `session-check` from a shell
profile, or from a coding assistant's session-start hook.

### The agent

`local.crashsieve.alert` is a user LaunchAgent. launchd's `WatchPaths` notices a change to the
path it names, not to files deep inside a folder, so the agent watches crashkeep's run record,
`last.json` in crashkeep's state folder, which crashkeep rewrites at the end of every run; a
run that kept nothing costs one sweep. It watches crashkeep's default state folder,
`$XDG_STATE_HOME/crashkeep`, else `~/.local/state/crashkeep`, so crashkeep must be installed
without `--state` (or with the same `XDG_STATE_HOME`) and have run once before install: a
crashkeep keeping its record elsewhere would leave the agent watching a file that never
changes. It also runs at load and daily at 12:15. Its arguments
name the store explicitly, and it never edits the store, so it sees a verdict once the file
it names holds it: for a store kept under version control, once the verdict is committed in
that copy. Install it from a copy of crashsieve that stays where it is: install bakes in
this script's resolved path and the interpreter that ran it, so moving or deleting that
copy breaks the agent. Its output goes to `alert-agent.log` in the state folder, which
install creates first, private (`0700`), so launchd can open the log. launchd does not pass
a shell's environment on, so install bakes `XDG_CONFIG_HOME` and `XDG_STATE_HOME`, each when
set at install, into the agent's environment: every run then reads crashkeep's config and
crashsieve's own from the folders install read them from. Install refuses, loading nothing,
when the store is missing or invalid, when crashkeep is not configured, when crashkeep's
run record is not in its default state folder, when an XDG home is not absolute, or when a
path holds a control character.

`status` judges the agent by its label, `local.crashsieve.alert`, which is the same for every
copy, so a user account has one installed copy: installing a second copy replaces the
first's agent and plist, and status then reports on the second.

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | The mode did its work |
| 1 | capture: one or more files were conflicts and were left as they are; alert: alerting is not working (the store, the archive, or the notification), and one `crashsieve:` line on stderr says why |
| 2 | A usage error, or a config, store, ledger, destination, or report that cannot be used; one `crashsieve:` line on stderr says why |

`session-check` always exits 0. `status` uses its own three codes: 0 healthy, 1 needs
attention, 2 cannot judge.

## The config file

Optional: `$XDG_CONFIG_HOME/crashwarden/crashsieve.toml`, else
`~/.config/crashwarden/crashsieve.toml`, read only when it exists. `--config` names another,
which must exist. Its keys are all optional paths:

```toml
store = "<triage-folder>/signatures.toml"
ledger = "<triage-folder>/crash-log-triage.md"
evidence_root = "~/<bug-reports-folder>"
```

`~/` means the home folder, and any other relative path is relative to the config file's own
folder. `--store`, `--ledger`, and `--to` override the keys.

## Files

| Path | What |
| --- | --- |
| `$XDG_CONFIG_HOME/crashwarden/crashsieve.toml`, else `$HOME/.config/crashwarden/crashsieve.toml` | the optional config, read only |
| `$HOME/Library/LaunchAgents/local.crashsieve.alert.plist` | the alert agent, written by install, removed by uninstall |
| `<state folder>/alerts.json` | the alert record, read by `status` and `session-check` |
| `<state folder>/alert.lock` | the alert run's lock |
| `<state folder>/alert-agent.log` | the agent's output |

The state folder is `--state`, by default `$XDG_STATE_HOME/crashwarden`, else
`$HOME/.local/state/crashwarden`. Uninstall removes the agent and its plist only.

## Examples

```bash
python crashsieve.py --mode sweep --since 2021-03-04
python crashsieve.py --mode sweep --path "<reports-folder>" --format json
python crashsieve.py --mode sweep --signature "<id>"
python crashsieve.py --mode record --store "<store>" --signature "<id>" --entry "<slug>" --verdict candidate --label "<label>" --summary "<summary>"
python crashsieve.py --mode ledger --store "<store>" --ledger "<ledger>"
python crashsieve.py --mode capture --signature "<id>" --to "<evidence-folder>"
python crashsieve.py --mode session-check
python crashsieve.py --mode install --store "<triage-folder>/signatures.toml"
python crashsieve.py --mode status
```

`samples/` holds invented reports, a store, and a ledger, with the commands to run against
them and their expected output.

## Privacy

Rows, tables, and JSON stay on this machine: crashsieve sends nothing anywhere. Alert
notifications hold process names, exception types, and IDs only, never a file path; the
alert record and the agent's log stay in the private state folder. The committed files, the
store and the generated ledger, hold process names, symbols, and verdicts only, and the
store refuses any home-folder path. Untrusted report text is printed safely: the table
spells out control characters and unencodable characters, and the JSON escapes them.

crashsieve reads each report before any scrubbing, so its rows can hold identifying details.
Anything that leaves the machine, a report attached to an upstream bug above all, still goes
through `ips_scrub` first: scrubbing is its job, not crashsieve's.

## Tests

```bash
python -m unittest -v test_crashsieve
```

Run from this folder, with the suite's `test` extra installed, since some tests are
Hypothesis properties. Temporary folders stand in for the archive, the store, the ledger,
and the state folder, and launchd and the notifier are replaced, so no test reads your
reports, loads an agent, or shows a notification. One opt-in live test
(`CRASHSIEVE_LIVE_NOTIFY=1`, macOS only, in `tests/test_cs_notify_live.py`) posts one real
notification through `osascript` and passes when `osascript` accepts it; look for the banner
to confirm it appeared. Without that variable it is skipped.

# crashsieve

crashsieve is crashwarden's triage command. It reads macOS crash reports, minidumps and
sanitizer reports, prints one row per report grouped into signatures and bursts, marks
which signatures are already known, records each verdict in a store file, regenerates an
optional triage ledger's tables from that store, and freezes one signature's or one burst's
reports as evidence.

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

- A **folder** is searched recursively for `.ips`, `.hang`, `.dmp`, and `.sanitizer` files;
  every other file in it is skipped. A sanitizer report's sidecar (`<report>.json`) is read
  through its report and never listed on its own, not even as unreadable.
- A **file named directly** is read whatever its name, because it was asked for. A file that
  is not a crash report is listed as unreadable rather than skipped. A named file with none
  of those four suffixes is read as a sanitizer report when its first 64 KiB hold a report
  start line (*Sanitizer reports*), else as an `.ips` report; a named sidecar stands for its
  report.
- `.ips` reports are parsed in full. A `.hang` report is read from the header at its top,
  its `Key:   value` lines within the first 16 KiB, the first of each key counting:
  `Command` is the process, `Path` the path, `Parent` the parent (its trailing process ID
  in brackets dropped), `OS Version` the OS version, and `Date/Time` the time when it
  parses. Without a usable
  `Date/Time` the time is the file's modification time, or empty when that lies past year
  9999, so one such file never ends a sweep. Without a `Command` the process
  comes from the file name, which macOS writes as
  `<process>_<YYYY-MM-DD-HHMMSS>_<host name>.hang`: everything from the timestamp on is
  dropped, so one process's hangs share a signature and no row names the machine. A name of
  any other shape is the process as it is.
- A `.dmp` minidump, the binary file an app's own crash reporter writes (Crashpad,
  Breakpad), is read by crashsieve's own minidump reader, at most 64 MiB of it. What it reads
  and refuses is in *Minidumps*.
- A `.sanitizer` file is a sanitizer or libFuzzer report, read by the published contract;
  what its row holds is in *Sanitizer reports*.
- `--since YYYY-MM-DD` drops reports captured before that day. A report whose capture time
  does not parse is kept, since nothing else would date it.

A report that cannot be read or parsed (truncated, removed mid-sweep, not a report at all) is
listed as unreadable with the reason; it never stops the sweep. Every reader opens a report
without following a symbolic link and without waiting on a named pipe, so a report path that
is a link (in a walked folder or named directly) or a pipe is listed as unreadable too, whatever
its suffix. crashsieve never modifies or deletes a report.

## One row per report

| Field | What it holds |
| --- | --- |
| `file` | The report's path |
| `time` | The capture time, as the report writes it; for a `.hang` report, its `Date/Time`, else its modification time (empty past year 9999) |
| `process` | The process name; for a `.hang` report, its `Command`, else its file name before the timestamp |
| `path` | The process's executable path |
| `parent` | The parent process |
| `responsible` | The responsible process |
| `exception` | The exception type (`hang` for a `.hang` report) |
| `signal` | The signal |
| `subtype` | The exception subtype |
| `termination` | The termination indicator; without one (an iOS kill), the namespace, the code in hex, and the first reason, such as `RUNNINGBOARD 0xdead10cc` |
| `abort` | Each malloc or abort message in the report's `asi`, as `image: message` |
| `reason` | The report's uncaught-exception reason, `name: composed_message` (an Objective-C or C++ abort's own words), or whichever half is text; empty when absent, and cut at `MAX_REASON_CHARS` (`src/cs_row.py`), with a trailing ellipsis. Shown and never signed |
| `thread` | The crashed thread's name |
| `frames` | The crashed thread's top frames as `image:symbol`; an unknown half is `?` |
| `build` | The main binary's build ID |
| `os_version` | The OS the report was written on, from the `.ips` header line's `os_version` (a `.hang` report's `OS Version`) |
| `symbols` | Each of `frames`' symbols alone, empty when unknown |
| `producer` | A sanitizer report's sidecar `producer`; empty for every other report |
| `target` | A sanitizer report's sidecar `target`; empty for every other report |
| `link` | A sanitizer report's sidecar `link`; empty for every other report |
| `pid` | The process ID a crash report (`.ips`) states, which a claim matches on (*Claims*); empty for every other report |

A field the report lacks, or holds in the wrong type, is empty rather than an error: the
report is untrusted input.

A **minidump's row** holds less. `time` is the dump header's time stamp, written in UTC in
the `.ips` capture format; `process` is the base name of the module list's first module,
the main executable, and `path` its full path; `exception` is the Mach exception's name
(`EXC_BAD_ACCESS`), Crashpad's two markers by name (`NSException`, `simulated`), or the code
in hex; `subtype` is the exception flags, `code 0x<flags>`; and `frames` is one frame, the
crashing program counter as `module:+0x<offset>` into the module holding it, or `?` when no
module does. `symbols` holds one empty entry. `parent`, `responsible`, `signal`,
`termination`, `abort`, `reason`, `thread`, `build`, and `os_version` stay empty: a
minidump's streams that would give them are not read.

## Signatures and bursts

A **signature** is the process name, exception type, signal, and the crashed thread's top
three frames, hashed to a 12-character ID. A crash report's frames are `image:symbol`, with
offsets and addresses left out, so the same crash in two runs has one signature; a
minidump's one frame is an offset into its module, as the paragraph below says.

A **burst** is two or more reports from one binary build where no gap between consecutive
reports exceeds the window (`--window-minutes`, 10 by default). Memory corruption crashes
wherever the damaged memory is next touched, so one bug can show up as several signatures;
the burst ties them together. A burst spanning two or more signatures is therefore flagged as
`possible memory corruption`. A report without a build or a parsable time is in no burst.

A minidump signs by its process, exception, and `module:+offset` frame. The offset is into
one build of the module, so the same crash after the app moves in memory keeps its
signature, but each new build of the app gives its crashes a new one. A dump row has no
build, so dumps are in no burst.

## Minidumps

The reader (`src/cs_minidump.py`) reads the header, the stream directory, and three streams:
system info (the processor architecture), exception (code, flags, and where the crashing
thread's context is), and the module list. From the context it takes only the program
counter, on ARM64 and x86-64. It walks no stack and reads no memory. A dump is untrusted
input, so every offset is checked against the file's length and the stream's stated size,
and every count is capped. It refuses, as unreadable with the reason:

- a file shorter than the header, without the `MDMP` magic, or of another format version;
- a dump with no exception stream, as the header-only dumps some reporters leave on disk
  are (`no exception stream`), or whose exception stream states fewer bytes than the
  exception record needs;
- a stream directory, stream, module name, or thread context past the end of the file;
- more streams or modules than its caps, more modules than the module list's stated size
  holds, a malformed module name length, or module names together longer than the file.

A context too short to hold the program counter, or of an architecture the reader does not
know, gives the frame `?` rather than a refusal.

A **simulated dump**, Crashpad's `SimulateCrash`, is one the app wrote on purpose without
crashing. `sweep` lists each one apart, as `SIMULATED  <process>  <time>  <file>` after the
summary line, and its JSON puts them in a `"simulated"` list shaped like `"rows"`; they are
in no signature and no burst and never alert; the sweep page lists them in its
*Simulated* group (`crashsieve-page.md`), apart from every crash.

`capture` refuses a signature or a burst holding a minidump, before it writes anything,
with exit 2 and `a minidump is not captured: it holds the process's memory, and ips_scrub
cannot scrub it`: evidence may be shared later, and `ips_scrub` reads only `.ips` reports.

The reader is checked by hand against `lldb` on real dumps: the frame a row names should be
the module and offset `lldb` gives for the crashing thread's program counter.

## Sanitizer reports

A `.sanitizer` file is one report as AddressSanitizer, UndefinedBehaviorSanitizer,
LeakSanitizer or libFuzzer printed it, from any program, with an optional sidecar,
`<report>.json`. The format, the signing rule and every refusal are the contract,
[`sanitizer-reports.md`](sanitizer-reports.md) (rule version 3), with its test vectors in
`samples/sanitizer/`; the reader (`src/cs_sanitizer.py`, with `cs_sanitizer_text.py` and
`cs_sidecar.py`) is held to every vector. A report over 4 MiB, or one the contract refuses,
is listed as unreadable with the contract's reason.

| Field | What it holds |
| --- | --- |
| `time` | The sidecar's `time` in the `.ips` capture format (its fraction cut to six digits), else the file's modification time (empty past year 9999) |
| `process` | The program: the sidecar's `program`, else the file name up to its first `.` |
| `exception` | The kind, from the report's `SUMMARY:` line (`heap-buffer-overflow`) |
| `termination` | The tool, from the same line (`AddressSanitizer`) |
| `frames`, `symbols` | The signed frames, at most three, normalized by the contract |
| `build`, `producer`, `target`, `link` | The sidecar's, shown and never signed |

Every other field is empty. The signature is the shared one with an empty signal, so it is
the contract's `[program, kind, "", frame 1, frame 2, frame 3]` and joins the same store.

**A sanitizer report joins no burst**, even with a sidecar's build: a sanitizer stops at the
first bad access, so the burst's premise (corruption crashing wherever it is next touched)
does not hold, and a fuzzer finds several bugs in one build within minutes, which a burst
would announce as possible memory corruption.

`capture` refuses a signature or a burst holding a sanitizer report, before it writes
anything, with exit 2 and `a sanitizer report is not captured: it holds home-folder paths,
and ips_scrub cannot scrub it`. A report counts when a sweep reads it as one: a `.sanitizer`
file, or a named file of no known suffix that starts like a report.

The row's `producer`, `target`, and `link` appear in `sweep --format json`, in the
one-signature detail and on the sweep page's report detail; a notification names the
process, the kind, and the ID only, as for every report.

Every row in `sweep --format json`, of any kind, also carries `pid`: the report's process
ID as text, empty when the report has none.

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

## Buckets

On a machine used for research, most crashes are deliberate: reproducers, harnesses, fuzz
runs, build probes. A bucket sorts each report by what caused it, so the session line, the
notifications, and the page's *Needs triage* show only the crashes that need a look. Buckets
come from a rules file the config's `buckets` key names (*The config file*), and from
claims (*Claims*). With no `buckets` key, or a rules file that is missing or holds no rule,
every report is `wild`, no claim is read, and nothing in this section or the next applies.
crashsieve ships no rules, because which tools count as a lab, a fuzzer, or a build is your
data, not its code: `samples/buckets.toml` is an example to copy.

### The rules file

A TOML file of `[[rule]]` tables, in order. Each rule names a bucket and how it is shown,
and sets any of the match keys; a match key it leaves out matches every report.

| Key | Meaning |
| --- | --- |
| `bucket` | Required: the bucket's name, lowercase letters and hyphens; `wild` is reserved for reports no rule matches |
| `display` | Required: `headline`, `quiet`, or `silent` (*What each display does*). A bucket named by two rules must have one display |
| `producer` | A name, or a list of names, one of which is the report's `producer`, which only a sanitizer report's sidecar gives. A list keeps one rule matching across a producer's rename, since archived reports keep the name they were written with |
| `process` | A glob on the process name, case-sensitive (`lab_*`) |
| `parent` | The parent process's exact name |
| `responsible` | A name, or a list of names, one of which is the report's responsible process |
| `claimed` | `true`: the report matches a claim; `false`: it matches none |

**Which bucket a report takes.** When a claim matches the report and some rule names the
bucket the claim asks for, the report takes that bucket, with that rule's display.
Otherwise the rules are tried top down, and the first whose every match key holds names
the bucket; a report no rule matches is `wild`, shown as `headline`. A claim whose bucket
no rule names still counts for `claimed`.

**Which bucket a signature takes.** The most visible among its reports' buckets, `headline`
before `quiet` before `silent`, so a crash seen once in the wild and many times in the lab
stays on the headline. Among equally visible buckets, the first report's whose claim lent a
link wins, so a tie never loses the link; with no link among them, the first report's.

**Known beats bucket.** A signature in the store keeps its verdict and its place on the page
whatever its bucket, and an open lead's growth is announced whatever its bucket.

**Refusals.** The file is read as strictly as the store. It is refused whole, never read in
part, when it is not TOML, holds a top-level key other than `rule` or a rule key not in the
table above, gives a key a value of the wrong kind (an empty name or list, or a `claimed`
that is not `true` or `false`), holds a NUL, a lone surrogate, or a home-folder path, gives
one bucket two displays, or repeats a rule exactly. A missing file is no rules; a folder, or
a file that cannot be read, is refused. What a refused file does to each mode is under
*The config file*.

### What each display does

| Display | Session line and notifications | `sweep` table | Page |
| --- | --- | --- | --- |
| `headline` | Each unrecorded signature named, and announced once. A headline bucket other than `wild` has its own part, ahead of `wild`'s (`1 unrecorded fuzz signature: ...`), and its notification says `new fuzz crash` | Listed under its bucket's heading | *Needs triage* |
| `quiet` | Never announced; one part at the end of the session line counts the quiet buckets' unrecorded reports and names the busiest bucket to sweep (*The session line*) | Listed under its bucket's heading | *Lab and agent runs* |
| `silent` | Nothing | Its heading line alone, with its counts | One count per bucket under *Silent buckets* |

Every unrecorded signature enters the alert record whatever its bucket, so one that later
moves to a headline bucket is not announced as new. A suspect burst is announced only while
it holds a headline signature.

### The sweep with buckets

With rules, the table lists the new signatures under one heading per bucket,
`<bucket>: <n> report(s), <m> signature(s)`, most visible first (`wild` first among the
headline ones, then by name), and a signature whose bucket a claim lent a link shows it
as `link: <link>` on its line. Known signatures, bursts, and unreadable files are listed
as without rules. `--format json` gives each signature a `bucket` object (`name`,
`display`, `link`) and, when any claim file could not be used, adds `bad_claims`, the
files it could not use. With no rules, neither field appears.

`--bucket <name>` narrows the sweep to that bucket's signatures (`wild` always works; a name
no rule defines is exit 2), and `record --bucket <name> --entry <slug>` attaches every new
signature in it to one entry at once (*Modes*). Clearing a session's lab runs is therefore
`sweep --bucket lab --since <day>` to look, then `record` with the same `--bucket` and
`--since`.

### Known limits

- An agent run inside a terminal app reports the terminal as its responsible process, so
  its unprefixed crashes land in `wild`. A process-name prefix or a claim covers it; adding
  terminal names to an agent rule would also catch your own shell work.
- A real crash of a program an agent launched (a browser under a test driver, say) lands in
  that agent's quiet bucket. It is not lost: it is listed until recorded.
- macOS redacts the middle of an executable's path in a report, so no rule can key on a
  build folder; the process name survives redaction, which is why `process` is a glob.

## Claims

A claim is a tool's statement that a crash it caused is its own. Any tool may write claims;
crashwarden reads them and names no client. This section is the contract: a writer needs
nothing from crashsieve's code, and `samples/claims/` holds the vectors to test a writer or
another reader against (its `vectors.md` states each one's outcome, and crashsieve's own
suite holds its reader to them).

**Where claims go.** A tool writes one file per child process it ran, named
`<anything>.claim.json`, into crashkeep's inbox. Write it under a name starting `.` and then
rename it, as for a sanitizer report: crashkeep never reads a dot-named file. crashkeep
archives the claim as it is, beside the reports, and never parses or deletes it
([crashkeep.md](../crashkeep/crashkeep.md)). crashsieve reads every claim file under the
folders it sweeps, and any named directly with `--path`, but only when the rules file holds
a rule.

**The format.** One JSON object, at most 64 KiB, format 1:

| Key | Type | Meaning |
| --- | --- | --- |
| `format` | the integer `1` | The contract's version |
| `producer` | non-empty string | The tool that wrote the claim |
| `process` | non-empty string | The child's process name, exactly as its crash report names it |
| `pid` | positive integer | The child's process ID |
| `started` | ISO 8601 time with a UTC offset | When the child started |
| `ended` | ISO 8601 time with a UTC offset, not before `started` | When the child ended |
| `bucket` | non-empty string | The bucket the tool asks for (`lab`, `fuzz`) |
| `link` | string, optional | Where the run is tracked (a bug-report folder, a finding), shown with the signature |

**The match.** A claim matches a report when all three hold: the same pid, the same process
name, and a capture time at or after `started` and at most 60 seconds after `ended`, since
ReportCrash can stamp a report just after its process ends. Never on the pid alone: pids are
reused. Only a crash report (`.ips`) states a pid, so a claim never matches a hang report, a
minidump, or a sanitizer report. When two claims match one report, the first read wins:
claims are read in `--path` order, and by path within each folder.
A matched report takes the claim's bucket when a rule names it (*Buckets*); either way the
claim's `link`, when not empty, is shown with the signature, as text, never made a link.

**Refusals.** A claim is read as strictly as the store, and refused whole when it is not
JSON (bad UTF-8, `NaN` or an infinity, and nesting too deep included), is not an object,
holds an unknown or repeated key, lacks a required key or gives one the wrong type (`true`
is not a pid, `1.0` is not a format), holds a NUL, a lone surrogate, or a home-folder path
in any text value, gives a time with no offset or an `ended` before `started`, is over
64 KiB, or is a link or a pipe rather than a file. A refused claim is never fatal: it is
listed with the unreadable files (`UNREADABLE` lines in the table, `bad_claims` in the
JSON), and the sweep goes on without it. Name a sanitizer report so its sidecar cannot end
in `.claim.json` (`sanitizer-reports.md`).

## Modes

| Mode | What it does |
| --- | --- |
| `sweep` | Print the table: a summary line, simulated dumps one line each, then new signatures, each with its reports, then each known signature on one line with its slug and verdict, then bursts, then unreadable files. `--format json` prints every row, signature, burst, unreadable file, and simulated dump instead. With `--signature` or `--burst` (not both), only that signature's or burst's reports, below |
| `record` | Attach `--signature` to the entry `--entry`. With `--verdict`, `--label`, and `--summary` (and optionally `--link`) the entry is created first, its `first_seen` today. Once the store is written, and only when it is the store the alert agent reads and no `--path` is given, it rebuilds the default page and `waiting.json` in the state folder from crashkeep's archive as `page` does (*Sweep page*). With `--bucket` instead of `--signature`, every new signature in that bucket (only those with a report on or after `--since`, when given) is attached to the one entry in a single write of the store, one `recorded` line each; a signature already in any entry is left where it is, and a bucket with nothing new prints `nothing to record in <bucket>` and exits 0 with the store untouched |
| `ledger` | Regenerate the tables between the ledger's two marker lines from the store; every line outside the markers stays as it is |
| `capture` | Copy every report of one `--signature` or one `--burst`, with a `SHA256SUMS` file, into an evidence folder; a minidump (*Minidumps*) or a sanitizer report (*Sanitizer reports*) is refused |
| `alert` | Sweep the archive (or `--path`) against the store, compare with the alert record, notify about anything newly worth it, and update the record; reads the store, never writes it. See *Alerts* |
| `session-check` | Print one line naming every signature the store does not know and every open lead grown since its store entry last changed, or nothing; always exits 0, and prints one `could not run` line when it cannot run. See *Alerts* |
| `page` | Sweep the archive (or `--path`) against the store and the alert record, and write the sweep page, one static HTML file, to `--to` or `sweep.html` in the state folder, and `waiting.json` beside it. See *Sweep page* |
| `install` | Load the alert agent `local.crashsieve.alert`, which runs `alert` with `--store` resolved now. Needs a store that exists and loads, and crashkeep configured and run once with its default state folder. Run it from a copy of crashsieve that stays where it is. See *The agent* |
| `uninstall` | Remove the agent; keep the alert record |
| `status` | Judge the agent: exit 0 healthy or switched off, 1 needs attention (each reason on its own line), 2 not installed or never run. `--format json` prints the same verdict as one JSON object instead (*Status as JSON*) |
| `enable` | Switch the installed agent on: clear launchd's disabled switch for it and load it, confirmed. Exit 0 done, 2 could not (no plist installed, or launchd did not confirm). See *Switching the agent off and on* |
| `disable` | Switch the installed agent off: set launchd's disabled switch for it and unload it, confirmed, keeping its plist. Exit 0 done, 2 could not (no plist installed, or launchd did not confirm) |

### Options

Every option is named. A mode ignores the options it does not use.

| Option | Modes | Default | Meaning |
| --- | --- | --- | --- |
| `--mode` | all | required | `sweep`, `record`, `ledger`, `capture`, `alert`, `session-check`, `page`, `install`, `uninstall`, `status`, `enable`, or `disable` |
| `--path` | sweep, capture, alert, session-check, page | crashkeep's archive | A report file or folder; repeatable |
| `--since` | sweep, capture, record --bucket | unset | `YYYY-MM-DD`; drop reports captured before that day (undated reports are kept) |
| `--window-minutes` | sweep, capture, alert, session-check, page, record | 10 | The burst window, a positive integer |
| `--format` | sweep, status | table | `table` or `json`; `json` with any other mode, `session-check` included, is a usage error (exit 2) |
| `--config` | all | the default location | The config file (below) |
| `--store` | sweep, record, ledger, alert, session-check, page, install | the config's `store` | The store file; a sweep or a page without one treats every signature as new |
| `--ledger` | ledger | the config's `ledger` | The ledger file |
| `--signature` | sweep, record, capture | unset | A 12-character signature ID |
| `--burst` | sweep, capture | unset | A burst ID, instead of `--signature` |
| `--bucket` | sweep, record | unset | A bucket name from the rules file, or `wild`; sweep shows only that bucket's reports, and record attaches every new signature in it to `--entry` instead of `--signature`. A name the rules do not define is exit 2 |
| `--entry` | record, capture | unset | The store entry's slug; capture names the evidence folder with it |
| `--verdict` | record | unset | Create the entry with this verdict |
| `--label` | record | unset | A new entry's label |
| `--summary` | record | unset | A new entry's one-line summary |
| `--link` | record | unset | A new entry's reference link |
| `--to` | capture, page | capture: `<evidence_root>/<entry>/evidence/crash-reports`; page: `sweep.html` in the state folder | capture: the destination folder. page: the page file, with `waiting.json` written beside it; both are checked as *Sweep page* says |
| `--state` | alert, session-check, page, record, install, status | `$XDG_STATE_HOME/crashwarden`, else `~/.local/state/crashwarden` | crashsieve's state folder: the alert record, its lock, and the default page with its `waiting.json`; `record` rebuilds the page there |

`record` re-checks the whole store it is about to write against every rule above, and
writes nothing when one fails. The store and the ledger are each replaced in one step,
readable by everyone (`0644`), since both are often kept under version control. A store or
ledger given as a symbolic link is replaced by a regular file holding the new text; the
link's target is left as it was.

### One signature or one burst in full

`sweep --signature <id>` or `sweep --burst <id>` shows only that group's reports, every field
of each, to read one cause without opening its reports. Giving both, or an ID no report in
the sweep has, is a usage error (`no reports for <id>`).

- The table starts with one header line. For a signature it is `SIGNATURE`, the ID, the
  process, the report count, and `KNOWN <slug> (<verdict>)` from the store or `NEW`; for a
  burst it is the burst's line from the full table.
- One block per report follows, after a blank line: each field of the row on its own labeled
  line (a sanitizer report's `producer`, `target`, and `link` among them), the
  `reason` line when the report has an exception reason, every abort message on its own
  `abort` line after it, and each kept frame as `frame 0`,
  `frame 1`, and so on, top first. A field the report lacks is left out rather than printed
  blank.
- With a `leads` key in the config, a signature's header is followed by one `MAY MATCH` line
  per sourcewarden lead it may match, with the command that would confirm it (*Sourcewarden
  leads*). A leads file that cannot be read is one `crashsieve:` line on stderr, and the
  view is still shown, exit 0.
- `--format json` prints the usual document cut down to the chosen reports: their rows,
  their signatures counted afresh, the bursts holding any of them, and no unreadable files
  or simulated dumps. It names no sourcewarden lead.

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
- A minidump among the reports refuses the whole capture before anything is written, at
  exit 2 (*Minidumps*): it holds the crashed process's memory, which no scrubber here can
  clean.
- So does a sanitizer report, a `.sanitizer` file or any named file read as one, at exit 2
  (*Sanitizer reports*): it holds source paths, often under the home folder, and whatever
  the program printed, which `ips_scrub` cannot scrub.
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
process names, exception types, and IDs, and, for a new signature that may match a
sourcewarden lead, that lead's function name (*Sourcewarden leads*); never a file path. Each
run drops from the record every signature the store now knows, so a verdict later removed is
announced again.

### Sourcewarden leads

sourcewarden files leads per function, and lists its open ones (`waiting` or `believed`) in
its leads file, `leads.json` in its store ("Leads output" in sourcewarden's companion doc).
When crashsieve's config names that file under `leads`, each alert run compares every new
signature with it, and the notification adds `may match sourcewarden lead <function>` to
that signature's phrase (the function cut to 60 characters, inside the message's 240). The
full command appears only in `sweep --signature <id>`:

```text
MAY MATCH  sourcewarden lead <lead-id> in <function>; if it is the same bug, run: sourcewarden.py --mode confirm --lead <lead-id> --crash-id <id>
```

crashsieve never runs that command and never confirms anything: a crash in the same
function can be a different bug, so a match is only ever "may match". These are
sourcewarden's leads, not the store's own `open-lead` verdict, which *Alerts* above calls an
open lead.

- **The match** is on the function name only: a crash may match a lead when any of the top
  five frame symbols of any of its reports equals the lead's `function`, once both are
  normalized. Normalizing drops an ABI tag such as `[abi:cxx11]`, a trailing C++ parameter
  list, and the qualifiers after it (`const`, `volatile`, `noexcept`, `&`, `&&`), so
  `lean::buffer::back() const` matches `lean::buffer::back`. An operator keeps its own
  token, so `S::operator()(int) const` matches `S::operator()` and `X::operator&&(bool)`
  matches `X::operator&&`. A function template keeps its template arguments, and any
  return type its symbol carries, so the lead must name it the same way: `int f<int>(int)`
  matches `int f<int>`, never `f`. Target and process are not compared. A signature
  matching several leads names the one at the topmost frame first, then the file's order.
- **The file is untrusted input.** It is read never through a link and never past 16 MiB;
  a `format` other than 2 or a `kind` other than `sourcewarden.leads` refuses the whole
  file; a lead whose `id` is not 16 lowercase hex digits, whose `function` is not printable
  text of at most 1024 characters, or whose `state` is neither `waiting` nor `believed` is
  skipped.
- **A missing or refused file never stops the alert.** The run announces as usual, naming
  no sourcewarden lead, and records why (*When alerting cannot work*).
- **Without a `leads` key** nothing is compared, and every output is as it was before.
  crashsieve names no default path for the file and imports nothing of sourcewarden's.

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
| Bucket rules file refused | As above, naming the rules file and why it was refused |
| Record would pass 1 MiB | As above: the record is never written past the size its reader accepts, so nothing new is announced until recording signatures in the store shrinks it |
| Lock held | Exit 0 at once, the record untouched; the next trigger runs again |
| Notification not shown | The record keeps what it held, so the next run announces the same findings; `alert` exits 1 |
| Sourcewarden leads file missing or refused | The findings are announced and recorded as usual, naming no sourcewarden lead; the record's problem names the file and why, unless the run has a problem of its own, the page was not written, or the record would not fit with it; stderr names it after any other problem; no failure notification; `alert` exits 1 |
| Page not written | The findings are announced and recorded as usual; the record's problem reads `page not written: <reason>` unless the run has a problem of its own or the record would not fit with it; no failure notification; `alert` exits 1 |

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

With bucket rules, the line names the unrecorded signatures of headline buckets only, one
part per bucket other than `wild`, by name, ahead of `wild`'s; the grown leads follow, and
then one part for the quiet buckets when they hold any: `crashsieve: 1 unrecorded fuzz
signature: <process> (<id>); 12 agent and lab reports waiting (3 signatures); sweep
--bucket lab`. That part names every quiet bucket holding unrecorded signatures, by name,
and the sweep it suggests is the bucket with the most waiting reports (a tie goes to the
first name). Silent buckets are never on it.

Its store is `--store`, else the config's `store`, else the store the last alert run read.
It is silent in two cases: crashkeep is not configured and no `--path` is given, or no
store is known (no `--store`, no `store` in the config, and no alert run has recorded
one). Any other failure, an unreadable alert record included, is one `could not run` line.

To see the line at the start of each working session, run `session-check` from a shell
profile, or from any session-start hook.

### The agent

`local.crashsieve.alert` is a user LaunchAgent. launchd's `WatchPaths` notices a change to
the path it names, not to files deep inside a folder, so the agent watches crashkeep's run
record, `last.json` in crashkeep's state folder, which crashkeep rewrites at the end of
every run; a run that kept nothing costs one sweep. It watches crashkeep's default state
folder, `$XDG_STATE_HOME/crashkeep`, else `~/.local/state/crashkeep`, so crashkeep must be
installed without `--state` (or with the same `XDG_STATE_HOME`) and have run once before
install: a crashkeep keeping its record elsewhere would leave the agent watching a file
that never changes. It also runs at load and daily at the config's `daily_at`, 12:15 by
default (*The config file*). Its arguments name the store explicitly, and it never edits
the store, so it sees a verdict once the file it names holds it: for a store kept under
version control, once the verdict is committed in that copy. Install it from a copy of
crashsieve that stays where it is: install bakes in this script's resolved path and the
interpreter that ran it, so moving or deleting that copy breaks the agent. A published copy
always installs that direct form. When the tree also holds the stable launcher (the
author's source tree does; a published copy does not), install starts the agent through the
launcher instead, with the same environment, and refuses at exit `2`, writing nothing, when
the launcher is present but not healthy; [cw_launcher.md](../cw_launcher/cw_launcher.md)
has the details. The plist, in either form, names Crashwarden.app (`local.crashwarden.menubar`) through `AssociatedBundleIdentifiers`, so System Settings' Login Items lists the agent under that app. Its output goes to `alert-agent.log` in the state folder, which install
creates first, private (`0700`), so launchd can open the log. launchd does not pass a
shell's environment on, so install bakes `XDG_CONFIG_HOME` and `XDG_STATE_HOME`, each when
set at install, into the agent's environment: every run then reads crashkeep's config and
crashsieve's own from the folders install read them from. Install refuses, loading nothing,
when the store is missing or invalid, when crashkeep is not configured, when crashkeep's
run record is not in its default state folder, when an XDG home is not absolute, or when a
path holds a control character.

`status` judges the agent by its label, `local.crashsieve.alert`, which is the same for every
copy, so a user account has one installed copy: installing a second copy replaces the
first's agent and plist, and status then reports on the second. An install also switches
the agent back on.

Install bakes the daily time in, so a `daily_at` changed afterward takes effect only once the
agent is installed again. Until then `status` needs attention with one line naming both
times, `the installed agent runs daily at 12:15, the config says 06:30; reinstall it`, or
saying the installed time cannot be read. The watched file is not compared: no config key
names it. An installed plist that cannot be parsed or opened needs attention too, one line.

### Switching the agent off and on

`disable` switches the agent off without uninstalling it: it sets launchd's own disabled
switch for `local.crashsieve.alert`, which survives a login, unloads the agent, and keeps
its plist and the alert record. `enable` clears the switch and loads the installed plist
again. With no plist installed each refuses, exit 2, before launchctl runs: `enable` has
nothing to load, and `uninstall` never clears launchd's switch, so a switch set on a label
never installed would outlive everything that explains it. Each confirms by reading launchd
back. Each prints its outcome as one stdout line, success or not, because a client such as
a menu-bar app may show only stdout for a failed switch:

```text
crashsieve: switched off
crashsieve: switched on
crashsieve: could not switch off: <reason>
```

A failure also prints the reason as the usual `crashsieve:` line on stderr. Neither mode
reads the config, so a broken `crashsieve.toml` never blocks switching the agent off. While
the agent is switched off, `status` reads that switch first and prints `off (switched
off)`, exit 0, without judging anything else, a broken config included: a switched-off
agent's record goes stale by design. The switch is read only while the agent's plist is
installed: a switch left behind by `disable` then `uninstall` is not an off agent, so
status says the agent is not installed, exit 2. A switch that cannot be read is taken as
on, so every other check still runs, and adds the needs-attention line `launchd's switch
for the alert agent cannot be read: <reason>`, kept ahead of a not-installed or no-run-yet
line when those make the verdict cannot judge.

### Status as JSON

`status --format json` prints one line, the shared status object
([cw_status.md](../cw_status/cw_status.md)) with `tool` set to `crashsieve`, for a program
to read rather than a person. It carries the same verdict as the text form, mapped by
`report_from_lines`: a healthy verdict's lines become `status` rows, a needs-attention or
cannot-judge verdict's lines its reasons, the first of them the `summary`. An alert record
that cannot be read is a needs-attention reason, as in the text. A switched-off agent is
`cw_status`'s off report: verdict `off`, summary `off (switched off)`, exit 0, no rows or
reasons. A config that cannot be used prints a cannot-judge object, exit 2, its one reason
`the config cannot be used: <reason>`, rather than only the stderr line other modes print.
The object's `exit_code` is always the process's exit. Its one blocking call, the launchctl
query, is bounded at 10 seconds, so a client that allows a status command 20 seconds always
gets an answer.

```json
{"format": 1, "tool": "crashsieve", "exit_code": 2, "verdict": "cannot judge", "summary": "<reason>", "rows": [], "reasons": [{"kind": "cannot judge", "text": "<reason>"}]}
```

## Sweep page

`page` writes one static HTML page for reading the archive in a browser. Every alert run
that sweeps and records rebuilds it, as does `record` after writing the store the alert
agent reads. Beside it goes `waiting.json`, the waiting list for a client such as a
menu-bar app to read. What the page shows, where it is written, the waiting list's format,
its caps, and why it must stay local are in [crashsieve-page.md](crashsieve-page.md).

## Exit codes

| Code | Meaning |
| --- | --- |
| 0 | The mode did its work |
| 1 | capture: one or more files were conflicts and were left as they are; alert: alerting is not working (the store, the archive, the bucket rules, a full record, or the notification), or the sourcewarden leads file or the sweep page could not be used, and one `crashsieve:` line on stderr says why for each (the leads file's last) |
| 2 | A usage error, or a config, store, ledger, destination, page target, or report that cannot be used; one `crashsieve:` line on stderr says why. At install, also a launcher present but not healthy, said in one `ERROR:` line instead (*The agent*) |

`session-check` always exits 0, once its options parse (`--format json` with it is a usage
error, exit 2). `status` uses its own three codes: 0 healthy or switched off, 1 needs
attention, 2 cannot judge. `enable` and `disable` exit 0 done, 2 could not.

## The config file

Optional: `$XDG_CONFIG_HOME/crashwarden/crashsieve.toml`, else
`~/.config/crashwarden/crashsieve.toml`, read only when it exists. `--config` names another,
which must exist. Its keys are all optional: five paths, and the alert agent's daily time:

```toml
store = "<triage-folder>/signatures.toml"
ledger = "<triage-folder>/crash-log-triage.md"
evidence_root = "~/<bug-reports-folder>"
daily_at = "12:15"
buckets = "<triage-folder>/buckets.toml"
leads = "<sourcewarden-store>/leads.json"
```

`buckets` names the bucket-rules file. Without it, no claim file is read, every report is
`wild`, and every mode's output is as it was before buckets existed. A rules file that is
refused is exit 2 for `sweep` and `page`; `alert` records it and notifies as it does a
refused store, exit 1 (*When alerting cannot work*); `session-check` names it in its one
line, and `record`'s page rebuild in its one stderr line.

`leads` names sourcewarden's leads file (*Sourcewarden leads*). Without it, no crash is
compared with a sourcewarden lead and every output is unchanged. A file that is missing or
refused never stops `alert`, which records it and exits 1; `sweep --signature` names it in
one stderr line and still exits 0.

`~/` means the home folder, and any other relative path is relative to the config file's own
folder. `--store`, `--ledger`, and `--to` override the path keys. `daily_at` is two-digit
`HH:MM` on a 24-hour clock, `12:15` when absent; anything else is a config error, exit 2.
Install bakes it into the agent, so after changing it, install again (*The agent*).

## Files

| Path | What |
| --- | --- |
| `$XDG_CONFIG_HOME/crashwarden/crashsieve.toml`, else `$HOME/.config/crashwarden/crashsieve.toml` | the optional config, read only |
| `$HOME/Library/LaunchAgents/local.crashsieve.alert.plist` | the alert agent, written by install, removed by uninstall |
| `<state folder>/alerts.json` | the alert record, read by `status` and `session-check` |
| `<state folder>/alert.lock` | the alert run's lock |
| `<state folder>/alert-agent.log` | the agent's output |
| `<state folder>/sweep.html` | the sweep page, `0600`, rewritten by every alert run that sweeps, by `page` without `--to`, and by `record` on the store the alert agent reads |
| `<state folder>/waiting.json` | the waiting list, `0600`, written after the page by each of the same runs |
| `$XDG_STATE_HOME/crashkeep/presence.json`, else `$HOME/.local/state/crashkeep/presence.json` | crashkeep's optional pruned-report snapshot, read only (no-follow, 4 MiB cap) when building `sweep.html` to show the header pruning summary and `deleted`/`retired` pills; missing, symlinked, or invalid files are ignored |

The state folder is `--state`, by default `$XDG_STATE_HOME/crashwarden`, else
`$HOME/.local/state/crashwarden`. Uninstall removes the agent and its plist only.

## Examples

```bash
python crashsieve.py --mode sweep --since 2021-03-04
python crashsieve.py --mode sweep --path "<reports-folder>" --format json
python crashsieve.py --mode sweep --signature "<id>"
python crashsieve.py --mode sweep --config "<config-naming-leads>" --signature "<id>"
python crashsieve.py --mode sweep --bucket lab --since 2021-03-04
python crashsieve.py --mode record --bucket lab --since 2021-03-04 --entry "<slug>" --verdict ours --label "<label>" --summary "<summary>"
python crashsieve.py --mode record --store "<store>" --signature "<id>" --entry "<slug>" --verdict candidate --label "<label>" --summary "<summary>"
python crashsieve.py --mode ledger --store "<store>" --ledger "<ledger>"
python crashsieve.py --mode capture --signature "<id>" --to "<evidence-folder>"
python crashsieve.py --mode session-check
python crashsieve.py --mode page --to "<page-file>"
python crashsieve.py --mode install --store "<triage-folder>/signatures.toml"
python crashsieve.py --mode status
python crashsieve.py --mode status --format json
python crashsieve.py --mode disable
python crashsieve.py --mode enable
```

`samples/` holds invented reports, a store, and a ledger, with the commands to run against
them and their expected output; in `samples/page` the sweep page's sample inputs and its
golden pages; `samples/buckets.toml`, a sample rules file; `samples/sourcewarden-leads.json`
and `samples/leads-config.toml`, a sample leads file and the config naming it; and in
`samples/claims` the claim contract's vectors.

## Privacy

Rows, tables, and JSON stay on this machine: crashsieve sends nothing anywhere. Alert
notifications hold process names, exception types, IDs, and a matched sourcewarden lead's
function name only, never a file path; the
alert record and the agent's log stay in the private state folder. The committed files, the
store and the generated ledger, hold process names, symbols, and verdicts only, and the
store refuses any home-folder path. A sanitizer report's row keeps no path field and its
frames hold no source path, and crashsieve shows the row's fields only, never the report's
raw text, which can hold home-folder paths and whatever the program printed; `capture`
refuses it. Untrusted report text is printed safely: the table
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

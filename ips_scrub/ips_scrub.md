# ips_scrub

Scrubs a macOS crash report (`.ips`) so it can be attached to a bug report, checks a scrubbed
one, and writes the plain-text excerpt filed beside it. Run the check on every `.ips` before
you share it: a script that packages reports can refuse any file the check fails.

## Why it exists

A scrubber that redacts a fixed list of keys and keeps everything else passes through any
key a later macOS adds, as written, and a general-purpose PII scanner does not know what a
crash reporter key or a boot session UUID looks like. This tool rests on these decisions:

- **A keep-list.** Every top-level key not listed as kept is redacted, and a key on
  neither list is named on stderr, so the list grows only by decision.
- **Nested keep-lists.** Each object inside a kept key has a known key set, and any
  other key's value is redacted and named on stderr the same way.
- **The fault's own description is kept.** `os_fault` is kept with its own nested key
  set; any other key inside it is redacted like any other unknown nested key.
- **Only what a triager reads is kept.** `roots_installed` is kept, because a triager reads
  it to rule out a modified OS. Uptime, process start and exit times, charging status, and
  code-signing monitor and auxiliary info stay redacted.
- **Paths are rewritten, then everything is checked.** Home and per-user temp paths are
  always rewritten, then a leftover check runs over the whole output.
- **The excerpt is a mode of this tool**, built from the scrubbed report, so no
  introduction is edited by hand.
- **A failed check refuses.** `--mode check` exits `1` on a report that fails it, so a
  packaging script can refuse that report.

## Usage

```text
python ips_scrub.py --mode scrub --ips IN.ips --out OUT.ips
python ips_scrub.py --mode check --ips FILE.ips
python ips_scrub.py --mode excerpt --ips SCRUBBED.ips --out OUT.txt
```

| Option | Required | Default | Meaning |
| --- | --- | --- | --- |
| `--mode` | yes | | `scrub`, `check`, or `excerpt`. |
| `--ips` | yes | | The report to read. |
| `--out` | for `scrub` and `excerpt` | | Where the result is written, atomically. Refused with `check`, and refused when it is the input under any name. |

Exit codes: `0` written, or clean; `1` refused: the input is not a crash report, or the
leftover check failed, each reason printed to stderr as `file: reason`, and nothing written;
`2` usage or could not run (a missing or refused `--out`, or a file that could not be read or
written).

The `file` in a refusal is the file its reasons are about. A scrub that fails the leftover
check names `--out`: the check ran on the scrubbed result, and its findings are what would
have been written there, though nothing is written and an earlier file at `--out` stays as
it was. Every other refusal names `--ips`.

`--out` is compared with `--ips` by file identity, not by spelling, so a name differing only
in case (one file on a case-insensitive volume, macOS's default), a hard link, or a symbolic
link to the input is refused in every mode. A refused run writes nothing and leaves any
earlier file at `--out` as it was. A written file is created under a fresh unique temporary
name beside `--out` and renamed over it; `mkstemp` creates it with mode 0600, so it is
readable by its owner only.

## What each mode does

**`scrub`** reads the report once, refusing a file over 16 MiB, one that is not UTF-8, or
one that is not a JSON-object header line followed by a JSON-object body nested at most 64
deep. A key repeated in any object is refused, because a JSON reader keeps only the last
copy, so a real value followed by a redacted one would read as redacted; so are `NaN`,
`Infinity`, and a number too large for a float, which are not JSON. It then:

1. replaces the value of every top-level key not marked kept below with `"<redacted>"`,
   printing `IN: unknown key body.<key> redacted; ...` for a key on neither list;
2. inside each kept value, keeps only the keys [the nested keep-lists](#the-nested-keep-lists)
   name for each object, and redacts and reports any other key the same way, once per
   location (`body.threads[].frames[].<key>`), however many threads carry it. A key
   already holding `"<redacted>"` is not reported again, so scrubbing a scrubbed report
   prints nothing. An unknown key whose name is not a plain identifier
   (`[A-Za-z_][A-Za-z0-9_]*`), or would itself fail the check, is written, and reported, as
   `<unknown-key-1>`, `<unknown-key-2>`, and so on; a placeholder already there is kept;
3. rewrites, in every string left (header included, at any depth), a home folder of any
   account to `<home>`: `/Users/<name>` or `/home/<name>` in any case, with any run of
   slashes, plain or escaped as JSON text writes them (`\/`, as in a message quoting
   JSON), and past any `.` or `<any>/..` component before the name (so `Shared/..`
   followed by a name is a home, though the all-users `Shared` folder itself is not); the
   name runs to the next `/`, spaces included, stopping only at a double quote or a control
   character. `~<name>` is a home too, ending at any character a name cannot hold, except a
   C++ destructor's `::~Name(` or `~Name(`. A per-user temp folder
   `/var/folders/<a>/<b>/<c>` (with or without `/private`, in any case) becomes
   `<temp-dir>`. The folders between a home and the end of its path name the person's
   work (a client, a project), so they become `*`, the mask macOS writes itself:
   `<home>/Documents/<client>/Tool.app/Contents/MacOS/Tool` becomes
   `<home>/*/Tool.app/Contents/MacOS/Tool`, and `<home>/src/<project>/main.c` becomes
   `<home>/*/main.c`. What is kept is the program's name: everything from the first
   bundle (`.app`, `.appex`, `.bundle`, `.framework`, `.plugin`, `.xpc`) on, or else the
   last component. A path of one component after the home, or one macOS already masked
   (`<home>/*/...`), is kept as it is. The rewrite runs at most three passes over a
   string, since a rewrite can join the text around it into a new path; a string still changing after that (a contrived chain of `Shared`
   folders, say) refuses the report rather than costing a pass per path;
4. runs the leftover check on the text it is about to write, also searching for what it
   just removed, so a redacted value copied into a kept field is caught: each removed string
   of two or more characters as a whole word in any string; each removed integer value of
   three or more digits as a whole number inside a string (not one joined to a dot, which
   is a version or a decimal, and not in a binary's UUID) and as the whole value of an
   integer field whose key ends `Pid` (`termination.byPid`), but in no other integer field;
   and the removed parent and responsible process names, at any length, in any field naming
   a process (`termination.byProc`). Not searched for: the crashed process's own names
   (`procName`, `codeSigningID`, the header's `name`, `app_name` and `bundleID`, and
   `bundleInfo`'s identifier), because an XPC service's coalition is
   named by its own bundle identifier, which the report states anyway; its own `pid`, which
   a process that is its own responsible process repeats; a coalition name equal to a
   loaded image's bundle identifier, which `usedImages` lists anyway; and the integers inside
   a removed structure, whose counters matched version strings by chance. As with the
   account's names (below), none is looked for inside the text the scrub writes itself;
5. writes the output atomically, only if the check passed.

**`check`** runs the leftover check alone. Each string is searched as written and
percent-decoded, again and again until a pass changes nothing (at most eight passes), and
both forms and the names are compared in Unicode normal form C, so a `file://` URL, text
encoded several times over, or an accent written decomposed hides nothing. It fails on:

- a key outside the keep-lists whose value is not `"<redacted>"`, or whose name is neither
  a plain identifier nor a scrub placeholder, at the top level or inside a kept object;
- a home path or a per-user temp path of any account, in the spellings above, in any key or
  string value;
- any of the account's names (below) in any case: one of four or more characters anywhere
  inside a string, so inside a computer name or a volume name too; a two- or
  three-character one as a whole word; a one-letter one is not searched. The text the scrub
  writes itself (`<home>`, `<temp-dir>`, `<redacted>`, and the `<unknown-key-N>`
  placeholders) is skipped, so an account whose home folder is named `home` can still
  scrub, while a name written next to one of them is still found;
- any run of 32 or more hex digits, with or without dashes between them, anywhere except
  `header.slice_uuid`, `body.usedImages[].uuid`, and `body.sharedCache.uuid` when the field
  holds exactly one dashed UUID and nothing else, which is a binary's own. That is the
  shape of the incident, boot, sleep-wake, and crash-reporter keys and of the log
  signature.

The account's names are the union of the account database's login name, the home folder's
last component, the `LOGNAME`, `USER`, `LNAME`, and `USERNAME` variables, and each word of
two or more characters of the account's full name (an initial alone is dropped), all read at
run time.

Each finding prints its location and reason, never the value, and a key in the location
that itself fails the check, or is neither on a keep-list nor a plain identifier (one
holding a terminal escape or a line break, say), prints as `<masked-key>`, so a refusal
cannot leak what it found or act on the terminal.

**`excerpt`** refuses an input that fails the check, then writes the text excerpt in this
layout:

- the introduction, whose first line is
  `Original crash: <procPath> on <osVersion.train>, excerpt of the macOS crash report.`
  and whose three following lines are fixed;
- the process, signing, UUID, model, and OS lines, and the launch and capture times with
  their dates;
- the exception, termination, and ESR lines, and the VM region around the faulting address;
- the crashing thread's frames and its ARM64 registers;
- a binary-images block: each image on the crashing thread's stack, once, in the order the
  stack first reaches it, with its version, build, and UUID (`-` for one the report omits);
- the VM summary's writable, heap, stack, and total rows.

A field the excerpt needs that is missing or of the wrong type refuses the input, naming it.
An excerpt that needs analysis added by hand, such as annotations or a system log, is a
separate document and is not made by this tool.

## The keep-list

Each key the tool keeps or redacts by name. A test holds this table to the code, so a key
cannot be added to one without the other. `Part` is the header line or the body.

| Key | Part | Verdict | Why |
| --- | --- | --- | --- |
| `app_name` | header | kept | The crashed program's name. |
| `app_version` | header | kept | The program's version, which says which release crashed. |
| `build_version` | header | kept | The program's build number, the same. |
| `bug_type` | header | kept | The report type (309 is a crash); tells a triager how to read the rest. |
| `bundleID` | header | kept | The crashed bundle's identifier, which routes the report. |
| `is_first_party` | header | kept | Whether the program is Apple's, which routes the report. |
| `name` | header | kept | The process name. |
| `os_version` | header | kept | The OS release and build that crashed. |
| `platform` | header | kept | The platform number (macOS, Catalyst, a simulator). |
| `roots_installed` | header | kept | Whether system roots are installed: rules out a modified OS. |
| `share_with_app_devs` | header | kept | A sharing flag; describes the report, not the machine. |
| `slice_uuid` | header | kept | The crashed binary's UUID, which a symbolicator matches. |
| `timestamp` | header | kept | When the report was written; dates the crash. |
| `incident_id` | header | redacted | A per-report identifier that links the file to the machine's own logs. |
| `bug_type` | body | kept | The report type, repeated in the body. |
| `buildInfo` | body | kept | The project name and source version of the crashed build. |
| `bundleInfo` | body | kept | The bundle identifier and versions of the crashed program. |
| `captureTime` | body | kept | When the crash was captured, which the excerpt dates. |
| `codeSigningFlags` | body | kept | How the binary was signed, which bears on what it may load. |
| `codeSigningID` | body | kept | The signing identifier, naming the program. |
| `codeSigningTeamID` | body | kept | The signing team: empty for Apple and ad hoc builds, a vendor's public team otherwise. |
| `codeSigningTrustLevel` | body | kept | The signature's trust level. |
| `codeSigningValidationCategory` | body | kept | The signature's category (platform, developer, ad hoc). |
| `cpuType` | body | kept | The architecture that crashed. |
| `deployVersion` | body | kept | The report format's deployment version. |
| `developerMode` | body | kept | Whether Developer Mode is on, which changes what may run. |
| `exception` | body | kept | The exception type, signal, codes, and subtype: the crash itself. |
| `extMods` | body | kept | Counts of outside modifications to the process (thread injection and the like). |
| `faultingThread` | body | kept | Which thread crashed. |
| `instructionByteStream` | body | kept | The instruction bytes around the faulting address. |
| `ktriageinfo` | body | kept | The kernel's triage line for the fault. |
| `legacyInfo` | body | kept | The crashed thread's queue, in the older layout. |
| `modelCode` | body | kept | The hardware model, which hardware-specific bugs need. |
| `osVersion` | body | kept | The OS train, build, and release type. |
| `os_fault` | body | kept | The fault itself: its category, format, process, and subsystem. |
| `pid` | body | kept | The crashed process's own id, which ties the report to log lines; reused, not identifying. |
| `procLaunch` | body | kept | When the process started, which places the crash in a log. |
| `procName` | body | kept | The process name. |
| `procPath` | body | kept | The program's path, after the home and temp rewrite. |
| `procRole` | body | kept | The process's scheduling role. |
| `roots_installed` | body | kept | The installed-roots flag, repeated in the body. |
| `sharedCache` | body | kept | The shared cache's base, size, and UUID, which symbolication needs. |
| `sip` | body | kept | Whether System Integrity Protection is on. |
| `termination` | body | kept | The termination namespace, code, and reason. |
| `threads` | body | kept | Every thread's frames and the crashed thread's registers. |
| `throttleTimeout` | body | kept | The launchd throttle setting for a service. |
| `translated` | body | kept | Whether the process ran under Rosetta. |
| `trmStatus` | body | kept | A status flag of the report itself. |
| `usedImages` | body | kept | Every loaded image's name, version, UUID, and address: symbolication. |
| `version` | body | kept | The body's format version. |
| `vmRegionInfo` | body | kept | The memory region around the faulting address. |
| `vmSummary` | body | kept | The process's memory summary. |
| `vmregioninfo` | body | kept | The same region text, in the lowercase key some versions also write. |
| `bootSessionUUID` | body | redacted | Identifies one boot of the machine. |
| `chargingStatus` | body | redacted | Whether the machine was on power; not diagnostic. |
| `coalitionID` | body | redacted | The process group's id on this boot. |
| `coalitionName` | body | redacted | The app that launched the process, which shows what the user was running. |
| `codeSigningAuxiliaryInfo` | body | redacted | Code-signing auxiliary data; a triager does not read it. |
| `codeSigningMonitor` | body | redacted | The code-signing monitor state; a triager does not read it. |
| `crashReporterKey` | body | redacted | A stable per-machine key: identifies the machine across reports. |
| `incident` | body | redacted | The per-report identifier, repeated in the body. |
| `logWritingSignature` | body | redacted | A per-report signature. |
| `parentPid` | body | redacted | The parent process, which shows how the user ran the program. |
| `parentProc` | body | redacted | The parent process's name, the same. |
| `procExitAbsTime` | body | redacted | Exit time in machine ticks since boot; not diagnostic. |
| `procStartAbsTime` | body | redacted | Start time in machine ticks since boot; not diagnostic. |
| `responsiblePid` | body | redacted | The responsible app's process id. |
| `responsibleProc` | body | redacted | The responsible app's name, which shows what the user was running. |
| `sleepWakeUUID` | body | redacted | Identifies one sleep and wake cycle of the machine. |
| `trialInfo` | body | redacted | The experiment rollouts this machine is enrolled in. |
| `uptime` | body | redacted | Time since boot; not diagnostic. |
| `userID` | body | redacted | The account's user id. |

To keep a key a later macOS adds, add it to the right set in `src/ips_report.py` and a row
here with its reason; the scrub's stderr names it until then.

## The nested keep-lists

Each object inside a kept key keeps only these keys; `src/ips_nested.py` holds them, and a
test holds this table to it. Every set was read from the keys present in real crash reports
and in the test fixture, and holds only diagnostic keys. A path drops list indices; `*` is
any one register of a thread state, which all share one set. An object at a path not listed
has no known keys at all.

| Object | Known keys | Why |
| --- | --- | --- |
| `body.buildInfo` | `BuildVersion`, `ProjectName`, `SourceVersion` | The crashed build's project and source version. |
| `body.bundleInfo` | `CFBundleIdentifier`, `CFBundleShortVersionString`, `CFBundleVersion` | The crashed bundle's identifier and versions. |
| `body.exception` | `codes`, `message`, `namespc`, `rawCodes`, `reason`, `signal`, `subtype`, `type` | The exception itself: its type, codes, signal, and reason text. |
| `body.extMods` | `caller`, `system`, `targeted`, `warnings` | The groups of outside-modification counts. |
| `body.extMods.caller` | `task_for_pid`, `thread_create`, `thread_set_state` | Counts of each kind of outside modification. |
| `body.extMods.system` | `task_for_pid`, `thread_create`, `thread_set_state` | The same counts, system-wide. |
| `body.extMods.targeted` | `task_for_pid`, `thread_create`, `thread_set_state` | The same counts, aimed at this process. |
| `body.instructionByteStream` | `atPC`, `beforePC` | The instruction bytes at and before the faulting address. |
| `body.legacyInfo` | `threadTriggered` | The crashed thread, in the older layout. |
| `body.legacyInfo.threadTriggered` | `name`, `queue` | That thread's name and queue. |
| `body.osVersion` | `build`, `releaseType`, `train` | The OS train, build, and release type. |
| `body.os_fault` | `category`, `format`, `process`, `subsystem` | The fault's description, as observed in real reports. |
| `body.sharedCache` | `base`, `size`, `uuid` | The shared cache's address, size, and UUID, for symbolication. |
| `body.termination` | `byPid`, `byProc`, `code`, `flags`, `indicator`, `namespace` | How the process ended and what ended it. |
| `body.threads[]` | `frames`, `id`, `name`, `queue`, `threadState`, `triggered` | Each thread's stack, name, queue, and registers. |
| `body.threads[].frames[]` | `imageIndex`, `imageOffset`, `sourceFile`, `sourceLine`, `symbol`, `symbolLocation` | One stack frame: its image, offset, symbol, and source line. |
| `body.threads[].threadState` | `cpsr`, `esr`, `far`, `flavor`, `fp`, `lr`, `pc`, `sp`, `x` | The ARM64 registers macOS writes. |
| `body.threads[].threadState.*` | `description`, `matchesCrashFrame`, `objc-selector`, `symbol`, `symbolLocation`, `value` | One register's value and the annotations macOS adds to it. |
| `body.threads[].threadState.*[]` | `description`, `matchesCrashFrame`, `objc-selector`, `symbol`, `symbolLocation`, `value` | One general register (`x[n]`), the same. |
| `body.usedImages[]` | `CFBundleIdentifier`, `CFBundleShortVersionString`, `CFBundleVersion`, `arch`, `base`, `name`, `path`, `size`, `source`, `uuid` | One loaded image's name, versions, UUID, and address: symbolication. |

## Limits

- The check knows the shapes above and the exact values the scrub just removed. A value the
  keep-lists keep is trusted, so a new kind of identifier inside a kept field (a host name
  inside a log line, a path under `/Volumes` not naming the account) is not caught. Read the
  output before filing.
- The account's names are this account's; a report made on another account is checked for
  this account's names and for any account's home path, not for that account's other names.
- A name of four or more characters is matched inside any word, so one that is also part of
  an ordinary word refuses a report that merely contains that word. Read the location and
  scrub by hand when that happens.
- A home folder's name, and each folder after it, runs to the next `/`, because a name may
  hold spaces, so a home path ending a sentence (`/Users/<name> was not found`) takes the
  rest of the sentence with it, and one followed by another path
  (`<home path> copied to /tmp/x`) keeps only that path's last component. The rewrite
  errs toward removing too much.
- The folders between a home folder and the program or file are reduced to `*` only up to
  the first double quote or control character: a folder named `Client "Acme"` keeps the
  part after the quote, and the folders after it. A path under the temporary folder keeps
  its folders, and a remainder that already starts with `*` is kept whole, so a scrubbed
  report scrubs to itself.
- What the rewrite does not recognize stays as written: a relative `Users/<name>/...`
  with no leading slash, another account's `/private/var/<name>` or `/Volumes/<name>`,
  and free text in a kept field (an exception message, a thread or queue name) that names
  a person, a client or a project without a path. Read the output before filing.
- An Intel or Rosetta thread state's registers are not in the nested lists yet: the scrub
  redacts them and names each on stderr until they are added.

## Layout

| Path | Holds |
| --- | --- |
| `ips_scrub.py` | The CLI and the three modes. |
| `src/ips_parse.py` | Reading and bounding a report into its header and body, importable alone. |
| `src/ips_report.py` | Writing a report and the top-level keep-list; re-exports the parsing names. |
| `src/ips_nested.py` | The nested keep-lists. |
| `src/ips_redact.py` | The keep-lists applied, and the path rewrite. |
| `src/ips_check.py` | The leftover check. |
| `src/ips_account.py` | The account's names the check searches for. |
| `src/ips_excerpt.py` | The text excerpt. |
| `tests/` | The grouped suites, run by `test_ips_scrub.py`, with an invented report as fixture. |
| `samples/` | An invented report and both outputs, for checking the tool by hand. |

`parse_report` and `rewrite_paths` read untrusted text, so each has Hypothesis properties in
`tests/test_fuzz.py`; the `# fuzz-target` comment above each marks it as a property-test
subject. The same file holds the leftover check to its handling of the scrub's own text.

## Tests

```bash
python -m unittest -v test_ips_scrub
```

Run from this folder, with the suite's `test` extra installed, since `tests/test_fuzz.py`
holds Hypothesis properties. Every test works on an invented report in a temporary folder,
so no test reads a real crash report or writes outside that folder. One test reads your own
entry in the account database, to prove the lookup works; the others pass in or replace the
account names the leftover check searches for. There are no live tests and no opt-in
variables.

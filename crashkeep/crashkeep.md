# crashkeep

Copy macOS and Windows crash reports to an archive folder before the system prunes them.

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
and `--mode status` reports it. The `sources` key in the config replaces the list;
`extra_sources` appends to it without repeating the defaults.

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
On Windows a browser's folder is not even listed (*On Windows*, below).

The agent's `WatchPaths` holds the configured folders that existed at install, the folders
install's own discovery found, every folder the last run recorded as `discovered`, and the
shared devices folder (*Reports from an iPhone or an Apple TV*, below). A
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

Every added device's crash logs land in one shared folder,
`~/Library/Application Support/crashwarden/devices/`, one subfolder per device, where
`devicepull` ([devicepull.md](../devicepull/devicepull.md)) copies them. crashkeep needs no
setting for it. Install makes the folder (mode `0700`) and always watches it, and every run
reads each device folder there, so **a device added later needs no config edit and no
reinstall**. `cw_devices` ([cw_devices.md](../cw_devices/cw_devices.md)) says where the
folder is, which folders in it count (real ones only, never a link or a dot name), and how a
new report in a subfolder wakes crashkeep.

- The device folders are not configured sources, so status never takes one for an edit since
  install. One that `sources` also names is read once.
- A run reads at most `MAX_DEVICE_FOLDERS` of them. Any past that, or a shared folder that is
  a link or cannot be listed, is one unreadable-source line, so status needs attention and
  the run counts no archived report as deleted.
- Install refuses (exit `2`) when a link or a file stands in the shared folder's place.
- An agent installed before crashkeep watched the folder needs one reinstall, which status
  asks for. Until then its runs read the devices, but a new report there starts none.

A device's reports can also come from a folder of your own. crashkeep reads only regular
files directly inside a source, never its subfolders, so they must land there flat. Name that
folder in `extra_sources`, which appends to the four defaults without repeating them:

```toml
archive = "~/<archive folder>"
extra_sources = [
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
  a VPN can prevent. To make this copy daily and unattended, use `devicepull`, which also
  flattens the device's subfolders; it copies an iPhone or iPad through `idevicecrashreport`,
  with no Developer Mode.

Install again after changing `sources` or `extra_sources` so the agent watches the new list.
Added devices need no install: they are in the shared folder the agent already watches.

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

### On Windows

A run on Windows keeps `.dmp` files only, from every source: anything else is skipped unread
and counted. An inbox works as it does on macOS. A Task Scheduler task runs crashkeep every hour
(*The hourly task on Windows*). With no `sources` key, these are read:

- `%LOCALAPPDATA%\CrashDumps`, where Windows writes your programs' dumps, and its `lab` folder;
- the same folder in the profiles of the four service accounts: SYSTEM's two (64-bit and
  32-bit), LocalService, and NetworkService;
- `%SystemRoot%\Minidump` and `%SystemRoot%\LiveKernelReports` (including subdirectories up to
  two levels deep, such as `WATCHDOG` and `WHEA`, skipping junctions), where Windows writes
  kernel minidumps and live kernel dumps. `%SystemRoot%\MEMORY.DMP` (full kernel memory dumps)
  is excluded.

A folder that does not exist is quiet; one that refuses access is an unreadable-source line.

**Vendors' folders.** Windows' `LocalDumps` registry key can name a folder for one program, and
installers add such keys. Every run reads them and adds each folder. It must be a full path on
a lettered local drive, not a whole drive or a network path, not around or inside the archive,
and not in a browser's folder unless it is one of that browser's known crash folders. It must
also be clear of your private stores: not one of them, inside one, or a folder that holds one.
Those are the stores discovery passes over (below), your `Documents` folder, and your OneDrive,
iCloud Drive, Dropbox, and Google Drive folders. The one exception is a vendor's own folder
inside `%LOCALAPPDATA%\Temp`, which is read, though never `Temp` itself. The same holds for every
other account: the folder that holds the accounts' profiles is refused with all in it but your own
home folder, and so is the Windows folder with all in it but the four service accounts'
`CrashDumps` folders. Each check is made on the path as written, then as Windows resolves it. A
refused folder is one unreadable-source line. So is a program's key that cannot be read, or the
registry as a whole, and the run goes on.

**Crashpad folders.** Discovery searches `%LOCALAPPDATA%` and `%APPDATA%` to the same depth, for
Windows' own Crashpad folder, `reports`. The record names what it finds starting `Local/` or
`Roaming/`. The privacy rule above holds, more strictly: a browser's folder is never listed,
not even its top level. Only the fixed paths in `BROWSER_CRASH_FOLDERS`, in
`src/ck_browsers_windows.py`, are looked up, so a browser laid out in some other way is missed
until its path is added. Temporary files, packaged apps' data, mail, and Windows' stores of
passwords and keys (`PASSED_OVER`) are neither listed nor looked into.

**Links.** A folder junction looks like a plain folder, and here it counts as a link: discovery
never follows one, and a source reached through one is an unreadable-source line, not read. The
check starts below your home folder, the two application data folders, or the Windows folder,
so a profile that itself sits behind a junction still works.

A program that owns one of these folders could put a junction in its place after that check. So a
run holds each folder open while it lists it and copies from it, reads it only if it is really
where the checked path says, and reads a dump only if the file it opened is really in that folder.
Meanwhile programs can still create, rename, and delete files in the folder, but Windows refuses to
rename or delete the folder itself. One that fails the check is an unreadable-source line, or a
failure line when a dump fails it.

**Copying.** A dump that a program still has open, or that changed in the last 60 seconds, waits for
a later run, and is counted as waiting. One dump may be up to 64 MB, or 4 GB directly in
`%LOCALAPPDATA%\CrashDumps\lab` and in no other folder of that name; of a larger one only an excerpt
is kept (below). A dump is archived under its own name, its suffix always written `.dmp`, and one
already kept is recognized by its name, size, and time without being read again. A run leaves 10 GB
free on the archive's drive: when a copy would not, one failure line says so, and the dumps still to
copy wait. A copy never locks the original, so its owner may delete it meanwhile. A path too long
for Windows to open is a failure, not a dump gone before it was read.

**Excerpts.** Some programs have Windows write full dumps of them, which can run to gigabytes. Of a
dump over its limit crashkeep keeps an excerpt: a small minidump of its own, 8 MB at most and most
often far less, which crashsieve signs as it would the whole dump. It is named `<name>.excerpt.dmp`,
has the dump's own time, and counts as copied; a line on stderr names the dump and its size.

- It holds the dump's header, the system and process details, the exception, the list of modules
  with their names, the crashing thread with its registers, and that thread's stack from the stack
  pointer up, at most 1 MB. A stack whose size the dump does not state is left out, since what
  follows it is other memory. A list of up to 64 unloaded modules is kept too.
- No excerpt is made of a browser's dump: it would mean reading the threads and memory in it, which
  the privacy rule above allows nobody. Such a dump is copied whole or, over its limit, named and
  left where it is. It is a browser's when it is in a browser's folder or named for a browser
  (`chrome.exe.1234.dmp`), by the words in `src/ck_browsers_windows.py`. A browser with a name
  not listed there, whose dump is in Windows' own folder, is not recognized.
- It leaves out all other memory, the other threads, the modules' debug records, open handles,
  comments, and anything else in the dump. The stack is still the program's own data, so an excerpt
  is as private as any other dump.
- To see the crash's call stack in Windows' debugger, type `.ecxr` first. It moves to the moment of
  the crash, which is where the stack kept here begins.
- The whole dump stays where it was, untouched, until the program that made it removes it. To keep
  it whole, copy it yourself before then.
- When no excerpt can be made, because the dump has no exception, is a `PAGEDU64` kernel dump
  over the 64 MiB cap, or is malformed, the dump is skipped: each run names it and its size on
  stderr and goes on, and status gives the number without needing attention.
- A whole dump whose own name ends `.excerpt.dmp` is archived as `<name>.excerpt.whole.dmp`, so that
  an excerpt's name always means one.

**Interrupted copies.** A run that is killed, by a shutdown say, can leave a part of a dump under
a hidden name ending `.partial`. The next run removes it, while it holds the run lock: only a
plain file, directly in one of the archive's month folders, whose name is exactly the one
crashkeep gives a dump it is copying. A folder or a link of that name stays, and so does the rest
of a dump whose own name is over 128 bytes, since its hidden name is cut short. One that
cannot be removed is one line on stderr, and the run goes on.

**The archive.** Windows ignores a private file mode, so only your profile's permissions keep
other accounts out. An archive outside your home folder is refused, as is one in OneDrive,
iCloud Drive, Dropbox, or Google Drive, with links resolved first.

**Windows' own settings.** `--mode windows-setup` writes a script that makes the settings
crashkeep wants, and one that undoes them, and changes nothing itself:

- Windows keeps the last 100 small dumps of every program.
- Each program in `lab_programs` gets full dumps, the last 10, in the `lab` folder.
- Your account may read the four service accounts' dump folders, by way of a new folder that
  takes the old one's place (*The service folders*, below).
- Your account may read `%SystemRoot%\Minidump` and `%SystemRoot%\LiveKernelReports`, by way of
  new folders that take the old ones' places (the same folder-swap mechanism as *The service
  folders*, below); older dumps stay in the renamed `-before-crashkeep` folders without that
  access, and the undo script reverses the setup.

The mode prints today's values, the changes, and how to run either script as administrator: a
line for the Run box, which opens a PowerShell window without your profile, your modules, or the
variables in `CLEARED` (`src/ck_winsetup_modes.py`), then a line to paste there. Windows asks for
consent in between. The prompt should show Windows Command Processor, verified publisher
Microsoft Windows; answer No to anything else. The window's title may name `cmd.exe`, which
started PowerShell in it: it is the right window when its prompt starts with `PS`. The pasted line
runs the script only if it is still, byte for byte, what crashkeep wrote. Run the mode again to
see both lines again, and after any change to `lab_programs`.

A lab program whose key another program made is left alone, and the mode says so. Once that key is
gone, or holds just what crashkeep would write, the next setup makes it crashkeep's, and the undo
then removes it.

The Windows folder in all of this is the one Windows itself reports. If the `SystemRoot` variable
names another, the mode stops with nothing written.

**The record and the undo.** The values from before the first setup stay in `windows-setup.json`,
in the state folder, and no later run replaces them. They can be out of date: you may run the
setup weeks after the mode, or another program may change the values after an undo. When today's
values are neither the record's nor the setup's own, and no program has crashkeep's key for full
dumps, the mode says so. To record afresh, first run the undo script, then delete
`windows-setup.json`, then run the mode again. Never skip the undo: with the setup on, today's
values are partly the setup's own, and the new record would keep that mix for good.

Undoing leaves `DumpType` or `DumpCount` alone, and says so, when it no longer holds what the
setup wrote, since another program changed it.

**The service folders.** Setup never changes the permissions of a folder that exists, because
Windows would hand the change down to whatever the service has put inside. It makes a new, empty
folder that you can read, checks that the service can still write there, and puts it in the old
one's place. Administrators own the new folder, and the rule setup adds lets you read it and no
more. LocalService and NetworkService keep full control of theirs, so what is in one is only as
trustworthy as that service.

- **Older service dumps are not collected.** They stay in the old folder, beside the new one,
  named `CrashDumps-before-crashkeep`, and you still cannot read them.
- A folder you had already given yourself access to, by the same rule, is left as it is by both
  scripts. So is one that was changed since the setup, by the undo.
- A folder that cannot be done, such as one with a junction in the way, is named as `NOT DONE`.
  The rest go on, and the script ends in an error. Fix the cause, then run the same script again.
  The registry settings are made all the same, even when every folder is `NOT DONE`.
- Permissions set on the old folder itself are copied to the new one when Windows gives them to
  such a folder: full control for the accounts that write there, and passing through for isolated
  desktop apps (the capability `isolatedWin32-userProfileMinimal`). A folder that takes nothing
  from the folder above is replaced by one that takes nothing either.
- A folder with any other permission of its own is `NOT DONE`. The setup does not know what it is
  for, and the service could lose its dumps without it. The message names each one.
  Leaving the folder is the safe choice, and its dumps are then not collected. It can be done only
  after you remove those permissions yourself, knowing what they are for.
- When a service has no `CrashDumps` folder, setup makes it, and any missing folder above it.
  Those above stay, after a later step that fails and after an undo.

Undo puts the old folder back. It deletes no folder that holds anything, and prints the path of
each one it leaves beside `CrashDumps`:

| Name | What it holds |
| --- | --- |
| `CrashDumps-from-crashkeep-<id>` | Dumps made while the setup was on, which you can still read |
| `CrashDumps-before-crashkeep` | The old folder, when it could not go back |
| `CrashDumps-kept-<id>` | A folder replaced by a later setup, while an older one was still kept |
| `CrashDumps-new-<id>` | A new folder from a step that was cut short, by closing the window for example; undo names it, and removes it if it is empty |

Leave these where they are: they cost disk space and nothing else, and no later step needs them
gone. Deleting one as an administrator is not safe while the service can change it, since it could
swap the folder, in the same moment, for a link to files of its choosing.

**The limit.** These steps narrow what a program already running as you could do to a window you
open as administrator. They do not end it: the .NET runtime inside PowerShell also reads settings
from your account's part of the registry, for example, and such a program could change what you
paste. That is a limit of Windows for an account that is an administrator.

## What counts as a real crash

- An `.ips` file whose first-line JSON header has `bug_type` `309` (a real crash) without
  `isSimulated` set, or `bug_type` `210` (an Apple kernel panic). That leaves out
  memory-pressure records (`JetsamEvent`, `bug_type` `298`) and simulated faults
  (`ExcUserFault_*`), which share the extension.
- A `.panic` file: an Apple kernel panic report (JSON-headed or plain text), matched by its
  extension.
- A `.hang` file: a frozen app. It has no `.ips` header, so it is matched by its extension.
- A `.dmp` file: a minidump, written by Windows, Crashpad, Breakpad, or another reporter. Its
  first `PREFIX_BYTES` are checked for the exception code Crashpad gives a dump taken with no
  crash (`SimulateCrash`): `0x43507378` on macOS, and `0x0517A7ED` in a dump whose system-info
  stream says Windows. Such a dump is skipped as a simulated minidump, as an `.ips` simulated
  fault is. Any other `.dmp` is kept, so truncated or non-Crashpad dumps are never dropped. So
  is a simulated one whose exception or system-info stream lies past those bytes; crashsieve,
  which reads much more of it, lists it as simulated and never announces it.
- In the inbox only, a sanitizer report: a start line and a `SUMMARY:` line, or a start line
  left unfinished for 24 hours (*Sanitizer reports from an inbox*, above).
- Nothing else. `.diag` resource telemetry and anything unparsable are skipped and counted.

Only a bounded prefix of each `.ips` is read, enough for the header and the `isSimulated`
key, so a huge or hostile file cannot make a run read without limit. A file whose name alone
decides it is never opened. Every read, the prefix and the copy, refuses a symbolic link or
anything but a regular file at the name, even one put there after the folder was listed, and
never waits on a named pipe; the copy reads at most 64 MiB, failing a larger file. Each refusal
fails that file only.

A known limit, on macOS: a minidump over that 64 MiB cap is never kept, and fails loudly on every
run (exit `1`, and status needs attention) until it is moved or the cap is raised. No minidump
seen in testing there came near it; the largest was under 3 MB. On Windows an excerpt of it is kept
instead (*On Windows*, above).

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
those minidumps once the folder they are written to is a configured source, so add VLC's
crash folder with `extra_sources` without repeating the defaults:

```toml
extra_sources = ["~/<VLC crash folder>"]
```

A Crashpad app's dumps need no configuration:
its folders are discovered (*Crashpad folders, found on every run*, above). A reporter that is
not one of these stock libraries is unclassified.

### What is left out on Windows

crashkeep keeps the dumps Windows and Crashpad write, so a failure that leaves none is not in the
archive, and no line says it is missing:

- **Full kernel memory dumps (`%SystemRoot%\MEMORY.DMP`) and kernel dumps over 64 MiB.**
  Windows kernel minidumps in `%SystemRoot%\Minidump` and live kernel dumps in
  `%SystemRoot%\LiveKernelReports` up to 64 MiB are collected once `--mode windows-setup`
  grants read-only access; `%SystemRoot%\MEMORY.DMP` is excluded and any `PAGEDU64` kernel
  dump larger than 64 MiB is skipped without excerpting.
- **Hangs.** A program that stops responding and is closed has not crashed, so `LocalDumps` writes
  nothing for it. Only macOS's `.hang` reports are kept.
- **Programs that turn error reporting off**, or catch the crash themselves and exit. Windows then
  writes no dump. One whose own reporter writes minidumps into a folder of its own, not a Crashpad
  one, is kept once `extra_sources` names that folder.
- **Programs started by one that turned it off.** A program passes its error mode to each one it
  starts, and Git Bash, among others, switches the crash dialogs and Windows' error reporting off
  that way. A lab program started from such a shell crashes and leaves no dump. Start it from
  Explorer, or with the `CREATE_DEFAULT_ERROR_MODE` flag.

A vendor's own `LocalDumps` key can also have Windows keep very few dumps of that program, so that
some are gone before the hourly run.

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
  the inbox when one is configured, each folder the last run discovered, and the shared
  devices folder);
- when it is loaded, at install and at each login (`RunAtLoad`);
- once a day, at noon unless the config's `daily_at` names another time, for anything a
  sleeping Mac's missed trigger left behind.

A `ThrottleInterval` of 30 seconds bounds how often a crash loop can start it. A run holds a
lock in the state folder, so two runs never copy at once; a run that finds the lock held exits
`0`: the holder takes the new report if it lists the folders after this trigger fired, and
otherwise the next trigger picks the report up. Every trigger is a full run, and a run with
nothing new copies nothing, so there is no "only if due" option. The agent runs at normal
priority (`ProcessType` `Standard`), since a busy Mac holds a `Background` run back for many
minutes while new reports wait.

Install bakes the absolute path of the interpreter running it into the agent, so launchd's
minimal `PATH` cannot pick another Python. Run from a Homebrew formula, it names the
interpreter and the script through the formula's `opt` link, so the agent keeps working after
an upgrade removes the old version. The agent's own output goes to `agent.log` in the
state folder. When the tree also holds the stable launcher (the author's source tree does; a
published copy does not), install starts the agent through it instead, or refuses at exit
`2` while it is unhealthy ([cw_launcher.md](../cw_launcher/cw_launcher.md)); a published
copy always installs the direct form. The plist, in either form, names Crashwarden.app (`local.crashwarden.menubar`) through `AssociatedBundleIdentifiers`, so System Settings' Login Items lists the agent under that app.

### The hourly task on Windows

`--mode install` creates a Task Scheduler task, `local.crashkeep` in the `LocalAgents` folder. It
runs `--mode run` every hour and at each sign-in, with no window, and Task Scheduler stops a run
that takes over 30 minutes. Windows has no counterpart to `WatchPaths`, so a new dump is kept
within the hour, not within seconds.

A run that kept something then starts crashsieve's alert task, `local.crashsieve.alert`, when that
is installed and switched on. It does so after releasing the run lock. A start that cannot be
confirmed is one line in the log and never changes the exit code: the alert may have run all the
same, since a short run can end before Task Scheduler reports it, and it also runs once a day by
itself.

The task has no output of its own, so what a run prints goes to `agent.log` in the state folder.
A run that finds the log past 1 MB empties it first.

## Options

| Option | Default | Meaning |
| --- | --- | --- |
| `--mode` | required | `run`, `status`, `install`, `uninstall`, `enable`, `disable`, `show-config`, `set-config`, or, on Windows only, `windows-setup` |
| `--config` | `$XDG_CONFIG_HOME/crashkeep/config.toml`, else `$HOME/.config/crashkeep/config.toml` | the config file |
| `--state` | `$XDG_STATE_HOME/crashkeep`, else `$HOME/.local/state/crashkeep` | the state folder: the last run's record and the lock |
| `--archive` | none; on Windows `%LOCALAPPDATA%\crashwarden\archive` | install or set-config only: the folder copies go to |
| `--daily-at` | none | set-config only: daily run time as `"HH:MM"` on a 24-hour clock |
| `--inbox` | none | set-config only: sanitizer inbox folder; empty string `""` removes the key |
| `--sources-json` | none | set-config only: JSON array of watched source folders (non-empty) |
| `--extra-sources-json` | none | set-config only: JSON array of extra source folders (may be empty) |
| `--format` | `table` | status, show-config, or set-config only: `table` or `text`, lines for a person, or `json`, one JSON object for a program |

`--archive` with any mode other than `install` or `set-config` is a usage error (exit `2`),
`--daily-at`, `--inbox`, `--sources-json`, and `--extra-sources-json` are valid only with
`set-config`, and `--format` other than `table` is valid only with `status`, `show-config`,
or `set-config`.

## The config file

TOML, with the keys below. A path starting `~/` is under your home folder; any other relative path
is relative to the config file's own folder.

| Key | Required | Meaning |
| --- | --- | --- |
| `archive` | yes, but for Windows | the folder copies go to; it may not be a source or inside one. On Windows it defaults to `%LOCALAPPDATA%\crashwarden\archive` |
| `sources` | no | the folders to watch, replacing the four defaults above |
| `extra_sources` | no | additional folders to watch, appended to `sources` (or the four defaults when `sources` is omitted), deduplicating resolved paths in order; default `[]` |
| `warn_size_mb` | no | the archive size, in MB, past which status needs attention; default 500, or 5000 on Windows |
| `discover_crashpad` | no | `true` or `false`: whether each run and install also finds the Crashpad folders under Application Support; default `true` |
| `daily_at` | no | the daily run's time, `"HH:MM"` on a 24-hour clock with two digits each, such as `"06:30"`; default `"12:00"`. Anything else fails the config load, and so does the key itself on Windows, where crashkeep runs every hour |
| `inbox` | no | the folder sanitizer reports are written into (*Sanitizer reports from an inbox*); it may not be the archive, inside it, or a source. Unset means no inbox |
| `lab_programs` | no | Windows only: the programs whose full dumps are kept, each an exact file name ending `.exe`, with no folder and no wildcard; default `[]` |

On macOS `archive` has no default: you choose it at install.

`sources`, `extra_sources`, `inbox`, and `daily_at` are baked into the agent's plist at install, so an edit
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

Its `devices` says install watched the shared devices folder. A record written before this key
existed reads it as `false`, which is one needs-attention line until a reinstall.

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

Where `/etc/fstab` mounts a scratch volume at `<scratch-volume>`,
install bakes `TMPDIR`, that volume's `tmp` folder, into the agent's environment, so the
agent's temporary files land there; elsewhere the plist carries no environment. The fstab is
read at install, so install again after the volume is added or removed.

Check health:

```bash
python crashkeep.py --mode status
```

For a program, such as a menu-bar app, `--format json` prints the same verdict as one line
of JSON instead, built by the shared `cw_status` report, with the same exit code:
each line a healthy status shows becomes a `status` row, and each line of a failing one a
reason, `needs attention` for exit `1` and `cannot judge` for exit `2` or `75`. The discovery note,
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

### Install, check, and remove on Windows

The modes are the same, and install needs neither a config nor `--archive`:

```bash
python crashkeep.py --mode install
python crashkeep.py --mode status
python crashkeep.py --mode disable
python crashkeep.py --mode enable
python crashkeep.py --mode uninstall
```

**Install** writes a config naming the archive when there is none, creates the archive, the state
folder, the inbox when one is configured, and the `lab` folder, then creates the task. It prints
how many folders a run would read now, and a line for each one refused. It then starts the first
run and says so. A start that cannot be confirmed is one line, and still exit `0`: a short run can
end before Task Scheduler reports it, and the task runs within the hour anyway. Waiting to confirm
it can take about 30 seconds. The task names the `pythonw.exe` beside the interpreter that ran
install, the config, and the state folder, and nothing else. Each run reads the config and
searches for folders afresh, so a config edit needs no new install; a moved interpreter does. The
settings Windows itself needs are a separate step, `--mode windows-setup` (*On Windows*).

**Status** reads Task Scheduler once, for 10 seconds at most, and judges as it does on macOS,
with these differences:

- The agent is called the hourly task. When Task Scheduler's answer cannot be read, that is one
  line at exit `1`, and the other checks still run. There is no exit `75`.
- The last run is too old once the PC has been awake for more than 3 hours since it. That count
  starts again with each boot, so on a PC that restarts often it can stay short. The last run is
  therefore also too old when it finished over three days ago and that count is over an hour, by
  which the hourly task was due. A PC that was off or asleep for a week has that hour before status
  says anything. A run that recorded no awake time is held to this boot's own, and when that is not
  known either, the limit is three days alone, as on macOS.
- Windows' own settings are checked: the values `--mode windows-setup` sets, a full-dump key for
  each of `lab_programs`, and whether each service account's `CrashDumps` folder exists and can be
  listed. No dump is opened. Each problem is one line at exit `1`, and so is a registry that
  cannot be read.
- What the last run could not read is said to be that run's, with its time: `the last run (<time>)
  could not read a source: ...`. The line about a service account's folder that can be read by now,
  because the setup script has run since, ends `; this account can read it now`, and the next run
  clears it. One that still cannot be read, or is gone, has only the settings line above.
- Waiting dumps are named apart from inbox reports: `N dump(s) waiting`. So are dumps too big to
  keep whole that gave no excerpt: `N dump(s) over the size limit gave no excerpt`.

**Uninstall** removes the task only. When Windows' settings were changed with
`--mode windows-setup`, it also names the script that undoes them, which it never runs.
**Disable** and **enable** switch the task off and on in Task Scheduler.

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
  at all, as opposed to a malformed one). Any attention line found as well (a changed daily
  time, say) is printed ahead of it.
- `75`: launchd was too slow to answer, and nothing else is wrong. Each call gets 30 seconds, and
  every other check still runs, so any real problem is found and decides the code (`1` or `2`)
  and the summary, with the slow line after it. While the switch is slow, an agent may be off
  unless launchd says it is loaded, so its absence, an old run, and a missing record are not
  held against it. A record that cannot be read as one, its finish time included, still is.

`1` also covers a folder the last run discovered that the installed agent does not watch, and
an agent that does not watch the shared devices folder.
A failure to keep a report is named by the report and its error, not by the run, so the same
failure in the next run reads the same. The text prints a line for each, `failed to keep a report:
<report>: <error>`, at most the 20 the record keeps, and one more with the count of the rest. A
line-based monitor knows a failure by its line and leaves counts out, so past 20 it is silent when
the rest grow; the app is not. In JSON one reason stands for them all, naming the first. Each reason there also has a
`cause`; that one has `causes` too, one for each line of the text, so a tray keeps each quiet on
its own and one that clears never brings the others back. The archive's holds the last multiple of `warn_size_mb` passed, so it changes only when the
archive grows past the next. In the text, launchd reads that failed are under `Could not read:`
and reads that ran out of time under `Ran out of time:`.

After its lines, status prints the discovery note, under `Notes:`, when the last run recorded
any folder:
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

On Windows, Task Scheduler confirms a switch, an install, and an uninstall in launchd's place.
`--mode status` differs in more than that:

- It never exits `75`. Task Scheduler's answer has no form for "too slow", so one that ran out of
  time is an unknown answer, exit `1`.
- No line is about a config edit, a plist, or an install record. The task holds two paths only, and
  each run reads the config afresh. Nor is there one about a folder or the devices folder not
  being watched.
- Exit `1` also covers Windows' own settings, and a last run over three hours of awake time ago
  (*Install, check, and remove on Windows*).

`--mode show-config` and `--mode set-config`:

- `0`: `show-config` printed the current validated settings (or defaults when no config file
  exists); `set-config` validated the edited config and replaced `config.toml` atomically at
  mode `0600` under `<state folder>/config.lock`, preserving comments and untouched keys.
- `2`: invalid or unreadable config, no edit option given to `set-config`, malformed JSON in
  `--sources-json` or `--extra-sources-json`, lock held by another edit, or a rejected
  resulting config (leaving `config.toml` untouched).

`--mode windows-setup`: `0` when both scripts are written, `2` when anything stops it.

`--mode install` and `--mode uninstall`:

- `0`: done, confirmed by launchd. On Windows an install whose first run could not be confirmed
  as started is `0` too.
- `2`: refused or failed: no archive for a new config, an archive the config refuses or
  that differs from the config's, nothing to watch, a launcher present but not healthy,
  launchd not settling, or a write that failed. The reason is one line on stderr. Windows needs
  no archive named, watches nothing, and has no launcher; there `2` also covers no `pythonw.exe`
  beside the interpreter, and a link where the `lab` folder goes.

## Files

| Path | What |
| --- | --- |
| `$HOME/Library/LaunchAgents/local.crashkeep.plist` | macOS only: the agent, written by install, removed by uninstall |
| `%USERPROFILE%\AppData\Local\LocalAgents\local.crashkeep.xml` | Windows only: the file the hourly task was registered from, written by install, removed by uninstall; crashsieve's session line reads it |
| `<state folder>/last.json` | the last run's finish time, counts (`copied`, `present`, `skipped`, `failed`, `pruned`, and `waiting`, `waiting_dumps`, `no_excerpt`, `unreadable_more`, `discovered_more` and `unlisted_more` when not 0; `waiting` includes `waiting_dumps`, and `skipped` includes `no_excerpt`), on Windows `awake_s`, the seconds that boot had been awake when the run finished, when known, optional archive pruning counts (`archive_total`, `archive_retired`, and `archive_deleted`, omitted when unset; `archive_deleted` is omitted when a source was unreadable or failed), its unreadable-source and failure lines (capped in number, each clipped to 1 KiB as JSON), and the folder names `discovered` and `unlisted` (capped in number, each at most 1 KiB as JSON), read by status and install; a record without `pruned` or one of the counts written only when not 0, from an earlier version or a run with nothing to count, reads it as 0, and one without the names reads them as empty |
| `<state folder>/presence.json` | format-1 presence snapshot (mode `0600`, 4 MiB cap) recording `finished`, the resolved `archive` path, whether the source scan was `complete`, and sorted disjoint lists of archive-relative POSIX paths for watched source reports (`.ips`, `.hang`, `.dmp`) currently matched in `active` vs `Retired` source folders; if serialized bytes exceed 4 MiB, any stale file is removed and a warning is printed to stderr without failing the run |
| `<state folder>/installed.json` | macOS only: the install record: the configured `sources`, `daily_at`, `inbox`, and `discovered` folders the last install baked in, and whether it watched the shared `devices` folder, read by status |
| `<state folder>/run.lock` | the run lock |
| `<state folder>/config.lock` | the config edit lock held by `--mode set-config` |
| `<state folder>/agent.log` | the agent's output |
| `<state folder>/windows-setup.json` | Windows only: its settings before `--mode windows-setup` first changed them |
| `<state folder>/windows-setup.ps1` | Windows only: the script that makes the settings, written by `--mode windows-setup`, run by you as administrator |
| `<state folder>/windows-setup-undo.ps1` | Windows only: the script that undoes them, written and run the same way |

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
No test creates, changes, or starts a real Task Scheduler task.

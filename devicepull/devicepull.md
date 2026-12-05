# devicepull

Copy each configured device's crash logs from the device, flat, into a folder on this Mac.

## Why it exists

An iPhone, an iPad or an Apple TV keeps its own crash logs, and a device that never syncs
with Finder never hands them over. A tool can copy them (`devicectl` or
`idevicecrashreport`, below), but only when someone runs it, and each copies the logs with
their subfolders (`Retired`, `Panics` and others). crashkeep reads only files directly
inside a source folder, so a hand copy also had to be flattened by hand. devicepull does
both, once a day, for every device its config names, so the folder it fills can be one of
crashkeep's sources.

## Supported devices and routes

Each device is copied by its **route**, the config's `route` key (below):

- **An iPhone or iPad: `route = "idevicecrashreport"`, no Developer Mode needed.**
  `idevicecrashreport`, from libimobiledevice (`brew install libimobiledevice`, run as an
  external program), reads the same lockdown crash-report service Finder sync uses, so it
  needs neither Xcode nor Developer Mode; the device must trust this Mac. devicepull tries
  it over USB first, then once over Wi-Fi (its `-n`), which is slower.
- **An Apple TV: the default `route = "devicectl"`.** It needs Xcode (for `xcrun
  devicectl`) and the device paired with this Mac in Xcode, and is copied over the network;
  the Mac must reach it, which a VPN can prevent.
- **The devicectl route still works for an iPhone or iPad with Developer Mode on**
  (Settings, Privacy & Security, Developer Mode). With it off, the developer disk image
  will not mount and `devicectl` cannot copy anything; devicepull then records a hint
  naming both fixes.

**`idevicecrashreport` never removes anything from the device.** Without its `-k` it
*moves* each report off the device, deleting it there, and its `--remove-all` deletes every
one. Every command devicepull builds carries `-k` and never `--remove-all`, and a test pins
both across every path, so a report stays on the device and Finder sync still sees it.
The tool already strips the `.synced` suffix (below) from what it writes.

**Finder sync stays an alternative.** Syncing an iPhone or iPad with Finder copies its
reports, already flat, into `~/Library/Logs/CrashReporter/MobileDevice/<device name>/`,
which can be a crashkeep source directly, with no devicepull involved.

## What a run does

1. Takes the run lock in the state folder; a run that finds it held exits `0` and does
   nothing, since the run holding it is already copying.
2. Removes any temporary folder a killed run left in the state folder. One that cannot be
   removed is a warning line, and the run goes on (below).
3. When at least one device uses the devicectl route, asks `devicectl` once for its device
   list (`xcrun devicectl list devices --json-output <file> --timeout <timeout_seconds>`),
   matching each such device's `id` against each entry's UDID
   (`hardwareProperties.udid`) and its CoreDevice `identifier`. **The list never skips a
   device**, listed or not: it only annotates a copy that fails (below). Its
   `developerModeStatus` is a cache, which has read "disabled" while a phone had Developer
   Mode on (and the reverse) until a live connection refreshed it, so skipping on it could
   block a working device forever, since no copy would run to refresh it. A list that fails
   (a nonzero exit, a timeout, JSON that does not parse) is not fatal and annotates nothing.
4. When at least one device uses the idevicecrashreport route, finds that executable once:
   the config's `idevicecrashreport` path when set, else a search of `PATH` and then of
   `/opt/homebrew/bin` and `/usr/local/bin`, the Homebrew prefixes launchd's minimal `PATH`
   lacks. The config is never written to. Not found is that device's reason, "idevicecrashreport
   not found; install libimobiledevice (Homebrew: libimobiledevice)", and the run goes on as
   for an unreachable device.
5. Copies each device's crash logs into a fresh temporary folder under the state folder, by
   its route. The devicectl route:

   ```text
   /usr/bin/xcrun devicectl device copy from --device <id> --domain-type systemCrashLogs --source . --destination <temporary folder> --timeout <timeout_seconds> --json-output <file> --quiet
   ```

   The idevicecrashreport route, over USB, then, only if that fails, once over the network
   into another fresh folder:

   ```text
   <idevicecrashreport> -k -u <id> <temporary folder>
   <idevicecrashreport> -k -u <id> -n <another temporary folder>
   ```

   Each call is bounded by a process timeout 30 seconds above `timeout_seconds`, which
   kills it and everything it started; `devicectl` also gets `timeout_seconds` as its own
   `--timeout`. Each call may also write at most 16 MiB to stdout
   (`dp_devicectl.MAX_OUTPUT_BYTES`), since both tools print a line per file and a hostile
   or faulty device can expose a tree with no end: past it the call is killed with
   everything it started, and the device's reason says it "wrote more than 16777216 bytes
   of output and was stopped". Only the last 64 KiB of a call's stderr is kept. The
   temporary copy on disk has no byte or file-count cap of its own: the tool writes it
   while it runs, so it is bounded by the process timeout above, at most 3630 seconds.
   When a copy succeeds, the device's type is read (below, "The device's label").
6. Flattens the copy into the device's `destination` (below), then removes the temporary
   folder, whatever happened.
7. Checks each `destination` for a staging leftover (below) and reports any it finds.
8. Records each device's attempt in `last.json`, prints one line per device, then one
   `devicepull: warning:` line on stderr per warning.

**Removing a temporary folder never changes a device's outcome.** A device can send a
read-only folder, so when a removal is refused, devicepull makes the refused entry's folder
writable (mode `0700`), and a folder that could not be opened writable and searchable with
every folder under it, then tries again. A removal that still fails is a warning line naming
the folder; the device keeps its own outcome, the exit code is unchanged, and the next run's
sweep tries again, going on past any leftover it cannot remove.

A device that cannot be reached is the normal case for a device that is asleep or away, so a
failed copy is recorded with the first line of its error and the run still exits `0`; on
the idevicecrashreport route, a failure of both tries records each one's first line, "over
USB: ...; over the network: ...". When a devicectl copy's output says the developer disk
image could not be mounted (`CoreDeviceError 12040`), the recorded reason is the Developer
Mode hint, which also names `route = "idevicecrashreport"` for an iPhone or iPad. When only
the device list cached Developer Mode as "disabled", the raw line stays and a note follows
it saying that list can be stale, since a device that is merely asleep fails the same way.
Status reports a device that stays unreached (below).

**A recorded reason is one status line long, whatever the device sent.** The line is the
device's tool's, so a faulty or hostile device chooses its length. Each tool's first line is
cut to 200 characters (`dp_devicectl.MAX_LINE_CHARS`), so both halves of an
idevicecrashreport reason survive, and the whole reason is clipped to 500 characters
(`dp_state.MAX_REASON_CHARS`), ending `...` when it was cut. The clip falls between two
characters of the original line, so an escaped control character is kept whole or dropped
whole. A record that would still be larger than the 1 MiB its reader accepts is never
written: the run prints why, exits `1`, and the previous `last.json` stays, so no device's
history is lost to a record the next run could not read.

### The device's label

Status, and any client that reads its JSON (a menu-bar app, say), label each device by what
it is (`Apple TV 4K (3rd generation)`, `iPhone 16 Pro`) rather than by the end of its
identifier alone. After a device's copy succeeds, the run reads its type through the route
it just used and records it in `last.json` as `device_type`:

- **devicectl:** from the device list the run already read, with no extra call: the
  entry's `hardwareProperties.marketingName`, else its `productType`, else its
  `deviceType`. A live list carries `marketingName`; the other two are fallbacks. The
  device's serial number and its own name are never read.
- **idevicecrashreport:** the same list's model, when the run read the list (it does
  only when a switched-on device uses devicectl) and the list names the device, since
  devicectl lists an iPhone it does not pull from. Otherwise one call to `ideviceinfo`,
  from the same folder as the `idevicecrashreport` executable (Homebrew's libimobiledevice
  installs both), over the network when the copy went that way:

  ```text
  <folder>/ideviceinfo -u <id> -k DeviceClass
  <folder>/ideviceinfo -u <id> -k ProductType
  ```

  The second runs only when the first answers with nothing. Each is bounded by a
  10-second process timeout.

The read runs only after the copy succeeded, so it can neither fail nor delay a pull. A
read that fails, times out or finds no tool is silent: the run keeps the type it recorded
before. A device that has not been copied since this version was installed has no recorded
type, so it keeps its earlier label (the route and the end of its id) until its first
successful pull.

A `name` in the device's `[[devices]]` table overrides the recorded type (the config file,
below). Either way the label is cleaned before it is shown: control and format characters
are dropped and it is cut to 40 characters.

### The flatten

- Every regular file anywhere under the copy goes directly into `destination`, by its own
  name, less a trailing `.synced`: iOS names a report a computer has synced `X.ips.synced`,
  and crashkeep knows a report by its `.ips` extension, so it lands as `X.ips`. The rules
  below apply to the stripped name.
- Links are never followed: a linked folder is not descended, and a link, pipe or other
  special file is skipped and counted.
- **Nothing in `destination` is overwritten or deleted**: it is your folder. A file with
  identical bytes under the same name, or under any of that name's suffixed forms, counts
  as already there; every existing form is compared, so one past a gap (`name.2.ips` with
  no `name.1.ips`) is still found. Otherwise the file is a different report of that name,
  so it is kept beside the others under the first free numeric suffix, `name.1.ips`, the
  rule crashkeep's archive uses. Any entry already at a name, a dangling link included,
  makes that name taken. The destination is listed once per device per run, and names are
  looked up in that listing rather than probed one by one; a destination that cannot be
  listed places nothing and fails that device.
- Each file is staged beside its target, given its modification time, and only then hard
  linked into place, so it appears whole and with its time, or not at all, and a name taken
  in the meantime is refused rather than replaced. A file that fails before the link
  (setting its time, say) places nothing and is tried again by the next run. The
  destination must be on a file system with hard links (APFS or HFS+, not exFAT), and on
  the same volume as its staging file, which is why the staging file sits beside it.
- Each file keeps its modification time and is private (mode `0600`).
- **A staging leftover.** The staging file is named `.<name>.<random hex>.partial`, the
  pattern `.*.*.partial`, and is removed whatever happens, except when the run is killed
  outright (`SIGKILL`, a power cut) between staging and removing it. Such a leftover stays
  in `destination`, since devicepull never deletes there: each run reports every entry
  matching that pattern as a warning line, and you remove it by hand once you have checked
  it. A destination that cannot be listed for the check is a warning too.
- One file that fails (unreadable, over 64 MB, or a thousand different files already of
  its name) fails alone, and the rest are still placed. Such a failure is a failure on this
  Mac: the run exits `1`.

## Options

| Option | Default | Meaning |
| --- | --- | --- |
| `--mode` | required | `run`, `status`, `install`, `uninstall`, `enable`, `disable`, or `set-device` |
| `--config` | `$XDG_CONFIG_HOME/crashwarden/devicepull.toml`, else `$HOME/.config/crashwarden/devicepull.toml` | the config file |
| `--state` | `$XDG_STATE_HOME/devicepull`, else `$HOME/.local/state/devicepull` | the state folder: the record, the lock, the agent's log, and each run's temporary folders |
| `--format` | `table` | how `--mode status` answers: `table`, one line per finding, each starting `devicepull:`, or `json`, one JSON object; any other mode refuses `json` with exit `2` |
| `--id` | unset | for `--mode set-device`: the id of the device to switch, as its `[[devices]]` table names it; any other mode refuses it with exit `2` |
| `--enabled` | unset | for `--mode set-device`: `true` switches the device on, `false` off; any other mode refuses it with exit `2` |

## The config file

TOML. A path starting `~/` is under your home folder; any other relative path is relative to
the config file's own folder. You write the config by hand, private (`chmod 600`), before
installing; the only thing that edits it afterward is `--mode set-device`, which switches one
device's `enabled` key and leaves every other line, `name` included, as it was.

```toml
stale_days = 7
timeout_seconds = 90
daily_at = "12:40"

[[devices]]
id = "<Apple TV identifier>"
destination = "~/<Apple TV crash logs folder>"

[[devices]]
id = "<iPhone UDID>"
destination = "~/<iPhone crash logs folder>"
route = "idevicecrashreport"
name = "<a label of your choosing>"
```

| Key | Required | Meaning |
| --- | --- | --- |
| `stale_days` | no | days without a successful copy after which status needs attention; default 7, at most 3650 |
| `timeout_seconds` | no | the `--timeout` each `devicectl` call gets, and 30 seconds less than each call's process bound; default 90, at most 3600 |
| `idevicecrashreport` | no | the `idevicecrashreport` executable's absolute (or `~/`) path; unset means a search at each run (above) |
| `daily_at` | no | the agent's daily run, `"HH:MM"` on a 24-hour clock with two digits each; default `"12:40"`; anything else is a config error |
| `[[devices]]` | yes, at least one | one table per device |
| `id` | yes | the device's identifier; prefer the UDID, which `xcrun devicectl list devices` and `idevice_id -l` print |
| `destination` | yes | an existing folder the device's files land in, flat; never created for you |
| `route` | no | `devicectl` (the default) or `idevicecrashreport`; any other value is a config error |
| `enabled` | no | `true` (the default) or `false`, which switches the device off: a run skips it, printing `<id>: switched off, not copied`, and keeps its last record as it was; status neither judges it nor names it among reasons, and its destination is not checked anywhere; any other value is a config error |
| `name` | no | the device's label in status and in its JSON, in place of its recorded type ("The device's label", above): a string of 1 to 40 characters with no control character; anything else is a config error naming the device |

An `id` may not start with `-`, which either tool would read as an option, and may not name a
device twice. A switched-on device's destination that is not an existing folder stops `run`
and `install` with exit `2`, and makes status need attention; a switched-off device's is not
checked, so switching a device off is how to stop pulling into a folder that is gone.

**Switching a device without opening the file.** `--mode set-device` edits one device's
`enabled` line in place, so a client program (a menu-bar app, say) can switch a device:

```bash
python devicepull.py --mode set-device --id "<device id>" --enabled false
```

It rewrites only the value token of that table's `enabled` line, keeping its indent, its
`=` spacing, any trailing comment and its own line ending; with no such line it inserts
`enabled = <value>` right after the `id` line, with that line's indent and line ending.
Every other line stays byte for byte, so comments and layout survive. A symlinked config is
followed: its target is edited and the link stays. The `id` line must be written
`id = "<id>"`, a basic string on its own line, as above; an id spelled any other way is not
found and is refused. The edit is re-parsed, with the device reading back as asked, before
anything is written; the file is then replaced atomically at mode `0600` and read back once
more with the normal loader. It prints `<id>: on` or `<id>: off`; a refusal prints
`set-device: <reason>` on stdout, for a client that reads only stdout, and on stderr, and
exits `2` (see the exit codes below for when the file is unchanged). An `--enabled` word
other than `true` or `false` prints `set-device: --enabled takes true or false`.
Destinations are not checked, so a device whose folder is gone can still be switched off. A
changed `enabled` needs no reinstall: each run reads the config.

To have crashkeep take the files in, name each `destination` in crashkeep's `sources`
(crashkeep.md, "Reports from an iPhone or an Apple TV").

## Install, check and remove

`python` in the commands below is Python 3.12 or later, such as the virtual environment the
suite's README sets up; run them from this folder. With the config written, install once:

```bash
python devicepull.py --mode install
```

This checks the config and every destination, creates the state folder (mode `0700`),
records the install time in it, and loads the user LaunchAgent `local.devicepull`, which
runs `--mode run` daily at the config's `daily_at` (12:40 unless set) and at each load (at
install, so it runs at once, and at each login). The agent's output goes to `agent.log` in
the state folder. An install also switches the agent back on.

**`daily_at` takes effect only on a reinstall.** Install bakes the time into the agent's
plist, so a changed `daily_at` changes nothing until `--mode install` runs again, from the
copy the agent should run from. Until then status needs attention with one line naming both
times, so an edit never installed does not go unnoticed.

**Install from a copy that stays where it is.** Install bakes the script's resolved path and
the interpreter into the agent, so an agent installed from a copy that is later moved or
removed (a temporary checkout, say) breaks. Running install again replaces the loaded
agent, which is how to pick up a moved interpreter. A published copy always installs this
direct form; when the tree also holds the stable launcher (the author's source tree does),
the agent starts through it instead, and a launcher present but not healthy refuses the
install with `ERROR: <reason>` and writes nothing
([cw_launcher.md](../cw_launcher/cw_launcher.md) has the details). The plist, in either form, names Crashwarden.app (`local.crashwarden.menubar`) through `AssociatedBundleIdentifiers`, so System Settings' Login Items lists the agent under that app.

Check health:

```bash
python devicepull.py --mode status
```

For a program rather than a person (a menu-bar app, say), `--format json` prints
the same verdict as one line of JSON, the shape [cw_status.md](../cw_status/cw_status.md)
describes, with `tool` set to `devicepull` and `exit_code` equal to the command's own exit
code. Whenever the config reads, the rows start with one per device, in config order,
`["device <id>", "on <route>"]` or `["device <id>", "off <route>"]`, whatever the verdict,
`off` included, so a client can list the devices from them; the value then ends
with a space and the device's label when it has one, its `name`, else its recorded type, as in
`["device <id>", "on devicectl AppleTV"]`. The route is always one word, so everything after
it is the label. Those two strings are the row's whole contract, so they never gain a third.
After the device rows comes one `["last pull", "<value>"]` row, `off` included: the newest
`last copied` time among the devices switched on in the config (among every configured
device when none is on), in the record's own form, local time with its offset, or `never`
when none of them has been copied. It names no device. It is left out when no device is
configured, and when the record cannot be read or is malformed, since an unknown time is
not `never`. A healthy status then shows each finding as a `status` row; one needing
attention or that cannot judge shows each as a reason of that kind. Only `--mode status`
takes `--format json`: with any other mode it is refused with exit `2` before the mode does
anything.

```bash
python devicepull.py --mode status --format json
```

Status only reads, and must never write: crashsieve's sweep page runs it on every alert
run, and the alert agent wakes on crashkeep's `last.json`, so the crashwarden statuses
must stay side-effect free. `test_dp_status.py` pins this: every file status can see comes
out byte-identical, with the same mtime, in both formats.

Remove the agent:

```bash
python devicepull.py --mode uninstall
```

Uninstall removes the agent and its plist only: the config, the state, and every pulled file
are kept.

Switch the installed agent off, and back on:

```bash
python devicepull.py --mode disable
python devicepull.py --mode enable
```

`disable` marks the agent disabled in launchd's own override record, which survives a login,
and unloads it; `enable` clears that mark and loads the plist already installed. Neither
writes the plist, so either is safe from any copy or client program. Either on an agent never
installed, or uninstalled, is refused before launchctl runs: there is no agent to switch, and
enabling one needs `--mode install`. Each prints one line on stdout
either way, `devicepull: switched off` or `devicepull: could not switch off: <reason>` (and
the same with `on`), for a client that reads only stdout; a refusal is also a line on
stderr. While switched off, status reports `off (switched off)`, exit `0`, verdict `off` in
JSON, instead of the agent's usual not-loaded line. Off needs the plist installed: uninstall
removes the plist but leaves launchd's switch as it was, so after an uninstall status says
not installed, not off.

## Exit codes

`--mode run`:

- `0`: every device was copied, or could not be reached (a failed `devicectl` or
  `idevicecrashreport` call, Developer Mode off, or `idevicecrashreport` not found), or
  another run held the lock.
- `1`: a failure on this Mac: a file could not be flattened, a temporary folder could not
  be made, or the state could not be written. Each failed device is a line on stderr.
- `2`: no config, an invalid one, or a destination that is not a folder.

A warning (a temporary folder that could not be removed, a staging leftover in a
destination, or no temporary folder for devicectl's device list, when each device is tried
without the list) is a line on stderr and changes no exit code; the run is still recorded.

`--mode status`, one line per device or per reason:

- `0`: healthy. Each device copied within `stale_days`, or, never copied, is still within
  `stale_days` of the time it counts from (below); one not attempted yet is reported as
  pending. With every device switched off there is no device to list, so the text form
  prints the one line `devicepull: healthy`. Or off: the installed agent is switched off
  (`--mode disable`), which is decided first, whatever the record or the install time
  say; the JSON carries the device rows when the config reads, and none when it does not.
- `1`: needs attention: a device has had no successful copy for more than `stale_days`,
  with the recorded reason; the last attempt failed on this Mac; a destination is not a
  folder; launchd's answer was unknown; a recorded time, the install time included, cannot
  be read as a time; the config is invalid; the installed plist runs at another time
  than `daily_at`, or cannot be read (reinstall it); launchd's switch for the agent
  cannot be read, which is taken as on so every other check is still judged; or the record
  cannot be read or is malformed (the next run replaces it). devicepull writes that record
  itself, so one it cannot read is a fault to fix, as crashkeep's is, not a state with
  nothing to judge yet.
- `2`: cannot judge: no config, an install time that cannot be read, or the agent is not
  installed. With the agent not
  installed, any problem found with the agent as well (an unread switch, a plist that no
  longer matches the config) is printed ahead of that line.

**What a never-copied device counts from.** Install writes the time it ran into the state
folder (`installed`). A device that has been attempted but never copied counts from the
later of that time and its first attempt, so installing again restarts its clock. A device
never attempted at all counts from the install time: pending within `stale_days` of it,
needing attention after, so an agent that never runs, or whose every run dies before the
record is written (its interpreter gone, say), stops reading healthy once `stale_days` have
passed. The agent's log shows why. A device never attempted with no install time recorded
needs attention at once (install again to start the clock); with the agent not installed,
status cannot judge.

`--mode enable` and `--mode disable`:

- `0`: done, confirmed by launchd.
- `2`: launchd refused or did not settle, or there is no installed plist to switch.

`--mode set-device`:

- `0`: written and read back as asked.
- `2`: refused before any write, with the file unchanged: `--id` or `--enabled` missing, an
  `--enabled` word other than `true` or `false`, a config that cannot be read, an id no
  device has, or an edit that would not parse or read back; or the write failed, which
  leaves the old file whole.
- `2` after the write: the file was replaced, but did not read back as asked with the
  normal loader. The new text is on disk; run `--mode status` or read the file to see it.

`--mode install` and `--mode uninstall`:

- `0`: done, confirmed by launchd.
- `2`: refused or failed: no config, an invalid one, a destination that is not a folder, a
  launcher present but not healthy, launchd not settling, or a write that failed.

## Files

| Path | What |
| --- | --- |
| `$HOME/Library/LaunchAgents/local.devicepull.plist` | the agent, written by install, removed by uninstall |
| `<state folder>/last.json` | each device's first and last attempt, last success, files added, last error, and recorded type |
| `<state folder>/installed` | the time `--mode install` last ran, one line |
| `<state folder>/run.lock` | the run lock |
| `<state folder>/agent.log` | the agent's output |
| `<state folder>/work-*` | a run's temporary folders, removed when it ends |
| `<destination>/.*.*.partial` | only after a killed run: a staging leftover, reported by each run and never deleted |

## Personal data

Crash logs carry personal data: paths, process names, sometimes more. devicepull copies them
as they are, privately (mode `0600`), from the device to this Mac only, and never sends them
anywhere. The config and the record name your devices; neither belongs in a repository.

## Samples

`samples/` flattens an invented nested copy by hand; [samples/README.md](samples/README.md)
gives the command and [samples/expected.md](samples/expected.md) the result. Its
`set-device/` folder is a before and after config for `--mode set-device`, with the commands
in the same README.

## Tests

```bash
python -m unittest -v test_devicepull
```

Run from this folder. A fake runner stands in for every `devicectl` and
`idevicecrashreport` call, a fake locator for the executable search, launchd's calls are
replaced, and every path is a temporary folder, so no test reaches a device, runs either
tool, or touches the real launchd or the real home folder.

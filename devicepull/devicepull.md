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

- **Either, whichever works: `route = "auto"`.** devicepull tries the devicectl route
  first and, when it does not copy for any reason (Developer Mode off, not reached, a
  timeout, a copy error), falls back to the idevicecrashreport route, in its own
  USB-then-network order. Success on either is the device's success. This suits an iPhone
  whose Developer Mode is switched on and off: with it on, devicectl copies over Wi-Fi,
  where idevicecrashreport's network try can fail; with it off, idevicecrashreport copies
  over USB, and the config never needs editing. The run's line says which route copied,
  `<id>: copied via devicectl, ...` or `<id>: copied via idevicecrashreport (devicectl:
  <devicectl's reason>), ...`. When both fail, the recorded reason names all three tries,
  `devicectl: <line>; idevicecrashreport: over USB: <line>; over the network: <line>`,
  each line clipped to an equal share of the 500-character reason (`dp_auto.HALF_CHARS`,
  ending `...` when cut) so none is lost; with no idevicecrashreport executable, its half
  is the not-found reason. An auto device whose devicectl route cannot copy (Developer
  Mode off, say) still tries devicectl first on every run, so one run can spend up to
  about three process timeouts on it (devicectl, then USB, then the network). A run with
  an auto device reads devicectl's device list and
  locates idevicecrashreport, as one with a device on each route does. `--mode doctor`
  adds an `auto_route` check while a switched-on device uses it: `ok` with both tools,
  `warn` with only one (no fallback), `fail` with neither.

**`idevicecrashreport` never removes anything from the device.** Without its `-k` it
*moves* each report off the device, deleting it there, and its `--remove-all` deletes every
one. Every command devicepull builds carries `-k` and never `--remove-all`, and a test pins
both across every path, so a report stays on the device and Finder sync still sees it.
The tool already strips the `.synced` suffix (below) from what it writes.

**Finder sync stays an alternative.** Syncing an iPhone or iPad with Finder copies its
reports, already flat, into `~/Library/Logs/CrashReporter/MobileDevice/<device name>/`,
which can be a crashkeep source directly, with no devicepull involved.

## Adding a device

Connect the iPhone or iPad with a cable, unlock it and tap Trust (pair an Apple TV in Xcode
instead), then:

```bash
python devicepull.py --mode add-device
```

It looks for devices with `xcrun devicectl` and `idevice_id -l`. Only physical iPhones, iPads
and Apple TVs are offered, here and by `--mode init` and `doctor`: devicectl also lists
Simulators, watches and headsets, and those are left out. An entry that does not say what it is
is kept, since an older devicectl may not. A device is offered only by an id shaped as a UDID or
a CoreDevice identifier, which names its folder unchanged. It then leaves out every device the
config already names by any of its identifiers, compared without case, and:

- **One new device** is added. In this order, it creates the device's private folder in the
  shared devices folder ("Waking crashkeep", below), named from the id alone; appends its
  `[[devices]]` table to the config, creating the config when there is none; installs the
  agent when it is not installed, which also runs it; and otherwise starts the agent. When it was
  added is recorded in the state folder, for status to count from ("Exit codes", below). A pull
  that cannot be started leaves the device added, and the answer says why. The route is
  `devicectl` for an Apple TV and `auto` for anything else, so switching Developer Mode on or
  off later needs no edit.
- **Several new devices** change nothing: each is listed with its model and id, and the exit
  is `3`, a code used for nothing else. Run it again with `--id "<device id>"`.
- **None** exits `1`, saying whether nothing was found or everything found is already added.

When devicectl gives no list and the config names a device by its CoreDevice identifier (a
UUID, which only devicectl can match to a UDID), a device found over USB may be that same one,
so it is refused with exit `2` and nothing changes. Try again once devicectl answers, or put
the device's UDID in the config.

`--name "<label>"` sets the label; otherwise it is the model, when devicectl gave one. An
agent you switched off stays off: the device is added, and the answer says pulls are off and
where to turn them on. A device whose folder another configured device already uses is refused.

As text, it then waits up to 5 minutes for the device's first result and prints it. A pull
that was already running read the config before the device was in it, so when that one ends
one more is started, once. A launchd answer that does not say whether the pull is running
never counts as ended. With `--format json` it answers as soon as the pull is asked for, for a
program that follows it with `--mode devices`:

```json
{"ok": true, "outcome": "added", "message": "iPhone 12 mini was added. Copying its crash reports now.", "device": {"id": "<device id>", "model": "iPhone 12 mini"}, "choices": [], "pull": "started", "since": "2021-03-04T05:06:07+00:00"}
```

`outcome` is `added`, `none`, `refused` or `choose`, whose `choices` are objects like
`device`; `pull` is `started`, `running`, `off` or `failed`. Every field is always there.

### Renaming, removing, pulling and listing

```bash
python devicepull.py --mode rename-device --id "<device id>" --name "Old phone"
python devicepull.py --mode remove-device --id "<device id>"
python devicepull.py --mode pull-now
python devicepull.py --mode devices
```

- **`rename-device`** sets the device's `name`; `--name ""` removes it, so the recorded type
  shows again. Write a name that starts with a dash as `--name=-x`.
- **`remove-device`** takes out the device's table with the comment block directly above it, its
  history in `last.json`, when it was added, and its snooze. **Every copied file stays**, and
  nothing on the device changes. History a run in progress is holding is dropped by the next
  run. The last device can be removed ("The config file", below).
- **`pull-now`** starts the agent's run, installing the agent when it is not installed. The
  pull is always the agent's own, since its launcher holds the Local Network permission a
  terminal or an app may lack. One already running, or being started by launchd, is left
  alone, and an agent switched off stays off. As JSON: `ok`, `pull`, `message` and `since`.
- **`devices`** only reads. It lists each device's label, id, switch, and last copy or
  problem. As JSON it is one object: `ok`; `running` (null when launchd does not say);
  `agent` (`on`, `off`, `absent` or `unknown`); and `devices`, each with `id`, `label`,
  `enabled`, `route`, `destination`, `last_attempt`, `last_success`, `files_added`,
  `problem` and `detail`. A device never tried has nulls. A switched-on device whose folder is
  missing, or is no folder, has that as its `problem`, whatever its last try did.

A known failure is said as something to do, with the tool's own line kept in `detail`. An
unknown one is never guessed at: it reads `The copy did not work. The tool said: <its line>`, so
a line a device chose never reads as the app's own advice. A failure on this Mac keeps
devicepull's own words.

| Cause | What it says |
| --- | --- |
| Not trusted | Unlock the device, tap Trust, then try again. |
| Locked | Unlock the device, then try again. |
| Not reached, or this connection cannot pair | Connect the device with a cable, or put it on the same Wi-Fi network, then try again. |
| Developer Mode off, as the copy itself showed (never the cached list alone) | Turn on Developer Mode on the device (Settings, Privacy & Security), then try again. |
| Timed out | The copy took too long. Keep the device connected and unlocked, then try again. |
| `idevicecrashreport` missing | Crashwarden needs the libimobiledevice package. Reinstall Crashwarden to add it. |

On the `auto` route, devicectl's timeout, lost tunnel, or missing Developer Mode gives way to
`idevicecrashreport`'s reason, since that tool needs none of them: an unplugged iPhone is asked
for its cable.

### Setting up every device at once, and checking the tools

`--mode init` writes a starter config naming every device found, each with a folder and a route
as `add-device` gives it. The folders are made first, private, then the config. It keeps a
config that is already there, and does not install the agent. `--force` replaces that config,
**its whole device list included**, so prefer `add-device` once one exists. It refuses to write
through a symbolic link.

`--mode doctor` changes nothing. It checks Python, `xcrun devicectl`, `idevicecrashreport`,
`idevice_id`, the config with its folders, and the devices found, one line each: `ok`, `warn`
or `fail`. Both take `--format json`.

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
5. Takes the devices one at a time, any with no successful copy yet first, so a device just
   added shows a result soonest, and otherwise in the config's order. It first checks the
   `destination`: a missing folder directly in the shared devices folder is made again, private
   and never through a link, and one missing anywhere else is not, since its disk may only be
   disconnected. That device then fails alone, as a failure on this Mac. It copies each device's
   crash logs into a fresh temporary folder under the state folder, by its route. The devicectl route:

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
7. Records that device's attempt in `last.json` at once, carrying the others' entries over,
   so a program following the run sees each result while the rest are still copying. A
   failure of this write is a warning and the next device is still tried.
8. When the pull added files and the `destination` sits directly in the shared devices folder,
   replaces `.last-pull` there, which wakes crashkeep ("Waking crashkeep", below).
9. After the last device, checks each `destination` that is there for a staging leftover (below)
   and reports any it finds, then writes `last.json` once more. That write failing is a failure
   on this Mac (exit `1`).
10. Prints one line per device, then one `devicepull: warning:` line on stderr per warning.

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

### Waking crashkeep

crashkeep watches one shared folder for added devices, `$HOME/Library/Application
Support/crashwarden/devices` ([cw_devices.md](../cw_devices/cw_devices.md)), where each has a
subfolder. launchd reports a change to a watched folder's own entries, never one inside a
subfolder, so after a pull that added files to a subfolder devicepull atomically replaces
`.last-pull` at the shared folder's top (one ISO time, mode `0600`). A pull that added
nothing leaves it alone, and so does a device whose `destination` is anywhere else: crashkeep
watches that folder itself, through its `sources`. A marker that cannot be written is a
warning, since crashkeep's daily run takes the files anyway.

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
| `--mode` | required | `run`, `status`, `install`, `uninstall`, `enable`, `disable`, `set-device`, `snooze`, `unsnooze`, `reset-snoozes`, `init`, `doctor`, `add-device`, `rename-device`, `remove-device`, `pull-now`, `devices`, `show-config`, or `set-config` |
| `--config` | `$XDG_CONFIG_HOME/crashwarden/devicepull.toml`, else `$HOME/.config/crashwarden/devicepull.toml` | the config file |
| `--state` | `$XDG_STATE_HOME/devicepull`, else `$HOME/.local/state/devicepull` | the state folder: the record, the lock, the agent's log, and each run's temporary folders |
| `--format` | `table` | how `--mode status`, `init`, `doctor`, `add-device`, `pull-now`, `devices`, `show-config`, and `set-config` answer: `table` (or `text` for `show-config` and `set-config`), one line per finding, each starting `devicepull:`, or `json`, one JSON object; any other mode refuses `json` or `text` with exit `2` |
| `--id` | unset | for `--mode set-device`, `snooze`, `unsnooze`, `rename-device` and `remove-device`: the id of the device, as its `[[devices]]` table names it; for `add-device`: which found device to add; any other mode refuses it with exit `2` |
| `--name` | unset | for `--mode add-device` and `rename-device`: the device's label, 1 to 40 characters; empty clears it (`rename-device`) or means the model (`add-device`); any other mode refuses it with exit `2` |
| `--enabled` | unset | for `--mode set-device`: `true` switches the device on, `false` off; any other mode refuses it with exit `2` |
| `--days` | unset, meaning 14 | for `--mode snooze`: how many days the snooze lasts, 1 to 90; any other mode refuses it with exit `2` |
| `--daily-at` | unset | for `--mode set-config`: the daily run time, `"HH:MM"` on a 24-hour clock; any other mode refuses it with exit `2` |
| `--force` | `false` | for `--mode init`: replace an existing `devicepull.toml`, its whole device list included; any other mode refuses it with exit `2` |

## The config file

TOML. A path starting `~/` is under your home folder; any other relative path is relative to
the config file's own folder. `--mode add-device` creates it, private (mode `0600`), and
`add-device`, `rename-device`, `remove-device` and `set-device` each change one device's lines
and leave every other line as it was. You can also write it by hand (`chmod 600`), then install.

**A config with no device is valid.** A run then copies nothing, and status is healthy and
says no devices are set up. An empty list written out, `devices = []`, is valid too;
`add-device` takes that line out, keeping its comment, since TOML allows no `[[devices]]` table
after it. Written over several lines or with the key in quotes, it is refused, asking you to
delete it. Devices written inline, `devices = [{...}]`, are valid and are pulled, but
`add-device`, `rename-device` and `remove-device` refuse that config, asking you to write each
device as its own `[[devices]]` table.

**One edit at a time.** Every edit, `init`'s included, holds `config.lock` in the state folder
from its read to its read-back, waiting a few seconds for another holder before refusing, so
two edits at once never lose each other's change.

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

[[devices]]
id = "<iPad UDID>"
destination = "~/<iPad crash logs folder>"
route = "auto"
```

| Key | Required | Meaning |
| --- | --- | --- |
| `stale_days` | no | days without a successful copy after which status needs attention; default 7, at most 3650 |
| `timeout_seconds` | no | the `--timeout` each `devicectl` call gets, and 30 seconds less than each call's process bound; default 90, at most 3600 |
| `idevicecrashreport` | no | the `idevicecrashreport` executable's absolute (or `~/`) path; unset means a search at each run (above) |
| `daily_at` | no | the agent's daily run, `"HH:MM"` on a 24-hour clock with two digits each; default `"12:40"`; anything else is a config error |
| `[[devices]]` | no | one table per device; with none, a run copies nothing and status says no devices are set up |
| `id` | yes | the device's UDID or CoreDevice identifier, never its name; prefer the UDID, which `xcrun devicectl list devices` and `idevice_id -l` print |
| `destination` | yes | an existing folder the device's files land in, flat; never created for you, except directly in the shared devices folder |
| `route` | no | `devicectl` (the default), `idevicecrashreport`, or `auto` (devicectl, then idevicecrashreport when devicectl does not copy; "Supported devices and routes", above); any other value is a config error |
| `enabled` | no | `true` (the default) or `false`, which switches the device off: a run skips it, printing `<id>: switched off, not copied`, and keeps its last record as it was; status neither judges it nor names it among reasons, and its destination is not checked anywhere; any other value is a config error |
| `name` | no | the device's label in status and in its JSON, in place of its recorded type ("The device's label", above): a string of 1 to 40 characters with no control character; anything else is a config error naming the device |

An `id` may not start with `-`, which either tool would read as an option, and may not name a
device twice. A switched-on device's destination that is not an existing folder stops `install`
with exit `2`, fails that device alone in a `run`, and makes status need attention; a
switched-off device's is not checked, so switching a device off is how to stop pulling into a
folder that is gone.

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

## Snoozing a device you know is out of reach

A device away from this Mac (the Apple TV while you travel with the Mac, an iPhone left
uncabled) has no successful copy for a while, and after `stale_days` status needs
attention. A snooze acknowledges that for one device, for a length you pick each time,
without hiding a real breakage for good:

```bash
python devicepull.py --mode snooze --id "<device id>" --days 14
python devicepull.py --mode unsnooze --id "<device id>"
python devicepull.py --mode reset-snoozes
```

- `--days` runs 1 to 90 and defaults to 14. The snooze is kept in the state folder
  (`snoozes.json`, mode `0600`, replaced atomically), never in the config.
- **While it holds**, that device's staleness does not make status need attention, and
  status still says it, one line naming the device and its label: `<id> (<label>): snoozed
  until <end>; last success <time>` (or `never copied`). It is said after the verdict's
  lines whatever the verdict, and in JSON as a `["note", ...]` row.
- **It lifts on whichever comes first**: the device's next successful copy (the run drops
  it, and status treats any copy after the snooze started as lifting it), or its end.
- **After its end**, a device still not copied and still stale needs attention again,
  worded `<id> (<label>): snoozed since <start>, the snooze ended <end>, and it is still
  not copied; ...`, so a device that never came back is not missed.
- **A snooze only covers staleness.** A failure on this Mac, a time that cannot be read,
  and a device never attempted since install (the agent, not the device, is at fault)
  still need attention while snoozed.
- Snoozing a device already snoozed (or lapsed) sets a new end and keeps the first start,
  so the lapsed wording names when the stretch began; `--mode unsnooze` lifts it early.
- Each prints one line on stdout: `<id>: snoozed until <end>`, `<id>: unsnoozed`,
  `<id>: not snoozed`, or `<id>: not snoozed; the malformed snooze file was replaced`,
  exit `0`. A refusal (no `--id`, `--days` out of range, a config
  that cannot be read, or an id no device has) prints `snooze: <reason>` (or
  `unsnooze: <reason>`) on stdout and stderr and exits `2`, writing nothing. An unknown
  id is refused naming each configured device by its label (its `name`, else its recorded
  type, else its route) and the last four characters of its id, never an id in full.
- **A snooze file that does not parse** honors no snooze, and status needs attention
  saying so; the next snooze or unsnooze of any configured device rewrites it, keeping
  nothing of it. **One that cannot be read at all** (its permissions, or a folder in its
  place) honors no snooze either, and status names the error; snooze and unsnooze refuse
  with that error as their reason.
- **`--mode reset-snoozes` clears either.** It moves the file aside in the state folder, as
  `snoozes.json.bad-<time>`, never deleting it, and prints `snoozes: reset; the old file is kept
  as <name>`. Every device is then unsnoozed. A file that reads is left alone (`snoozes: nothing
  to reset`). While the file cannot be used, status has the row `["snoozes", "unusable"]`, for
  which the menu-bar app shows **Reset snoozes**.
- **A snooze ending more than 90 days from now** (a hand-edited end; no snooze writes one)
  is void, so it can never hide staleness for good. The end is measured from now, not from
  the start, since snoozing again keeps the start.
- Every change holds `snooze.lock` in the state folder for its read and rewrite, waiting a
  few seconds for another holder before refusing, so a run dropping a snooze and a snooze
  being set never lose each other's change. A run that cannot drop one prints a warning
  and keeps its exit code, since status already ignores a snooze a copy has voided.

The Crashwarden menu-bar app offers the same snooze from its HEALTH section
([menubar.md](../menubar/menubar.md)).

To have crashkeep take the files in from a folder of your own, name each `destination` in
crashkeep's `sources` (crashkeep.md, "Reports from an iPhone or an Apple TV").

## Install, check and remove

`python` in the commands below is Python 3.12 or later, such as the virtual environment the
suite's README sets up; run them from this folder. `--mode add-device` installs the agent
itself, checking the config but not the other devices' destinations. With a config written by
hand, or by `init`, install once:

```bash
python devicepull.py --mode install
```

This checks the config and every destination, creates the state folder (mode `0700`),
records the install time in it, and loads the user LaunchAgent `local.devicepull`, which
runs `--mode run` daily at the config's `daily_at` (12:40 unless set) and at each load (at
install, so it runs at once, and at each login). The agent's output goes to `agent.log` in
the state folder. An install also switches the agent back on. The agent runs at normal
priority (`ProcessType` `Standard`): the app starts it with someone waiting, and a busy Mac
holds a `Background` job back for many minutes.

**`daily_at` takes effect only on a reinstall.** Install bakes the time into the agent's
plist, so a changed `daily_at` changes nothing until `--mode install` runs again, from the
copy the agent should run from. Until then status needs attention with one line naming both
times, so an edit never installed does not go unnoticed.

Where `/etc/fstab` mounts a scratch volume at `<scratch-volume>`,
install bakes `TMPDIR`, that volume's `tmp` folder, into the agent's environment, as
crashkeep's install does.

**Install from a copy that stays where it is.** Install bakes the script's resolved path and
the interpreter into the agent, so an agent installed from a copy that is later moved or
removed (a temporary checkout, say) breaks. Run from a Homebrew formula, install names both
through the formula's `opt` link, which an upgrade keeps. Running install again replaces the loaded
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
not `never`. Next comes one `["snooze <id>", "<value>"]` row per device a client may
snooze or unsnooze: `stale` for a device needing attention for staleness with no snooze,
`until <end>` for one snoozed, and `lapsed <start>` for one whose snooze ended with the
device still not copied and stale. Each reason also has a `cause`
([cw_status.md](../cw_status/cw_status.md)): a stale device's holds the time it was last copied
and its snooze's end, and names the device as `snooze`; a failure on this Mac's holds the error and
the last copy that worked (*Exit codes*). A `["note", "<text>"]` row says what is not judged: a
snoozed device, when a failed run was, and why a stale device was not reached. A healthy status then shows each finding as a `status` row; one needing
attention or that cannot judge shows each as a reason of that kind. With no config, or a config
naming no device, there is one `["setup", "none"]` row, `off` included, so a client can tell
nothing set up from something wrong.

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
- `1`: a failure on this Mac: a destination that is not a folder, a file that could not be
  flattened, a temporary folder that could not be made, or a state that could not be written.
  Each failed device is a line on stderr, and the other devices are still copied.
- `2`: no config, or an invalid one.

A warning (a temporary folder that could not be removed, a staging leftover in a
destination, a record that could not be written part way through the run, a `.last-pull` that
could not be replaced, or no temporary folder for devicectl's device list, when each device is
tried without the list) is a line on stderr and changes no exit code; the run is still recorded.

`--mode status`, one line per device or per reason:

- `0`: healthy. Each device copied within `stale_days`, or, never copied, is still within
  `stale_days` of the time it counts from (below); one not attempted yet is reported as
  pending; a snoozed stale device is said, not judged (above, "Snoozing a device").
  With no device in the config it says no devices are set up.
  With every device switched off there is no device to list, so the text form
  prints the one line `devicepull: healthy`. Or off: the installed agent is switched off
  (`--mode disable`), which is decided first, whatever the record or the install time
  say; the JSON carries the device rows when the config reads, and none when it does not.
- `1`: needs attention: a device has had no successful copy for more than `stale_days`,
  with its last attempt's error in a note; the last attempt failed on this Mac; a destination is not a
  folder; launchd's answer was unknown; a recorded time, the install time included, cannot
  be read as a time; the config is invalid; the installed plist runs at another time
  than `daily_at`, or cannot be read (reinstall it); launchd's switch for the agent
  cannot be read, which is taken as on so every other check is still judged; or the record
  cannot be read or is malformed (the next run replaces it); a snooze ended with the
  device still stale; or the snooze file is malformed or cannot be read. devicepull writes that record
  itself, so one it cannot read is a fault to fix, as crashkeep's is, not a state with
  nothing to judge yet.
- `2`: cannot judge: no config, an install time that cannot be read, or the agent is not
  installed. With the agent not
  installed, a plist that no longer matches the config is printed ahead of that line.
- `75`: launchd was too slow to answer, and nothing else is wrong. Each call gets 30 seconds, and
  every other check still runs, so any real problem is found and decides the code (`1` or `2`)
  and the summary, with the slow line after it. While the switch is slow, an agent may be off
  unless launchd says it is loaded, so its absence and a device not copied are not held against
  it. A copy that failed on this Mac still is.

A device whose last run failed on this Mac reads `<id>: the last run failed on this Mac:
<error>`, with the run's time in a note, so a failure that only happened again reads the same. A
stale device's last error is in a note too, since it may change at every attempt while the device
is out of reach.
The `cause` of a failure in JSON is the device, its last copy that worked, and the error without the random
part of a temporary file's name: a failure that a copy ended is a new one when it returns. When
several files failed, the text has a line for each, at most the 20 the record keeps, and one more
with the count of the rest; in JSON one reason names the first and counts the others, with `causes` for
each line of the text. Watchpost knows a failure by its line and leaves counts out, so past 20 it is
silent when the rest grow; the app is not.
JSON also names, as `unreachable`, each device the last attempt did not reach: that attempt tried
nothing on this Mac, so a failure there before it may still stand. In the
text, launchd reads that failed are under `Could not read:`, those that ran out of time under
`Ran out of time:`, and notes under `Notes:`.

**What a never-copied device counts from.** Install writes the time it ran into the state
folder (`installed`), and `add-device` writes the time it added each device (`added.json`),
which no run touches and `remove-device` drops. A device never attempted counts from the later
of the two, so an agent installed long ago raises no alarm about a device added today. One
attempted but never copied counts from its first attempt when that is later still, so installing
again restarts its clock. A device never attempted is pending within `stale_days` of its start,
needing attention after, so an agent that never runs, or whose every run dies before the
record is written (its interpreter gone, say), stops reading healthy once `stale_days` have
passed. The agent's log shows why. A device never attempted with neither time recorded
needs attention at once (install again to start the clock); with the agent not installed,
status cannot judge.

`--mode enable` and `--mode disable`:

- `0`: done, confirmed by launchd.
- `2`: launchd refused or did not settle, or there is no installed plist to switch.

`--mode add-device`:

- `0`: the device was added, whether or not its first copy worked; the output says which.
- `1`: nothing new was found.
- `2`: refused: an `--id` not found or already added, a device that may already be added, a
  folder another device already uses, a name the config does not take, a config that cannot be
  read, locked or edited, or a folder that cannot be made. The config is as it was, unless the
  message says it did not read back.
- `3`: several new devices were found and none was named; nothing was changed.

`--mode rename-device`, `remove-device`, `pull-now` and `devices`:

- `0`: done. For `pull-now`, a pull was started, one was already running, or pulls are off.
  Something of a removed device that could not be cleared is a warning on stderr.
- `2`: refused, with the config unchanged as for `set-device`; or `pull-now` could not start a
  pull; or `devices` could not read the config or the record. `rename-device` and
  `remove-device` print `<mode>: <reason>` on stdout as well as a line on stderr.

`--mode set-device`:

- `0`: written and read back as asked.
- `2`: refused before any write, with the file unchanged: `--id` or `--enabled` missing, an
  `--enabled` word other than `true` or `false`, the config's lock still held after its
  waits or not to be had, a config that cannot be read, an id no device has, or an edit
  that would not parse or read back; or the write failed, which leaves the old file whole.
- `2` after the write: the file was replaced, but did not read back as asked with the
  normal loader. The new text is on disk; run `--mode status` or read the file to see it.

`--mode snooze` and `--mode unsnooze`:

- `0`: snoozed, unsnoozed, or not snoozed to begin with (a malformed snooze file is
  replaced either way).
- `2`: refused, with nothing written: no `--id`, `--days` outside 1 to 90, a config that
  cannot be read, an id no device has, a snooze file that cannot be read, the snooze lock
  still held after its waits, or a write that failed.

`--mode reset-snoozes`:

- `0`: the file was moved aside, or there was nothing to reset.
- `2`: refused, with nothing moved: the lock still held after its waits, or a move that failed.

`--mode show-config` and `--mode set-config`:

- `show-config` reads the config without writing anything: when `devicepull.toml` exists, `--format json` prints `{"configured": true, "config_path": "<path>", "daily_at": "HH:MM", "device_count": N}`; when it does not exist, `{"configured": false, "config_path": "<path>", "defaults": {"daily_at": "12:40"}, "device_count": 0}`. Exit `0` when read or absent; exit `2` when the existing file cannot be parsed.
- `set-config --daily-at HH:MM` validates `HH:MM` on a 24-hour clock, updates top-level `daily_at` (or inserts it before any `[[devices]]` table, creating the file at mode `0600` when absent) under `config.lock`, verifies the edited text parses and reads back as asked, and replaces the file atomically. Comments and all `[[devices]]` entries stay untouched. Exit `0` when written and read back; exit `2` when refused.

`--mode install` and `--mode uninstall`:

- `0`: done, confirmed by launchd.
- `2`: refused or failed: no config, an invalid one, a destination that is not a folder, a
  launcher present but not healthy, launchd not settling, or a write that failed.

## Files

| Path | What |
| --- | --- |
| `$HOME/Library/LaunchAgents/local.devicepull.plist` | the agent, written by install, removed by uninstall |
| `<state folder>/last.json` | each device's first and last attempt, last success, files added, last error, recorded type, and each failure on this Mac in the last attempt (`failures`, at most 20 and 16 KiB, with `failed` counting them all) |
| `<state folder>/installed` | the time `--mode install` last ran, one line |
| `<state folder>/added.json` | when `add-device` added each device; a missing or malformed one counts devices from the install time |
| `<state folder>/added.lock` | held while those times are read and rewritten |
| `<state folder>/run.lock` | the run lock |
| `<state folder>/snoozes.json` | each snoozed device's start and end |
| `<state folder>/snoozes.json.bad-<time>` | a snooze file nobody could use, moved aside by `reset-snoozes` |
| `<state folder>/snooze.lock` | held while the snoozes are read and rewritten |
| `<state folder>/config.lock` | held while any mode reads and rewrites the config |
| `<state folder>/agent.log` | the agent's output |
| `<state folder>/work-*` | a run's temporary folders, removed when it ends |
| `$HOME/Library/Application Support/crashwarden/devices/.last-pull` | the time of the last pull that added files under that shared folder; replacing it wakes crashkeep |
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

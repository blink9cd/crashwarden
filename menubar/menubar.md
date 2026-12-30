# menubar

crashwarden's menu-bar app shows how many crashes wait for a look, and the health of the
three agents that keep, sort and pull them. It has two halves: the Swift package under
`app/` is the app, and `menubar.py` is the command line that builds, signs, installs and
checks it. Both read one layout file, `layout.json`, so a name or a folder changes in one
place; the app's `LayoutTests` fails when its constants and the file disagree.

The bar shows crashwarden's mark, the warden family's cracked shield with a burst cut
between the cracks, drawn in code as a template image so the menu bar tints it for light and
dark; the count of findings waiting for triage and not acknowledged sits beside it and a dot over its lower
right. A waiting signature is a finding, so the dot is the worst problem by the kit's
`Light.rank`, with findings last: orange when an agent needs a look, else gray when an agent
or the waiting list cannot be judged, else blue while any of that count is left. Nothing
acknowledged lights the dot or is counted (*Acknowledging a problem*, below), and devicepull
with no device set up lights nothing. The count is the same whatever the dot. The kit draws
the label (`BarLabelDrawing`) and its red failed dot, which crashwarden never lights. VoiceOver reads
the kit's `BarSpeech` with crashwarden's phrase: `Crashwarden: 3 need triage` (`1 needs
triage`) whatever the dot, and with nothing waiting `Crashwarden: all clear`, `alert`,
or `status unknown`, by the dot. The shield and the cracks are
the menu-bar kit's frame (`WardenMark`, drawn by `WardenMarkDrawing`), as every warden
tray's are; crashwarden passes only its sign, `BurstSign`: an eight-point star centered at
(12, 11) on the 24-unit grid, cut out of the shield, its long points on the diagonals. The
mark's geometry is also crashsieve's `mark.json`, which the sweep page's heading draws, and
the app's `MarkTests` fails when the kit's shield, its cracks and their caps and joins, or
`BurstSign` disagree with it, so the tray and the page show one picture. The file also holds
`tile_color`, the teal the sweep page takes its accent from. `MarkTests` decodes only the
geometry keys, so other keys, such as `tile_color`, do not affect it.

## Usage

Run each mode with the Python release `requires-python` names in the project's
`pyproject.toml`, from any folder; the paths below start at the project's root:

```text
python menubar/menubar.py --mode version
python menubar/menubar.py --mode build --out <folder> [--sign] [--secure-timestamp] [--notarize-profile <profile>] [--portable-formula <name>] [--signing-config <file>]
python menubar/menubar.py --mode install
python menubar/menubar.py --mode uninstall
python menubar/menubar.py --mode status [--format json]
python menubar/menubar.py --mode disable
python menubar/menubar.py --mode enable
python menubar/menubar.py --mode triage-action --request "<file>"
```

| Option | Meaning |
| --- | --- |
| `--mode` | Required: `version`, `build`, `install`, `uninstall`, `status`, `enable`, `disable` or `triage-action`. |
| `--format` | For `status` only: `table` (the default) for a person, `json` for a program. |
| `--out` | For `build` only, and required there: the folder the bundle is assembled in. |
| `--sign` | For `build` only: sign the bundle with the configured identity, then verify it. |
| `--portable-formula` | For `build` only: emit portable `page-app.json` and `homebrew-runtime.json` resolving the given Homebrew formula at runtime. |
| `--secure-timestamp` | For `build` only: sign with a Developer ID secure timestamp (`--timestamp`). Default `false`. |
| `--notarize-profile` | For `build` only: notarize, staple, verify, and zip the signed bundle using the given Keychain profile (requires `--sign` and `--secure-timestamp`). |
| `--signing-config` | For `build` only: the signing setting naming this build's codesign identity, outside every checkout (needs `--sign`; default `~/.config/swift_gate/signing.toml`). A named file that is absent is refused. |
| `--request` | For `triage-action` only, and required there: bounded JSON request file written by the triage window. |

An option given with a mode it does not belong to is one `ERROR:` line and exit 2.

| Exit | Meaning |
| --- | --- |
| 0 | Done; for `status`, healthy or off; for `enable` and `disable`, switched. |
| 1 | A build, sign, verify, launchd or file-system step failed, or the installed app was not confirmed running; for `status`, needs attention. |
| 2 | Could not run or refused; for `status`, cannot judge, not installed included; for `enable` and `disable`, could not switch. |
| 75 | For `status` only: launchd or codesign was too slow to answer, and nothing else is wrong. |

Every failure is one `ERROR:` line, never a traceback.

## Interactive triage window

Clicking **Open triage…** (`⌘O`) opens the in-app `PageAppLive` triage window served
from `web/` inside the bundle's `Resources/` folder using the sealed `page-app.json`
allowlist (falling back to the static `sweep.html` viewer when unbundled). The secondary
**Open status page** item opens `sweep.html` directly.

The web UI communicates with Python strictly through `--mode triage-action --request <file>`
(`src/mb_triage.py` and the `src/mb_triage_*.py` modules it calls), which validates every
input and runs only the actions in its allowlist (`mb_triage.ALLOWED_ACTIONS`):

- `load`, `detail`, `record`, `scrub-excerpt`, `capture`, and `record-bucket` show and record
  signatures; `ledger-view` and `ledger-sync` show and regenerate the ledger; and
  `confirm-sourcewarden` confirms a matching Sourcewarden lead.
- `reinstall-crashkeep` reinstalls crashkeep's agent when its status asks for it.
- `doctor` checks what crashsieve and devicepull need, and `init-setup` writes crashsieve's
  starter `buckets.toml`. `init-setup` accepts crashsieve alone, so its overwrite checkbox
  can never replace the device list.
- `devices`, `device-add`, `device-rename`, `device-remove`, `device-switch`, and
  `device-pull` serve the Devices panel (below).

Reinstalling crashkeep, recording, scrubbing, and adding or pulling a device can take minutes
on a busy Mac. From the click until such an action ends or fails, one line under the toolbar's
panels says what is running and that it can take several minutes (`web/slow_calls.js`). It is a
status region, so a screen reader says it too, and it stays when the Devices panel is closed.
Calls run one at a time, so with several waiting it names the running one. There is no cancel:
a reinstall stopped partway could leave its agent unloaded.

### The Devices panel

**Devices** in the window's toolbar opens the panel, and **Add device…** in the menu opens it
already looking for a device, before it reads the devices already set up. Everything about
devices can be done there, with no terminal and no config edit:

- **Add device** looks for connected and paired iPhones, iPads, and Apple TVs. One new device is
  added at once and its first pull started; several are listed, each with its own **Add**; with
  none, the panel says to connect, unlock, and trust the device, and the button reads **Look
  again**. The first device needs no config and no installed agent: adding it makes both.
- **Each device** has a row with its name and its last copy, or its problem in plain words
  with **Try again**. **Copy reports** switches the device on or off. **Rename** takes up to 40
  characters, and an empty name goes back to the device's own. **Remove** asks first. Reports
  already copied are kept.
- **Pull now** pulls every switched-on device, and waits while a pull is running.
- While a pull runs, the panel asks for its results every 2 seconds, for at most 5 minutes. A
  pull just started can read as not running for a while, since launchd may hold it back, so it
  counts as ended without a result only 15 seconds after it was asked for.
- After an add that did not add a device, or that failed, the devices are read again, so one
  added just before a time limit still shows.
- When crashkeep's agent is not installed, or is switched off, one line says that copied
  reports are not archived yet.

Each action runs one devicepull mode ([devicepull.md](../devicepull/devicepull.md), "Adding a
device") as an argument list with no shell:

| Action | Request | devicepull's mode |
| --- | --- | --- |
| `devices` | none | `devices` |
| `device-add` | `id`, only to pick one of several | `add-device` |
| `device-rename` | `id`, `name` | `rename-device` |
| `device-remove` | `id` | `remove-device` |
| `device-switch` | `id`, `enabled` | `set-device` |
| `device-pull` | none | `pull-now` |

`devices`, `device-add`, and `device-pull` hand the page devicepull's own JSON, with its
`message` also as the `error` whenever `ok` is false, and `devices` adds `archiving`, whether
crashkeep's agent is installed and not switched off (a switch launchd does not answer about is
taken as on). The others answer `ok`, or the reason devicepull gave. The
pull itself always runs in devicepull's agent, which holds the Local Network permission this
app does not, so no action waits for the pull itself. Each has a limit past all it may wait for on a
loaded Mac: 50 seconds for a config edit; for `devices`, 200, and 60 more for
crashkeep's switch; for `device-pull`, 630, since it may install the agent first; and
for `device-add`, 70 more than that, to search for the device. The app's own limit on every
action, baked into `page-app.json` at build time, is 10 seconds past the sum of what the action
may run (`mb_triage.ACTION_BUDGETS_S`). These actions work before `--mode install` has
written any settings, through the devicepull beside this tool.

## Switching the app off and on

The app's Settings section runs `--mode disable` and `--mode enable` on this script, the
one its settings name as `menubar`, to switch the app's own login agent. Each prints one
outcome line on stdout, which the app shows under the switch, in the kit's small gray note
line, when the switch fails: `menubar: switched off`, `menubar: switched on`, or `menubar: could not switch
off: <reason>` (and `on`); a failure also prints its `ERROR:` line on stderr and exits
2. The line stays until the menu has closed once with the Settings section open and
showing it, and is gone at the next opening. Each switch command runs inside a system
activity of its own, as a check does, so App Nap does not delay one that finishes after
the menu closed.

`disable` writes launchd's own override record through `launchd_agent.disable_agent`,
keeping the plist, and does **not** unload the agent: the app runs the command on
itself, and a bootout would end it before the switch was confirmed. The running app
stays up until it quits; from the next login launchd no longer starts it. `status` then
reads `off` (below).

To turn the app back on once it is off, and so no longer in the menu bar to click, run
`--mode enable` from a terminal with the interpreter the settings name. It clears the
override and loads the installed plist when the agent is not loaded, which starts the
app. When the agent is still loaded but the app is not running, as after the app
switched itself off and quit, it runs `launchctl kickstart` on the agent instead, then
polls `launchctl print` until the app runs, as install does; an app not confirmed
running within that wait is a failed switch, exit 2. With no plist installed it refuses
("install it first"): run `--mode install`.

## Build, bundle and signing

`build` runs `swift build -c release` on `app/` with its scratch folder in the app's
private (0700) data folder, never in the checkout or a shared temporary folder, asks
`--show-bin-path` where the product went, and assembles
`<out>/Crashwarden.app/Contents/{MacOS/crashwarden-menubar, Info.plist,
Resources/AppIcon.icns, Resources/web/}`. With `--sign` it signs with the configured identity and the
hardened runtime (`--options runtime`), and verifies with `codesign --verify --strict`. A
relative `--out` is made absolute against the folder you run from. With `--sign` a missing
output folder is made with mode 0700 (its missing parents as for any build; the mode is
set through a descriptor that never follows a link), and the folder must then be a secure
path: a link in it is resolved once, and the folder must be yours and writable by you
alone, and every folder above it yours or root's and closed to others' writes unless
sticky, as `/tmp` is. Any other is refused before the scratch folder is made or anything
compiles, and its mode is never changed. The bundle is assembled and signed in the
resolved folder, so a link swapped during the build cannot redirect it. ACLs are not read,
so a folder writable through its group, such as `/Applications`, is refused: choose
another output folder. The hardened runtime makes the loader ignore `DYLD_` variables and
load only Apple's or the app's own team's libraries, so no other process can put code into
the app through its environment. The app takes no entitlement back: it loads no plug-in,
runs no JIT code, and asks for no privacy grant.

The `Info.plist` sets `LSUIElement`, so the app launches menu-bar-only with no Dock icon or
app menu (the Dock icon appears only while the in-app crash report window is open),
`CFBundleIconFile`, which names the app's icon, and `CFBundleURLTypes`, registering the
`crashwarden://` URL scheme for alert notification hand-off, and nothing else beyond its
names and version: the app sends no Apple events and opens no network connection, so it
states no Apple-events or local-networking key. The golden copy is
`tests/golden/info_plist.xml`. On startup the app requests notification authorization once
and syncs `{"allowed": true|false}` (`0600`) to `app-notifications.json` in crashsieve's
state folder; when `crashwarden://alert` arrives, it reads `alert-notice.json` and posts a
native `UNUserNotificationCenter` notification whose click opens the in-app triage window.
The icon is `AppIcon.icns` in `Contents/Resources/`, copied directly from the prebuilt
`icon/AppIcon.icns` beside the two source drawings (`app-icon.svg`, and
`app-icon-small.svg` for 32 pixels and below): Finder and System Settings show it, and
the menu bar still draws the mark itself. Inkscape 1.x (found by `inkscape_locate`:
`INKSCAPE`, then `PATH`, then the standard app bundle) and macOS's `sips` and `iconutil`
are needed only when regenerating `AppIcon.icns` from the SVGs.

The signing identity is set in `~/.config/swift_gate/signing.toml`, outside every
checkout, as `identity = "<codesign identity>"`; a setting inside a checkout is refused.
A self-made certificate must be trusted for code signing. The identity is never printed,
and codesign's output is redacted before any message shows it.

## Install

`install` is run by hand, at the Mac, from a copy that is not a linked git worktree: it
starts the app at once. It refuses a linked worktree, a link in the settings file's
place, an interpreter that is not an absolute path to a file, and a missing crashkeep or
crashsieve script. Then, in order:

1. It sweeps work folders a dead install left, then builds, signs and verifies the
   new bundle in a staging folder, and reads the signed bundle's designated requirement
   (`codesign -d -r-`) for the settings. A failed build, or a requirement codesign cannot
   give, leaves the running app and its settings alone.
2. It writes the agent's plist before stopping anything, so a later failure still
   leaves a plist to retry from.
3. It stops a loaded agent, keeping its plist; an unexpected `launchctl` answer is
   refused here, before the old app is touched.
4. It swaps the new bundle in atomically, then writes `settings.json`, so an old app
   never reads settings written for a new one.
5. It loads the agent, polling `launchctl print` for absent before the bootstrap and
   for loaded after it. An install also switches the agent back on.
6. It polls until the app is seen running, else exits 1 naming the last exit and the
   error log. It reads the agent's launch constraint back from the same print, and
   warns when launchd keys it on the app's cdhash, as an ad-hoc signature leaves it:
   the next rebuild's app may then not launch, where a team identity's would.

`install` and `uninstall` call `/bin/launchctl` by absolute path. The agent starts the
app at load and at each login, as an `Interactive` process, with `KeepAlive`
`{SuccessfulExit: false}` and a 10 s throttle: Quit exits 0 and stays quit until the next
login, and a crash restarts. Its `PATH` is `/usr/bin:/bin`; where the machine's fstab
mounts a scratch volume, its `TMPDIR` is that volume's `tmp` zone. The plist
also carries whichever of `XDG_CONFIG_HOME` and `XDG_STATE_HOME` was set when `install`
ran: the app runs its status commands with its own environment, so without them the tools
would look in the default folders while the settings name others. Logs go to a `logs`
folder in the data folder, which install makes.

The agent names its own app (`AssociatedBundleIdentifiers`, the layout's `bundle_id`, written by menubar_kit), so Login Items lists it under the app's row.

`install` puts `Crashwarden.app` in `~/Applications` (where macOS keeps an app record for
Login Items) and keeps `settings.json`, logs, and build scratch in the data folder
(`~/Library/Application Support/crashwarden/menubar`). After the new app is confirmed
running, `install` retires any earlier copy left in the data folder once no LaunchAgent
plist names it (`app_location.retire_legacy`); if an earlier copy remains, `status` reports
it as a needs-attention reason.

`uninstall` unloads the agent and removes its plist; the app stays in `~/Applications` and
its settings stay in the data folder.

## The settings

`install` writes `settings.json` in the data folder, mode 0600, replaced atomically. The
keys are the ones the app's `MenubarSettings` reads; `samples/settings.json` shows them.

| Key | Value |
| --- | --- |
| `format` | `1`. |
| `python` | The interpreter `install` ran under, as launched and never resolved, since a virtual environment's interpreter is a link. |
| `crashkeep`, `crashsieve` | Each agent's script, beside this tool's folder. |
| `devicepull` | devicepull's script, written whenever it exists beside this tool's folder. It needs no config, since the app adds the first device. An app whose settings lack this key, as an earlier install left them on a Mac with no config, shows no devicepull row and no **Add device…** until a reinstall. |
| `menubar` | This tool's own `menubar.py`, resolved, which the app runs to switch itself off and on. |
| `waiting_file`, `page_file` | crashsieve's `waiting.json` and `sweep.html` in its state folder, `$XDG_STATE_HOME/crashwarden`, else `~/.local/state/crashwarden`. |
| `requirement` | The installed app's designated requirement, as codesign states it for the bundle install signed: the signer `status` verifies the app against. Optional, with no format change: a settings file written before this key reads as valid, and `status` asks for a reinstall to pin the signer. |

Every path is absolute: a relative `XDG_CONFIG_HOME` or `XDG_STATE_HOME` is refused.

A Homebrew Cask install never runs `install`, so it has no `settings.json`. The app then
resolves its bundled `homebrew-runtime.json`, and the triage window's backend
(`src/mb_portable.py`) finds the same scripts and the same default state folder; there a relative `XDG_STATE_HOME` is ignored, as in the
app. It does so only when it runs under the formula's own `<prefix>/libexec/venv/bin/python`, so an
unconfigured checkout still reads as not configured. A `settings.json` always wins, and a
malformed one is never replaced by the fallback.

The app (`MenubarSettings.parse`) and `status` (`mb_layout.parse_settings`) read the file
with the same checks, and both also refuse what JSON readers disagree on, so the two can
never take one file as naming different files: a key given twice in any object (the app's
decoder would keep the first copy, Python's the last), a `format` written as anything but
the integer token `1` (`1.0` and `1e0`), a byte order mark, and a NUL in any path or in
the requirement (the app's `posix_spawn` would stop at it and run the prefix).
`tests/settings_vectors.json` holds the cases, and both suites read it.

The app follows crashsieve's default state folder only, the one above. crashsieve's alert
agent must therefore be installed without `--state`: one writing its waiting list
elsewhere leaves the app reading a `waiting.json` that never appears, so it shows the
gray dot, and `status` cannot tell.

## What the app reads, and the requests it makes

The app makes **no** network request. It reads `settings.json` at start, the waiting list
`waiting_file` names (at most 64 KiB), and runs each agent's
`<python> <script> --mode status --format json`, which reads only that agent's own state,
so the app needs no privacy usage string. "Open status page" opens `page_file`
(`sweep.html`) directly from disk in Crashwarden's in-app status-page window (the kit's
`PageWindowController`), showing Crashwarden's Dock icon while the window is open,
refreshing automatically when crashsieve rewrites `sweep.html`, opening external store links
in the default browser, and returning to menu-bar-only mode when closed. Without usable
settings, or while `page_file` has not been written yet, there is no page to open, and the
action shows disabled with `no page yet` at its right, never hidden. The app looks for the
file each time it draws the menu, so the action comes on once crashsieve writes the page.

The app runs on menubar_kit's Swift half, which holds the plumbing every tray shares: the
kit's `ProcessCommandRunner` runs each command, its `FileWatch` reloads the waiting list when
the file changes, its `RunLoopClock` times the status rounds and a check's waits, and its
window fit (`menuBarWindow()`) sizes the menu to its content, keeping the top edge.
The menu is drawn in the kit's frame and rows too, so it matches the other kit trays: the
kit's `MenuStack`, at every tray's width, owns every gap; each
section is a `MenuSection` (a divider, its heading, then its rows), and the actions sit in
`MenuGroup`s. The rows are the kit's `ProblemRow` for each agent (the kit's name column,
then the detail, then its button), its `StatusRow`, `MenuItem` and `SwitchRow`, and its `NoteLine` for a
failure under an action or a switch. A waiting signature is a `ProblemRow` lit blue, the
kit's `finding` light (`WaitingLine.light`), its process in the name column and its report
count as the detail, with the orange `grew` mark at the row's end when it grew; a click
opens Crashwarden's in-app triage window. The rows are
findings, in their own FINDINGS section. The waiting rows sit closer together than the
others (the section's `.tight` rows). Every row the file lists is there, newest first, as many
as the screen has room for and the rest under the kit's `N more` (`CappedRows`), as HEALTH's
and the snooze rows are. Those the file only counts read `N more on the page` in the kit's gray
note (`MoreOnPage`), which opens the static status page (`sweep.html`) in the kit's
`PageWindowController`. An agent not asked yet draws the kit's gray dash, as
one waiting to answer does, while its detail says it is checking.

### Acknowledging a problem

Everything the app shows as wrong can be cleared in the app. **Acknowledge** makes a problem
quiet: it leaves the count and the dot, and comes back only when something new is wrong. What
is acknowledged is kept in the app's own preferences, so a restart changes nothing. It is
quiet only here: the triage window, the sweep page, notifications, and the agents' own statuses
still list everything, and none of them says what was acknowledged.

**FINDINGS.** Each listed signature has its own Acknowledge, and **Acknowledge all** covers
every waiting signature and burst the file names, listed or not; it shows for more than one, or
for one with no row of its own, as a burst has none. A signature is acknowledged at the time of
its newest report (the file's `newest`) and at its report count, so it means "seen" until either
rises: a later report shows it again, and so does one more report that is no later, such as an
older one copied in since, one with no readable time, or any beside one dated in the future. A
waiting lead that grew shows for the same reason. When reports are deleted it stays quiet and is
taken as it then stands, so the next one still shows, and so does a deleted report put back, which
cannot be told from another crash. A file that gives no time, as an older one does not, leaves the
count alone to tell. A burst stays quiet for good.
The acknowledged ones move to a folded group under the section, each one the file lists
with Undo, and **Undo all**. The section's count and the bar's are what is left. An older
`waiting.json` names only the rows it lists, so the rest stay counted. A missing, stale, or
unreadable file changes nothing that was acknowledged, and has no Acknowledge of its own.

**HEALTH.** A row stays where it is and turns quiet, with Undo. One click covers everything
wrong with that agent now, each problem on its own, known by the `cause` its status gives
([cw_status.md](../cw_status/cw_status.md)), which leaves out ages and moving sizes. An older
status gives none, so its text is used, steadied by the kit. One line may stand for several
problems, as crashkeep's for the reports it could not keep, and lists them as `causes`: each is
known for itself, so one that clears brings none back. When a new problem joins acknowledged
ones, the row says only the new one, a slow agent's row too. The archive's size warning returns
only when the archive passes the next multiple of `warn_size_mb`, and a failed pull only once a
copy has worked since, or for another error. A problem is forgotten once an answer that looked at everything no longer names it,
so if it happens again it is new. A slow, partial, or unreadable answer, and a switched-off agent, forget
nothing. Nor does a device out of reach, which devicepull's answer names (`unreachable`): a copy that
failed on this Mac before the device went away is the same failure when it is back, while every other
problem is judged as ever. An hour with no answer is one problem however long it lasts, until the agent answers.

No row sends you to a terminal: an app that is not set up, settings that cannot be read, and an
agent to reinstall each say what is wrong and can be configured or reinstalled directly from the
in-app Setup panel (`setup-state`, `install-agent`, `reinstall-agent`, `uninstall-agent`,
`save-config`).

A device not copied for too long already has its snooze, so a devicepull row with only such
devices has no Acknowledge. With anything else wrong too, Acknowledge covers the whole row,
those devices included, since the row could not turn quiet otherwise.

**Reset snoozes** shows on devicepull's row while its snooze file cannot be used. It runs
`<python> <devicepull> --mode reset-snoozes`, which moves the file aside and keeps it, and reads
`Running…` until devicepull has answered afresh. A failure leaves `Reset snoozes failed:
<reason>` under the row until the menu has shown it.

**A slow agent is not a broken one.** A status command still running after 120 seconds, or one
that exits 75, says nothing about its agent, so the row keeps its last answer, good or bad, with
its light, and says when it came: `healthy, as of 9:00 AM`. Hovering says it is slow. The
`Devices pulled` and `Saved` rows of STATUS show that time too, and Settings and the snooze rows
keep reading that answer. It lights nothing, counts nothing, and is not asked again early, as a
first bad answer is. An agent that has never answered shows the kit's gray dash and `waiting to
answer`. After an hour awake with no answer (the kit's `Patience`, which does not count sleep)
the row turns orange: `no answer for 1 h`, after the words of the last answer when that was bad.
A switch or snooze stays disabled until an answer begun after it is shown, since the answer
before it would show the old position, whether its row is only slow or already overdue. It is
never disabled for good: with no answer at all it is freed an hour awake after it was used, at
the next slow result. Nothing here notifies.

Every section says what it shows when empty, as the kit requires. FINDINGS answers with its
message: one line in place of the rows (`None`, a
file's trouble, or the not-set-up line; `None` also when all that waits is acknowledged), which the kit's `MenuSection` draws as its gray
italic `MessageLine` under the heading (`WaitingSection.isEmpty` and `whenEmpty`); the note
counting rows only the page shows fills it too. STATUS and HEALTH are left out when empty
(`MenuModel.statusWhenEmpty` and `healthWhenEmpty`, both `.hide`): STATUS is empty only when
none of its rows has a value, whose reasons FINDINGS and HEALTH already show, and HEALTH only
in the not-set-up menu, whose one line says why.

The menu runs, top to bottom: the title, FINDINGS, STATUS, HEALTH, then the actions ("Open
triage…", "Open status page", and "Check for new crashes now", a divider, "Settings" and "Add
device…", a divider, then "Quit"), each action with its symbol before it, in the column the
health rows' dots share. Open triage, Check, Settings, and Quit have Command-key shortcuts
(`⌘O`, `⌘R`, `⌘,`, `⌘Q`). Settings opens in place: its switches under the headings
AGENTS, DEVICES, and CRASHWARDEN ("Start at login", read from `launchctl print-disabled`), each heading with its own dividing line. DEVICES has a switch per device, and
is left out while there is none. **Add device…**, below Settings whether that is open or shut,
opens the triage window at the Devices panel, already looking; it shows whenever the settings
name devicepull, so the first device can be added there too.

**Until a device is set up, devicepull is quiet.** Its status then carries the row `setup`
`none`, and for that answer the app draws no HEALTH row and no AGENTS switch for it, lights no
dot on the bar, and "Check for new crashes now" skips the pull. Once a device is added, the row
and the switch appear with devicepull's next answer, with no reinstall of the app.

STATUS has up to three rows, each left out when nothing can be said:

- `Last checked`: when crashsieve built the waiting list, its `built` time, stale or not;
  `never` when there is no waiting list, and left out when it cannot be read, since
  FINDINGS already says why.
- `Devices pulled`: devicepull's newest copy from a switched-on device, from the `last
  pull` row of its status answer, shown even while devicepull's agent is switched off;
  `never` when no device has been copied, and left out when devicepull has given no usable answer or
  no such row.
- `Saved`: crashkeep's running total of archived reports that macOS has since retired or
  deleted from its source folders, from the `saved` row of crashkeep's status answer,
  shown even while crashkeep's agent is switched off, and left out when crashkeep gave
  no answer, no such row, or an empty value.

A time reads `2:15 PM` the same day, `yesterday 2:15 PM` the day before, and `Nov 22 2:15
PM` before that, in this Mac's time zone; one ahead of the clock reads as today's. The
days and month names are always Gregorian, whatever calendar the Mac is set to.

"Check for new crashes now" starts up to three agents through launchd, in order, each once the
one before has ended: devicepull's (`local.devicepull`), which pulls the devices; crashkeep's
(`local.crashkeep`), which copies new reports into the archive; and crashsieve's alert agent
(`local.crashsieve.alert`), which sweeps it. The first two are skipped while switched off or
with no usable answer, and the pull also with no device set up. They go through launchd because
they need the data and Local Network grants their agents' launcher holds, which this app does not. A
run already going is left to finish, never killed (`launchctl kickstart` with no `-k`).

The app reads `launchctl print` once before each start, then every 2 seconds after it until the
run has ended, for at most 5 minutes a step, counted from its own start. Only the state `not running`, or an agent no longer loaded (exit
113), counts as ended. `running`, `xpcproxy`, and `spawn scheduled` mean the run is live, and
any other state, exit code, or answer without a state is unknown, so the wait goes on. So it
does after a `launchctl` that times out, the start itself included, which says nothing of the
run; one that cannot start is the step's failure. So is a run that ended with an exit other than
0 or by a signal, one that never launched (exit 78) among them. An exit counts only when it is
this run's: launchd's count of runs went up since the look before the start, the exit changed, or
the run was seen going. When the look before the start got no answer, the first idle answer after
it ends nothing, since it may be from before the run: it stands in for the look, and with no change
from it in the 5 minutes the line says launchd has not said, which is no failure. An agent launchd
accepted and never ran is a failure too.

A failed step does not stop the next. It leaves the line `Check for new crashes failed: <step>:
<reason>` under the action, where the step is `the device pull`, `crashkeep`, or `the alert
agent`: the alert agent's when it failed, else the first to fail. A step that goes on past its 5
minutes is no failure and does not stop the next either. With nothing failed, the first of them is
the line, as in `Check for new crashes: the device pull is still running after 5 minutes`. The action is disabled until the last run
has ended, showing `Checking…` at its right, so a second click starts nothing. The whole check
runs inside a system activity, as each status round does, so App Nap does not stretch its waits
while no window is on screen.

**Device snoozes, under HEALTH.** devicepull's status answer carries one `snooze <id>` row
per device it offers a snooze for ([devicepull.md](../devicepull/devicepull.md), "Snoozing
a device you know is out of reach"), and HEALTH draws one row per such device under its
health rows (`SnoozeSection`): the device's title, as its Settings switch shows it, with
its standing at the right: `not copied` (stale, needing attention, unsnoozed), `snoozed
until Mar 13` (the end as a day in this Mac's time zone), or `snooze ended` (the snooze ran
out with the device still not copied). The row opens in place, keeping the menu open, to
`Snooze 1 week`, `Snooze 2 weeks` and `Snooze 1 month`, which run `<python> <devicepull>
--mode snooze --id <id> --days 7|14|30`, and, for a device snoozed or lapsed, `Unsnooze`,
which runs `--mode unsnooze --id <id>`, each an argument list with no shell, bounded at 30
seconds, through the same runner and system activity as the switches. Each ends by asking
devicepull afresh, so the row always shows what devicepull last said; the items stay
disabled until that answer is shown. A failure leaves `Snooze failed: <reason>` (or
`Unsnooze failed: <reason>`) under the row's items, until the menu has shown it: the reason
is devicepull's own first line when it printed one, less its leading `snooze:` or
`unsnooze:` and the space after it.
No row shows while the settings name no devicepull or no device needs one.

While crashsieve's health row reads switched off, that action is shown but disabled, and a
waiting list that is only stale (the alert agent rewrites it, so it goes stale by design)
shows one row, `crashsieve alerts: switched off`, in place of the stale-file reason, and
lights no gray dot on the bar. Any other trouble with the file still shows its reason and
the gray dot.

The settings name what the app runs, so it reads them without following a link, and
refuses a file another user owns or the group or others may write, as `install` and
`status` refuse a linked one. The app is signed with the hardened runtime, so a future
privacy grant could not be borrowed by code another process loads into it.

Every string another process wrote (a waiting row's process, a status answer's tool,
summary, reasons, and saved row) passes one display step before the menu shows it, crashsieve's
own rule: at most 256 characters, a truncation mark last, and each control or format
character spelled out as `\uXXXX`.

Its log goes to the unified log under its bundle id. It holds each health row's tool and
light, public, and the row's detail, which can name a device, a home path or a crash
report, as private, so the log redacts it unless private data logging is turned on; the
bar's count and dot are public. To read it:

```bash
/usr/bin/log show --predicate 'subsystem == "local.crashwarden.menubar"' --last 1h
```

## Status

`status` first reads the agent's switch (`launchctl print-disabled`). An agent switched
off is `off`, exit 0, with the one row `agent` `switched off` and summary `off (switched
off)`, ahead of every check below, so a switched-off app is never "not loaded" or "not
installed". A switch that cannot be read adds the row `switch` `unreadable`, which needs
attention, and the checks below still run; one that is only slow to answer is a timeout, and an
app that is then not loaded may be switched off, so that is a timeout too. A timeout never hides
another check's answer: exit 75 means timeouts alone, and any real problem beside one decides the
exit and the summary.

It then reads the app from `launchctl print`. No plist is "not installed", which cannot
be judged (exit 2), and nothing else is asked. Otherwise its rows are:

| Row | Judged |
| --- | --- |
| `agent` | Loaded is healthy; absent needs attention; an unexpected answer cannot be judged, and none in time is a timeout. |
| `process` | Running, quit (last exit 0) or not yet started is healthy; a failed exit or a signal needs attention; a print it cannot read shows `unknown`. |
| `launch constraint` | `cdhash`, `signing-identity`, `other` or `none`, shown and never judged. |
| `app` | Verified with `codesign --verify --strict`, and against the settings' `requirement` (`-R`) when they hold one: `signed`. Missing, failing the check, or `signer does not match` (a valid signature by another signer, as an app re-signed by another identity has) needs attention; codesign that cannot run cannot be judged, and one that is slow is a timeout. Settings with no requirement, or none that can be read, show `signed; reinstall to pin the signer`, which is not a problem. |
| `settings` | Read first, for the requirement, without following a link and at most 64 KiB, then checked as the app checks them; missing, a link, oversized, refused (owned by another user, writable by the group or others, a relative path, another format, a key given twice, a NUL), or naming an interpreter or script that is gone (`menubar` included) needs attention. So does naming one another user could change: the file (through any link) or the folder holding its name owned by someone other than the user or root, or writable by the group or others unless the folder is sticky. That last check is `status`'s alone: the app still runs the file. |

`--format json` prints the kit's status object (`mk_status`), byte-identical to
crashwarden's shared one (`cw_status`), with `tool` `menubar`, the same shape crashkeep,
crashsieve and devicepull print.

## Layout

| File | Holds |
| --- | --- |
| `menubar.py` | The command line. |
| `src/mb_layout.py` | The layout file, its paths, and the settings written and read back. |
| `src/mb_portable.py` | A Homebrew install's paths, and the files the triage window uses there with no settings. |
| `src/mb_bundle.py` | Build, assemble, sign and verify, through menubar_kit. |
| `src/mb_agent.py` | Install and uninstall, in the order above, through menubar_kit. |
| `src/mb_status.py` | The status rows and reasons, through menubar_kit. |
| `src/mb_triage.py`, `src/mb_triage_*.py` | The triage window's actions: `_devices` runs devicepull's device modes; `_agents` runs setup, config editing, and agent install/reinstall/uninstall across crashkeep, crashsieve, and devicepull. |
| `src/mb_libs.py` | Finds menubar_kit, which puts the shared libraries and signed_app on the path. |
| `icon/` | The app's two drawings (`app-icon.svg`, `app-icon-small.svg`) and Crashwarden Launcher's two (`launcher-icon.svg`, `launcher-icon-small.svg`). |

Tests run on fakes only: swift, codesign, git, launchd, Inkscape, sips, and iconutil
are scripted and the home is a temporary folder, so no test touches the real
`~/Applications`, `~/Library` or launchd. `tests/test_mb_devices_real.py` runs the bridge's
`devices`, `device-rename`, `device-switch`, and `device-remove` through the real
`devicepull.py`, in process, so a change to its options or answers fails here.

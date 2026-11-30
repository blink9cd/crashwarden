# menubar

crashwarden's menu-bar app shows how many crashes wait for a look, and the health of the
three agents that keep, sort and pull them. It has two halves: the Swift package under
`app/` is the app, and `menubar.py` is the command line that builds, signs, installs and
checks it. Both read one layout file, `layout.json`, so a name or a folder changes in one
place; the app's `LayoutTests` fails when its constants and the file disagree.

The bar shows crashwarden's mark, a cracked shield with an eye, drawn in code as a template
image so the menu bar tints it for light and dark; the count sits beside it and the health
dot over its lower right. The mark's geometry is crashsieve's `mark.json`, which the sweep
page's heading draws too, and the app's `MarkTests` fails when `Mark.swift` disagrees with
it. The file also holds `tile_color`, the teal behind the mark in crashsieve's tile (the app
icon and the page's favicon). `MarkTests` decodes only the geometry keys, so other keys,
such as `tile_color`, do not affect it.

## Usage

Run each mode with the Python release `requires-python` names in the project's
`pyproject.toml`, from any folder; the paths below start at the project's root:

```bash
python menubar/menubar.py --mode version
python menubar/menubar.py --mode build --out <folder> [--sign]
python menubar/menubar.py --mode install
python menubar/menubar.py --mode uninstall
python menubar/menubar.py --mode status [--format json]
python menubar/menubar.py --mode disable
python menubar/menubar.py --mode enable
```

| Option | Meaning |
| --- | --- |
| `--mode` | Required: `version`, `build`, `install`, `uninstall`, `status`, `enable` or `disable`. |
| `--format` | For `status` only: `table` (the default) for a person, `json` for a program. |
| `--out` | For `build` only, and required there: the folder the bundle is assembled in. |
| `--sign` | For `build` only: sign the bundle with the configured identity, then verify it. |

An option given with a mode it does not belong to is one `ERROR:` line and exit 2.

| Exit | Meaning |
| --- | --- |
| 0 | Done; for `status`, healthy or off; for `enable` and `disable`, switched. |
| 1 | A build, sign, verify, launchd or file-system step failed, or the installed app was not confirmed running; for `status`, needs attention. |
| 2 | Could not run or refused; for `status`, cannot judge, not installed included; for `enable` and `disable`, could not switch. |

Every failure is one `ERROR:` line, never a traceback.

## Switching the app off and on

The app's Settings section runs `--mode disable` and `--mode enable` on this script, the
one its settings name as `menubar`, to switch the app's own login agent. Each prints one
outcome line on stdout, which the app shows in orange under the switch when the switch
fails: `menubar: switched off`, `menubar: switched on`, or `menubar: could not switch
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
`<out>/Crashwarden.app/Contents/{MacOS/crashwarden-menubar, Info.plist}`. With `--sign`
it signs with the configured identity and the hardened runtime (`--options runtime`), and
verifies with `codesign --verify --strict`. A relative `--out` is made absolute against
the folder you run from. With `--sign` a missing output folder is made with mode 0700
(its missing parents as for any build; the mode is set through a descriptor that never
follows a link), and the folder must then be a secure path: a link in it is resolved
once, and the folder must be yours and writable by you alone, and every folder above it
yours or root's and closed to others' writes unless sticky, as `/tmp` is. Any other is
refused before the scratch folder is made or anything compiles, and its mode is never
changed. The bundle is assembled and signed in the resolved folder, so a link swapped
during the build cannot redirect it. ACLs are not read, so a folder writable through its group,
such as `/Applications`, is refused: choose another output folder. The
hardened runtime makes the loader ignore
`DYLD_` variables and load only Apple's or the app's own team's libraries, so no other
process can put code into the app through its environment. The app takes no entitlement
back: it loads no plug-in, runs no JIT code, and asks for no privacy grant.

The `Info.plist` sets `LSUIElement`, so the app has no Dock icon and no app menu, and
nothing else beyond its names and version: the app sends no Apple events and opens no
network connection, so it states no Apple-events or local-networking key. The golden
copy is `tests/golden/info_plist.xml`. The bundle has no icon file, so System Settings
(Login Items, for one) shows a blank icon for it; the menu bar draws the mark itself.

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
login, and a crash restarts. Its `PATH` is `/usr/bin:/bin`, and the plist also carries
whichever of `XDG_CONFIG_HOME` and `XDG_STATE_HOME` was set when `install` ran: the app
runs its status commands with its own environment, so without them the tools would look in
the default folders while the settings name others. Logs go to a `logs` folder in the data
folder, which install makes.

`uninstall` unloads the agent and removes its plist; the app and its settings stay.

## The settings

`install` writes `settings.json` in the data folder, mode 0600, replaced atomically. The
keys are the ones the app's `MenubarSettings` reads; `samples/settings.json` shows them.

| Key | Value |
| --- | --- |
| `format` | `1`. |
| `python` | The interpreter `install` ran under, as launched and never resolved, since a virtual environment's interpreter is a link. |
| `crashkeep`, `crashsieve` | Each agent's script, beside this tool's folder. |
| `devicepull` | devicepull's script, written only when it and its config (`$XDG_CONFIG_HOME/crashwarden/devicepull.toml`, else under `~/.config`) both exist; a Mac without it gets no devicepull row. |
| `menubar` | This tool's own `menubar.py`, resolved, which the app runs to switch itself off and on. |
| `waiting_file`, `page_file` | crashsieve's `waiting.json` and `sweep.html` in its state folder, `$XDG_STATE_HOME/crashwarden`, else `~/.local/state/crashwarden`. |
| `requirement` | The installed app's designated requirement, as codesign states it for the bundle install signed: the signer `status` verifies the app against. Optional, with no format change: a settings file written before this key reads as valid, and `status` asks for a reinstall to pin the signer. |

Every path is absolute: a relative `XDG_CONFIG_HOME` or `XDG_STATE_HOME` is refused.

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
so the app needs no privacy usage string. "Open crash report page" opens `page_file`.

The menu runs, top to bottom: the title, NEEDS TRIAGE, STATUS, HEALTH, then the actions ("Open
crash report page" and "Check for new crashes now", a divider, "Settings", a divider,
"Quit"), each action with its symbol before it, in the column the health rows' dots share.
STATUS has two rows, each left out when nothing can be said:

- `Last checked`: when crashsieve built the waiting list, its `built` time, stale or not;
  `never` when there is no waiting list, and left out when it cannot be read, since
  NEEDS TRIAGE already says why.
- `Devices pulled`: devicepull's newest copy from a switched-on device, from the `last
  pull` row of its status answer, shown even while devicepull's agent is switched off;
  `never` when no device has been copied, and left out when devicepull gave no answer or
  no such row.

A time reads `2:15 PM` the same day, `yesterday 2:15 PM` the day before, and `Nov 22 2:15
PM` before that, in this Mac's time zone; one ahead of the clock reads as today's. The
days and month names are always Gregorian, whatever calendar the Mac is set to.

"Check for new crashes now" first pulls the devices, unless
devicepull's health row is switched off or has no answer: it starts devicepull's agent
(`local.devicepull`) through launchd, then reads `launchctl print` every 2 seconds until
the pull no longer runs, for at most 5 minutes. A `launchctl print` that times out or
cannot start is the pull's failure; one that exits non-zero or names another state ends
the wait with no line. Through launchd, because the pull needs
the Local Network and data grants its agent's launcher holds, which this app does not.
Then it starts crashsieve's alert agent (`local.crashsieve.alert`). A failed
pull, or one still running at 5 minutes, does not stop the alert agent; a failure leaves
the line `Check for new crashes failed: <step>: <reason>` under the action, where the
step is `the device pull` or `the alert agent`, the alert agent's when both failed. A
pull still running at 5 minutes reads `Check for new crashes failed: the device pull
took over 5 minutes`. The action is disabled while a check runs, so a second click starts
nothing. The whole check runs inside a system activity, as each status round does, so
App Nap does not stretch its waits while no window is on screen.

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
summary and reasons) passes one display step before the menu shows it, crashsieve's own
rule: at most 256 characters, a truncation mark last, and each control or format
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
attention, and the checks below still run.

It then reads the app from `launchctl print`. No plist is "not installed", which cannot
be judged (exit 2), and nothing else is asked. Otherwise its rows are:

| Row | Judged |
| --- | --- |
| `agent` | Loaded is healthy; absent needs attention; an unexpected answer cannot be judged. |
| `process` | Running, quit (last exit 0) or not yet started is healthy; a failed exit or a signal needs attention; a print it cannot read shows `unknown`. |
| `launch constraint` | `cdhash`, `signing-identity`, `other` or `none`, shown and never judged. |
| `app` | Verified with `codesign --verify --strict`, and against the settings' `requirement` (`-R`) when they hold one: `signed`. Missing, failing the check, or `signer does not match` (a valid signature by another signer, as an app re-signed by another identity has) needs attention; codesign that cannot run cannot be judged. Settings with no requirement, or none that can be read, show `signed; reinstall to pin the signer`, which is not a problem. |
| `settings` | Read first, for the requirement, without following a link and at most 64 KiB, then checked as the app checks them; missing, a link, oversized, refused (owned by another user, writable by the group or others, a relative path, another format, a key given twice, a NUL), or naming an interpreter or script that is gone (`menubar` included) needs attention. So does naming one another user could change: the file (through any link) or the folder holding its name owned by someone other than the user or root, or writable by the group or others unless the folder is sticky. That last check is `status`'s alone: the app still runs the file. |

`--format json` prints crashwarden's shared status object (`cw_status`), with `tool`
`menubar`, the same shape crashkeep, crashsieve and devicepull print.

## Layout

| File | Holds |
| --- | --- |
| `menubar.py` | The command line. |
| `src/mb_layout.py` | The layout file, its paths, and the settings written and read back. |
| `src/mb_bundle.py` | Build, assemble, sign and verify, through signed_app. |
| `src/mb_agent.py` | Install and uninstall, in the order above. |
| `src/mb_status.py` | The status rows and reasons. |
| `src/mb_host.py` | signed_app's injectable host. |
| `src/mb_libs.py` | The bounded search for the shared libraries and signed_app. |

Tests run on fakes only: swift, codesign, git and launchd are scripted and the home is a
temporary folder, so no test touches the real `~/Applications`, `~/Library` or launchd.

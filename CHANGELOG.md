# Changelog

Notable changes to crashwarden, newest first.

## 0.5.0 - 2026-12-07

### Added

- `menubar_kit` adds a green `waiting` menu-bar dot (`BarDot.waiting`, rendered with
  `NSColor.systemGreen` in `BarLabelDrawing`) and its VoiceOver label
  (`BarSpeech.waiting`, `"something is waiting"`), with corresponding unit tests in
  `menubar_kit/swift` and `menubar/app`.

### Changed

- Updated `menubar_kit` documentation and vendored library comments (`bounded_run`,
  `menubar_kit`, `signed_app`, and `swift_gate`) for standalone clarity and to document
  `BarDot.waiting` and `BarSpeech.waiting`.
- Bumped `Crashwarden.app` bundle metadata (`menubar/layout.json` and `Layout.version`) to
  `0.5.0`.

## 0.4.0 - 2026-12-05

### Added

- Pruned-report tracking across `crashkeep`, `crashsieve`, and `menubar`. On each run,
  `crashkeep` records which archived source reports (`.ips`, `.hang`, `.dmp`, excluding the
  sanitizer inbox) are still present in active sources vs. only in a `Retired` folder, writes
  `<state>/presence.json`, and records `archive_total`, `archive_retired`, and
  `archive_deleted` in `last.json` (withholding `archive_deleted` whenever any source folder
  was unreadable or failed to copy). `crashkeep --mode status` appends the summary to its
  healthy line and emits a `saved` JSON row; the menu-bar app displays it as a `Saved` row in
  its `STATUS` section; and `crashsieve`'s `sweep.html` shows the total in the header plus
  `deleted` and `retired` pills on signature rows and individual reports inside **All N
  reports**.
- Family icon, burst mark, and Login Items association for `Crashwarden.app`. The menu-bar
  app now bundles `AppIcon.icns` rendered from `menubar/icon/` via Inkscape, shares the
  eight-point burst-in-cracked-shield mark with `sweep.html` (whose favicon is the app's
  small icon), shows waiting signatures in blue under `FINDINGS`, and associates `crashkeep`,
  `crashsieve`, and `devicepull` LaunchAgents with `Crashwarden.app` via
  `AssociatedBundleIdentifiers`.
- `crashsieve` now displays Objective-C and C++ uncaught-exception reasons in signature
  detail, JSON output, and the sweep page's error line, and matches new crashes against
  optional sourcewarden leads.
- `menubar_kit` vendored whole (Python and Swift package) to share the menu frame, status
  rows, switches, process runner, file watch, and window fit.

### Changed

- `crashsieve` signing rule version 3 drops abort-path frames (including glibc 2.34's
  `pthread_kill` frames) from the top of the stack before signing, and tries lab bucket rules
  before fuzz rules.
- `menubar` is now built on `menubar_kit`, aligns `Start at login`, `Quit`, shortcuts, and
  row spacing, and keeps the `Open crash report page` action disabled as "no page yet" until
  the sweep page exists.

### Fixed

- Cross-platform test and type-check portability across Linux and Windows in the commands and
  vendored libraries (`signed_app`, `menubar_kit`, `atomic_write`, `bounded_run`,
  `os_schedule_gen`, and `swift_gate`).
- `crashsieve` reports sweep-page build failures alongside notification and leads failures,
  and exits `2` cleanly on an unreadable or non-UTF-8 favicon file.
- `signed_app` keeps a torn earlier `Info.plist` with a warning instead of raising a
  traceback, and cleans up newly created scratch folders when staging fails.

## 0.3.0 - 2026-11-30

### Added

- `menubar`, a fifth command, and Crashwarden.app, the menu-bar app it builds. The app
  shows how many crashes wait for a look, the health of crashkeep's, crashsieve's, and
  devicepull's agents, and when crashsieve last checked and devicepull last copied; it
  opens the sweep page, checks for new crashes on demand, and switches each agent, and
  each of devicepull's devices, off and on. The app itself opens no network
  connection; checking for new crashes starts devicepull's agent, which reaches your
  devices as its daily run does.
  `menubar.py` builds it from source with SwiftPM, signs it with your own codesign
  identity, set in `~/.config/swift_gate/signing.toml` (a certificate's, or `-` for an
  ad hoc signature), installs it in
  `~/Library/Application Support/crashwarden/menubar/`, and starts it at login from a
  LaunchAgent. Its modes are `version`, `build`, `install`, `uninstall`, `status`,
  `enable`, and `disable`. It needs macOS 14 or newer and the Swift toolchain, from Xcode
  or its Command Line Tools. See `menubar/menubar.md`, and the front README's
  *The signing identity*.
- Seven more vendored libraries, each whole with its tests and doc: `signed_app`, which
  bundles, signs, and installs the app; `swift_gate`, whose signing reader `signed_app`
  uses, and which gates the app's Swift tests at 100% region coverage;
  `pyproject_config`, `venv_prune`, `nested_checkout`, and `inkscape_locate`, which those
  two import; and `tool_subdirs`, which `pyproject_config`'s suite imports.

### Changed

- crashsieve's `record` rebuilds the sweep page and `waiting.json` once it has written
  the store, so a verdict recorded by hand leaves the waiting list at once rather than at
  the next alert run. It does so only when the store it wrote is the one the alert agent
  reads (the config's, before the agent's first run), and only from crashkeep's archive,
  so `record` with `--path` leaves the page alone. A rebuild that fails prints one line
  and leaves `record`'s exit at 0, since the store is already written. See
  `crashsieve/crashsieve-page.md`.
- crashkeep's discovery passes over Apple's own data stores below Application Support
  (Contacts, call history, FaceTime, usage history, device backups, and any data vault)
  by name, without listing them. macOS closes them to the agent and none holds crash
  reports, so status no longer names them among the folders it could not list.
- The front README's type-check runs mypy over one top-level folder at a time, since
  some vendored libraries now ship test files of the same name.

### Security

- Signing is stricter. `swift_gate`'s scratch folder and the signing file are refused,
  never re-moded, when another user owns them or the group or others may write them; the
  identity may not hold control characters; git runs with its repository-local variables
  cleared; `codesign`, `sips`, and `iconutil` run from `/usr/bin`, never from `PATH`; and
  `menubar.py --mode build --sign` makes a missing output folder private and refuses one
  that is another user's or writable by others, before it builds anything.
- The output folder is judged as a secure path: it is made absolute and resolved once,
  every folder from `/` down to it must be a real folder of yours or root's, writable by
  others only when sticky (as `/tmp` is), and the output folder itself must be yours and
  closed to others. The bundle is built, signed, and verified in that resolved folder,
  so a link swapped after the check cannot redirect `codesign`. A relative `--out` works
  from any working folder. ACLs are not read, so a folder open to you only through its
  group, such as `/Applications`, is refused.
- Every folder above `swift_gate`'s scratch folder, from `/` down, must be a real folder
  owned by you or root and closed to others unless sticky, and its package folder is made
  through the checked folder, never through a link. Deeply nested or malformed SwiftPM
  output, and a link loop in `--scratch-path`, are refused cleanly rather than ending in a
  traceback.
- Crashwarden.app is signed with the hardened runtime, and `menubar`'s `status` checks it
  against the signer recorded at install. Status also flags a file the settings name that
  another user could change, and both settings readers, the app's and status's, refuse a
  key given twice, a format that is not the integer 1, and a NUL.
- crashsieve's signing rule is now version 2: a sanitizer report of more than 65,536 lines
  is refused, and crashkeep's inbox fails one as it does an oversized report. No signature
  changes.
- crashsieve's `record` leaves the sweep page alone when the alert record cannot be read.

## 0.2.0 - 2026-11-24

### Added

- `devicepull`, a fourth command: it copies each configured device's crash logs, flat
  and never overwriting, into a folder crashkeep watches. An iPhone or iPad is copied
  through libimobiledevice's `idevicecrashreport` with no Developer Mode, and its reports
  stay on the device; an Apple TV is copied through `xcrun devicectl` once it is paired
  in Xcode. It runs daily from its own LaunchAgent (`daily_at`, 12:40 by default), and
  its modes are `run`, `status`, `install`, `uninstall`, `enable`, `disable`, and
  `set-device`, which switches one device on or off in the config file in place. See
  `devicepull/devicepull.md`.
- Sanitizer reports as a third kind of input. crashkeep keeps the AddressSanitizer,
  UndefinedBehaviorSanitizer, and libFuzzer reports written into an optional `inbox`
  folder, and crashsieve reads and signs them by program, error kind, and top frames, so
  the store, verdicts, and notifications treat them like any other crash. An optional
  JSON sidecar beside a report can name its producer and target. The format and the
  signing rule, with test vectors, are in `crashsieve/sanitizer-reports.md`.
- Minidumps. crashkeep keeps the `.dmp` files that Crashpad and Breakpad write, from the
  `Crashpad` folders it discovers, and crashsieve lists and signs them by module and
  offset. A dump an app wrote on purpose without crashing (Crashpad's `SimulateCrash`) is
  listed apart as `SIMULATED`.
- crashsieve's sweep page: `--mode page` writes one local HTML page grouped by OS and by
  store entry, showing each report's source and each agent's health, with
  `waiting.json` beside it for other programs. Every alert run rebuilds it.
  `--mode icon` writes the suite's tile as an SVG. See `crashsieve/crashsieve-page.md`.
- `enable` and `disable` modes for crashkeep's and crashsieve's agents, which switch an
  installed agent off without uninstalling it, and a `status` that reports a switched-off
  agent as off with exit 0.
- `status --format json` for crashkeep, crashsieve, and devicepull: one JSON object in a
  shared shape, for a program to read.
- A `daily_at` config key for crashkeep's and crashsieve's agents, setting the time of
  their daily run.
- crashkeep records each crash folder it discovers but does not watch, and its status
  says to reinstall so the agent picks the folder up.

### Changed

- The vendored `bounded_run` can bound a child's whole process tree in memory, and
  streams a child's output under the same deadline and memory bound.

### Fixed

- `install` enables an agent's label in launchd before loading it, so an agent that was
  once disabled loads again.
- crashkeep counts a report that macOS pruned between listing and copying as pruned,
  not failed.
- A report whose modification time lies past year 9999, which some non-APFS volumes can
  store, no longer stops a crashkeep run or a crashsieve sweep with a traceback: crashkeep
  fails that one report, and crashsieve lists it with an empty time.

## 0.1.0 - 2026-11-17

- The first release: crashkeep, crashsieve, and ips_scrub.

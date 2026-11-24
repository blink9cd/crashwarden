# Changelog

Notable changes to crashwarden, newest first.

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

// The SwiftUI side's handle on the tested controller.
//
// Excluded from coverage as a real-host seam: it wires the live seams together, logs, and
// holds the system's activity. What the menu and the bar show is MenubarCore's, tested there.
import Foundation
import MenubarCore
import MenubarKitCore
import MenubarKitViews
import os

/// The controller, observed: each change bumps `revision`, which redraws every view.
@MainActor
public final class AppState: ObservableObject {
  /// Bumped on every change the controller reports, and as each check starts and ends.
  @Published public private(set) var revision = 0
  /// The tested controller everything is drawn from.
  public let controller: MenubarController
  /// The runner the check's launchctl calls go through.
  let runner: any CommandRunner
  /// The runner the switches' commands go through: `runner`, inside an activity of their
  /// own.
  private let switchRunner: any CommandRunner
  /// The Check action: each agent in turn, one chain at a time.
  let check: CheckNow
  /// The line a failed check leaves, until the menu has shown it.
  private(set) var checkNotice = ShownUntilSeen()
  /// The watch on the waiting file's folder, when configured.
  private var watch: FileWatch?
  /// Native notification center bridge, started when settings are usable.
  private let notifier = Notifier()
  /// Interactive PageAppLive triage window controller.
  let triage = TriageWindowController()
  /// The settings the switches' commands are built from; nil when unusable.
  private let settings: MenubarSettings?
  /// Quit the app, once its own switch has turned it off.
  private let quit: @MainActor () -> Void
  /// The Settings section's switches: their commands run through `switchRunner`, and each
  /// ends by asking its tool afresh, since the switches are read from those answers.
  private(set) lazy var switches = SettingsSwitches(
    state: SettingsSwitchState(
      settings: settings, runner: switchRunner,
      refresh: { [weak self] tool, answered in
        guard let self else { return }
        controller.refresh(tool, then: answered)
      },
      refreshLogin: { [weak self] answered in
        guard let self else { return }
        controller.refreshOverrides(then: answered)
      },
      quit: { [weak self] in self?.quit() }))

  /// The HEALTH section's device snoozes: their commands run through `switchRunner`, and
  /// each ends by asking devicepull afresh, since the snoozes are read from its answer.
  private(set) lazy var snoozes = SnoozeSwitches(
    state: SnoozeState(
      settings: settings, runner: switchRunner,
      refresh: { [weak self] tool, answered in
        guard let self else { return }
        controller.refresh(tool, then: answered)
      }))

  /// The log each light and bar-state change is written to, read back with
  /// `/usr/bin/log show --predicate 'subsystem == "local.crashwarden.menubar"'`.
  private static let healthLog = Logger(subsystem: Layout.bundleID, category: "health")

  /// State over `controller`, running the check and the switches through `runner` with
  /// `settings`, each inside an activity of its own, the check's waits on `clock`, quitting
  /// through `quit`, redrawing on each change and logging each light and bar-state change.
  public init(
    controller: MenubarController, runner: any CommandRunner, clock: any MenubarClock,
    settings: MenubarSettings?, quit: @escaping @MainActor () -> Void
  ) {
    self.controller = controller
    self.runner = runner
    // Its own activity, not the probes': each releases only what it holds, so a probe
    // round ending mid-check cannot drop the check's.
    let activity = ProbeActivity(reason: ProbeActivity.checkReason)
    check = CheckNow(
      uid: getuid(), runner: runner, clock: clock, begin: { activity.begin() },
      end: { activity.end() })
    // A switch command can run for minutes, often finishing after the menu closed, when
    // App Nap would let it run late; its activity is its own for the same reason.
    let switching = ProbeActivity(reason: ProbeActivity.switchReason)
    switchRunner = ActivityRunner(
      wrapping: runner, begin: { switching.begin() }, end: { switching.end() })
    self.settings = settings
    self.quit = quit
    controller.onChange = { [weak self] in self?.revision += 1 }
    controller.onLightChange = { row in
      let light = String(describing: row.light)
      // The tool and its light are the app's own words. The detail is another process's,
      // and can hold a device identifier, a home path, or a crash report's name, so it is
      // private: redacted in the log unless private data logging is turned on.
      Self.healthLog.notice(
        "\(row.tool.rawValue, privacy: .public): \(light, privacy: .public), \(row.detail, privacy: .private)"
      )
    }
    controller.onBarChange = { bar in
      let count = bar.count ?? "-"
      let dot = bar.dot.map { String(describing: $0) } ?? "-"
      Self.healthLog.notice(
        "bar: count \(count, privacy: .public), dot \(dot, privacy: .public)")
    }
  }

  /// The live state: the settings under the user's home, real files and processes, the
  /// waiting file's folder watched, and the run loop, already started.
  public static func live() -> AppState {
    let home = FileManager.default.homeDirectoryForCurrentUser
    let paths = MenubarPaths(home: home)
    let files = LocalFileReader()
    // The settings name the interpreter and scripts the app runs, so only the user's own
    // file, never a link, is trusted.
    let settings = loadLiveSettings(home: home, settingsPath: paths.settingsFile.path)
    let processes = ProcessCommandRunner()
    let activity = ProbeActivity(reason: ProbeActivity.probeReason)
    let probes = ActivityRunner(
      wrapping: processes, begin: { activity.begin() }, end: { activity.end() })
    let clock = RunLoopClock()
    // The user's own calendar, following a change of time zone while the app runs.
    let controller = MenubarController(
      settings: settings, runner: probes, clock: clock, files: files, uid: getuid(),
      wallClock: { Date() }, calendar: .autoupdatingCurrent,
      store: UserDefaultsAcknowledgmentStore(defaults: .standard))
    var loadedSettings: MenubarSettings?
    if case .loaded(let loaded) = settings { loadedSettings = loaded }
    let state = AppState(
      controller: controller, runner: processes, clock: clock, settings: loadedSettings,
      quit: { MenubarKitViews.MenuActions.quit() })
    if let loaded = loadedSettings {
      let watch = FileWatch(file: loaded.waitingFile) { [weak controller] in
        controller?.waitingFileChanged()
      }
      watch.start()
      state.watch = watch
      state.notifier.onOpen = { [weak state] in
        state?.openTriage(fallbackPage: loaded.pageFile)
      }
      let permissionFile = MenubarCore.NotificationsPermissionFile.path(beside: loaded.waitingFile)
      let noticeFile = MenubarCore.AlertNotice.path(beside: loaded.waitingFile)
      state.notifier.configure(permissionFile: permissionFile, noticeFile: noticeFile)
      Task {
        await state.notifier.start()
      }
    }
    controller.start()
    return state
  }

  /// Open the interactive triage window, falling back to `fallbackPage` when unbundled.
  func openTriage(fallbackPage: String?) {
    triage.open(fallbackPage: fallbackPage)
  }

  /// Open the triage window at its Devices panel, already looking for a device to add,
  /// falling back to `fallbackPage` when unbundled.
  func openAddDevice(fallbackPage: String?) {
    triage.open(fallbackPage: fallbackPage, menuItem: TriageWindowController.addDeviceItem)
  }

  /// Handle a `crashwarden://alert` hand-off by posting the latest alert notice.
  func handleAlertURL() {
    Task {
      await notifier.postLatestNotice()
    }
  }

  /// Re-sync notification authorization status to `app-notifications.json`.
  func syncNotificationPermission() {
    Task {
      await notifier.syncPermission()
    }
  }

  /// The menu opened: read the file, ask every agent, and redraw.
  func menuOpened() {
    checkNotice.menuOpened()
    switches.state.menuOpened()
    snoozes.state.menuOpened()
    controller.menuOpened()
    syncNotificationPermission()
    revision += 1
  }

  /// The menu closed: a failure line it drew has been seen.
  func menuClosed() {
    // The Check row, and the line under it, are drawn whenever the menu is.
    checkNotice.menuClosed(drawn: true)
    switches.state.menuClosed()
    snoozes.state.menuClosed()
  }

  /// Start a check of the agents that answer switched on, and redraw so its row shows
  /// disabled; a click while one runs does nothing.
  func checkNow() {
    let started = check.start(controller.checkSteps) { [weak self] line in
      self?.recordCheck(line)
    }
    if started { revision += 1 }
  }

  /// A check ended with `failure`, its line or nil: keep it, and redraw.
  private func recordCheck(_ failure: String?) {
    checkNotice.record(failure)
    revision += 1
  }
}

extension AppState {
  /// Load local `settings.json` or fall back to bundled `homebrew-runtime.json`.
  private static func loadLiveSettings(home: URL, settingsPath: String) -> SettingsLoad {
    let bundledURL = Bundle.main.url(
      forResource: HomebrewRuntimeSpec.resourceName, withExtension: nil)
    let env = ProcessInfo.processInfo.environment
    let probes = HomebrewProbes(
      isDirectory: { path in
        var isDir: ObjCBool = false
        return FileManager.default.fileExists(atPath: path, isDirectory: &isDir) && isDir.boolValue
      },
      fileExists: { path in
        var isDir: ObjCBool = false
        return FileManager.default.fileExists(atPath: path, isDirectory: &isDir) && !isDir.boolValue
      },
      isExecutable: { path in
        var isDir: ObjCBool = false
        return FileManager.default.fileExists(atPath: path, isDirectory: &isDir)
          && !isDir.boolValue
          && FileManager.default.isExecutableFile(atPath: path)
      }
    )
    let lookup = MenubarSettings.HomebrewLookup(
      home: home.path,
      stateHome: env["XDG_STATE_HOME"],
      inheritedPath: env["PATH"],
      probes: probes
    )
    let result = SettingsLoad.readWithFallback(
      path: settingsPath,
      files: LocalFileReader(ownedOnly: true),
      readBundledRuntime: {
        guard let bundledURL else { return .missing }
        return LocalFileReader().read(bundledURL.path, limit: HomebrewRuntimeSpec.maxBytes)
      },
      lookup: lookup
    )
    if let path = result.path {
      setenv("PATH", path, 1)
    }
    return result.load
  }
}

/// The system activity held while a probe round, a check, or a switch command runs: with no window on
/// screen, macOS naps a menu-bar app and lets its work run late. Idle sleep stays allowed.
@MainActor
private final class ProbeActivity {
  /// Why the probes' activity is held, as the system's activity list shows it.
  static let probeReason = "Asking the crash agents for their status"
  /// Why the check's is held.
  static let checkReason = "Checking for new crashes"
  /// Why the switches' is held.
  static let switchReason = "Switching a crash agent off or on"
  /// Why this activity is held.
  private let reason: String
  /// The held activity, while a round runs.
  private var token: NSObjectProtocol?

  /// An activity held for `reason`.
  init(reason: String) {
    self.reason = reason
  }

  /// A round started: hold the activity.
  func begin() {
    guard token == nil else { return }
    token = ProcessInfo.processInfo.beginActivity(
      options: [.userInitiatedAllowingIdleSystemSleep, .latencyCritical], reason: reason)
  }

  /// The round ended: release it.
  func end() {
    guard let held = token else { return }
    ProcessInfo.processInfo.endActivity(held)
    token = nil
  }
}

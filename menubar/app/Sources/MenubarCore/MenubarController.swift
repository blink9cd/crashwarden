import Foundation
import MenubarKitCore

/// The app's one stateful piece: the health monitor and the last read of `waiting.json`
/// over the settings, and the menu and bar worked out from them on request.
///
/// Without usable settings it runs and reads nothing, the menu is one explaining row, and
/// the bar shows the gray dot.
@MainActor
public final class MenubarController {
  /// The pieces a configured app runs.
  private struct Running {
    let settings: MenubarSettings
    let health: HealthMonitor
  }

  /// What the controller has: running pieces, or the reason there are none.
  private enum State {
    case running(Running)
    case unconfigured(SettingsProblem)
  }

  /// Called after any change the menu or bar would show.
  public var onChange: (@MainActor () -> Void)?
  /// Called with the new row whenever a health row's light changes, for the live log.
  public var onLightChange: (@MainActor (HealthRow) -> Void)?
  /// Called with the new state whenever the bar state changes, for the live log.
  public var onBarChange: (@MainActor (BarState) -> Void)?

  private let state: State
  private let runner: any CommandRunner
  private let files: any FileReader
  /// The user whose launchd domain Start at login reads.
  private let uid: UInt32
  /// The wall-clock time, which a file's build time is judged against.
  private let wallClock: @MainActor () -> Date
  /// The calendar whose time zone the status times are read in, on Gregorian days.
  private let calendar: Calendar
  /// The last read of the waiting file.
  public private(set) var waiting: WaitingRead
  /// launchd's per-user overrides, last read: label to disabled.
  private var disabled: [String: Bool] = [:]
  /// What was acknowledged, and where it is kept between launches.
  private var acknowledgments: Acknowledgments
  private let store: any AcknowledgmentStore
  /// The bar state as last reported, so only a change is.
  private var lastBar: BarState

  /// A controller over `settings`, running status commands and launchd override reads through
  /// `runner` on `clock` for `uid`, reading `waiting.json` through `files`, judging its age
  /// at `wallClock`'s time, and wording the status times on `calendar`. What `store` kept
  /// acknowledged stays quiet. A configured
  /// controller reads the file at once, so the first bar state is a real one.
  public init(
    settings: SettingsLoad, runner: any CommandRunner, clock: any MenubarClock,
    files: any FileReader, uid: UInt32, wallClock: @escaping @MainActor () -> Date,
    calendar: Calendar, store: any AcknowledgmentStore
  ) {
    self.store = store
    acknowledgments = store.load()
    self.runner = runner
    self.files = files
    self.uid = uid
    self.wallClock = wallClock
    self.calendar = calendar
    switch settings {
    case .failed(let problem):
      state = .unconfigured(problem)
      waiting = .unjudged(MenuText.cannotJudge)
    case .loaded(let loaded):
      let health = HealthMonitor(
        settings: loaded, runner: runner, clock: clock, wallClock: wallClock,
        calendar: calendar)
      state = .running(Running(settings: loaded, health: health))
      waiting = WaitingFile.read(
        files.read(loaded.waitingFile, limit: WaitingFile.maxBytes), now: wallClock())
    }
    lastBar = BarState(count: nil, dot: nil)
    reconcileFindings()
    lastBar = barState
    running?.health.onChange = { [weak self] in self?.healthChanged() }
    running?.health.onLightChange = { [weak self] in self?.onLightChange?($0) }
  }

  /// The running pieces, when configured.
  private var running: Running? {
    guard case .running(let running) = state else { return nil }
    return running
  }

  /// The agents a check starts, in order; none when unconfigured.
  public var checkSteps: [CheckStep] { running?.health.board.checkSteps ?? [] }

  /// What the menu-bar item shows now: nothing acknowledged is counted or lights the dot.
  public var barState: BarState {
    let board = running?.health.board
    let health = ProblemSplit(board?.problems ?? [], acknowledgments: acknowledgments)
    let findings = Findings(waiting, acknowledgments: acknowledgments)
    return BarState.make(
      waiting: waiting, acknowledged: findings.split.acknowledged.count,
      lights: health.activeProblems.map(\.light), alertsOff: board?.alertsOff ?? false)
  }

  /// Everything wrong with `tool` now.
  func problems(of tool: Tool) -> [Problem] {
    running?.health.board.row(for: tool).problems ?? []
  }

  /// Make `change` to what is acknowledged, keep it, and redraw.
  func change(_ change: (inout Acknowledgments) -> Void) {
    store.update(&acknowledgments, change)
    changed()
  }

  /// Whether Start at login shows on: the app's own agent's override in launchd.
  public var loginOn: Bool {
    LaunchdOverrides.isOn(Layout.launchdLabel, in: disabled)
  }

  /// Start the health checks and read launchd's overrides.
  public func start() {
    running?.health.start()
    refreshOverrides()
  }

  /// Stop the health checks.
  public func stop() {
    running?.health.stop()
  }

  /// The menu opened: read the file, ask every agent afresh, and read launchd's overrides.
  public func menuOpened() {
    reloadWaiting()
    running?.health.refresh()
    refreshOverrides()
  }

  /// Read launchd's overrides afresh, then call `answered`. A failed read keeps the last
  /// known positions.
  public func refreshOverrides(then answered: @escaping @MainActor () -> Void = {}) {
    runner.run(LaunchdOverrides.command(uid: uid)) { [weak self] outcome in
      if case .exited(code: 0, output: let output, errorTail: _) = outcome {
        self?.disabled = LaunchdOverrides.parse(output)
        self?.changed()
      }
      answered()
    }
  }

  /// Ask `tool` afresh, and call `answered` once the menu shows an answer begun after this
  /// call; at once when there is nothing to ask.
  public func refresh(_ tool: Tool, then answered: @escaping @MainActor () -> Void) {
    guard let running else {
      answered()
      return
    }
    running.health.refresh(tool, then: answered)
  }

  /// The folder holding the waiting file changed: read it afresh.
  public func waitingFileChanged() {
    reloadWaiting()
  }

  /// What the menu shows now, titled with `version`, with `checkRunning` while a check
  /// is in flight. The page is looked for afresh each time, so it opens once written.
  public func menu(version: String, checkRunning: Bool = false) -> MenuModel {
    switch state {
    case .unconfigured(let problem):
      return MenuModel.unconfigured(problem, version: version, loginOn: loginOn)
    case .running(let running):
      return MenuModel.build(
        version: version, waiting: waiting, board: running.health.board,
        settings: running.settings, loginOn: loginOn, acknowledgments: acknowledgments,
        at: WallTime(now: wallClock(), calendar: calendar)
      ).pageWritten(files.exists(running.settings.pageFile)).checking(checkRunning)
    }
  }

  /// Read the waiting file again, when configured, then say so.
  private func reloadWaiting() {
    guard let running else { return }
    waiting = WaitingFile.read(
      files.read(running.settings.waitingFile, limit: WaitingFile.maxBytes), now: wallClock())
    reconcileFindings()
    changed()
  }

  /// Drop what the waiting file shows no longer waits.
  private func reconcileFindings() {
    store.update(&acknowledgments) { Findings.reconcile(&$0, with: waiting) }
  }

  /// A tool answered, or was slow to: drop what its answer shows is mended, and redraw.
  private func healthChanged() {
    if let board = running?.health.board {
      let recovered = board.recovered(among: Set(acknowledgments.stored.keys))
      store.update(&acknowledgments) {
        $0.reconcile(shown: [], healthy: recovered, readable: true, absent: .unknown)
      }
    }
    changed()
  }

  /// Something the menu or bar shows changed: report a new bar state, then redraw.
  private func changed() {
    let bar = barState
    if bar != lastBar {
      lastBar = bar
      onBarChange?(bar)
    }
    onChange?()
  }
}

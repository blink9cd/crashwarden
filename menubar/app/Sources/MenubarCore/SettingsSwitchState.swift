import Foundation
import MenubarKitCore

/// The Settings section's state: whether it is open, which switches are waiting on their
/// command or on the fresh answer that follows it, and the line a failed one left.
///
/// It keeps no switch of its own. Whether a thing is on is read fresh from the tools'
/// status answers (`SettingsSection`), so every toggle ends by asking its tool afresh, and a
/// failed one leaves the switch exactly where the tool says it is. Each change it reports
/// through `onChange`, which the live layer turns into a redraw.
@MainActor
public final class SettingsSwitchState {
  /// Ask `tool` afresh, then call back once its fresh answer is shown.
  public typealias Refresh =
    @MainActor (_ tool: Tool, _ answered: @escaping @MainActor () -> Void) -> Void
  /// Read launchd's per-user overrides afresh, then call back once the menu reflects them.
  public typealias RefreshLogin = @MainActor (_ answered: @escaping @MainActor () -> Void) -> Void

  /// Called after any change a row or the section would show.
  public var onChange: (@MainActor () -> Void)?

  /// Whether switches can act: the settings name the scripts to run. While false every
  /// switch draws disabled.
  public var canSwitch: Bool { settings != nil }

  /// The settings naming the interpreter and each tool's script; nil when unusable.
  private let settings: MenubarSettings?
  /// The runner each switch command goes through.
  private let runner: any CommandRunner
  /// Ask a tool for its status again.
  private let refresh: Refresh
  /// Read launchd's overrides again for Start at login.
  private let refreshLogin: RefreshLogin
  /// Quit the app, after its own switch turned it off.
  private let quit: @MainActor () -> Void
  /// Whether the section is expanded under its row.
  public private(set) var sectionOpen = false {
    didSet { onChange?() }
  }
  /// The switches whose command, or the fresh answer after it, is still to come.
  private var pending: Set<SwitchID> = [] {
    didSet { onChange?() }
  }
  /// Each failed switch's line, kept until the menu has shown it.
  private var failures: [SwitchID: ShownUntilSeen] = [:] {
    didSet { onChange?() }
  }

  /// Switches running commands for `settings` through `runner`, asking the switched tool
  /// afresh through `refresh` (or launchd overrides through `refreshLogin` for Start at
  /// login) after each, and calling `quit` once Start at login turned the app off.
  public init(
    settings: MenubarSettings?, runner: any CommandRunner, refresh: @escaping Refresh,
    refreshLogin: @escaping RefreshLogin, quit: @escaping @MainActor () -> Void
  ) {
    self.settings = settings
    self.runner = runner
    self.refresh = refresh
    self.refreshLogin = refreshLogin
    self.quit = quit
  }

  /// Whether `id` is waiting on its command or the answer after it, so its row is disabled.
  public func isPending(_ id: SwitchID) -> Bool {
    pending.contains(id)
  }

  /// The line `id`'s last failed command left, drawn under its row.
  public func failure(_ id: SwitchID) -> String? {
    failures[id]?.line
  }

  /// Expand the section, or collapse it.
  public func toggleSection() {
    sectionOpen.toggle()
  }

  /// Flip `row`: run its tool's command to turn it the other way, unless it is already
  /// pending or the settings name no script for it.
  public func toggle(_ row: SwitchRow) {
    guard !pending.contains(row.id), let settings,
      let command = SettingsCommands.toggle(row.id, to: !row.isOn, settings: settings)
    else { return }
    pending.insert(row.id)
    failures[row.id] = nil
    runner.run(command) { [weak self] outcome in
      self?.finish(row, turningOn: !row.isOn, outcome: outcome)
    }
  }

  /// `row`'s command ended as `outcome`. The app's own switch turned off quits the app. A
  /// failure leaves its line and frees the row at once, its switch still read afresh.
  /// A success keeps the row pending until its tool's fresh answer is shown, so it never
  /// sits clickable beside the switch it is about to lose.
  private func finish(_ row: SwitchRow, turningOn: Bool, outcome: CommandOutcome) {
    let failure = SettingsCommands.failure(for: outcome)
    if failure == nil, row.id == .agent(.menubar), LoginToggle.quitsAfter(turningOn: turningOn) {
      quit()
      return
    }
    if let failure {
      var notice = ShownUntilSeen()
      notice.record(failure)
      failures[row.id] = notice
    }
    let finishRefresh: (@escaping @MainActor () -> Void) -> Void
    if let tool = Self.tool(answering: row.id) {
      finishRefresh = { [refresh] done in refresh(tool, done) }
    } else {
      finishRefresh = refreshLogin
    }
    guard failure == nil else {
      // Freed now, so nothing may free a later toggle of the same row when this answers.
      pending.remove(row.id)
      finishRefresh {}
      return
    }
    finishRefresh { [weak self] in self?.pending.remove(row.id) }
  }

  /// The tool whose status answer says whether `id` is on: the agent's own, devicepull's
  /// for a device, and none for the menu-bar app, which has no health row.
  public static func tool(answering id: SwitchID) -> Tool? {
    switch id {
    case .agent(let agent): Tool(rawValue: agent.rawValue)
    case .device: .devicepull
    }
  }

  /// The menu opened: failure lines it has already shown are cleared.
  public func menuOpened() {
    failures = failures.compactMapValues { notice in
      var opened = notice
      opened.menuOpened()
      return opened.line == nil ? nil : opened
    }
  }

  /// The menu closed: failure lines have now been seen, but only when the section was open
  /// and drawing them. A switch command can outlast the menu, so a line often arrives with
  /// the section shut, and is kept until an opening shows it.
  public func menuClosed() {
    let drawn = sectionOpen
    failures = failures.mapValues { notice in
      var closed = notice
      closed.menuClosed(drawn: drawn)
      return closed
    }
  }
}

import Foundation

/// One waiting signature's row in the menu.
public struct WaitingLine: Equatable, Sendable {
  /// The signature, so a click can name it.
  public let signature: String
  /// The crashing process's name, drawn verbatim.
  public let process: String
  /// The report count's text, such as "4 crashes".
  public let reports: String
  /// Whether the row shows the grown mark.
  public let grew: Bool
}

/// What the waiting section shows.
public enum WaitingSection: Equatable, Sendable {
  /// The newest rows, then the line counting the rest when any are not shown.
  case rows([WaitingLine], more: String?)
  /// One line in place of rows: nothing waits, the file cannot be judged, or the app is not
  /// set up.
  case message(String)
}

/// One agent's health row in the menu.
public struct HealthLine: Equatable, Sendable {
  /// The agent's row name.
  public let name: String
  /// The row's dot.
  public let light: Light
  /// The line beside the name.
  public let detail: String
  /// Why the agent's answer could not be used, when it could not.
  public let problem: String?
}

/// The menu's actions, in order.
public enum MenuAction: CaseIterable, Sendable {
  /// Open the sweep page in the default browser.
  case openSweepPage
  /// Check for new crashes: pull the devices when devicepull answers switched on, then
  /// start the alert agent once.
  case check
  /// Open the Settings section, which switches agents and devices.
  case settings
  /// Quit the app.
  case quit

  /// The action's title.
  public var title: String {
    switch self {
    case .openSweepPage: MenuText.openCrashReportPage
    case .check: MenuText.checkForCrashes
    case .settings: MenuText.settings
    case .quit: MenuText.quit
    }
  }

  /// The SF Symbol drawn before the title. Decorative: VoiceOver reads the title alone.
  public var symbol: String {
    switch self {
    case .openSweepPage: "arrow.up.right.square"
    case .check: "arrow.clockwise"
    case .settings: "gearshape"
    case .quit: "power"
    }
  }

  /// Whether a divider sits above the row, setting Settings and Quit apart from the two
  /// actions above them.
  public var dividerAbove: Bool {
    self == .settings || self == .quit
  }
}

/// Everything the menu shows, worked out from the app's state on request.
public struct MenuModel: Equatable, Sendable {
  /// The most waiting rows the menu lists, so its height stays steady.
  public static let waitingRowLimit = 5

  /// The title row's name.
  public let title: String
  /// The title row's version, as given.
  public let version: String
  /// The waiting section's header.
  public let waitingHeader: String
  /// The waiting section.
  public let waiting: WaitingSection
  /// The status section's header.
  public let statusHeader: String
  /// The status section's rows, each left out when unknown; none hides the section.
  public let status: [StatusLine]
  /// The health section's header.
  public let healthHeader: String
  /// One row per agent the settings name, in the menu's order.
  public let health: [HealthLine]
  /// The actions, in order.
  public let actions: [MenuAction]
  /// The actions shown but not clickable: Check for new crashes while crashsieve's alerts
  /// are switched off, since it ends by starting that agent once, and while a check is
  /// running (`checking`).
  public private(set) var disabledActions: Set<MenuAction>
  /// The Settings section's switches.
  public let settings: SettingsSection

  /// The menu of a configured app at `version`, from `waiting`, `board`, and `settings`,
  /// its status times worded at `time`.
  public static func build(
    version: String, waiting: WaitingRead, board: HealthBoard, settings: MenubarSettings,
    at time: WallTime
  ) -> MenuModel {
    MenuModel(
      title: Layout.displayName, version: version, waitingHeader: header(waiting),
      waiting: section(waiting, alertsOff: board.alertsOff), statusHeader: MenuText.statusHeader,
      status: StatusSection.lines(waiting: waiting, board: board, at: time),
      healthHeader: MenuText.healthHeader, health: board.rows.map(line(for:)),
      actions: MenuAction.allCases, disabledActions: board.alertsOff ? [.check] : [],
      settings: SettingsSection.build(board: board, settings: settings))
  }

  /// This menu, with the Check action disabled too while `checkRunning`, so a second click cannot
  /// start a second check.
  public func checking(_ checkRunning: Bool) -> MenuModel {
    var menu = self
    if checkRunning { menu.disabledActions.insert(.check) }
    return menu
  }

  /// The menu of an app without usable settings: one explaining row, and Quit.
  public static func unconfigured(_ problem: SettingsProblem, version: String) -> MenuModel {
    let text: String
    switch problem {
    case .missing: text = MenuText.noSettings
    case .invalid(let reason): text = MenuText.badSettings(reason)
    }
    return MenuModel(
      title: Layout.displayName, version: version, waitingHeader: MenuText.waitingHeader,
      waiting: .message(text), statusHeader: MenuText.statusHeader, status: [],
      healthHeader: MenuText.healthHeader, health: [], actions: [.quit], disabledActions: [],
      settings: .empty)
  }

  /// The waiting header, with the group's count when the file reads.
  private static func header(_ waiting: WaitingRead) -> String {
    guard case .ready(let snapshot) = waiting else { return MenuText.waitingHeader }
    return MenuText.waitingHeader(count: snapshot.waitingTotal)
  }

  /// The waiting section for `waiting`: the reason when it cannot be judged,
  /// `MenuText.nothingWaiting` ("None") when none waits, else the first rows and a count
  /// of the rest. A file only stale while the alerts are switched off says that instead,
  /// `MenuText.alertsSwitchedOff`.
  private static func section(_ waiting: WaitingRead, alertsOff: Bool) -> WaitingSection {
    switch waiting {
    case .unjudged(let reason):
      return .message(reason)
    case .missing:
      return .message(MenuText.waitingMissing)
    case .stale:
      return .message(alertsOff ? MenuText.alertsSwitchedOff : MenuText.waitingStale)
    case .ready(let snapshot):
      guard snapshot.waitingTotal > 0 else {
        return .message(MenuText.nothingWaiting)
      }
      let shown = snapshot.rows.prefix(waitingRowLimit).map(line(for:))
      let rest = snapshot.waitingTotal - shown.count
      return .rows(shown, more: rest > 0 ? MenuText.andMore(rest) : nil)
    }
  }

  /// The menu row for `row`.
  private static func line(for row: WaitingRow) -> WaitingLine {
    WaitingLine(
      signature: row.signature, process: row.process, reports: MenuText.reports(row.reports),
      grew: row.grewFrom != nil)
  }

  /// The menu row for `row`. A switched-off row shows its name only: its hollow ring says
  /// off, and VoiceOver reads the ring as `MenuText.lightName(.off)`.
  private static func line(for row: HealthRow) -> HealthLine {
    HealthLine(
      name: MenuText.toolName(row.tool), light: row.light,
      detail: row.light == .off ? "" : row.detail, problem: row.problem)
  }
}

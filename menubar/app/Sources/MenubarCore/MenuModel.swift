import Foundation
import MenubarKitCore

/// One waiting signature's row in the menu.
public struct WaitingLine: Equatable, Sendable {
  /// Every waiting row's dot: a waiting signature is a finding, blue, in the FINDINGS
  /// section.
  public static let light: MenubarKitCore.Light = .finding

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
  /// The newest rows, and how many more only the crash report page shows: the menu counts
  /// them in the kit's `MoreOnPage` note while `cut` is above 0.
  case rows([WaitingLine], cut: Int)
  /// One line in place of rows: nothing waits, the file cannot be judged, or the app is not
  /// set up.
  case message(String)

  /// Whether the section has no rows: a message stands in their place. Rows, or only the
  /// note counting the rest, fill it.
  public var isEmpty: Bool {
    if case .message = self { return true }
    return false
  }

  /// What the section shows with no rows: its message, which the kit draws as a
  /// `MessageLine` under the heading. With rows it is never read, and names
  /// `MenuText.nothingWaiting`, the line the section shows when nothing waits.
  public var whenEmpty: WhenEmpty {
    guard case .message(let text) = self else { return .message(MenuText.nothingWaiting) }
    return .message(text)
  }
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
    case .openSweepPage: "doc.text.magnifyingglass"
    case .check: "arrow.clockwise"
    case .settings: "gearshape"
    case .quit: "power"
    }
  }

  /// The Command-key equivalent for the action.
  public var shortcut: Character {
    switch self {
    case .openSweepPage: "o"
    case .check: "r"
    case .settings: ","
    case .quit: "q"
    }
  }

  /// Whether a divider sits above the row, setting Settings apart from the actions above it
  /// and Quit apart from Settings (whether collapsed or expanded).
  public var dividerAbove: Bool {
    self == .settings || self == .quit
  }
}

/// Everything the menu shows, worked out from the app's state on request.
public struct MenuModel: Equatable, Sendable {
  /// The most waiting rows the menu lists, so its height stays steady.
  public static let waitingRowLimit = 5
  /// STATUS with no rows is left out: it is empty only when none of its rows has a value,
  /// and FINDINGS and HEALTH already show why, or in the unconfigured menu.
  public static let statusWhenEmpty = WhenEmpty.hide
  /// HEALTH with no rows is left out: it is empty only in the unconfigured menu, whose
  /// one line under FINDINGS says why.
  public static let healthWhenEmpty = WhenEmpty.hide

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
  /// The crash report (sweep) page the page action and each waiting row open; nil while
  /// none is configured or its file is not yet written, when the page action shows
  /// disabled with "no page yet".
  public private(set) var page: String?
  /// Whether a check is running, so its row shows `MenuText.checkingTrailing`.
  public private(set) var checkRunning = false

  /// The actions in their groups, each drawn under a divider of its own: a new group
  /// starts at each action with `dividerAbove`.
  public var actionGroups: [[MenuAction]] {
    var groups: [[MenuAction]] = []
    for action in actions {
      if action.dividerAbove || groups.isEmpty {
        groups.append([action])
      } else {
        groups[groups.count - 1].append(action)
      }
    }
    return groups
  }

  /// The italic word shown at the right of `action`'s row: "Checking…" on the Check row
  /// while a check runs, else none. The page action's "no page yet" is the kit's
  /// `PageAction`, from `page`.
  public func trailingText(for action: MenuAction) -> String? {
    action == .check && checkRunning ? MenuText.checkingTrailing : nil
  }

  /// The menu of a configured app at `version`, from `waiting`, `board`, `settings`, and
  /// `loginOn` (launchd's override for Start at login), its status times worded at `time`.
  /// Its page is the settings' page file, which `pageWritten` clears while that file is not
  /// there to open.
  public static func build(
    version: String, waiting: WaitingRead, board: HealthBoard, settings: MenubarSettings,
    loginOn: Bool = true, at time: WallTime
  ) -> MenuModel {
    MenuModel(
      title: Layout.displayName, version: version, waitingHeader: header(waiting),
      waiting: section(waiting, alertsOff: board.alertsOff), statusHeader: MenuText.statusHeader,
      status: StatusSection.lines(waiting: waiting, board: board, at: time),
      healthHeader: MenuText.healthHeader, health: board.rows.map(line(for:)),
      actions: MenuAction.allCases, disabledActions: board.alertsOff ? [.check] : [],
      settings: SettingsSection.build(board: board, settings: settings, loginOn: loginOn),
      page: settings.pageFile)
  }

  /// This menu with its page only when `written`: a configured page whose file is not yet
  /// written has nothing to open, so the action shows "no page yet".
  public func pageWritten(_ written: Bool) -> MenuModel {
    var menu = self
    if !written {
      menu.page = nil
    }
    return menu
  }

  /// This menu while `checkRunning`: the Check action disabled too, so a second click cannot
  /// start a second check, and showing "Checking…".
  public func checking(_ checkRunning: Bool) -> MenuModel {
    var menu = self
    if checkRunning {
      menu.disabledActions.insert(.check)
      menu.checkRunning = true
    }
    return menu
  }

  /// The menu of an app without usable settings: one explaining row, the page action
  /// disabled with no page to open (never hidden), Settings (with switches disabled),
  /// and Quit.
  public static func unconfigured(
    _ problem: SettingsProblem, version: String, loginOn: Bool = true
  ) -> MenuModel {
    let text: String
    switch problem {
    case .missing: text = MenuText.noSettings
    case .invalid(let reason): text = MenuText.badSettings(reason)
    }
    return MenuModel(
      title: Layout.displayName, version: version, waitingHeader: MenuText.waitingHeader,
      waiting: .message(text), statusHeader: MenuText.statusHeader, status: [],
      healthHeader: MenuText.healthHeader, health: [], actions: [.openSweepPage, .settings, .quit],
      disabledActions: [], settings: .unconfigured(loginOn: loginOn), page: nil)
  }

  /// The waiting header, with the group's count when the file reads.
  private static func header(_ waiting: WaitingRead) -> String {
    guard case .ready(let snapshot) = waiting else { return MenuText.waitingHeader }
    return MenuText.waitingHeader(count: snapshot.waitingTotal)
  }

  /// The waiting section for `waiting`: the reason when it cannot be judged,
  /// `MenuText.nothingWaiting` ("None") when none waits, else the first rows and how many
  /// of the rest only the page shows. A file only stale while the alerts are switched off says that instead,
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
      // The file guarantees the total is at least the rows it lists, so the cut is never
      // below 0.
      return .rows(shown, cut: snapshot.waitingTotal - shown.count)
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

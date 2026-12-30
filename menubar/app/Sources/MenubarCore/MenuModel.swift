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
  /// The listed rows, newest first, and how many more only the crash report page shows: the menu counts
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
  /// What hovering over the row says: why the agent's answer could not be used, or that it is
  /// slow or overdue. Nil for a row whose detail says it all.
  public let help: String?
  /// The row's Acknowledge or Undo button.
  public var control: HealthControl = .none
  /// Whether its problem was acknowledged, so it is drawn quiet, in place.
  public var isQuiet: Bool { control == .undo }
  /// Whether the row offers Reset snoozes: devicepull says its snooze file cannot be used.
  public var resetsSnoozes = false

  /// The tool the row is for, which its button names.
  public var tool: Tool? { Tool(rawValue: name) }
}

/// The menu's actions, in order.
public enum MenuAction: CaseIterable, Sendable {
  /// Open the interactive crash triage window (falling back to the static report if needed).
  case openTriage
  /// Open the full static HTML sweep report.
  case openSweepPage
  /// Check for new crashes: pull the devices when devicepull answers switched on, then
  /// start the alert agent once.
  case check
  /// Open the Settings section, which switches agents and devices.
  case settings
  /// Open the triage window at its Devices panel, already looking for a device.
  case addDevice
  /// Quit the app.
  case quit

  /// The action's title.
  public var title: String {
    switch self {
    case .openTriage: MenuText.openCrashTriage
    case .openSweepPage: MenuText.openFullHTMLReport
    case .check: MenuText.checkForCrashes
    case .settings: MenuText.settings
    case .addDevice: MenuText.addDevice
    case .quit: MenuText.quit
    }
  }

  /// The SF Symbol drawn before the title. Decorative: VoiceOver reads the title alone.
  public var symbol: String {
    switch self {
    case .openTriage: "doc.text.magnifyingglass"
    case .openSweepPage: "doc.text"
    case .check: "arrow.clockwise"
    case .settings: "gearshape"
    case .addDevice: "plus"
    case .quit: "power"
    }
  }

  /// The Command-key equivalent for the action, or nil when none is assigned.
  public var shortcut: Character? {
    switch self {
    case .openTriage: "o"
    case .openSweepPage: nil
    case .check: "r"
    case .settings: ","
    case .addDevice: nil
    case .quit: "q"
    }
  }

  /// Whether a divider sits above the row, setting Settings (collapsed or expanded) and
  /// Add device apart from the actions above them, and Quit apart from both.
  public var dividerAbove: Bool {
    self == .settings || self == .quit
  }
}

/// Everything the menu shows, worked out from the app's state on request.
public struct MenuModel: Equatable, Sendable {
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
  /// The acknowledged findings, folded under the section.
  public private(set) var acknowledged = AcknowledgedFindings(count: 0, lines: [])
  /// Whether Acknowledge all is offered (`Findings.offersAcknowledgeAll`).
  public private(set) var offersAcknowledgeAll = false
  /// How many findings Acknowledge all takes: every one the file names, listed or not.
  public private(set) var acknowledgeable = 0
  /// The status section's header.
  public let statusHeader: String
  /// The status section's rows, each left out when unknown; none hides the section.
  public let status: [StatusLine]
  /// The health section's header.
  public let healthHeader: String
  /// One row per agent the settings name, in the menu's order, but one answering that
  /// nothing is set up for it.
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
  /// The devices the HEALTH section offers to snooze or unsnooze, under devicepull's row;
  /// none in the unconfigured menu.
  public private(set) var snoozes: [SnoozeRow] = []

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

  /// The menu of a configured app at `version`, from `waiting`, `board`, `settings`,
  /// `loginOn` (launchd's override for Start at login), and what `acknowledgments` keep
  /// quiet, its status times worded at `time`.
  /// Its page is the settings' page file, which `pageWritten` clears while that file is not
  /// there to open. Add device is offered whenever the settings name devicepull, so the
  /// first device can be added too.
  public static func build(
    version: String, waiting: WaitingRead, board: HealthBoard, settings: MenubarSettings,
    loginOn: Bool = true, acknowledgments: Acknowledgments = Acknowledgments(),
    at time: WallTime
  ) -> MenuModel {
    let findings = Findings(waiting, acknowledgments: acknowledgments)
    var menu = MenuModel(
      title: Layout.displayName, version: version, waitingHeader: header(waiting, findings),
      waiting: section(waiting, findings, alertsOff: board.alertsOff),
      statusHeader: MenuText.statusHeader,
      status: StatusSection.lines(waiting: waiting, board: board, at: time),
      healthHeader: MenuText.healthHeader,
      health: board.rows.filter(\.isSetUp).map { line(for: $0, acknowledgments) },
      actions: MenuAction.allCases.filter {
        $0 != .addDevice || settings.tools[.devicepull] != nil
      },
      disabledActions: board.alertsOff ? [.check] : [],
      settings: SettingsSection.build(board: board, settings: settings, loginOn: loginOn),
      page: settings.pageFile)
    menu.acknowledged = AcknowledgedFindings(
      count: findings.split.acknowledged.count,
      lines: findings.acknowledgedRows.map(line(for:)))
    menu.offersAcknowledgeAll = findings.offersAcknowledgeAll
    menu.acknowledgeable = findings.split.count
    menu.snoozes = SnoozeSection.rows(board: board, settings: settings, at: time)
    return menu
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
      healthHeader: MenuText.healthHeader, health: [],
      actions: [.openTriage, .openSweepPage, .settings, .quit],
      disabledActions: [], settings: .unconfigured(loginOn: loginOn), page: nil)
  }

  /// The waiting header, with the count still to look at when the file reads.
  private static func header(_ waiting: WaitingRead, _ findings: Findings) -> String {
    guard case .ready = waiting else { return MenuText.waitingHeader }
    return MenuText.waitingHeader(count: findings.count)
  }

  /// The waiting section for `waiting`: the reason when it cannot be judged,
  /// `MenuText.nothingWaiting` ("None") when none waits that is not acknowledged, else the
  /// listed rows of `findings` and how many more only the page shows. A file only
  /// stale while the alerts are switched off says that instead, `MenuText.alertsSwitchedOff`.
  private static func section(_ waiting: WaitingRead, _ findings: Findings, alertsOff: Bool)
    -> WaitingSection
  {
    switch waiting {
    case .unjudged(let reason):
      return .message(reason)
    case .missing:
      return .message(MenuText.waitingMissing)
    case .stale:
      return .message(alertsOff ? MenuText.alertsSwitchedOff : MenuText.waitingStale)
    case .ready:
      guard findings.count > 0 else { return .message(MenuText.nothingWaiting) }
      let shown = findings.activeRows.map(line(for:))
      // Every listed row is named, so the count holds each of them and the cut is never
      // below 0.
      return .rows(shown, cut: findings.count - shown.count)
    }
  }

  /// The menu row for `row`.
  private static func line(for row: WaitingRow) -> WaitingLine {
    WaitingLine(
      signature: row.signature, process: row.process,
      reports: MenuText.waitingDetail(
        size: row.severity ?? row.size, error: row.error, reports: row.reports),
      grew: row.grewFrom != nil)
  }

  /// The menu row for `row`. A switched-off row shows its name only: its hollow ring says
  /// off, and VoiceOver reads it so. A slow one shows when it said so. A problem says what is
  /// wrong in full, with the button `acknowledgments` leave it.
  private static func line(for row: HealthRow, _ acknowledgments: Acknowledgments) -> HealthLine {
    HealthLine(
      name: MenuText.toolName(row.tool), light: row.light,
      detail: row.light == .off && row.asOf == nil ? "" : row.reason(acknowledgments),
      help: row.help(acknowledgments), control: row.control(acknowledgments),
      resetsSnoozes: row.report?.rows.contains(SnoozeSection.unusableRow) ?? false)
  }
}

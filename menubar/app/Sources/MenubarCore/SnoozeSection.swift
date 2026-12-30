import Foundation
import MenubarKitCore

/// How long a snooze from the menu lasts: devicepull's `--days`.
public enum SnoozeChoice: CaseIterable, Hashable, Sendable {
  /// One week.
  case week
  /// Two weeks.
  case twoWeeks
  /// One month, as 30 days.
  case month

  /// The days devicepull is asked for.
  public var days: Int {
    switch self {
    case .week: 7
    case .twoWeeks: 14
    case .month: 30
    }
  }
}

/// What one snooze item does to a device.
public enum SnoozeAction: Hashable, Sendable {
  /// Snooze the device for the choice's length.
  case snooze(SnoozeChoice)
  /// Lift the device's snooze early.
  case unsnooze
  /// Move a snooze file that cannot be used aside: the health row's own button, for no one
  /// device.
  case reset

  /// The id `reset` runs under, which no device has: a `snooze <id>` row with none is dropped.
  public static let resetID = ""

  /// The item's title.
  public var title: String { MenuText.snoozeTitle(self) }
}

/// Where a device stands, as devicepull's `snooze <id>` row says.
public enum SnoozeStanding: Equatable, Sendable {
  /// Needs attention for staleness, with no snooze.
  case stale
  /// Snoozed until this instant, or nil when the end is not a time this app reads.
  case snoozed(until: Date?)
  /// The snooze ended with the device still not copied.
  case lapsed
}

/// One device the HEALTH section offers to snooze or unsnooze.
public struct SnoozeRow: Equatable, Sendable {
  /// The device's configured id, which the commands name.
  public let id: String
  /// The device's title, as the Settings section's device switch shows it.
  public let title: String
  /// The row's trailing words: the standing, worded.
  public let detail: String
  /// The items the row expands to, in order.
  public let actions: [SnoozeAction]
}

/// devicepull's snooze rows, read from its latest usable answer.
public enum SnoozeSection {
  /// The devicepull row saying its snooze file cannot be used.
  static let unusableRow = StatusRow(label: "snoozes", value: "unusable")
  /// The label prefix of a devicepull row giving a device's snooze standing.
  static let snoozePrefix = "snooze "
  /// The value of a stale device's row.
  static let staleValue = "stale"
  /// The prefix of a snoozed device's value, before its end.
  static let untilPrefix = "until "
  /// The prefix of a lapsed snooze's value, before its start.
  static let lapsedPrefix = "lapsed "

  /// One row per device devicepull offers a snooze for, in its order, worded at `time`.
  /// None when the settings name no devicepull; a malformed row is dropped.
  public static func rows(board: HealthBoard, settings: MenubarSettings, at time: WallTime)
    -> [SnoozeRow]
  {
    guard settings.tools[.devicepull] != nil,
      let report = board.rows.first(where: { $0.tool == .devicepull })?.report
    else { return [] }
    // Walked from the end, so the first row naming a device gives its title.
    var titles: [String: String] = [:]
    for row in report.rows.reversed() {
      if let device = SettingsSection.deviceRow(row) {
        titles[String(row.label.dropFirst(SettingsSection.devicePrefix.count))] = device.title
      }
    }
    return report.rows.compactMap { row in
      snoozeRow(row, titles: titles, time: time)
    }
  }

  /// The snooze row a devicepull row describes, or nil when it describes none.
  private static func snoozeRow(_ row: StatusRow, titles: [String: String], time: WallTime)
    -> SnoozeRow?
  {
    guard row.label.hasPrefix(snoozePrefix) else { return nil }
    let id = String(row.label.dropFirst(snoozePrefix.count))
    guard !id.isEmpty, let standing = standing(row.value) else { return nil }
    let title = titles[id] ?? Display.shown(SettingsSection.shortID(id))
    let snoozes = SnoozeChoice.allCases.map(SnoozeAction.snooze)
    return SnoozeRow(
      id: id, title: title, detail: detail(standing, calendar: time.calendar),
      actions: standing == .stale ? snoozes : snoozes + [.unsnooze])
  }

  /// The standing a row's value gives, or nil for a value of no known shape.
  static func standing(_ value: String) -> SnoozeStanding? {
    if value == staleValue { return .stale }
    if value.hasPrefix(untilPrefix) {
      return .snoozed(until: ISOInstant.instant(String(value.dropFirst(untilPrefix.count))))
    }
    return value.hasPrefix(lapsedPrefix) ? .lapsed : nil
  }

  /// The trailing words for `standing`, a snooze's end as a day in `calendar`'s zone.
  static func detail(_ standing: SnoozeStanding, calendar: Calendar) -> String {
    switch standing {
    case .stale: MenuText.snoozeStale
    case .lapsed: MenuText.snoozeLapsed
    case .snoozed(let until):
      until.map { MenuText.snoozedUntil(day(of: $0, calendar: calendar)) }
        ?? MenuText.snoozedNoDate
    }
  }

  /// `date` as a short day, `Mar 13`, the same words in every locale.
  static func day(of date: Date, calendar: Calendar) -> String {
    let formatter = DateFormatter()
    formatter.locale = Locale(identifier: "en_US_POSIX")
    formatter.calendar = Calendar(identifier: .gregorian)
    formatter.timeZone = calendar.timeZone
    formatter.dateFormat = "MMM d"
    return formatter.string(from: date)
  }
}

/// The commands the snooze items run, as the switches run theirs: an argument list with
/// no shell, the interpreter and devicepull's script taken from the settings.
public enum SnoozeCommands {
  /// How long one snooze may run: devicepull waits about 3 s at most for the snooze lock,
  /// and the rest is the interpreter's start and one small file read and rewritten.
  public static let timeoutSeconds: Double = 30

  /// The command doing `action` to device `id`: `--mode snooze --id <id> --days <n>` or
  /// `--mode unsnooze --id <id>`, or `--mode reset-snoozes`, which takes no id. Nil when the
  /// settings name no devicepull.
  public static func command(_ action: SnoozeAction, id: String, settings: MenubarSettings)
    -> Command?
  {
    settings.tools[.devicepull].map { script in
      let arguments: [String]
      switch action {
      case .snooze(let choice):
        arguments = [script, "--mode", "snooze", "--id", id, "--days", String(choice.days)]
      case .unsnooze:
        arguments = [script, "--mode", "unsnooze", "--id", id]
      case .reset:
        arguments = [script, "--mode", "reset-snoozes"]
      }
      return Command(
        executable: settings.python, arguments: arguments, timeoutSeconds: timeoutSeconds)
    }
  }

  /// The line `action`'s command that ended as `outcome` leaves, or nil when it worked:
  /// the tool's own first line of output when it printed one, else why it failed.
  public static func failure(for outcome: CommandOutcome, action: SnoozeAction) -> String? {
    let reason: String
    switch outcome {
    case .exited(code: 0, _, _):
      return nil
    case .exited(let code, let output, _):
      reason = SettingsCommands.firstLine(of: output).map(dropLead) ?? MenuText.commandExited(code)
    case .timedOut:
      reason = MenuText.commandTimedOut
    case .couldNotStart(let why):
      reason = MenuText.commandCouldNotStart(why)
    }
    return MenuText.snoozeFailed(reason, action: action)
  }

  /// devicepull's refusals lead with their mode (`snooze: `, and the like), which the
  /// menu's own `Snooze failed: ` already says, so the lead is dropped.
  static func dropLead(_ line: String) -> String {
    for lead in ["snooze: ", "unsnooze: ", "reset-snoozes: "] where line.hasPrefix(lead) {
      return String(line.dropFirst(lead.count))
    }
    return line
  }
}

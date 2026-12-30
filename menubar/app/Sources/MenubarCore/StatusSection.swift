import Foundation
import MenubarKitCore

/// One row of the STATUS section: a label, and its value drawn in the secondary color.
public struct StatusLine: Equatable, Sendable {
  /// The row's label, such as "Last checked".
  public let label: String
  /// The row's value, such as "2:15 PM" or "never".
  public let value: String
}

/// When something last happened, as far as anybody can say.
public enum LastTime: Equatable, Sendable {
  /// It happened at this instant.
  case time(Date)
  /// It has never happened.
  case never
}

/// The moment the menu is drawn, and the user's calendar, whose time zone its times are
/// read in; their days and months are always Gregorian (the kit's `StatusTime`).
public struct WallTime: Sendable {
  /// The wall-clock time now.
  public let now: Date
  /// The calendar whose time zone the times are read in.
  public let calendar: Calendar

  /// A wall time of `now` on `calendar`.
  public init(now: Date, calendar: Calendar) {
    self.now = now
    self.calendar = calendar
  }
}

/// The STATUS section's rows: when crashsieve last built the waiting list, when
/// devicepull last copied from a device, and crashkeep's saved-from-pruning summary.
/// A row whose answer is unknown is left out, and one from an answer its tool has been slow
/// since shows when that answer came.
public enum StatusSection {
  /// The label of devicepull's status row giving its newest copy.
  static let lastPullLabel = "last pull"
  /// That row's value when no device has been copied.
  static let neverPulled = "never"
  /// The label of crashkeep's status row giving its archived-report pruning summary.
  static let savedLabel = "saved"

  /// The rows for `waiting` and `board`, each time worded at `time`.
  public static func lines(waiting: WaitingRead, board: HealthBoard, at time: WallTime)
    -> [StatusLine]
  {
    var result: [StatusLine] = []
    if let checked = lastChecked(waiting) {
      result.append(
        StatusLine(
          label: MenuText.lastChecked,
          value: text(checked, now: time.now, calendar: time.calendar)))
    }
    if let pulled = lastPull(board) {
      let value = text(pulled, now: time.now, calendar: time.calendar)
      result.append(
        StatusLine(
          label: MenuText.devicesPulled, value: dated(value, row: board.row(for: .devicepull))))
    }
    if let summary = saved(board) {
      result.append(
        StatusLine(label: MenuText.saved, value: dated(summary, row: board.row(for: .crashkeep))))
    }
    return result
  }

  /// When the waiting list was built: the file's build time, stale or not; never when
  /// there is no file; unknown when it cannot be read, whose reason FINDINGS shows.
  static func lastChecked(_ waiting: WaitingRead) -> LastTime? {
    switch waiting {
    case .ready(let snapshot): .time(snapshot.built)
    case .stale(let built): .time(built)
    case .missing: .never
    case .unjudged: nil
    }
  }

  /// devicepull's newest copy, from the `last pull` row of its latest usable answer, off
  /// included. Unknown without an answer or the row, or when its value is neither `never`
  /// nor an ISO 8601 time with its offset.
  static func lastPull(_ board: HealthBoard) -> LastTime? {
    let report = board.rows.first { $0.tool == .devicepull }?.report
    guard let value = report?.rows.first(where: { $0.label == lastPullLabel })?.value else {
      return nil
    }
    if value == neverPulled { return .never }
    return ISOInstant.instant(value).map(LastTime.time)
  }

  /// crashkeep's archived-report pruning summary, from the `saved` row of its latest usable
  /// answer, off included. Unknown without an answer or the row, or when the value is blank.
  static func saved(_ board: HealthBoard) -> String? {
    guard
      let report = board.rows.first(where: { $0.tool == .crashkeep })?.report,
      let raw = report.rows.first(where: { $0.label == savedLabel })?.value
    else { return nil }
    let trimmed = raw.trimmingCharacters(in: .whitespacesAndNewlines)
    guard !trimmed.isEmpty else { return nil }
    return Display.shown(trimmed)
  }

  /// `value` with when `row`'s answer came, when its tool has been slow since.
  private static func dated(_ value: String, row: HealthRow) -> String {
    row.asOf.map { MenuText.held(value, time: $0) } ?? value
  }

  /// `time` as its row shows it.
  private static func text(_ time: LastTime, now: Date, calendar: Calendar) -> String {
    switch time {
    case .time(let date): StatusTime.text(date, now: now, calendar: calendar)
    case .never: MenuText.never
    }
  }
}

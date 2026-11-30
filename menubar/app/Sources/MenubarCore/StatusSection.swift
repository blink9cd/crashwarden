import Foundation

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
/// read in; their days and months are always Gregorian (`StatusTime`).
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

/// The STATUS section's rows: when crashsieve last built the waiting list, and when
/// devicepull last copied from a device. A row whose answer is unknown is left out.
public enum StatusSection {
  /// The label of devicepull's status row giving its newest copy.
  static let lastPullLabel = "last pull"
  /// That row's value when no device has been copied.
  static let neverPulled = "never"

  /// The rows for `waiting` and `board`, each time worded at `time`.
  public static func lines(waiting: WaitingRead, board: HealthBoard, at time: WallTime)
    -> [StatusLine]
  {
    let rows: [(String, LastTime?)] = [
      (MenuText.lastChecked, lastChecked(waiting)), (MenuText.devicesPulled, lastPull(board)),
    ]
    return rows.compactMap { label, last in
      last.map {
        StatusLine(label: label, value: text($0, now: time.now, calendar: time.calendar))
      }
    }
  }

  /// When the waiting list was built: the file's build time, stale or not; never when
  /// there is no file; unknown when it cannot be read, whose reason NEEDS TRIAGE shows.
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

  /// `time` as its row shows it.
  private static func text(_ time: LastTime, now: Date, calendar: Calendar) -> String {
    switch time {
    case .time(let date): StatusTime.text(date, now: now, calendar: calendar)
    case .never: MenuText.never
    }
  }
}

/// A status time's wording, in the 12-hour style and the same words in every locale:
/// `2:15 PM` the same day, `yesterday 2:15 PM` the day before, `Nov 22 2:15 PM` before
/// that. The days are Gregorian ones, in `calendar`'s time zone.
public enum StatusTime {
  /// The hours on a 12-hour clock's face.
  private static let hoursOnFace = 12

  /// `date` worded at `now`. A date ahead of `now`, from a clock that moved, shows its
  /// clock alone, as for today, never a day that would read as long ago.
  ///
  /// Only `calendar`'s time zone is used: every day, month, and hour is read on the
  /// Gregorian calendar, since the month names are Gregorian, and a user's own calendar
  /// can be Hebrew, whose month 13 has no name among them, or Islamic, whose months would
  /// be named wrong.
  public static func text(_ date: Date, now: Date, calendar user: Calendar) -> String {
    var calendar = Calendar(identifier: .gregorian)
    calendar.timeZone = user.timeZone
    let time = clock(date, calendar: calendar)
    if date >= now || calendar.isDate(date, inSameDayAs: now) { return time }
    if let dayBefore = calendar.date(byAdding: .day, value: -1, to: now),
      calendar.isDate(date, inSameDayAs: dayBefore)
    {
      return "\(MenuText.yesterday) \(time)"
    }
    // A Gregorian month runs 1 to 12, the names' index plus one.
    let month = MenuText.monthNames[calendar.component(.month, from: date) - 1]
    return "\(month) \(calendar.component(.day, from: date)) \(time)"
  }

  /// `date`'s clock: hour without a leading zero, two-digit minute, and the noon mark.
  private static func clock(_ date: Date, calendar: Calendar) -> String {
    let hour = calendar.component(.hour, from: date)
    let minute = calendar.component(.minute, from: date)
    let face = hour % hoursOnFace == 0 ? hoursOnFace : hour % hoursOnFace
    let mark = hour < hoursOnFace ? MenuText.beforeNoon : MenuText.afterNoon
    return String(format: "%d:%02d %@", face, minute, mark)
  }
}

import Foundation

/// The one reader of the ISO 8601 times the tools write, with their offset: the waiting
/// file's times and devicepull's last pull both go through it, so the two cannot drift.
public enum ISOInstant {
  /// The ISO 8601 style with fractional seconds.
  private static let fractional = Date.ISO8601FormatStyle(includingFractionalSeconds: true)

  /// The instant `text` names, with fractional seconds or without, or nil when it is not
  /// an ISO 8601 time with its offset. A writer may give a fraction whenever it is not
  /// zero, so both forms are read.
  public static func instant(_ text: String) -> Date? {
    (try? Date(text, strategy: fractional)) ?? (try? Date(text, strategy: .iso8601))
  }
}

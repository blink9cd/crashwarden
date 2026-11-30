import Foundation

/// Why a status answer was refused.
public enum HealthReportError: Error, Equatable {
  /// The answer names a format this app does not read.
  case unsupportedFormat(Int)
  /// The answer's exit code is not 0, 1, or 2.
  case badExitCode(Int)
}

/// One label and value row of a status answer, sent as a two-string JSON array.
public struct StatusRow: Equatable, Sendable, Decodable {
  /// The row's label, such as "archived".
  public let label: String
  /// The row's value, such as "12".
  public let value: String

  /// A row from its two parts.
  public init(label: String, value: String) {
    self.label = label
    self.value = value
  }

  /// A row from a JSON array of exactly two strings.
  public init(from decoder: any Decoder) throws {
    var pair = try decoder.unkeyedContainer()
    label = try pair.decode(String.self)
    value = try pair.decode(String.self)
    guard pair.isAtEnd else {
      throw DecodingError.dataCorruptedError(
        in: pair, debugDescription: "a row is exactly two strings")
    }
  }
}

/// One reason a tool gave for its verdict.
public struct StatusReason: Equatable, Sendable, Decodable {
  /// The reason's kind, such as "needs attention".
  public let kind: String
  /// What the reason says.
  public let text: String

  /// This reason with both strings through the display step.
  func shown() -> StatusReason {
    StatusReason(kind: Display.shown(kind), text: Display.shown(text))
  }
}

/// One tool's `--mode status --format json` answer: its verdict, rows, and reasons. Every
/// string the menu or the log may show (the tool, the summary, its first line, and each
/// reason) has passed `Display.shown`, since another process wrote it.
public struct HealthReport: Equatable, Sendable {
  /// The one status format this app reads.
  public static let supportedFormat = 1
  /// The exit codes a status answer may carry: healthy, needs attention, cannot judge.
  public static let exitCodes = 0...2
  /// The verdict of an agent switched off through launchd's disabled list.
  public static let offVerdict = "off"

  /// The answer's format.
  public let format: Int
  /// The tool that answered: crashkeep, crashsieve, or devicepull.
  public let tool: String
  /// The exit code the text form gives: 0 healthy, 1 needs attention, 2 not installed or
  /// cannot judge.
  public let exitCode: Int
  /// The verdict line, lower case.
  public let verdict: String
  /// The first reason's text, or "healthy", every line of it, a line break spelled.
  public let summary: String
  /// The summary's first line alone, so a summary of several lines never grows its row.
  public let headline: String
  /// The text form's rows, in order.
  public let rows: [StatusRow]
  /// The text form's reasons, in order.
  public let reasons: [StatusReason]

  /// The answer in `data`, checked: a supported format and an exit code of 0, 1, or 2.
  public static func decode(_ data: Data) throws -> HealthReport {
    let wire = try JSONDecoder().decode(StatusWire.self, from: data)
    guard wire.format == supportedFormat else {
      throw HealthReportError.unsupportedFormat(wire.format)
    }
    guard exitCodes.contains(wire.exitCode) else {
      throw HealthReportError.badExitCode(wire.exitCode)
    }
    return HealthReport(
      format: wire.format, tool: Display.shown(wire.tool), exitCode: wire.exitCode,
      verdict: wire.verdict, summary: Display.shown(wire.summary),
      // Cut before the display step, which spells the line break it would cut at.
      headline: Display.shown(String(wire.summary.prefix { !$0.isNewline })),
      rows: wire.rows, reasons: wire.reasons.map { $0.shown() })
  }
}

/// A status answer as it arrives, before any check or display step.
private struct StatusWire: Decodable {
  let format: Int
  let tool: String
  let exitCode: Int
  let verdict: String
  let summary: String
  let rows: [StatusRow]
  let reasons: [StatusReason]

  enum CodingKeys: String, CodingKey {
    case format, tool, verdict, summary, rows, reasons
    case exitCode = "exit_code"
  }
}

import Foundation
import MenubarKitCore

/// Why a status answer was refused.
public enum HealthReportError: Error, Equatable {
  /// The answer names a format this app does not read.
  case unsupportedFormat(Int)
  /// The answer's exit code is not one of `HealthReport.exitCodes`.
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
  /// The kind of a reason the tool cannot judge past; any other needs attention.
  static let cannotJudgeKind = "cannot judge"

  /// The reason's kind, such as "needs attention".
  public let kind: String
  /// What the reason says.
  public let text: String
  /// What the reason is known by, never empty: each thing it stands for, or the tool's one
  /// cause, which holds nothing that moves by itself, or its steadied text from a tool too old
  /// to send one.
  public let causes: [String]
  /// Whether the reason is only a read that ran out of time, which is no fault.
  public let isLate: Bool
  /// Whether a device's snooze clears the reason.
  public let isSnoozable: Bool

  private enum CodingKeys: String, CodingKey {
    case kind, text, cause, causes, late, snooze
  }

  /// The reason in `decoder`. The keys after its text were added within format 1, so one that
  /// is missing, or is not what it should be, is read as an older tool's answer.
  public init(from decoder: any Decoder) throws {
    let object = try decoder.container(keyedBy: CodingKeys.self)
    let said = try object.decode(String.self, forKey: .text)
    kind = Display.shown(try object.decode(String.self, forKey: .kind))
    text = Display.shown(said)
    // From the whole text, before the display step cuts it: its end may be all that differs.
    let whole = (try? object.decode(String.self, forKey: .cause)) ?? Cause.steady(said)
    let each = (try? object.decode([String].self, forKey: .causes)) ?? []
    causes = each.isEmpty ? [whole] : each
    isLate = (try? object.decode(Bool.self, forKey: .late)) ?? false
    isSnoozable = (try? object.decode(String.self, forKey: .snooze)) != nil
  }

  /// The light of a row this reason alone would light.
  var light: Light { kind == Self.cannotJudgeKind ? .unknown : .attention }
}

/// One tool's `--mode status --format json` answer: its verdict, rows, and reasons. Every
/// string the menu or the log may show (the tool, the summary, its first line, and each
/// reason) has passed `Display.shown`, since another process wrote it.
public struct HealthReport: Equatable, Sendable {
  /// The one status format this app reads.
  public static let supportedFormat = 1
  /// The exit code of a check that only ran out of time. An older tool never sends it.
  public static let timedOutExitCode = 75
  /// The exit codes a status answer may carry: healthy, needs attention, cannot judge, and
  /// only out of time.
  public static let exitCodes: Set<Int> = [0, 1, 2, timedOutExitCode]
  /// The verdict of an agent switched off through launchd's disabled list.
  public static let offVerdict = "off"

  /// The answer's format.
  public let format: Int
  /// The tool that answered: crashkeep, crashsieve, or devicepull.
  public let tool: String
  /// The exit code the text form gives: 0 healthy, 1 needs attention, 2 not installed or
  /// cannot judge, 75 only out of time.
  public let exitCode: Int
  /// The verdict line, lower case.
  public let verdict: String
  /// The text of a reason behind the exit code, or "healthy", every line of it, a line break spelled.
  public let summary: String
  /// The summary's first line alone, so a summary of several lines never grows its row.
  public let headline: String
  /// The text form's rows, in order.
  public let rows: [StatusRow]
  /// The text form's reasons, in order.
  public let reasons: [StatusReason]
  /// Whether the tool said it did not look at everything, so a problem the answer does not
  /// name may still be there.
  public let isPartial: Bool
  /// The devices the tool's last attempt did not reach, by id: a problem of one of these that the
  /// answer does not name may still be there too.
  let unreachable: [String]

  /// The row a tool answers with when nothing is set up for it to do.
  static let nothingSetUp = StatusRow(label: "setup", value: "none")

  /// Whether the tool has something to do. devicepull with no devices has not, which is
  /// neither healthy nor a problem.
  public var isSetUp: Bool { !rows.contains(Self.nothingSetUp) }

  /// The answer in `data`, checked: a supported format and one of `exitCodes`.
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
      rows: wire.rows, reasons: wire.reasons, isPartial: wire.partial ?? false,
      unreachable: wire.unreachable ?? [])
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
  /// Added within format 1, as the next; an older tool never sends either.
  let partial: Bool?
  let unreachable: [String]?

  enum CodingKeys: String, CodingKey {
    case format, tool, verdict, summary, rows, reasons, partial, unreachable
    case exitCode = "exit_code"
  }
}

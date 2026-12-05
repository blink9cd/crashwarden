import Foundation
import MenubarKitCore

/// A health row's dot.
public enum Light: Sendable {
  /// Exit 0: healthy (green).
  case good
  /// Exit 1: needs attention (orange).
  case attention
  /// Exit 2 (the tool cannot judge, or is not installed, as its summary says), or no
  /// usable answer at all: gray.
  case unknown
  /// Not asked yet: gray too, but not a problem, so it never lights the menu-bar dot.
  case pending
  /// The agent answered verdict "off": switched off on purpose, so its row shows a hollow
  /// gray ring and its name only, and it never lights the menu-bar dot.
  case off
}

extension Light {
  /// The kit's light this row's dot draws as: the same light, but `pending`, which the kit
  /// has no light for, draws as the shared gray `unknown` dot. The row's own detail still
  /// says it is checking.
  public var kitLight: MenubarKitCore.Light {
    switch self {
    case .good: .good
    case .attention: .attention
    case .unknown, .pending: .unknown
    case .off: .off
    }
  }
}

/// One tool's row: its dot, its one-line detail, and the answer behind them.
public struct HealthRow: Equatable, Sendable {
  /// The tool the row is for.
  public let tool: Tool
  /// The row's dot.
  public let light: Light
  /// The one line beside the name: the answer's summary's first line, or why there is none.
  public let detail: String
  /// The tool's answer, when it gave a usable one.
  public let report: HealthReport?
  /// Why the answer could not be used, when it could not.
  public let problem: String?

  /// Whether the row lights the menu-bar dot: an answer with a non-zero exit, or no usable
  /// answer. A row not yet asked, or switched off, does not.
  public var lightsDot: Bool { light == .attention || light == .unknown }
}

/// Turns a status command's outcome into a row.
public enum HealthJudge {
  /// The row for `tool` before its first answer.
  public static func checking(_ tool: Tool) -> HealthRow {
    HealthRow(tool: tool, light: .pending, detail: MenuText.checking, report: nil, problem: nil)
  }

  /// The row for `tool` from `outcome`: off for an answer whose verdict is "off" at exit 0,
  /// else green on exit 0, orange on 1, gray on 2 with the answer's summary as its reason,
  /// and gray "cannot judge" for a timeout, a failure to start, an undecodable answer, an
  /// "off" at another exit, or an answer that disagrees with the tool or exit code it came
  /// from. "off" is the only verdict read: a tool that is not installed says so only in
  /// its summary, at exit 2.
  public static func row(for tool: Tool, outcome: CommandOutcome) -> HealthRow {
    switch outcome {
    case .timedOut:
      return cannotJudge(tool, MenuText.statusTimedOut)
    case .couldNotStart(let reason):
      return cannotJudge(tool, MenuText.statusCouldNotStart(reason))
    case .exited(let code, let output, _):
      return answered(tool, code: Int(code), output: output)
    }
  }

  /// The row for `tool` from an exit with `code` and `output`.
  private static func answered(_ tool: Tool, code: Int, output: Data) -> HealthRow {
    guard let report = try? HealthReport.decode(output) else {
      return cannotJudge(tool, MenuText.notStatusJSON(exit: code))
    }
    guard report.tool == tool.rawValue else {
      return cannotJudge(tool, MenuText.answerForAnotherTool(report.tool, asked: tool.rawValue))
    }
    guard report.exitCode == code else {
      return cannotJudge(tool, MenuText.exitDisagrees(said: report.exitCode, exited: code))
    }
    // A switched-off agent answers exit 0, but its light is its own, never green; an "off"
    // at any other exit contradicts the status contract, so nobody can say what it means.
    let isOff = report.verdict == HealthReport.offVerdict
    guard !isOff || code == 0 else {
      return cannotJudge(tool, MenuText.offDisagrees(exited: code))
    }
    let light = isOff ? Light.off : lights[code]
    return HealthRow(
      tool: tool, light: light, detail: report.headline, report: report, problem: nil)
  }

  /// Each exit code's dot, indexed by the code, which `HealthReport.decode` has already
  /// held to 0, 1, or 2.
  private static let lights: [Light] = [.good, .attention, .unknown]

  /// A gray row for `tool`, saying why in `problem`.
  private static func cannotJudge(_ tool: Tool, _ problem: String) -> HealthRow {
    HealthRow(
      tool: tool, light: .unknown, detail: MenuText.cannotJudge, report: nil, problem: problem)
  }
}

/// The rows, one per tool the settings can ask, in the menu's order.
public struct HealthBoard: Equatable, Sendable {
  /// One row per tool the board holds, in the order it was given them.
  public private(set) var rows: [HealthRow]

  /// A board of `tools`, each still checking; every tool by default.
  public init(tools: [Tool] = Tool.allCases) {
    rows = tools.map(HealthJudge.checking)
  }

  /// The row for `tool`; a tool the board does not hold reads as not yet asked, which
  /// never lights the dot.
  public func row(for tool: Tool) -> HealthRow {
    rows.first { $0.tool == tool } ?? HealthJudge.checking(tool)
  }

  /// Put `row` in its tool's place; a row for a tool the board does not hold is dropped.
  public mutating func record(_ row: HealthRow) {
    guard let index = rows.firstIndex(where: { $0.tool == row.tool }) else { return }
    rows[index] = row
  }

  /// Whether any row answered with a non-zero exit, or with no usable answer. A row not
  /// yet asked does not count.
  public var needsAttention: Bool {
    rows.contains(where: \.lightsDot)
  }

  /// Whether crashsieve's alert agent answered switched off: it then writes no waiting
  /// file, so a stale one is expected, and the Check action, which ends by running it, is
  /// disabled.
  public var alertsOff: Bool {
    row(for: .crashsieve).light == .off
  }

  /// Whether the Check action pulls the devices first: devicepull gave a usable answer and
  /// is not switched off. Without an answer its agent may not even be there to start.
  public var pullsDevices: Bool {
    let row = row(for: .devicepull)
    return row.report != nil && row.light != .off
  }

  /// Each row's dot, in order, as the bar state reads them.
  public var lights: [Light] {
    rows.map(\.light)
  }
}

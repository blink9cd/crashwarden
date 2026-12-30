import Foundation
import MenubarKitCore

/// That a row's answer is not current, and since when.
enum Lateness: Equatable, Sendable {
  /// The tool is slow; its last answer came at `time`, worded.
  case held(time: String)
  /// The tool has been silent too long: `silence` says how long, and `lastAnswer` when it last
  /// answered.
  case overdue(silence: String, lastAnswer: String)
}

/// One tool's row: its dot, what its tool last said, and the answer behind them.
public struct HealthRow: Equatable, Sendable {
  /// The tool the row is for.
  public let tool: Tool
  /// The row's dot.
  public let light: Light
  /// The answer's summary's first line, or why there is none. What the menu shows is
  /// `reason`, which knows what is acknowledged.
  public let detail: String
  /// The tool's answer, when it gave a usable one.
  public let report: HealthReport?
  /// Why the answer could not be used, when it could not.
  public let problem: String?
  /// That the tool is slow, when it is and its row is not yet overdue: no problem, so it is
  /// drawn plainly.
  public var note: String?
  /// When the answer behind the row came, worded, when the tool has been slow since.
  public var asOf: String?
  /// How the tool is late, when it is and it has a last answer or is overdue.
  var lateness: Lateness?
  /// Everything wrong with the tool, each by a cause that holds nothing that moves by itself.
  public var problems: [Problem] = []
  /// Whether the row is the tool's own current answer, and not a slow or missing one's.
  var isCurrent = false

  /// False only for an answer saying nothing is set up: such a row is not drawn.
  public var isSetUp: Bool { report?.isSetUp ?? true }

  /// Whether the last answer said the agent is switched off, however long ago it came.
  var isSwitchedOff: Bool { report?.verdict == HealthReport.offVerdict }

  /// Whether the row lights the menu-bar dot: an answer with a non-zero exit, no usable
  /// answer, or none for an hour. A row not yet asked, only slow, switched off, or with
  /// nothing set up does not.
  public var lightsDot: Bool { isSetUp && light.isProblem }
}

/// One answer a status command gave, as the row it makes, and when it came.
struct HealthAnswer: Equatable, Sendable {
  /// The row the answer makes while it is current.
  let row: HealthRow
  /// When it came, by the wall clock, since the kit's ages count only time awake.
  let date: Date
}

/// Turns a status command's outcome into a row.
public enum HealthJudge {
  /// The row for `tool` before its first answer.
  public static func checking(_ tool: Tool) -> HealthRow {
    HealthRow(tool: tool, light: .waiting, detail: MenuText.checking, report: nil, problem: nil)
  }

  /// The row to show for `tool` at `standing`: a current answer's own, a slow one's last
  /// answer with its light kept, a quiet wait before any, and orange once overdue. `time`
  /// words when an answer came.
  static func row(
    for tool: Tool, standing: Standing<HealthAnswer>, time: (Date) -> String
  ) -> HealthRow {
    switch standing {
    case .current(let answer):
      return answer.row
    case .held(let answer, _):
      let last = answer.row
      let asOf = time(answer.date)
      return HealthRow(
        tool: tool, light: last.light, detail: last.detail, report: last.report,
        problem: last.problem, note: MenuText.heldNote, asOf: asOf, lateness: .held(time: asOf),
        problems: last.problems)
    case .waiting:
      return HealthRow(
        tool: tool, light: .waiting, detail: MenuText.waitingToAnswer, report: nil,
        problem: nil, note: MenuText.waitingNote)
    case .overdue(let answer, let ageSeconds):
      return overdueRow(
        for: tool, overdue: MenuText.overdue(ageSeconds: ageSeconds), last: answer?.row,
        asOf: answer.map { time($0.date) })
    }
  }

  /// The orange row for a tool that is `overdue`, which keeps what its `last` answer said was
  /// wrong beside the silence.
  private static func overdueRow(
    for tool: Tool, overdue: String, last: HealthRow?, asOf: String?
  ) -> HealthRow {
    HealthRow(
      tool: tool, light: .attention, detail: last?.detail ?? overdue, report: last?.report,
      problem: last?.problem, asOf: asOf,
      lateness: .overdue(silence: overdue, lastAnswer: MenuText.lastAnswer(time: asOf)),
      problems: (last?.problems ?? []) + [tool.problem(Tool.noAnswerCause, light: .attention)])
  }

  /// The row `tool`'s `outcome` answers with, or nil when it only ran out of time, by the app's
  /// limit or by its own exit 75, which says nothing about the tool: off for an answer whose
  /// verdict is "off" at exit 0, else green on exit 0, orange on 1, gray on 2 with the answer's
  /// summary as its reason, and gray "cannot judge" for a failure to start, an undecodable
  /// answer, an "off" at another exit, or an answer that disagrees with the tool or exit code
  /// it came from. "off" is the only verdict read: a tool that is not installed says so only in
  /// its summary, at exit 2.
  public static func answer(for tool: Tool, outcome: CommandOutcome) -> HealthRow? {
    switch outcome {
    case .timedOut:
      return nil
    case .couldNotStart(let reason):
      return cannotJudge(tool, MenuText.statusCouldNotStart(reason))
    case .exited(let code, let output, let errorTail):
      return answered(tool, code: Int(code), output: output, errorTail: errorTail)
    }
  }

  /// The row for `tool` from an exit with `code` and `output`; nil for its own answer that
  /// it only ran out of time. A command that printed no answer failed for what its
  /// `errorTail` ends in, which tells one such failure from the next.
  private static func answered(_ tool: Tool, code: Int, output: Data, errorTail: String)
    -> HealthRow?
  {
    guard let report = try? HealthReport.decode(output) else {
      let ending = errorTail.split(whereSeparator: \.isNewline).last.map(String.init) ?? ""
      return cannotJudge(tool, MenuText.notStatusJSON(exit: code), evidence: ending)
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
    guard let light = isOff ? Light.off : lights[code] else { return nil }
    return HealthRow(
      tool: tool, light: light, detail: report.headline, report: report, problem: nil,
      problems: report.problems(of: tool, light: light), isCurrent: true)
  }

  /// Each judging exit code's dot. `HealthReport.decode` has already refused every other
  /// code but `timedOutExitCode`, which judges nothing.
  private static let lights: [Int: Light] = [0: .good, 1: .attention, 2: .unknown]

  /// A gray row for `tool`, saying why in `problem`; `evidence` is part of its cause only.
  private static func cannotJudge(_ tool: Tool, _ problem: String, evidence: String = "")
    -> HealthRow
  {
    let cause = Cause.steady(evidence.isEmpty ? problem : "\(problem): \(evidence)")
    return HealthRow(
      tool: tool, light: .unknown, detail: MenuText.cannotJudge, report: nil, problem: problem,
      problems: [tool.problem(cause, light: .unknown)], isCurrent: true)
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

  /// Whether any row lights the dot (`HealthRow.lightsDot`).
  public var needsAttention: Bool {
    rows.contains(where: \.lightsDot)
  }

  /// Whether crashsieve's alert agent last answered switched off: it then writes no waiting
  /// file, so a stale one is expected, and the Check action, which ends by running it, is
  /// disabled.
  public var alertsOff: Bool {
    row(for: .crashsieve).isSwitchedOff
  }

  /// The agents the Check action starts, in order: devicepull's and crashkeep's while each
  /// last answered usably, has something set up, and is not switched off, then crashsieve's
  /// alert agent. Without an answer an agent may not even be there to start.
  public var checkSteps: [CheckStep] {
    let feeding: [(tool: Tool, step: CheckStep)] = [
      (.devicepull, .devicePull), (.crashkeep, .crashkeep),
    ]
    return feeding.filter { canStart($0.tool) }.map(\.step) + [.alertAgent]
  }

  /// Whether `tool`'s last answer leaves its agent there to start.
  private func canStart(_ tool: Tool) -> Bool {
    let row = row(for: tool)
    return row.report != nil && !row.isSwitchedOff && row.isSetUp
  }
}

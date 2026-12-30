import Foundation
import MenubarKitCore

// What a health row's Acknowledge covers: each thing wrong with a tool is a problem of its
// own, so one that goes away never brings back the rest, and a new one is never hidden by an
// old acknowledgment.

/// The button a health row's trailing column holds.
public enum HealthControl: Equatable, Sendable {
  /// Nothing to acknowledge, or only devices whose snoozes, drawn under the row, clear them.
  case none
  /// Acknowledge everything wrong with the tool.
  case acknowledge
  /// Everything wrong is acknowledged: bring it back.
  case undo
}

extension Tool {
  /// The cause of a tool that has not answered for an hour. It holds no time, so a longer
  /// wait, or the app's restart, is not a new problem.
  static let noAnswerCause = "no answer"

  /// What every problem of the tool's starts its name with.
  var problemPrefix: String { "\(rawValue)/" }

  /// The problem of the tool failing for `cause`, lit `light`. The cause is part of the name,
  /// so a tool's problems are told apart, and each is acknowledged for itself.
  func problem(_ cause: String, light: Light) -> Problem {
    Problem(id: problemPrefix + cause, cause: cause, light: light)
  }
}

extension HealthReport {
  /// The reasons that are something wrong: a read that only ran out of time is not.
  var faults: [StatusReason] { reasons.filter { !$0.isLate } }

  /// Whether the answer looked at everything, so a problem it does not name has gone.
  var isWhole: Bool {
    !isPartial && verdict != Self.offVerdict && (exitCode == 0 || exitCode == 1)
      && !reasons.contains(where: \.isLate)
  }

  /// Whether `cause` is of a device out of reach: the tool starts each cause of a device's with
  /// its id. The last attempt tried nothing past reaching it, so it shows no failure mended.
  func isUnseen(_ cause: some StringProtocol) -> Bool {
    unreachable.contains { cause.hasPrefix("\($0): ") }
  }

  /// What is wrong with `tool`, whose row is lit `light`: one problem for each cause of each fault, or the
  /// summary alone from an answer that names none.
  func problems(of tool: Tool, light: Light) -> [Problem] {
    guard light.isProblem else { return [] }
    guard !faults.isEmpty else { return [tool.problem(Cause.steady(summary), light: light)] }
    return faults.flatMap { fault in fault.causes.map { tool.problem($0, light: fault.light) } }
  }
}

extension HealthRow {
  /// The problems not yet acknowledged.
  func active(_ acknowledgments: Acknowledgments) -> [Problem] {
    problems.filter { !acknowledgments.suppresses($0) }
  }

  /// The row's button. A stale device already has a control, its snooze, so a row whose only
  /// problems are such devices offers no second one. With anything else wrong, one click
  /// acknowledges the whole row, those devices too: the row could not go quiet otherwise.
  func control(_ acknowledgments: Acknowledgments) -> HealthControl {
    guard !problems.isEmpty else { return .none }
    let active = active(acknowledgments)
    if active.isEmpty { return .undo }
    let snoozable = Set(
      (report?.faults ?? []).filter(\.isSnoozable).flatMap(\.causes).map {
        tool.problemPrefix + $0
      })
    return active.allSatisfy { snoozable.contains($0.id) } ? .none : .acknowledge
  }

  /// What the row says: what is wrong, by `words`, and when a slow tool said so or how long it
  /// has been silent. That silence is said alone while it is all there is to look at.
  func reason(_ acknowledgments: Acknowledgments) -> String {
    switch lateness {
    case .held(let time)?: return MenuText.held(words(acknowledgments), time: time)
    case .overdue(let silence, _)?:
      return overdueWords(acknowledgments).map { "\($0), \(silence)" } ?? silence
    case nil: return words(acknowledgments)
    }
  }

  /// What hovering over the row says: a slow row's words with why it is slow, or why there is
  /// no usable answer. Nil leaves the row's own detail.
  func help(_ acknowledgments: Acknowledgments) -> String? {
    if case .overdue(let silence, let lastAnswer)? = lateness {
      let why = "\(silence); \(lastAnswer)"
      return overdueWords(acknowledgments).map { "\(why): \($0)" } ?? why
    }
    return note.map { "\(problem ?? reason(acknowledgments)); \($0)" } ?? problem
  }

  /// What an overdue tool last said was wrong, since slowness is no evidence that it was fixed.
  /// Nil when nothing was, or when only the silence is still to look at.
  private func overdueWords(_ acknowledgments: Acknowledgments) -> String? {
    let active = active(acknowledgments).map(\.cause)
    guard problems.count > 1, active != [Tool.noAnswerCause] else { return nil }
    return words(acknowledgments)
  }

  /// What the tool's answer says is wrong: every fault still to look at, or every one when all
  /// are acknowledged, so a new fault is never behind an old one. A row with no fault of its
  /// answer's says why there is no usable answer, or its own detail.
  private func words(_ acknowledgments: Acknowledgments) -> String {
    guard light.isProblem, let faults = report?.faults, !faults.isEmpty else {
      return problem ?? detail
    }
    let active = Set(active(acknowledgments).map(\.id))
    let new = faults.compactMap { words($0, active: active) }
    if !new.isEmpty { return new.joined(separator: "; ") }
    return faults.map(\.text).joined(separator: "; ")
  }

  /// `fault`'s words when any of its causes is among the `active` problems: its text while all
  /// are, else the first that is, since the text may name one already acknowledged.
  private func words(_ fault: StatusReason, active: Set<String>) -> String? {
    let new = fault.causes.filter { active.contains(tool.problemPrefix + $0) }
    guard let first = new.first else { return nil }
    if new.count == fault.causes.count { return fault.text }
    return MenuText.andMore(Display.shown(first), more: new.count - 1)
  }

  /// The acknowledged problems, by name among `kept`, that this row's answer shows are gone.
  /// Only a current answer shows anything: a slow or missing one says nothing. Any answer
  /// ends "no answer", a switched-off agent's too; only a whole one ends the rest, and none ends
  /// what a device out of reach had.
  func recovered(among kept: Set<String>) -> Set<String> {
    guard isCurrent else { return [] }
    let mine = kept.filter { $0.hasPrefix(tool.problemPrefix) }
    guard let report, report.isWhole else {
      return mine.intersection([tool.problemPrefix + Tool.noAnswerCause])
    }
    return mine.subtracting(problems.map(\.id)).filter {
      !report.isUnseen($0.dropFirst(tool.problemPrefix.count))
    }
  }
}

extension HealthBoard {
  /// The problems of every drawn row.
  var problems: [Problem] { rows.filter(\.isSetUp).flatMap(\.problems) }

  /// The acknowledged problems among `kept` that the rows show are gone.
  func recovered(among kept: Set<String>) -> Set<String> {
    rows.reduce(into: []) { $0.formUnion($1.recovered(among: kept)) }
  }
}

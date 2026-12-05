import Foundation
import MenubarKitCore
import Testing

@testable import MenubarCore

/// Records each begin and end the runner calls, in order.
@MainActor
private final class ActivityLog {
  var events: [String] = []
}

/// A runner over `base` logging its activity into `log`.
@MainActor
private func runner(over base: FakeRunner, log: ActivityLog) -> ActivityRunner {
  ActivityRunner(
    wrapping: base, begin: { log.events.append("begin") }, end: { log.events.append("end") })
}

private let probe = Command(executable: "/bin/true", arguments: ["one"], timeoutSeconds: 1)
private let other = Command(executable: "/bin/true", arguments: ["two"], timeoutSeconds: 1)

/// Collects the outcomes a runner reports, in order.
@MainActor
private final class Answers {
  var outcomes: [CommandOutcome] = []
}

@MainActor
@Test func oneActivityIsHeldAcrossARoundAndEndedAfterItsLastAnswer() {
  let base = FakeRunner()
  let log = ActivityLog()
  let activity = runner(over: base, log: log)
  let answers = Answers()
  activity.run(probe) { answers.outcomes.append($0) }
  activity.run(other) { answers.outcomes.append($0) }
  #expect(log.events == ["begin"])
  #expect(base.commands == [probe, other])
  base.answer(containing: "one", with: .timedOut)
  #expect(log.events == ["begin"])
  base.answer(containing: "two", with: .exited(code: 0, output: Data()))
  #expect(log.events == ["begin", "end"])
  #expect(answers.outcomes == [.timedOut, .exited(code: 0, output: Data())])
}

@MainActor
@Test func aCommandStartedFromAnAnswerKeepsTheSameActivity() {
  let base = FakeRunner()
  let log = ActivityLog()
  let activity = runner(over: base, log: log)
  activity.run(probe) { _ in activity.run(other) { _ in } }
  base.answer(containing: "one", with: .timedOut)
  #expect(log.events == ["begin"])
  base.answer(containing: "two", with: .timedOut)
  #expect(log.events == ["begin", "end"])
}

@MainActor
@Test func eachRoundHoldsItsOwnActivity() {
  let base = FakeRunner()
  let log = ActivityLog()
  let activity = runner(over: base, log: log)
  activity.run(probe) { _ in }
  base.answerAll { _ in .timedOut }
  activity.run(probe) { _ in }
  base.answerAll { _ in .timedOut }
  #expect(log.events == ["begin", "end", "begin", "end"])
}

import Foundation
import Testing

import struct MenubarKitCore.Command
import enum MenubarKitCore.CommandOutcome
import enum MenubarKitCore.Light

@testable import MenubarCore

/// A monitor over fakes, with the fakes, for one test.
@MainActor
private struct MonitorRig {
  let runner = FakeRunner()
  let clock = FakeClock()
  let monitor: HealthMonitor

  init(settings: MenubarSettings = Sample.settings()) {
    monitor = HealthMonitor(
      settings: settings, runner: runner, clock: clock, wallClock: { Sample.now },
      calendar: Sample.calendar)
  }
}

/// A healthy answer to whichever tool `command` asks about.
private func healthyAnswer(_ command: Command) -> CommandOutcome {
  let line = command.arguments.joined(separator: " ")
  let tool = Tool.allCases.first { line.contains($0.rawValue) } ?? .crashkeep
  return .exited(code: 0, output: Sample.status(tool.rawValue, exit: 0))
}

/// An unhealthy answer from `tool`.
private func badAnswer(_ tool: Tool) -> CommandOutcome {
  .exited(code: 1, output: Sample.status(tool.rawValue, exit: 1, summary: "busy"))
}

/// A healthy answer from `tool`.
private func goodAnswer(_ tool: Tool) -> CommandOutcome {
  .exited(code: 0, output: Sample.status(tool.rawValue, exit: 0))
}

@MainActor
@Test func theIntervalIsSixtySecondsAndTheRecheckFive() {
  #expect(HealthMonitor.intervalSeconds == 60)
  #expect(HealthMonitor.recheckSeconds == 5)
}

@MainActor
@Test func startingAsksEveryToolAtOnce() {
  let rig = MonitorRig()
  rig.monitor.start()
  #expect(rig.runner.commands.count == 3)
  #expect(rig.clock.repeatingPeriods == [60])
}

@MainActor
@Test func aToolTheSettingsDoNotNameIsNeverAskedNorShown() {
  let rig = MonitorRig(settings: Sample.settingsWithoutDevicepull)
  rig.monitor.start()
  #expect(rig.runner.commands.count == 2)
  #expect(rig.monitor.board.rows.map(\.tool) == [.crashkeep, .crashsieve])
  rig.runner.answerAll(with: healthyAnswer)
  #expect(rig.monitor.board.rows.allSatisfy { $0.light == .good })
  #expect(!rig.monitor.board.needsAttention)
}

@MainActor
@Test func healthRefreshesEverySixtySeconds() {
  let rig = MonitorRig()
  rig.monitor.start()
  rig.runner.answerAll(with: healthyAnswer)
  rig.clock.advance(by: 59)
  #expect(rig.runner.commands.count == 3)
  rig.clock.advance(by: 1)
  #expect(rig.runner.commands.count == 6)
}

@MainActor
@Test func aToolStillAnsweringIsNotAskedAgain() {
  let rig = MonitorRig()
  rig.monitor.start()
  rig.runner.answer(containing: "crashsieve", with: goodAnswer(.crashsieve))
  rig.monitor.refresh()
  #expect(rig.runner.commands.count == 4)
  #expect(rig.runner.commands.last?.arguments.first == "/opt/sample/crashsieve.py")
}

@MainActor
@Test func eachAnswerUpdatesTheBoardAndSaysSo() {
  let rig = MonitorRig()
  var changes = 0
  rig.monitor.onChange = { changes += 1 }
  rig.monitor.start()
  rig.runner.answer(containing: "crashkeep", with: .couldNotStart("gone"))
  #expect(changes == 0)  // held for the recheck
  rig.clock.advance(by: HealthMonitor.recheckSeconds)
  rig.runner.answer(containing: "crashkeep", with: .couldNotStart("gone"))
  #expect(changes == 1)
  #expect(rig.monitor.board.row(for: .crashkeep).problem?.hasSuffix("gone") == true)
  rig.runner.answerAll(with: healthyAnswer)
  #expect(changes == 3)
  #expect(rig.monitor.board.rows.filter { $0.light == .good }.count == 2)
}

@MainActor
@Test func stoppingCancelsTheTimer() {
  let rig = MonitorRig()
  rig.monitor.start()
  rig.runner.answerAll(with: healthyAnswer)
  rig.monitor.stop()
  #expect(rig.clock.repeatingPeriods.isEmpty)
  rig.clock.advance(by: 120)
  #expect(rig.runner.commands.count == 3)
}

@MainActor
@Test func startingTwiceKeepsOneTimer() {
  let rig = MonitorRig()
  rig.monitor.start()
  rig.monitor.start()
  #expect(rig.clock.repeatingPeriods == [60])
}

@MainActor
@Test func aFirstBadAnswerIsHeldAndAHealthyRecheckNeverLightsTheDot() {
  let rig = MonitorRig()
  var lights: [Light] = []
  rig.monitor.onLightChange = { lights.append($0.light) }
  rig.monitor.start()
  rig.runner.answerAll(with: healthyAnswer)
  rig.clock.advance(by: HealthMonitor.intervalSeconds)
  rig.runner.answer(containing: "crashsieve", with: badAnswer(.crashsieve))
  #expect(rig.monitor.board.row(for: .crashsieve).light == .good)
  #expect(!rig.monitor.board.needsAttention)
  #expect(rig.clock.onceDelays == [HealthMonitor.recheckSeconds])
  rig.clock.advance(by: HealthMonitor.recheckSeconds)
  #expect(rig.runner.commands.last?.arguments.first == "/opt/sample/crashsieve.py")
  rig.runner.answer(containing: "crashsieve", with: goodAnswer(.crashsieve))
  #expect(!rig.monitor.board.needsAttention)
  #expect(lights == [.good, .good, .good])
}

@MainActor
@Test func aSecondBadAnswerLightsTheDot() {
  let rig = MonitorRig()
  var changed: [Tool] = []
  rig.monitor.onLightChange = { changed.append($0.tool) }
  rig.monitor.start()
  rig.runner.answer(containing: "crashsieve", with: badAnswer(.crashsieve))
  #expect(rig.monitor.board.row(for: .crashsieve).light == .waiting)
  rig.clock.advance(by: HealthMonitor.recheckSeconds)
  rig.runner.answer(containing: "crashsieve", with: badAnswer(.crashsieve))
  #expect(rig.monitor.board.row(for: .crashsieve).light == .attention)
  #expect(rig.monitor.board.needsAttention)
  #expect(changed == [.crashsieve])
}

@MainActor
@Test func aRowAlreadyLitTakesTheNextBadAnswerAtOnce() {
  let rig = MonitorRig()
  var lightChanges = 0
  rig.monitor.onLightChange = { _ in lightChanges += 1 }
  rig.monitor.start()
  rig.runner.answer(containing: "crashsieve", with: badAnswer(.crashsieve))
  rig.clock.advance(by: HealthMonitor.recheckSeconds)
  rig.runner.answer(containing: "crashsieve", with: badAnswer(.crashsieve))
  rig.monitor.refresh()
  rig.runner.answer(containing: "crashsieve", with: .couldNotStart("gone"))
  #expect(rig.monitor.board.row(for: .crashsieve).light == .unknown)
  #expect(rig.clock.onceDelays.count == 1)
  #expect(lightChanges == 2)
}

@MainActor
@Test func anAnswerFromAnotherAskSettlesTheHoldAndCancelsTheRecheck() {
  let rig = MonitorRig()
  rig.monitor.start()
  rig.runner.answer(containing: "crashsieve", with: badAnswer(.crashsieve))
  rig.monitor.refresh()  // the menu opened before the recheck was due
  rig.runner.answer(containing: "crashsieve", with: goodAnswer(.crashsieve))
  #expect(rig.monitor.board.row(for: .crashsieve).light == .good)
  let asked = rig.runner.commands.count
  rig.clock.advance(by: HealthMonitor.recheckSeconds)
  #expect(rig.runner.commands.count == asked)
}

@MainActor
@Test func aRecheckDueWhileTheToolIsStillAnsweringAsksNothingMore() {
  let rig = MonitorRig()
  rig.monitor.start()
  rig.runner.answer(containing: "crashsieve", with: badAnswer(.crashsieve))
  rig.monitor.refresh()
  let asked = rig.runner.commands.count
  rig.clock.advance(by: HealthMonitor.recheckSeconds)
  #expect(rig.runner.commands.count == asked)
  rig.runner.answer(containing: "crashsieve", with: badAnswer(.crashsieve))
  #expect(rig.monitor.board.row(for: .crashsieve).light == .attention)
}

@MainActor
@Test func stoppingCancelsAPendingRecheck() {
  let rig = MonitorRig()
  rig.monitor.start()
  rig.runner.answer(containing: "crashsieve", with: badAnswer(.crashsieve))
  rig.monitor.stop()
  let asked = rig.runner.commands.count
  rig.clock.advance(by: HealthMonitor.recheckSeconds)
  #expect(rig.runner.commands.count == asked)
}

@MainActor
@Test func anAnswerArrivingAfterStopArmsNoRecheckButIsShown() {
  let rig = MonitorRig()
  rig.monitor.start()
  rig.monitor.stop()
  rig.runner.answer(containing: "crashsieve", with: badAnswer(.crashsieve))
  let asked = rig.runner.commands.count
  rig.clock.advance(by: HealthMonitor.recheckSeconds)
  #expect(rig.runner.commands.count == asked)
  // Still reported, as any command already running does.
  #expect(rig.monitor.board.row(for: .crashsieve).light == .attention)
}

@MainActor
@Test func startingAgainAfterStopHoldsAnAnswerForItsRecheckOnceMore() {
  let rig = MonitorRig()
  rig.monitor.start()
  rig.monitor.stop()
  rig.monitor.start()
  rig.runner.answer(containing: "crashsieve", with: badAnswer(.crashsieve))
  #expect(rig.monitor.board.row(for: .crashsieve).light == .waiting)
  let asked = rig.runner.commands.count
  rig.clock.advance(by: HealthMonitor.recheckSeconds)
  #expect(rig.runner.commands.count == asked + 1)
}

/// How many of `runner`'s commands asked `tool`.
@MainActor
private func asks(of tool: Tool, on runner: FakeRunner) -> Int {
  runner.commands.filter { $0.arguments.first == "/opt/sample/\(tool.rawValue).py" }.count
}

@MainActor
@Test func aRefreshWhileAToolAnswersAsksItOnceMoreAfterward() {
  let rig = MonitorRig()
  rig.monitor.start()
  rig.monitor.refresh()
  rig.monitor.refresh()
  #expect(asks(of: .crashkeep, on: rig.runner) == 1)
  rig.runner.answer(containing: "crashkeep", with: goodAnswer(.crashkeep))
  // Two refreshes during the ask coalesce into exactly one more.
  #expect(asks(of: .crashkeep, on: rig.runner) == 2)
  rig.runner.answer(containing: "crashkeep", with: goodAnswer(.crashkeep))
  #expect(asks(of: .crashkeep, on: rig.runner) == 2)
}

@MainActor
@Test func aHeldAnswerLeavesTheAskAfterItToTheRecheck() {
  let rig = MonitorRig()
  rig.monitor.start()
  rig.monitor.refresh()
  rig.runner.answer(containing: "crashsieve", with: badAnswer(.crashsieve))
  #expect(asks(of: .crashsieve, on: rig.runner) == 1)
  rig.clock.advance(by: HealthMonitor.recheckSeconds)
  #expect(asks(of: .crashsieve, on: rig.runner) == 2)
}

@MainActor
@Test func aRecheckDueDuringAnAskAddsNoAskAfterIt() {
  let rig = MonitorRig()
  rig.monitor.start()
  rig.runner.answer(containing: "crashsieve", with: badAnswer(.crashsieve))
  rig.monitor.refresh()
  rig.monitor.refresh()
  rig.clock.advance(by: HealthMonitor.recheckSeconds)
  #expect(asks(of: .crashsieve, on: rig.runner) == 2)
  rig.runner.answer(containing: "crashsieve", with: badAnswer(.crashsieve))
  // The second refresh asks once more; the recheck adds nothing of its own.
  #expect(asks(of: .crashsieve, on: rig.runner) == 3)
  rig.runner.answer(containing: "crashsieve", with: badAnswer(.crashsieve))
  #expect(asks(of: .crashsieve, on: rig.runner) == 3)
}

@MainActor
@Test func aOneToolRefreshCallsBackOnItsNextShownAnswer() {
  let rig = MonitorRig()
  rig.monitor.start()
  rig.runner.answerAll(with: healthyAnswer)
  var answered = 0
  rig.monitor.refresh(.crashkeep) { answered += 1 }
  #expect(asks(of: .crashkeep, on: rig.runner) == 2)
  #expect(asks(of: .crashsieve, on: rig.runner) == 1)
  #expect(answered == 0)
  rig.runner.answer(containing: "crashkeep", with: goodAnswer(.crashkeep))
  #expect(answered == 1)
  rig.monitor.refresh()
  rig.runner.answerAll(with: healthyAnswer)
  #expect(answered == 1)
}

@MainActor
@Test func aOneToolRefreshDuringAnAskWaitsForTheAskAfterIt() {
  let rig = MonitorRig()
  rig.monitor.start()
  var answered = 0
  rig.monitor.refresh(.crashkeep) { answered += 1 }
  // The answer already on its way began before the refresh: it says nothing new.
  rig.runner.answer(containing: "crashkeep", with: goodAnswer(.crashkeep))
  #expect(answered == 0)
  #expect(asks(of: .crashkeep, on: rig.runner) == 2)
  rig.runner.answer(containing: "crashkeep", with: goodAnswer(.crashkeep))
  #expect(answered == 1)
}

@MainActor
@Test func aOneToolRefreshWaitsOutAHeldAnswer() {
  let rig = MonitorRig()
  rig.monitor.start()
  rig.runner.answerAll(with: healthyAnswer)
  var answered = 0
  rig.monitor.refresh(.crashsieve) { answered += 1 }
  rig.runner.answer(containing: "crashsieve", with: badAnswer(.crashsieve))
  #expect(answered == 0)
  rig.clock.advance(by: HealthMonitor.recheckSeconds)
  rig.runner.answer(containing: "crashsieve", with: badAnswer(.crashsieve))
  #expect(answered == 1)
}

@MainActor
@Test func aOneToolRefreshOfAToolNotAskedCallsBackAtOnce() {
  let rig = MonitorRig(settings: Sample.settingsWithoutDevicepull)
  var answered = 0
  rig.monitor.refresh(.devicepull) { answered += 1 }
  #expect(answered == 1)
  #expect(rig.runner.commands.isEmpty)
}

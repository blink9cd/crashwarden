import Foundation
import MenubarKitCore
import Testing

@testable import MenubarCore

/// launchctl print's answer with `state` as its service's state, and a nested section
/// whose own state line differs, as a real answer's endpoints carry.
private func printed(_ state: String) -> CommandOutcome {
  let text = """
    gui/501/local.devicepull = {
    \tactive count = 1
    \tstate = \(state)
    \tendpoints = {
    \t\tstate = active
    \t}
    }
    """
  return .exited(code: 0, output: Data(text.utf8))
}

/// A successful kickstart.
private let started = CommandOutcome.exited(code: 0, output: Data())

/// A check over a fake runner and clock, with the line each finished check gave.
@MainActor
private final class Rig {
  let runner = FakeRunner()
  let clock = FakeClock()
  lazy var check = CheckNow(
    uid: 501, runner: runner, clock: clock,
    begin: { [weak self] in self?.activity.append("begin") },
    end: { [weak self] in self?.activity.append("end") })
  /// Each finished check's failure line, nil for a check that worked.
  var lines: [String?] = []
  /// Each begin and end of the activity, in order.
  var activity: [String] = []

  /// Start a check, recording its line when it ends; whether it started.
  @discardableResult
  func start(pullDevices: Bool) -> Bool {
    check.start(pullDevices: pullDevices) { [weak self] line in self?.lines.append(line) }
  }

  /// Each command run, as its argument line.
  var argumentLines: [String] {
    runner.commands.map { $0.arguments.joined(separator: " ") }
  }
}

@Test func thePullCommandsGoToDevicepullsAgentThroughLaunchctl() {
  let kickstart = CheckCommands.pullCommand(uid: 501)
  #expect(kickstart.executable == "/bin/launchctl")
  #expect(kickstart.arguments == ["kickstart", "gui/501/local.devicepull"])
  #expect(kickstart.timeoutSeconds == 10)
  let print = CheckCommands.printCommand(uid: 501)
  #expect(print.executable == "/bin/launchctl")
  #expect(print.arguments == ["print", "gui/501/local.devicepull"])
  #expect(print.timeoutSeconds == 10)
}

@Test func theServiceIsRunningOnlyWhenItsOwnStateLineSaysSo() {
  #expect(CheckCommands.isRunning(printed("running")))
  #expect(!CheckCommands.isRunning(printed("not running")))
  #expect(!CheckCommands.isRunning(.exited(code: 0, output: Data("no state here".utf8))))
  #expect(!CheckCommands.isRunning(.exited(code: 0, output: Data([0xFF, 0xFE]))))
  #expect(!CheckCommands.isRunning(.exited(code: 113, output: Data("\tstate = running".utf8))))
  #expect(!CheckCommands.isRunning(.timedOut))
}

@MainActor
@Test func withoutAPullTheCheckStartsTheAlertAgentAlone() {
  let rig = Rig()
  #expect(rig.start(pullDevices: false))
  #expect(rig.check.isRunning)
  #expect(rig.argumentLines == ["kickstart gui/501/local.crashsieve.alert"])
  rig.runner.answer(containing: "crashsieve", with: started)
  #expect(rig.lines == [nil])
  #expect(!rig.check.isRunning)
}

@MainActor
@Test func aPullRunsFirstAndIsWaitedForEveryTwoSeconds() {
  let rig = Rig()
  rig.start(pullDevices: true)
  rig.runner.answer(containing: "kickstart gui/501/local.devicepull", with: started)
  rig.runner.answer(containing: "print", with: printed("running"))
  #expect(rig.runner.pendingCount == 0)
  rig.clock.advance(by: 1.9)
  #expect(rig.runner.pendingCount == 0)
  rig.clock.advance(by: 0.1)
  rig.runner.answer(containing: "print", with: printed("not running"))
  #expect(
    rig.argumentLines == [
      "kickstart gui/501/local.devicepull", "print gui/501/local.devicepull",
      "print gui/501/local.devicepull", "kickstart gui/501/local.crashsieve.alert",
    ])
  #expect(rig.clock.onceDelays == [CheckNow.pollSeconds])
  #expect(rig.check.isRunning)
  rig.runner.answer(containing: "crashsieve", with: started)
  #expect(rig.lines == [nil])
}

@MainActor
@Test func aFailedPullKickstartStillStartsTheAlertAgentAndIsTheLine() {
  let rig = Rig()
  rig.start(pullDevices: true)
  rig.runner.answer(containing: "devicepull", with: .exited(code: 113, output: Data()))
  rig.runner.answer(containing: "crashsieve", with: started)
  #expect(rig.lines == ["Check for new crashes failed: the device pull: launchctl exited 113"])
}

@MainActor
@Test func theAlertAgentsFailureWinsOverThePulls() {
  let rig = Rig()
  rig.start(pullDevices: true)
  rig.runner.answer(containing: "devicepull", with: .exited(code: 113, output: Data()))
  rig.runner.answer(containing: "crashsieve", with: .timedOut)
  #expect(rig.lines == ["Check for new crashes failed: the alert agent: launchctl timed out"])
}

@MainActor
@Test func aPrintThatAnswersWithoutRunningEndsTheWaitWithoutALine() {
  for outcome in [CommandOutcome.exited(code: 113, output: Data()), printed("not running")] {
    let rig = Rig()
    rig.start(pullDevices: true)
    rig.runner.answer(containing: "kickstart gui/501/local.devicepull", with: started)
    rig.runner.answer(containing: "print", with: outcome)
    rig.runner.answer(containing: "crashsieve", with: started)
    #expect(rig.lines == [nil])
  }
}

@MainActor
@Test(arguments: [
  (CommandOutcome.timedOut, "Check for new crashes failed: the device pull: launchctl timed out"),
  (
    CommandOutcome.couldNotStart("no such file"),
    "Check for new crashes failed: the device pull: launchctl could not start: no such file"
  ),
])
func aPrintThatNeverAnsweredIsThePullsFailure(outcome: CommandOutcome, line: String) {
  let rig = Rig()
  rig.start(pullDevices: true)
  rig.runner.answer(containing: "kickstart gui/501/local.devicepull", with: started)
  rig.runner.answer(containing: "print", with: outcome)
  #expect(rig.argumentLines.last == "kickstart gui/501/local.crashsieve.alert")
  rig.runner.answer(containing: "crashsieve", with: started)
  #expect(rig.lines == [line])
}

// MARK: The activity held through a check

@MainActor
@Test func theActivityIsHeldFromTheStartToTheEndOfAWholeChain() {
  let rig = Rig()
  rig.start(pullDevices: true)
  #expect(rig.activity == ["begin"])
  rig.runner.answer(containing: "kickstart gui/501/local.devicepull", with: started)
  rig.runner.answer(containing: "print", with: printed("running"))
  // Held through the wait between two prints, when no command runs.
  #expect(rig.activity == ["begin"])
  rig.clock.advance(by: CheckNow.pollSeconds)
  rig.runner.answer(containing: "print", with: printed("not running"))
  #expect(rig.activity == ["begin"])
  rig.runner.answer(containing: "crashsieve", with: started)
  #expect(rig.activity == ["begin", "end"])
}

@MainActor
@Test(arguments: [true, false])
func theActivityEndsOnAFailedCheckToo(pullDevices: Bool) {
  let rig = Rig()
  rig.start(pullDevices: pullDevices)
  if pullDevices { rig.runner.answer(containing: "devicepull", with: .timedOut) }
  rig.runner.answer(containing: "crashsieve", with: .exited(code: 113, output: Data()))
  #expect(rig.activity == ["begin", "end"])
  #expect(rig.lines.count == 1)
}

@MainActor
@Test func aRefusedSecondClickTouchesNoActivity() {
  let rig = Rig()
  rig.start(pullDevices: false)
  rig.start(pullDevices: false)
  #expect(rig.activity == ["begin"])
  rig.runner.answer(containing: "crashsieve", with: started)
  rig.start(pullDevices: false)
  #expect(rig.activity == ["begin", "end", "begin"])
}

@MainActor
@Test func theActivityEndsBeforeTheLineIsReported() {
  let rig = Rig()
  var heldAtReport: [String] = []
  rig.check.start(pullDevices: false) { _ in heldAtReport = rig.activity }
  rig.runner.answer(containing: "crashsieve", with: started)
  #expect(heldAtReport == ["begin", "end"])
}

@MainActor
@Test func aPullStillRunningAfterFiveMinutesIsTheLineAndTheAlertAgentStarts() {
  let rig = Rig()
  rig.start(pullDevices: true)
  rig.runner.answer(containing: "kickstart gui/501/local.devicepull", with: started)
  var polls = 0
  while !rig.argumentLines.contains("kickstart gui/501/local.crashsieve.alert") {
    rig.runner.answer(containing: "print", with: printed("running"))
    polls += 1
    rig.clock.advance(by: CheckNow.pollSeconds)
  }
  // One poll at once, then one every two seconds up to the five minutes, and none past.
  #expect(polls == Int(CheckNow.maxWaitSeconds / CheckNow.pollSeconds) + 1)
  #expect(rig.clock.now <= CheckNow.maxWaitSeconds + CheckNow.pollSeconds)
  rig.runner.answer(containing: "crashsieve", with: started)
  #expect(rig.lines == ["Check for new crashes failed: the device pull took over 5 minutes"])
}

@MainActor
@Test func aSecondClickWhileACheckRunsStartsNothing() {
  let rig = Rig()
  rig.start(pullDevices: true)
  #expect(!rig.start(pullDevices: false))
  #expect(rig.runner.commands.count == 1)
  rig.runner.answer(containing: "devicepull", with: .timedOut)
  rig.runner.answer(containing: "crashsieve", with: started)
  #expect(rig.start(pullDevices: false))
  #expect(rig.lines.count == 1)
}

@MainActor
@Test func eachCheckStartsWithNoLineFromTheLast() {
  let rig = Rig()
  rig.start(pullDevices: true)
  rig.runner.answer(containing: "devicepull", with: .timedOut)
  rig.runner.answer(containing: "crashsieve", with: started)
  rig.start(pullDevices: false)
  rig.runner.answer(containing: "crashsieve", with: started)
  #expect(
    rig.lines == ["Check for new crashes failed: the device pull: launchctl timed out", nil])
}

@MainActor
@Test func aCheckOutlivingItsOwnerReportsNothing() {
  let runner = FakeRunner()
  var check: CheckNow? = CheckNow(
    uid: 501, runner: runner, clock: FakeClock(), begin: {}, end: {})
  var lines: [String?] = []
  check?.start(pullDevices: false) { lines.append($0) }
  check = nil
  runner.answer(containing: "crashsieve", with: started)
  #expect(lines.isEmpty)
}

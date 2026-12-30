import Foundation
import MenubarKitCore
import Testing

@testable import MenubarCore

/// launchctl print's answer with `state` as its service's state, the count of its runs and how
/// the last ended, and a nested section whose own lines differ, as a real answer's carry.
func printed(_ state: String, runs: Int = 4, last: String = "last exit code = 0")
  -> CommandOutcome
{
  let text = """
    gui/501/local.devicepull = {
    \tactive count = 1
    \tstate = \(state)
    \truns = \(runs)
    \t\(last)
    \tendpoints = {
    \t\tstate = active
    \t\tlast exit code = 9
    \t}
    }
    """
  return .exited(code: 0, output: Data(text.utf8))
}

/// The answer before the kickstart: one run fewer than `printed` gives after it.
let idleBefore = printed("not running", runs: 3)

/// A successful kickstart.
let started = CommandOutcome.exited(code: 0, output: Data())

/// A check over a fake runner and clock, with the line each finished check gave.
@MainActor
final class CheckRig {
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
    start(pullDevices ? [.devicePull, .alertAgent] : [.alertAgent])
  }

  /// Start a check of `steps`, recording its line when it ends; whether it started.
  @discardableResult
  func start(_ steps: [CheckStep]) -> Bool {
    check.start(steps) { [weak self] line in self?.lines.append(line) }
  }

  /// Answer the look at `label`'s agent before its kickstart with `before`, then the
  /// kickstart with `outcome`.
  func kick(
    _ label: String, _ outcome: CommandOutcome = started, before: CommandOutcome = idleBefore
  ) {
    if runner.isWaiting(containing: "print gui/501/\(label)") {
      runner.answer(containing: "print gui/501/\(label)", with: before)
    }
    runner.answer(containing: "kickstart gui/501/\(label)", with: outcome)
  }

  /// Answer the alert agent's kickstart, then a print saying its run has ended.
  func endAlerts() {
    kick("local.crashsieve.alert")
    runner.answer(containing: "print gui/501/local.crashsieve.alert", with: printed("not running"))
  }

  /// Each command run, as its argument line.
  var argumentLines: [String] {
    runner.commands.map { $0.arguments.joined(separator: " ") }
  }
}

@Test func thePullCommandsGoToDevicepullsAgentThroughLaunchctl() {
  let kickstart = CheckCommands.startCommand(.devicePull, uid: 501)
  #expect(kickstart.executable == "/bin/launchctl")
  #expect(kickstart.arguments == ["kickstart", "gui/501/local.devicepull"])
  #expect(kickstart.timeoutSeconds == 60)
  let print = CheckCommands.printCommand(.devicePull, uid: 501)
  #expect(print.executable == "/bin/launchctl")
  #expect(print.arguments == ["print", "gui/501/local.devicepull"])
  #expect(print.timeoutSeconds == 60)
}

/// A print that exited 0 without the service's own state line: its nested section's is not it.
private let stateless = CommandOutcome.exited(
  code: 0, output: Data("\tactive count = 1\n\tendpoints = {\n\t\tstate = not running\n\t}".utf8))

@Test(arguments: ["running", "xpcproxy", "spawn scheduled"])
func aServiceWithAProcessOrOneOnItsWayIsRunning(state: String) {
  #expect(CheckCommands.isRunning(printed(state)) == true)
}

@Test func onlyNotRunningOrAnAbsentServiceIsKnownToHaveEnded() {
  #expect(CheckCommands.isRunning(printed("not running")) == false)
  #expect(CheckCommands.isRunning(.exited(code: 113, output: Data())) == false)
}

@Test(arguments: [
  printed("a new word"), stateless, .exited(code: 0, output: Data([0xFF, 0xFE])),
  .exited(code: 5, output: Data("\tstate = not running".utf8)), .timedOut,
])
func anyOtherAnswerLeavesTheServicesStateUnknown(outcome: CommandOutcome) {
  #expect(CheckCommands.isRunning(outcome) == nil)
}

@MainActor
@Test func withoutAPullTheCheckStartsTheAlertAgentAlone() {
  let rig = CheckRig()
  #expect(rig.start(pullDevices: false))
  #expect(rig.check.isRunning)
  rig.endAlerts()
  #expect(
    rig.argumentLines == [
      "print gui/501/local.crashsieve.alert", "kickstart gui/501/local.crashsieve.alert",
      "print gui/501/local.crashsieve.alert",
    ])
  #expect(rig.lines == [nil])
  #expect(!rig.check.isRunning)
}

@MainActor
@Test func aPullRunsFirstAndIsWaitedForEveryTwoSeconds() {
  let rig = CheckRig()
  rig.start(pullDevices: true)
  rig.kick("local.devicepull")
  rig.runner.answer(containing: "print", with: printed("running"))
  #expect(rig.runner.pendingCount == 0)
  rig.clock.advance(by: 1.9)
  #expect(rig.runner.pendingCount == 0)
  rig.clock.advance(by: 0.1)
  rig.runner.answer(containing: "print", with: printed("not running"))
  #expect(
    rig.argumentLines == [
      "print gui/501/local.devicepull", "kickstart gui/501/local.devicepull",
      "print gui/501/local.devicepull", "print gui/501/local.devicepull",
      "print gui/501/local.crashsieve.alert",
    ])
  #expect(rig.clock.onceDelays == [CheckNow.pollSeconds])
  #expect(rig.check.isRunning)
  rig.endAlerts()
  #expect(rig.lines == [nil])
}

@MainActor
@Test func aFailedPullKickstartStillStartsTheAlertAgentAndIsTheLine() {
  let rig = CheckRig()
  rig.start(pullDevices: true)
  rig.kick("local.devicepull", .exited(code: 113, output: Data()))
  rig.endAlerts()
  #expect(rig.lines == ["Check for new crashes failed: the device pull: launchctl exited 113"])
}

@MainActor
@Test func theAlertAgentsFailureWinsOverThePulls() {
  let rig = CheckRig()
  rig.start(pullDevices: true)
  rig.kick("local.devicepull", .exited(code: 113, output: Data()))
  rig.kick("local.crashsieve.alert", .exited(code: 5, output: Data()))
  #expect(rig.lines == ["Check for new crashes failed: the alert agent: launchctl exited 5"])
}

@MainActor
@Test func aPrintThatSaysThePullEndedEndsTheWaitWithoutALine() {
  for outcome in [CommandOutcome.exited(code: 113, output: Data()), printed("not running")] {
    let rig = CheckRig()
    rig.start(pullDevices: true)
    rig.kick("local.devicepull")
    rig.runner.answer(containing: "print", with: outcome)
    rig.endAlerts()
    #expect(rig.lines == [nil])
  }
}

@MainActor
@Test(arguments: [
  printed("xpcproxy"), printed("spawn scheduled"), printed("a new word"), stateless,
  .exited(code: 5, output: Data()), .timedOut,
])
func aPullNotKnownToHaveEndedIsAskedAboutAgain(outcome: CommandOutcome) {
  let rig = CheckRig()
  rig.start(pullDevices: true)
  rig.kick("local.devicepull")
  rig.runner.answer(containing: "print", with: outcome)
  #expect(rig.argumentLines.last == "print gui/501/local.devicepull")
  rig.clock.advance(by: CheckNow.pollSeconds)
  rig.runner.answer(containing: "print", with: printed("not running"))
  #expect(rig.argumentLines.last == "print gui/501/local.crashsieve.alert")
  rig.endAlerts()
  #expect(rig.lines == [nil])
}

@MainActor
@Test func aPrintThatCouldNotStartIsThePullsFailure() {
  let rig = CheckRig()
  rig.start(pullDevices: true)
  rig.kick("local.devicepull")
  rig.runner.answer(containing: "print", with: .couldNotStart("no such file"))
  #expect(rig.argumentLines.last == "print gui/501/local.crashsieve.alert")
  rig.endAlerts()
  #expect(
    rig.lines == [
      "Check for new crashes failed: the device pull: launchctl could not start: no such file"
    ])
}

// MARK: The activity held through a check

@MainActor
@Test func theActivityIsHeldFromTheStartToTheEndOfAWholeChain() {
  let rig = CheckRig()
  rig.start(pullDevices: true)
  #expect(rig.activity == ["begin"])
  rig.kick("local.devicepull")
  rig.runner.answer(containing: "print", with: printed("running"))
  // Held through the wait between two prints, when no command runs.
  #expect(rig.activity == ["begin"])
  rig.clock.advance(by: CheckNow.pollSeconds)
  rig.runner.answer(containing: "print", with: printed("not running"))
  #expect(rig.activity == ["begin"])
  rig.endAlerts()
  #expect(rig.activity == ["begin", "end"])
}

@MainActor
@Test(arguments: [true, false])
func theActivityEndsOnAFailedCheckToo(pullDevices: Bool) {
  let rig = CheckRig()
  rig.start(pullDevices: pullDevices)
  if pullDevices { rig.kick("local.devicepull", .couldNotStart("denied")) }
  rig.kick("local.crashsieve.alert", .exited(code: 113, output: Data()))
  #expect(rig.activity == ["begin", "end"])
  #expect(rig.lines.count == 1)
}

@MainActor
@Test func aRefusedSecondClickTouchesNoActivity() {
  let rig = CheckRig()
  rig.start(pullDevices: false)
  rig.start(pullDevices: false)
  #expect(rig.activity == ["begin"])
  rig.endAlerts()
  rig.start(pullDevices: false)
  #expect(rig.activity == ["begin", "end", "begin"])
}

@MainActor
@Test func theActivityEndsBeforeTheLineIsReported() {
  let rig = CheckRig()
  var heldAtReport: [String] = []
  rig.check.start([.alertAgent]) { _ in heldAtReport = rig.activity }
  rig.endAlerts()
  #expect(heldAtReport == ["begin", "end"])
}

@MainActor
@Test func aSecondClickWhileACheckRunsStartsNothing() {
  let rig = CheckRig()
  rig.start(pullDevices: true)
  #expect(!rig.start(pullDevices: false))
  #expect(rig.runner.commands.count == 1)
  rig.kick("local.devicepull", .exited(code: 113, output: Data()))
  rig.endAlerts()
  #expect(rig.start(pullDevices: false))
  #expect(rig.lines.count == 1)
}

@MainActor
@Test func eachCheckStartsWithNoLineFromTheLast() {
  let rig = CheckRig()
  rig.start(pullDevices: true)
  rig.kick("local.devicepull", .exited(code: 113, output: Data()))
  rig.endAlerts()
  rig.start(pullDevices: false)
  rig.endAlerts()
  #expect(
    rig.lines == ["Check for new crashes failed: the device pull: launchctl exited 113", nil])
}

@MainActor
@Test(arguments: [true, false])
func aCheckOutlivingItsOwnerReportsNothing(looked: Bool) {
  let runner = FakeRunner()
  var check: CheckNow? = CheckNow(
    uid: 501, runner: runner, clock: FakeClock(), begin: {}, end: {})
  var lines: [String?] = []
  check?.start([.alertAgent]) { lines.append($0) }
  if looked { runner.answer(containing: "print", with: idleBefore) }
  check = nil
  runner.answer(containing: "crashsieve", with: started)
  #expect(lines.isEmpty)
  #expect(runner.pendingCount == 0)
}

// MARK: Every step is started and waited for

@MainActor
@Test func crashkeepRunsBetweenThePullAndTheAlertsEachWaitedFor() {
  let rig = CheckRig()
  rig.start([.devicePull, .crashkeep, .alertAgent])
  for label in ["local.devicepull", "local.crashkeep", "local.crashsieve.alert"] {
    #expect(rig.argumentLines.last == "print gui/501/\(label)")
    rig.kick(label)
    rig.runner.answer(containing: "print gui/501/\(label)", with: printed("running"))
    #expect(rig.check.isRunning)
    rig.clock.advance(by: CheckNow.pollSeconds)
    rig.runner.answer(containing: "print gui/501/\(label)", with: printed("not running"))
  }
  #expect(rig.lines == [nil])
  #expect(!rig.check.isRunning)
  #expect(!rig.argumentLines.contains { $0.contains("-k ") })
}

@MainActor
@Test func theFirstFailedStepIsTheLineAndTheRestStillRun() {
  let rig = CheckRig()
  rig.start([.devicePull, .crashkeep, .alertAgent])
  rig.kick("local.devicepull", .exited(code: 5, output: Data()))
  rig.kick("local.crashkeep", .exited(code: 113, output: Data()))
  rig.endAlerts()
  #expect(rig.lines == ["Check for new crashes failed: the device pull: launchctl exited 5"])
}

@MainActor
@Test func aCrashkeepThatCannotStartIsNamed() {
  let rig = CheckRig()
  rig.start([.crashkeep, .alertAgent])
  rig.kick("local.crashkeep", .exited(code: 113, output: Data()))
  rig.endAlerts()
  #expect(rig.lines == ["Check for new crashes failed: crashkeep: launchctl exited 113"])
}

@Test func aCheckStartsOnlyWhatIsSwitchedOnAndAnswers() {
  #expect(Sample.board().checkSteps == [.devicePull, .crashkeep, .alertAgent])
  #expect(Sample.board(off: [.crashkeep]).checkSteps == [.devicePull, .alertAgent])
  #expect(Sample.board(off: [.devicepull]).checkSteps == [.crashkeep, .alertAgent])
  // A tool that has not answered may not even be installed.
  #expect(HealthBoard().checkSteps == [.alertAgent])
}

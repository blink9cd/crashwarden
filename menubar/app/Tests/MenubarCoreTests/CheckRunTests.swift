import Foundation
import MenubarKitCore
import Testing

@testable import MenubarCore

// What a check says of each run it started: how the run ended, and one that goes on past the
// wait. Its line is a failure only when something failed.

private let pull = "local.devicepull"
private let neverLaunched = "last exit code = 78: EX_CONFIG"

/// The line of a check whose device pull was `before` the kickstart, which ended as `kicked`,
/// and is `after` it, and whose alerts went well.
@MainActor
private func line(
  before: CommandOutcome = idleBefore, kicked: CommandOutcome = started,
  after: [CommandOutcome]
) -> String? {
  let rig = CheckRig()
  rig.start(pullDevices: true)
  rig.kick(pull, kicked, before: before)
  for outcome in after {
    rig.runner.answer(containing: "print gui/501/\(pull)", with: outcome)
    rig.clock.advance(by: CheckNow.pollSeconds)
  }
  rig.endAlerts()
  #expect(rig.lines.count == 1)
  return rig.lines.first ?? nil
}

private func failed(_ reason: String) -> String {
  "Check for new crashes failed: the device pull: \(reason)"
}

@MainActor
@Test func aRunThatNeverLaunchedIsTheStepsFailure() {
  let ended = printed("not running", last: neverLaunched)
  #expect(line(after: [ended]) == failed("its run exited 78"))
  // The run before failed the same way, and this one is known by the count of runs.
  let before = printed("not running", runs: 3, last: neverLaunched)
  #expect(line(before: before, after: [ended]) == failed("its run exited 78"))
}

@MainActor
@Test func aRunEndedByASignalIsTheStepsFailure() {
  let killed = printed("not running", last: "last terminating signal = Killed: 9")
  #expect(line(after: [killed]) == failed("its run was ended by a signal, Killed: 9"))
}

@MainActor
@Test func anExitFromARunBeforeTheCheckIsNotThisRuns() {
  // Its run goes on, then ends well: the 78 printed meanwhile is the last run's.
  let before = printed("not running", runs: 3, last: neverLaunched)
  let going = printed("running", last: neverLaunched)
  #expect(line(before: before, after: [going, printed("not running")]) == nil)
  // With no count to tell the runs apart, nobody can say whose exit it is.
  let countless = CommandOutcome.exited(
    code: 0, output: Data("\tstate = not running\n\t\(neverLaunched)\n".utf8))
  #expect(line(before: countless, after: [countless]) == nil)
  #expect(line(before: .timedOut, after: [countless, countless]) == nil)
}

@MainActor
@Test func aFirstIdlePrintAfterALookThatTimedOutEndsNothing() {
  // It may be from before the run: what comes after it is what tells.
  let stale = printed("not running", runs: 3, last: neverLaunched)
  let ended = printed("not running", runs: 4, last: "last exit code = 1")
  #expect(
    line(before: .timedOut, after: [stale, printed("running"), ended]) == failed("its run exited 1")
  )
  #expect(line(before: .timedOut, after: [stale, stale, ended]) == failed("its run exited 1"))
  #expect(line(before: .timedOut, after: [stale, printed("not running")]) == nil)
}

@MainActor
@Test func aRunAlreadyGoingIsTheOneWaitedFor() {
  let before = printed("running", runs: 4, last: "last exit code = 0")
  let ended = printed("not running", runs: 4, last: "last exit code = 1")
  #expect(line(before: before, after: [ended]) == failed("its run exited 1"))
}

@MainActor
@Test func aChangedExitIsThisRunsWithNoCount() {
  let print = { (code: String) in
    CommandOutcome.exited(
      code: 0, output: Data("\tstate = not running\n\tlast exit code = \(code)\n".utf8))
  }
  #expect(line(before: print("0"), after: [print("78")]) == failed("its run exited 78"))
  #expect(line(before: print("(never exited)"), after: [print("0")]) == nil)
}

@MainActor
@Test func aKickstartThatTimedOutIsWaitedForAsAnyOther() {
  #expect(line(kicked: .timedOut, after: [printed("running"), printed("not running")]) == nil)
  // launchd has yet to act on it: the old run's exit is not its own.
  let before = printed("not running", runs: 3, last: neverLaunched)
  #expect(
    line(before: before, kicked: .timedOut, after: [before, before, printed("not running")])
      == nil)
}

@MainActor
@Test func aKickstartThatTimedOutOverNoAgentIsTheStepsFailure() {
  let absent = CommandOutcome.exited(code: 113, output: Data())
  #expect(
    line(before: absent, kicked: .timedOut, after: [absent]) == failed("launchctl exited 113"))
}

// MARK: Past five minutes

/// A check of `steps` whose first step, `label`, is kicked as `kicked` and answers `outcome`
/// until the check goes past it; how many polls that took.
@MainActor
private func outlast(
  _ rig: CheckRig, _ label: String, before: CommandOutcome = idleBefore,
  kicked: CommandOutcome = started, _ outcome: CommandOutcome
) -> Int {
  rig.kick(label, kicked, before: before)
  let start = rig.clock.now
  var polls = 0
  while rig.runner.isWaiting(containing: "print gui/501/\(label)") {
    rig.runner.answer(containing: "print gui/501/\(label)", with: outcome)
    polls += 1
    rig.clock.advance(by: CheckNow.pollSeconds)
  }
  #expect(rig.clock.now - start <= CheckNow.maxWaitSeconds + CheckNow.pollSeconds)
  return polls
}

/// One poll at once, then one every two seconds up to the five minutes, and none past.
private let allPolls = Int(CheckNow.maxWaitSeconds / CheckNow.pollSeconds) + 1

@MainActor
@Test(arguments: [
  (printed("running"), "the device pull is still running after 5 minutes"),
  (printed("xpcproxy"), "the device pull is still running after 5 minutes"),
  (.timedOut, "launchd has not said in 5 minutes whether the device pull ended"),
  (printed("a new word"), "launchd has not said in 5 minutes whether the device pull ended"),
])
func aPullPastFiveMinutesIsNoFailureAndTheAlertsStart(outcome: CommandOutcome, words: String) {
  let rig = CheckRig()
  rig.start(pullDevices: true)
  #expect(outlast(rig, pull, outcome) == allPolls)
  rig.endAlerts()
  #expect(rig.lines == ["Check for new crashes: \(words)"])
}

@MainActor
@Test func aPullNotSeenToStartInFiveMinutesSaysSo() {
  // Accepted and never started is a failure; not known to be accepted is only slow.
  let accepted = CheckRig()
  accepted.start(pullDevices: true)
  #expect(outlast(accepted, pull, idleBefore) == allPolls)
  accepted.endAlerts()
  #expect(accepted.lines == [failed("launchd did not start it")])
  let slow = CheckRig()
  slow.start(pullDevices: true)
  #expect(outlast(slow, pull, kicked: .timedOut, idleBefore) == allPolls)
  slow.endAlerts()
  #expect(
    slow.lines == ["Check for new crashes: launchd has not started the device pull in 5 minutes"])
}

@MainActor
@Test func aRunNobodyCanTellEndedIsNoFailure() {
  // The look timed out, and launchd says idle ever since: it ended at once, or never began.
  let rig = CheckRig()
  rig.start(pullDevices: true)
  #expect(outlast(rig, pull, before: .timedOut, idleBefore) == allPolls)
  rig.endAlerts()
  let words = "launchd has not said in 5 minutes whether the device pull ended"
  #expect(rig.lines == ["Check for new crashes: \(words)"])
}

@MainActor
@Test func theFiveMinutesStartAgainForEachStep() {
  let rig = CheckRig()
  rig.start([.devicePull, .crashkeep, .alertAgent])
  #expect(outlast(rig, pull, printed("running")) == allPolls)
  #expect(outlast(rig, "local.crashkeep", printed("running")) == allPolls)
  #expect(outlast(rig, "local.crashsieve.alert", printed("running")) == allPolls)
  // The first is the line.
  #expect(
    rig.lines == ["Check for new crashes: the device pull is still running after 5 minutes"])
}

@MainActor
@Test func aRealFailureIsNeverBehindAStepStillRunning() {
  let rig = CheckRig()
  rig.start([.devicePull, .crashkeep, .alertAgent])
  _ = outlast(rig, pull, printed("running"))
  rig.kick("local.crashkeep")
  rig.runner.answer(
    containing: "print gui/501/local.crashkeep",
    with: printed("not running", last: "last exit code = 1"))
  rig.endAlerts()
  #expect(rig.lines == ["Check for new crashes failed: crashkeep: its run exited 1"])
}

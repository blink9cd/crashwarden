import Foundation
import Testing

import enum MenubarKitCore.CommandOutcome
import let MenubarKitCore.agentSwitchLimitSeconds
import let MenubarKitCore.defaultPatienceSeconds

@testable import MenubarCore

// A slow status command says nothing about its tool: the row keeps its last answer, good or
// bad, and only an hour awake without one lights the dot.

/// A configured app over fakes whose wall clock starts at an invented 9:00 AM and moves with
/// the fake clock.
@MainActor
private struct SlowRig {
  let runner = FakeRunner()
  let clock = FakeClock()
  let controller: MenubarController

  init() {
    let files = FakeFileReader()
    files.files["/opt/sample/state/waiting.json"] = .data(
      Sample.waiting(total: "0", rows: [], built: "\"1970-01-01T08:00:00+00:00\""))
    let clock = clock
    controller = MenubarController(
      settings: .loaded(Sample.settings()), runner: runner, clock: clock, files: files,
      uid: 501, wallClock: { Date(timeIntervalSince1970: 9 * 3600 + clock.now) },
      calendar: Sample.calendar, store: FakeAcknowledgmentStore())
    controller.start()
  }

  /// The menu as shown now.
  var menu: MenuModel { controller.menu(version: "0.1.0") }

  /// `tool`'s line in the menu.
  func line(_ tool: Tool) -> HealthLine? {
    menu.health.first { $0.name == tool.rawValue }
  }

  /// Answer `tool`'s running command with `outcome`.
  func answer(_ tool: Tool, _ outcome: CommandOutcome) {
    runner.answer(containing: "\(tool.rawValue).py", with: outcome)
  }

  /// Let `seconds` pass, then answer `tool`'s next command with `outcome`.
  func later(_ seconds: Double, _ tool: Tool, _ outcome: CommandOutcome) {
    clock.advance(by: seconds)
    answer(tool, outcome)
  }

  /// Show a bad answer from `tool`: the first is held, so the recheck repeats it.
  func showBad(_ tool: Tool) {
    answer(tool, answered(tool, 1, "copy is stuck"))
    later(HealthMonitor.recheckSeconds, tool, answered(tool, 1, "copy is stuck"))
  }
}

/// An answer from `tool` with exit `code`.
private func answered(
  _ tool: Tool, _ code: Int, _ summary: String = "healthy", verdict: String? = nil,
  rows: [[String]] = [["archived", "12"]]
) -> CommandOutcome {
  .exited(
    code: Int32(code),
    output: Sample.status(
      tool.rawValue, exit: code, summary: summary, verdict: verdict, rows: rows))
}

/// Both ways `tool`'s check is slow: the app's limit ends it, or its own answer says so.
private func slow(_ tool: Tool) -> [CommandOutcome] {
  [.timedOut, answered(tool, 75, "launchd did not answer in time")]
}

@Test func theLimitsOutlastWhatTheyHold() {
  #expect(StatusCommands.timeoutSeconds == 120)
  #expect(CheckCommands.timeoutSeconds == 60)
  #expect(SettingsCommands.timeoutSeconds == agentSwitchLimitSeconds)
}

@MainActor
@Test func aSlowCheckKeepsAGoodAnswerWithItsTimeAndNoDot() {
  for outcome in slow(.crashkeep) {
    let rig = SlowRig()
    rig.answer(.crashkeep, answered(.crashkeep, 0))
    rig.later(60, .crashkeep, outcome)
    #expect(rig.line(.crashkeep)?.light == .good)
    #expect(rig.line(.crashkeep)?.detail == "healthy, as of 9:00 AM")
    #expect(rig.controller.barState.dot == nil)
    #expect(rig.clock.onceDelays.isEmpty)  // slowness asks for no recheck
  }
}

@MainActor
@Test func aSlowCheckKeepsAFailureAndItsDot() {
  let rig = SlowRig()
  rig.showBad(.devicepull)
  rig.later(55, .devicepull, .timedOut)
  #expect(rig.line(.devicepull)?.light == .attention)
  #expect(rig.line(.devicepull)?.detail == "copy is stuck, as of 9:00 AM")
}

@MainActor
@Test func aSlowRecheckShowsTheBadAnswerItWasToSettle() {
  let rig = SlowRig()
  rig.answer(.crashkeep, answered(.crashkeep, 1, "copy is stuck"))
  #expect(rig.line(.crashkeep)?.light == .waiting)
  rig.later(HealthMonitor.recheckSeconds, .crashkeep, .timedOut)
  #expect(rig.line(.crashkeep)?.light == .attention)
}

@Test func onlyATimeoutIsSlow() {
  for outcome in slow(.crashkeep) {
    #expect(HealthJudge.answer(for: .crashkeep, outcome: outcome) == nil)
  }
  // An exit of 75 whose output is no answer for this tool is a fault, not slowness.
  let garbled = CommandOutcome.exited(code: 75, output: Data("oops".utf8))
  #expect(HealthJudge.answer(for: .crashkeep, outcome: garbled)?.light == .unknown)
  #expect(HealthJudge.answer(for: .devicepull, outcome: slow(.crashkeep)[1])?.light == .unknown)
  let off = answered(.crashkeep, 75, "slow", verdict: "off")
  #expect(HealthJudge.answer(for: .crashkeep, outcome: off)?.light == .unknown)
}

@MainActor
@Test func aHeldAnswerTheAppCouldNotUseStillSaysWhy() {
  let rig = SlowRig()
  rig.answer(.crashkeep, .couldNotStart("no such file"))
  rig.later(HealthMonitor.recheckSeconds, .crashkeep, .couldNotStart("no such file"))
  rig.later(55, .crashkeep, .timedOut)
  #expect(rig.line(.crashkeep)?.light == .unknown)
  #expect(
    rig.line(.crashkeep)?.help
      == "the status command could not start: no such file; slow to answer, "
      + "so this is its last answer")
}

@MainActor
@Test func aCheckThatNeverAnsweredWaitsQuietly() {
  let rig = SlowRig()
  rig.answer(.crashkeep, .timedOut)
  #expect(
    rig.line(.crashkeep)
      == HealthLine(
        name: "crashkeep", light: .waiting, detail: "waiting to answer",
        help: "waiting to answer; slow to answer, and it has not answered yet"))
  #expect(rig.controller.barState.dot == nil)
  #expect(rig.clock.onceDelays.isEmpty)
}

@MainActor
@Test func anHourWithoutAnAnswerNeedsALook() {
  let rig = SlowRig()
  rig.answer(.crashkeep, answered(.crashkeep, 0))
  rig.later(defaultPatienceSeconds - 60, .crashkeep, .timedOut)
  #expect(rig.line(.crashkeep)?.light == .good)
  rig.later(60, .crashkeep, .timedOut)
  #expect(
    rig.line(.crashkeep)
      == HealthLine(
        name: "crashkeep", light: .attention, detail: "no answer for 1 h",
        help: "no answer for 1 h; it last answered at 9:00 AM", control: .acknowledge))
  #expect(rig.controller.barState.dot != nil)
  #expect(rig.menu.settings.agents.map(\.isOn) == [true])
  rig.later(60, .crashkeep, answered(.crashkeep, 0))
  #expect(rig.line(.crashkeep)?.light == .good)
  #expect(rig.line(.crashkeep)?.help == nil)
}

@MainActor
@Test func anOverdueFailureKeepsItsWords() {
  let rig = SlowRig()
  rig.showBad(.devicepull)
  rig.later(defaultPatienceSeconds, .devicepull, .timedOut)
  #expect(rig.line(.devicepull)?.light == .attention)
  #expect(rig.line(.devicepull)?.detail == "copy is stuck, no answer for 1 h")
  #expect(
    rig.line(.devicepull)?.help
      == "no answer for 1 h; it last answered at 9:00 AM: copy is stuck")
}

@MainActor
@Test func anHourOfWaitingNeedsALookToo() {
  let rig = SlowRig()
  rig.answer(.crashkeep, .timedOut)
  rig.later(2 * defaultPatienceSeconds, .crashkeep, .timedOut)
  #expect(rig.line(.crashkeep)?.light == .attention)
  #expect(
    rig.line(.crashkeep)?.help
      == "no answer for 2 h; it has not answered since the app started")
}

@MainActor
@Test func anOverdueSwitchedOffAgentIsStillSwitchedOff() {
  let rig = SlowRig()
  rig.answer(.crashsieve, answered(.crashsieve, 0, "switched off", verdict: "off"))
  rig.later(defaultPatienceSeconds, .crashsieve, .timedOut)
  #expect(rig.line(.crashsieve)?.light == .attention)
  #expect(rig.menu.disabledActions.contains(.check))
  #expect(rig.menu.settings.agents.map(\.isOn) == [false])
}

@MainActor
@Test func aSwitchedOffAgentStaysOffWhileItIsSlow() {
  let rig = SlowRig()
  rig.answer(.crashsieve, answered(.crashsieve, 0, "switched off", verdict: "off"))
  rig.later(60, .crashsieve, .timedOut)
  #expect(rig.line(.crashsieve)?.light == .off)
  #expect(rig.line(.crashsieve)?.detail == "switched off, as of 9:00 AM")
  #expect(rig.menu.disabledActions.contains(.check))
  #expect(rig.menu.settings.agents.map(\.isOn) == [false])
}

@MainActor
@Test func whatAHeldAnswerSaysElsewhereShowsItsTimeToo() {
  let rig = SlowRig()
  rig.answer(.crashkeep, answered(.crashkeep, 0, rows: [["saved", "3 of 9"]]))
  rig.answer(
    .devicepull, answered(.devicepull, 0, rows: [["last pull", "1970-01-01T08:15:00+00:00"]]))
  #expect(rig.menu.status.map(\.value) == ["8:00 AM", "8:15 AM", "3 of 9"])
  rig.clock.advance(by: 60)
  rig.answer(.crashkeep, .timedOut)
  rig.answer(.devicepull, .timedOut)
  #expect(
    rig.menu.status.map(\.value)
      == ["8:00 AM", "8:15 AM, as of 9:00 AM", "3 of 9, as of 9:00 AM"])
}

@MainActor
@Test func aSlowAnswerAfterASwitchIsNotTheAnswerItWaitsFor() {
  let rig = SlowRig()
  rig.answer(.crashkeep, answered(.crashkeep, 0))
  var shown = 0
  rig.controller.refresh(.crashkeep) { shown += 1 }
  rig.answer(.crashkeep, .timedOut)
  // The held answer predates the switch, so it would show the old position as the new one.
  #expect(shown == 0)
  rig.later(60, .crashkeep, answered(.crashkeep, 0, "switched off", verdict: "off"))
  #expect(shown == 1)
}

@MainActor
@Test func aCallerWaitingOnAnOverdueToolGetsOnlyARealAnswer() {
  let rig = SlowRig()
  rig.answer(.crashkeep, answered(.crashkeep, 0))
  rig.later(defaultPatienceSeconds, .crashkeep, .timedOut)
  #expect(rig.line(.crashkeep)?.light == .attention)
  // Switched off now, with the row already orange: the overdue row still holds the answer
  // from before, so no slow result may show it as the new position.
  var shown = 0
  rig.controller.refresh(.crashkeep) { shown += 1 }
  rig.answer(.crashkeep, .timedOut)
  rig.later(60, .crashkeep, .timedOut)
  #expect(shown == 0)
  rig.later(60, .crashkeep, answered(.crashkeep, 0, "switched off", verdict: "off"))
  #expect(shown == 1)
}

@MainActor
@Test func aCallerIsLetGoAfterItsOwnHourWithoutAnAnswer() {
  let rig = SlowRig()
  rig.answer(.crashkeep, .timedOut)
  rig.later(defaultPatienceSeconds, .crashkeep, .timedOut)
  var first = 0
  var second = 0
  rig.controller.refresh(.crashkeep) { first += 1 }
  rig.answer(.crashkeep, .timedOut)
  rig.later(60, .crashkeep, .timedOut)
  rig.controller.refresh(.crashkeep) { second += 1 }
  rig.answer(.crashkeep, .timedOut)
  rig.later(defaultPatienceSeconds - 120, .crashkeep, .timedOut)
  #expect((first, second) == (0, 0))
  // An hour after each call, so the later one waits longer, and once each.
  rig.later(60, .crashkeep, .timedOut)
  #expect((first, second) == (1, 0))
  rig.later(60, .crashkeep, .timedOut)
  #expect((first, second) == (1, 1))
}

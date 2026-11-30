import Foundation
import Testing

@testable import MenubarCore

/// A waiting row for `process` with `reports` reports, grown from `grewFrom` when given.
private func row(_ process: String, reports: Int = 2, grewFrom: Int? = nil) -> WaitingRow {
  WaitingRow(
    signature: "0123456789ab", process: process, reports: reports, grewFrom: grewFrom, last: nil)
}

/// A ready read of `total` waiting, listing `rows`.
private func ready(_ total: Int, _ rows: [WaitingRow]) -> WaitingRead {
  .ready(WaitingSnapshot(built: Sample.built, waitingTotal: total, rows: rows))
}

@Test func theTitleIsTheAppsNameAndTheVersionGiven() {
  let menu = MenuModel.build(
    version: "0.1.0", waiting: ready(0, []), board: HealthBoard(), settings: Sample.settings())
  #expect(menu.title == "Crashwarden")
  #expect(menu.version == "0.1.0")
  #expect(menu.actions == [.openSweepPage, .check, .settings, .quit])
  #expect(
    menu.actions.map(\.title) == [
      "Open crash report page", "Check for new crashes now", "Settings", "Quit",
    ])
  #expect(menu.healthHeader == "HEALTH")
}

@Test func nothingWaitingSaysSo() {
  let menu = MenuModel.build(
    version: "0.1.0", waiting: ready(0, []), board: HealthBoard(), settings: Sample.settings())
  #expect(menu.waitingHeader == "NEEDS TRIAGE  (0)")
  #expect(menu.waiting == .message("None"))
}

@Test func aFewRowsShowEachWithItsCountAndGrowth() {
  let menu = MenuModel.build(
    version: "0.1.0",
    waiting: ready(2, [row("SampleApp", reports: 4, grewFrom: 2), row("sampletool", reports: 1)]),
    board: HealthBoard(), settings: Sample.settings())
  #expect(menu.waitingHeader == "NEEDS TRIAGE  (2)")
  #expect(
    menu.waiting
      == .rows(
        [
          WaitingLine(
            signature: "0123456789ab", process: "SampleApp", reports: "4 crashes", grew: true),
          WaitingLine(
            signature: "0123456789ab", process: "sampletool", reports: "1 crash", grew: false),
        ], more: nil))
}

@Test func atMostFiveRowsShowThenTheRestAreCounted() {
  let rows = (1...20).map { row("SampleApp\($0)") }
  let menu = MenuModel.build(
    version: "0.1.0", waiting: ready(18, rows), board: HealthBoard(), settings: Sample.settings())
  guard case .rows(let lines, let more) = menu.waiting else {
    Issue.record("no rows")
    return
  }
  #expect(MenuModel.waitingRowLimit == 5)
  #expect(lines.map(\.process) == (1...5).map { "SampleApp\($0)" })
  #expect(more == "+13 more")
}

@Test func waitingCountedButNoneListedShowsOnlyTheMoreLine() {
  // Untriaged bursts are counted in the group but never listed.
  let menu = MenuModel.build(
    version: "0.1.0", waiting: ready(3, []), board: HealthBoard(), settings: Sample.settings())
  #expect(menu.waiting == .rows([], more: "+3 more"))
}

@Test func aFileThatCannotBeJudgedShowsTheReasonInPlaceOfRows() {
  let menu = MenuModel.build(
    version: "0.1.0", waiting: .unjudged("waiting.json is missing"), board: HealthBoard(),
    settings: Sample.settings())
  #expect(menu.waitingHeader == "NEEDS TRIAGE")
  #expect(menu.waiting == .message("waiting.json is missing"))
}

@Test func aStaleFileShowsItsReasonWhileTheAlertsAreOn() {
  let menu = MenuModel.build(
    version: "0.1.0", waiting: .stale(built: Sample.built), board: Sample.board(),
    settings: Sample.settings())
  #expect(menu.waitingHeader == "NEEDS TRIAGE")
  #expect(menu.waiting == .message("waiting.json is more than 26 hours old"))
  #expect(menu.disabledActions.isEmpty)
}

@Test func aStaleFileSaysTheAlertsAreSwitchedOffWhileTheyAre() {
  let menu = MenuModel.build(
    version: "0.1.0", waiting: .stale(built: Sample.built),
    board: Sample.board(off: [.crashsieve]), settings: Sample.settings())
  #expect(menu.waiting == .message("crashsieve alerts: switched off"))
  #expect(menu.waiting == .message(MenuText.alertsSwitchedOff))
}

@Test func theCheckIsDisabledWhileTheAlertsAreSwitchedOff() {
  // The Check action ends by starting the alert agent, which a switched-off agent must
  // not run.
  let off = MenuModel.build(
    version: "0.1.0", waiting: ready(0, []), board: Sample.board(off: [.crashsieve]),
    settings: Sample.settings())
  #expect(off.disabledActions == [.check])
  let otherOff = MenuModel.build(
    version: "0.1.0", waiting: ready(0, []), board: Sample.board(off: [.crashkeep]),
    settings: Sample.settings())
  #expect(otherOff.disabledActions.isEmpty)
  #expect(MenuModel.unconfigured(.missing, version: "0.1.0").disabledActions.isEmpty)
}

@Test func theCheckIsDisabledWhileOneRuns() {
  // A second click would start a second chain of kickstarts.
  let menu = MenuModel.build(
    version: "0.1.0", waiting: ready(0, []), board: Sample.board(), settings: Sample.settings())
  #expect(menu.checking(true).disabledActions == [.check])
  #expect(menu.checking(false) == menu)
}

@Test func eachActionHasItsSymbol() {
  #expect(
    MenuAction.allCases.map(\.symbol) == [
      "arrow.up.right.square", "arrow.clockwise", "gearshape", "power",
    ])
}

@Test func aDividerSitsAboveSettingsAndAboveQuit() {
  #expect(MenuAction.allCases.filter(\.dividerAbove) == [.settings, .quit])
}

@Test func aFileOtherwiseUnjudgedShowsItsReasonWhileTheAlertsAreOff() {
  let menu = MenuModel.build(
    version: "0.1.0", waiting: .unjudged("waiting.json is missing"),
    board: Sample.board(off: [.crashsieve]), settings: Sample.settings())
  #expect(menu.waiting == .message("waiting.json is missing"))
}

@Test func aSwitchedOffRowShowsItsNameOnly() {
  // Its hollow ring says off; VoiceOver reads the ring as MenuText.lightName(.off).
  let menu = MenuModel.build(
    version: "0.1.0", waiting: ready(0, []), board: Sample.board(off: [.crashkeep]),
    settings: Sample.settings())
  #expect(menu.health[0] == HealthLine(name: "crashkeep", light: .off, detail: "", problem: nil))
  #expect(menu.health[1].detail == "healthy")
}

@Test func healthRowsFollowTheBoard() {
  var board = HealthBoard(tools: [.crashkeep, .crashsieve])
  board.record(HealthJudge.row(for: .crashsieve, outcome: .timedOut))
  let menu = MenuModel.build(
    version: "0.1.0", waiting: ready(0, []), board: board, settings: Sample.settings())
  #expect(
    menu.health == [
      HealthLine(name: "crashkeep", light: .pending, detail: "checking", problem: nil),
      HealthLine(
        name: "crashsieve", light: .unknown, detail: "cannot judge",
        problem: "the status command timed out"),
    ])
}

@Test(arguments: [
  (
    SettingsProblem.missing,
    "Not set up yet: from crashwarden's folder, run python menubar/menubar.py --mode install"
  ),
  (
    .invalid("not the settings JSON"),
    "The settings could not be read: not the settings JSON. From crashwarden's folder, "
      + "run python menubar/menubar.py --mode install again."
  ),
])
func withoutSettingsTheMenuExplainsAndOffersQuit(problem: SettingsProblem, text: String) {
  let menu = MenuModel.unconfigured(problem, version: "0.1.0")
  #expect(menu.title == "Crashwarden")
  #expect(menu.version == "0.1.0")
  #expect(menu.waiting == .message(text))
  #expect(menu.health.isEmpty)
  #expect(menu.actions == [.quit])
}

import Foundation
import Testing

import enum MenubarKitCore.MenuWords
import enum MenubarKitCore.SectionFill
import enum MenubarKitCore.WhenEmpty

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
  #expect(menu.waitingHeader == "FINDINGS  (0)")
  #expect(menu.waiting == .message("None"))
}

@Test func aFewRowsShowEachWithItsCountAndGrowth() {
  let menu = MenuModel.build(
    version: "0.1.0",
    waiting: ready(2, [row("SampleApp", reports: 4, grewFrom: 2), row("sampletool", reports: 1)]),
    board: HealthBoard(), settings: Sample.settings())
  #expect(menu.waitingHeader == "FINDINGS  (2)")
  #expect(
    menu.waiting
      == .rows(
        [
          WaitingLine(
            signature: "0123456789ab", process: "SampleApp", reports: "4 crashes", grew: true),
          WaitingLine(
            signature: "0123456789ab", process: "sampletool", reports: "1 crash", grew: false),
        ], cut: 0))
}

@Test func atMostFiveRowsShowThenTheRestAreCounted() {
  let rows = (1...20).map { row("SampleApp\($0)") }
  let menu = MenuModel.build(
    version: "0.1.0", waiting: ready(18, rows), board: HealthBoard(), settings: Sample.settings())
  guard case .rows(let lines, let cut) = menu.waiting else {
    Issue.record("no rows")
    return
  }
  #expect(MenuModel.waitingRowLimit == 5)
  #expect(lines.map(\.process) == (1...5).map { "SampleApp\($0)" })
  // The kit's note words the rest, the rows only the crash report page shows.
  #expect(cut == 13)
  #expect(MenuWords.moreOnPage(cut) == "13 more on the page")
}

@Test func waitingCountedButNoneListedShowsOnlyTheMoreLine() {
  // Untriaged bursts are counted in the group but never listed.
  let menu = MenuModel.build(
    version: "0.1.0", waiting: ready(3, []), board: HealthBoard(), settings: Sample.settings())
  #expect(menu.waiting == .rows([], cut: 3))
}

@Test func theMenuCarriesTheCrashReportPageOnceItIsWritten() {
  let menu = MenuModel.build(
    version: "0.1.0", waiting: ready(0, []), board: HealthBoard(), settings: Sample.settings())
  #expect(menu.pageWritten(true).page == Sample.settings().pageFile)
}

@Test func aConfiguredPageNotYetWrittenIsNoPageYet() {
  // The action shows disabled with "no page yet" until the page file exists.
  let menu = MenuModel.build(
    version: "0.1.0", waiting: ready(0, []), board: HealthBoard(), settings: Sample.settings())
  #expect(menu.pageWritten(false).page == nil)
  #expect(menu.pageWritten(false).actions == menu.actions)
}

@Test func theCheckShowsCheckingWhileItRuns() {
  let menu = MenuModel.build(
    version: "0.1.0", waiting: ready(0, []), board: Sample.board(), settings: Sample.settings())
  #expect(MenuAction.allCases.compactMap(menu.trailingText(for:)).isEmpty)
  let running = menu.checking(true)
  #expect(running.trailingText(for: .check) == "Checking…")
  #expect(running.trailingText(for: .settings) == nil)
  #expect(running.trailingText(for: .openSweepPage) == nil)
}

@Test func theActionsFallIntoThreeGroupsSplitAboveSettingsAndQuit() {
  let menu = MenuModel.build(
    version: "0.1.0", waiting: ready(0, []), board: Sample.board(), settings: Sample.settings())
  #expect(menu.actionGroups == [[.openSweepPage, .check], [.settings], [.quit]])
  #expect(
    MenuModel.unconfigured(.missing, version: "0.1.0").actionGroups == [
      [.openSweepPage], [.settings], [.quit],
    ])
}

@Test func aFileThatCannotBeJudgedShowsTheReasonInPlaceOfRows() {
  let menu = MenuModel.build(
    version: "0.1.0", waiting: .unjudged("waiting.json is missing"), board: HealthBoard(),
    settings: Sample.settings())
  #expect(menu.waitingHeader == "FINDINGS")
  #expect(menu.waiting == .message("waiting.json is missing"))
}

@Test func aStaleFileShowsItsReasonWhileTheAlertsAreOn() {
  let menu = MenuModel.build(
    version: "0.1.0", waiting: .stale(built: Sample.built), board: Sample.board(),
    settings: Sample.settings())
  #expect(menu.waitingHeader == "FINDINGS")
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

@Test func eachActionHasItsSymbolAndShortcut() {
  #expect(
    MenuAction.allCases.map(\.symbol) == [
      "doc.text.magnifyingglass", "arrow.clockwise", "gearshape", "power",
    ])
  #expect(MenuAction.allCases.map(\.shortcut) == ["o", "r", ",", "q"])
}

@Test func aDividerSitsAboveSettingsAndQuit() {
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
func withoutSettingsTheMenuExplainsAndOffersSettingsAndQuit(
  problem: SettingsProblem, text: String
) {
  let menu = MenuModel.unconfigured(problem, version: "0.1.0")
  #expect(menu.title == "Crashwarden")
  #expect(menu.version == "0.1.0")
  #expect(menu.waiting == .message(text))
  #expect(menu.health.isEmpty)
  // The page action stays, shown disabled with "no page yet", never hidden, and
  // Settings stays visible with its switches disabled.
  #expect(menu.actions == [.openSweepPage, .settings, .quit])
  #expect(menu.page == nil)
  #expect(
    menu.settings.login == SwitchRow(id: .agent(.menubar), title: "Start at login", isOn: true))
  let offMenu = MenuModel.unconfigured(problem, version: "0.1.0", loginOn: false)
  #expect(offMenu.settings.login?.isOn == false)
}

/// FINDINGS: a message in place of rows is the section's empty state, drawn by the kit as
/// its `MessageLine` under the heading, so the heading never stands over nothing.
@Test(arguments: [
  ("None", ready(0, [])), ("waiting.json is missing", .unjudged("waiting.json is missing")),
])
func aMessageIsTheFindingsSectionsEmptyLine(text: String, read: WaitingRead) {
  let menu = MenuModel.build(
    version: "0.1.0", waiting: read, board: HealthBoard(), settings: Sample.settings())
  #expect(menu.waiting.isEmpty)
  #expect(
    SectionFill.decide(isEmpty: menu.waiting.isEmpty, whenEmpty: menu.waiting.whenEmpty)
      == .message(text))
}

@Test func rowsOrTheMoreLineFillTheFindingsSection() {
  let listed = MenuModel.build(
    version: "0.1.0", waiting: ready(1, [row("SampleApp")]), board: HealthBoard(),
    settings: Sample.settings())
  let onlyCounted = MenuModel.build(
    version: "0.1.0", waiting: ready(3, []), board: HealthBoard(), settings: Sample.settings())
  for menu in [listed, onlyCounted] {
    #expect(!menu.waiting.isEmpty)
    #expect(
      SectionFill.decide(isEmpty: menu.waiting.isEmpty, whenEmpty: menu.waiting.whenEmpty)
        == .content)
  }
}

@Test func aWaitingRowIsLitAsAFinding() {
  // A waiting signature is a finding, lit blue.
  #expect(WaitingLine.light == .finding)
}

@Test func statusAndHealthAreLeftOutWhenEmpty() {
  // STATUS is empty only when none of its rows has a value, whose reasons FINDINGS and
  // HEALTH already show; HEALTH only in the unconfigured menu, whose one line says why.
  #expect(MenuModel.statusWhenEmpty == WhenEmpty.hide)
  #expect(MenuModel.healthWhenEmpty == WhenEmpty.hide)
}

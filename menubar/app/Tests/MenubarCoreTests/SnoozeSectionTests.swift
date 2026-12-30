import Foundation
import MenubarKitCore
import Testing

@testable import MenubarCore

// The HEALTH section's device snoozes, read from devicepull's `snooze <id>` rows, the
// commands they run, and their state over a runner of the test's own: nothing here runs
// a process, so no snooze reaches a real state folder. Every id is invented.

/// devicepull's rows for two invented devices: an Apple TV snoozed, an iPhone stale.
private let twoDevices: [[String]] = [
  ["device AAAA1234", "on devicectl AppleTV"],
  ["device BBBB5678", "on idevicecrashreport"],
  ["last pull", "never"],
  ["snooze AAAA1234", "until 2021-03-13T07:08:00+00:00"],
  ["snooze BBBB5678", "stale"],
]

/// The rows the HEALTH section shows for `rows`, worded at the sample time.
private func snoozes(
  _ rows: [[String]], settings: MenubarSettings = Sample.settings()
) -> [SnoozeRow] {
  SnoozeSection.rows(
    board: Sample.board(devicepullRows: rows), settings: settings,
    at: WallTime(now: Sample.now, calendar: Sample.calendar))
}

@Test func eachSnoozeRowNamesItsDeviceAndStanding() {
  let rows = snoozes(twoDevices)
  #expect(rows.map(\.id) == ["AAAA1234", "BBBB5678"])
  #expect(rows[0].title == "AppleTV")
  #expect(rows[0].detail == "snoozed until Mar 13")
  #expect(rows[0].actions == SnoozeChoice.allCases.map(SnoozeAction.snooze) + [.unsnooze])
  #expect(rows[1].title == "\u{2026}5678 (idevicecrashreport)")
  #expect(rows[1].detail == MenuText.snoozeStale)
  #expect(rows[1].actions == SnoozeChoice.allCases.map(SnoozeAction.snooze))
}

@Test func aLapsedSnoozeOffersBothAndSaysItEnded() {
  let rows = snoozes([["snooze AAAA1234", "lapsed 2021-03-01T00:00:00+00:00"]])
  #expect(rows.count == 1)
  #expect(rows[0].detail == MenuText.snoozeLapsed)
  #expect(rows[0].actions.last == .unsnooze)
  // With no device row for it, the title is the end of its id alone.
  #expect(rows[0].title == "\u{2026}1234")
}

@Test func aSnoozeEndInAnotherZoneIsWordedInTheUsersOwn() {
  let rows = SnoozeSection.rows(
    board: Sample.board(devicepullRows: [["snooze AAAA1234", "until 2021-03-13T23:30:00+00:00"]]),
    settings: Sample.settings(),
    at: WallTime(now: Sample.now, calendar: Sample.zonedCalendar(secondsFromGMT: 3600)))
  #expect(rows[0].detail == "snoozed until Mar 14")
}

@Test func malformedSnoozeRowsAreDropped() {
  let rows = snoozes([
    ["snooze ", "stale"], ["snooze AAAA1234", "asleep"], ["snooze CCCC0000", "until soon"],
    ["snooze DDDD0000", "lapsed"], ["snooze EEEE0000", "lapsed 2021-03-01T00:00:00+00:00"],
  ])
  // A lapsed value names its start after a space, as an until value names its end.
  #expect(rows.map(\.id) == ["CCCC0000", "EEEE0000"])
  // An end that is not a time still offers the snooze, worded without a date.
  #expect(rows[0].detail == MenuText.snoozedNoDate)
  #expect(rows[1].detail == MenuText.snoozeLapsed)
}

@Test func noSnoozesWithoutDevicepullInTheSettings() {
  #expect(snoozes(twoDevices, settings: Sample.settingsWithoutDevicepull).isEmpty)
}

@Test func theMenuCarriesTheSnoozes() {
  let menu = MenuModel.build(
    version: "1", waiting: .missing, board: Sample.board(devicepullRows: twoDevices),
    settings: Sample.settings())
  #expect(menu.snoozes.map(\.id) == ["AAAA1234", "BBBB5678"])
  #expect(MenuModel.unconfigured(.missing, version: "1").snoozes.isEmpty)
}

@Test func eachActionRunsDevicepullWithNamedOptions() {
  let settings = Sample.settings()
  let week = SnoozeCommands.command(.snooze(.week), id: "AAAA1234", settings: settings)
  #expect(week?.executable == settings.python)
  #expect(
    week?.arguments == [
      "/opt/sample/devicepull.py", "--mode", "snooze", "--id", "AAAA1234", "--days", "7",
    ])
  #expect(SnoozeChoice.twoWeeks.days == 14)
  #expect(SnoozeChoice.month.days == 30)
  let lift = SnoozeCommands.command(.unsnooze, id: "AAAA1234", settings: settings)
  #expect(
    lift?.arguments == ["/opt/sample/devicepull.py", "--mode", "unsnooze", "--id", "AAAA1234"])
  #expect(
    SnoozeCommands.command(.unsnooze, id: "A", settings: Sample.settingsWithoutDevicepull)
      == nil)
  #expect(SnoozeAction.snooze(.week).title == "Snooze 1 week")
  #expect(SnoozeAction.snooze(.twoWeeks).title == "Snooze 2 weeks")
  #expect(SnoozeAction.snooze(.month).title == "Snooze 1 month")
  #expect(SnoozeAction.unsnooze.title == "Unsnooze")
}

@Test func aFailedCommandSaysWhy() {
  let week = SnoozeAction.snooze(.week)
  #expect(SnoozeCommands.failure(for: .exited(code: 0, output: Data()), action: week) == nil)
  // devicepull's own `snooze: ` lead is dropped, so the line does not say it twice.
  #expect(
    SnoozeCommands.failure(
      for: .exited(code: 2, output: Data("snooze: busy\n".utf8)), action: week)
      == "Snooze failed: busy")
  #expect(
    SnoozeCommands.failure(
      for: .exited(code: 2, output: Data("unsnooze: busy\n".utf8)), action: .unsnooze)
      == "Unsnooze failed: busy")
  #expect(
    SnoozeCommands.failure(
      for: .exited(code: 2, output: Data("other: busy\n".utf8)), action: week)
      == "Snooze failed: other: busy")
  #expect(
    SnoozeCommands.failure(for: .exited(code: 2, output: Data()), action: week)
      == "Snooze failed: the command exited 2")
  #expect(
    SnoozeCommands.failure(for: .timedOut, action: .unsnooze)
      == "Unsnooze failed: the command timed out")
  #expect(
    SnoozeCommands.failure(for: .couldNotStart("gone"), action: week)
      == "Snooze failed: the command could not start: gone")
}

/// A runner that records each command and holds its completion until the test answers.
@MainActor
private final class HeldRunner: CommandRunner {
  private(set) var commands: [Command] = []
  private var waiting: [@MainActor @Sendable (CommandOutcome) -> Void] = []

  nonisolated func run(
    _ command: Command, done: @escaping @MainActor @Sendable (CommandOutcome) -> Void
  ) {
    MainActor.assumeIsolated {
      commands.append(command)
      waiting.append(done)
    }
  }

  /// Answer the oldest waiting command with `outcome`.
  func answer(_ outcome: CommandOutcome) {
    waiting.removeFirst()(outcome)
  }
}

/// The snooze state under test with its refreshes held until the test answers them.
@MainActor
private final class Rig {
  let runner = HeldRunner()
  var refreshed: [Tool] = []
  var waitingAnswers: [@MainActor () -> Void] = []
  var publishes = 0

  lazy var state: SnoozeState = {
    let made = SnoozeState(
      settings: Sample.settings(), runner: runner,
      refresh: { [unowned self] tool, answered in
        refreshed.append(tool)
        waitingAnswers.append(answered)
      })
    made.onChange = { [unowned self] in publishes += 1 }
    return made
  }()

  /// The oldest refresh answered.
  func answered() {
    waitingAnswers.removeFirst()()
  }
}

@MainActor
@Test func aSnoozeRunsItsCommandAndStaysPendingUntilDevicepullAnswers() {
  let rig = Rig()
  rig.state.perform(.snooze(.month), on: "BBBB5678")
  #expect(
    rig.runner.commands
      == [SnoozeCommands.command(.snooze(.month), id: "BBBB5678", settings: Sample.settings())!])
  #expect(rig.state.isPending("BBBB5678"))
  // A second click while pending runs nothing more.
  rig.state.perform(.unsnooze, on: "BBBB5678")
  #expect(rig.runner.commands.count == 1)
  rig.runner.answer(.exited(code: 0, output: Data()))
  #expect(rig.refreshed == [.devicepull])
  #expect(rig.state.isPending("BBBB5678"))
  rig.answered()
  #expect(!rig.state.isPending("BBBB5678"))
  #expect(rig.state.failure("BBBB5678") == nil)
  #expect(rig.publishes > 0)
}

@MainActor
@Test func aFailedSnoozeLeavesItsLineUntilTheMenuHasShownIt() {
  let rig = Rig()
  rig.state.toggleOpen("AAAA1234")
  rig.state.perform(.unsnooze, on: "AAAA1234")
  rig.runner.answer(.timedOut)
  #expect(!rig.state.isPending("AAAA1234"))
  #expect(rig.state.failure("AAAA1234") == "Unsnooze failed: the command timed out")
  #expect(rig.refreshed == [.devicepull])
  rig.answered()
  rig.state.menuOpened()
  #expect(rig.state.failure("AAAA1234") != nil)
  rig.state.menuClosed()
  rig.state.menuOpened()
  #expect(rig.state.failure("AAAA1234") == nil)
}

@MainActor
@Test func aFailureUnderAClosedRowWaitsForAnOpeningThatDrawsIt() {
  let rig = Rig()
  rig.state.perform(.unsnooze, on: "AAAA1234")
  rig.runner.answer(.timedOut)
  rig.state.menuClosed()
  rig.state.menuOpened()
  #expect(rig.state.failure("AAAA1234") != nil)
}

@MainActor
@Test func eachRowOpensAndClosesOnItsOwn() {
  let rig = Rig()
  #expect(!rig.state.isOpen("AAAA1234"))
  rig.state.toggleOpen("AAAA1234")
  #expect(rig.state.isOpen("AAAA1234"))
  #expect(!rig.state.isOpen("BBBB5678"))
  rig.state.toggleOpen("AAAA1234")
  #expect(!rig.state.isOpen("AAAA1234"))
}

@MainActor
@Test func withoutSettingsNothingRuns() {
  let runner = HeldRunner()
  let state = SnoozeState(settings: nil, runner: runner, refresh: { _, done in done() })
  #expect(!state.canSnooze)
  state.perform(.snooze(.week), on: "AAAA1234")
  #expect(runner.commands.isEmpty)
  #expect(!state.isPending("AAAA1234"))
}

// MARK: Reset snoozes

@Test func resetRunsDevicepullForNoOneDevice() {
  let command = SnoozeCommands.command(
    .reset, id: SnoozeAction.resetID, settings: Sample.settings())
  #expect(command?.arguments == ["/opt/sample/devicepull.py", "--mode", "reset-snoozes"])
  #expect(SnoozeAction.reset.title == "Reset snoozes")
  let failed = CommandOutcome.exited(code: 2, output: Data("reset-snoozes: denied\n".utf8))
  #expect(
    SnoozeCommands.failure(for: failed, action: .reset) == "Reset snoozes failed: denied")
}

@MainActor
@Test func aResetLastsUntilDevicepullAnswersAndItsFailureShowsOnce() {
  let rig = Rig()
  rig.state.reset()
  #expect(rig.state.isPending(SnoozeAction.resetID))
  rig.runner.answer(.timedOut)
  rig.answered()
  // Its line stands under the health rows, so the first closing has shown it.
  rig.state.menuOpened()
  #expect(
    rig.state.failure(SnoozeAction.resetID) == "Reset snoozes failed: the command timed out")
  rig.state.menuClosed()
  rig.state.menuOpened()
  #expect(rig.state.failure(SnoozeAction.resetID) == nil)
}

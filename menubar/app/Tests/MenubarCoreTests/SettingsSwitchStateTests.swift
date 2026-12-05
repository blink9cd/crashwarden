import Foundation
import MenubarKitCore
import Testing

@testable import MenubarCore

// The Settings section's state over a runner of the test's own: nothing here runs a
// process, so no switch reaches launchd or a real config file.

/// A runner that records each command and holds its completion until the test answers.
@MainActor
private final class HeldRunner: CommandRunner {
  /// The commands run, in order.
  private(set) var commands: [Command] = []
  /// The completions not yet answered, oldest first.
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

/// The switches under test with every seam counted. Each health refresh is held, as the
/// monitor holds it until the tool's next shown answer, until the test calls `answered`.
@MainActor
private final class Rig {
  let runner = HeldRunner()
  /// The tools a refresh was asked for, in order.
  var refreshed: [Tool] = []
  /// How many times a launchd override refresh was asked for.
  var loginRefreshes = 0
  /// The refreshes' callbacks not yet called, oldest first.
  var waitingAnswers: [@MainActor () -> Void] = []
  var quits = 0
  /// How many times the switches said they changed.
  var publishes = 0

  lazy var switches: SettingsSwitchState = {
    let made = SettingsSwitchState(
      settings: sampleSettings, runner: runner,
      refresh: { [unowned self] tool, answered in
        refreshed.append(tool)
        waitingAnswers.append(answered)
      },
      refreshLogin: { [unowned self] answered in
        loginRefreshes += 1
        waitingAnswers.append(answered)
      },
      quit: { [unowned self] in quits += 1 })
    made.onChange = { [unowned self] in publishes += 1 }
    return made
  }()

  /// The oldest refresh's tool answered.
  func answered() {
    waitingAnswers.removeFirst()()
  }
}

/// Invented settings naming every tool and the app's own script.
private let sampleSettings = MenubarSettings(
  python: "/opt/sample/bin/python3",
  tools: [
    .crashkeep: "/opt/sample/crashkeep.py", .crashsieve: "/opt/sample/crashsieve.py",
    .devicepull: "/opt/sample/devicepull.py",
  ],
  waitingFile: "/opt/sample/state/waiting.json", pageFile: "/opt/sample/state/sweep.html",
  menubar: "/opt/sample/menubar.py")

/// A status answer for `tool` with `verdict` and `rows`, in the tools' JSON shape.
private func status(_ tool: Tool, verdict: String, rows: String = "[]") -> CommandOutcome {
  .exited(
    code: 0,
    output: Data(
      """
      {"format": 1, "tool": "\(tool.rawValue)", "exit_code": 0, "verdict": "\(verdict)",
       "summary": "\(verdict)", "rows": \(rows), "reasons": []}
      """.utf8))
}

/// The section the menu would draw: crashkeep and crashsieve on, devicepull switched off
/// with one device off, and the app's own switch.
private let section: SettingsSection = {
  var board = HealthBoard()
  board.record(HealthJudge.row(for: .crashkeep, outcome: status(.crashkeep, verdict: "healthy")))
  board.record(HealthJudge.row(for: .crashsieve, outcome: status(.crashsieve, verdict: "healthy")))
  board.record(
    HealthJudge.row(
      for: .devicepull,
      outcome: status(.devicepull, verdict: "off", rows: #"[["device AAAA1234", "off devicectl"]]"#)
    ))
  return SettingsSection.build(board: board, settings: sampleSettings)
}()

/// The section's row for `id`, checked to be `isOn` as the test reads it.
private func row(_ id: SwitchID, on isOn: Bool) -> SwitchRow {
  let all = section.agents + section.devices + (section.login.map { [$0] } ?? [])
  let found = all.first { $0.id == id }!
  #expect(found.isOn == isOn)
  return found
}

/// A command that worked.
private let worked = CommandOutcome.exited(code: 0, output: Data())

@MainActor
@Test func aToggleRunsExactlyTheToolCommand() {
  let rig = Rig()
  rig.switches.toggle(row(.agent(.crashkeep), on: true))
  #expect(
    rig.runner.commands
      == [SettingsCommands.toggle(.agent(.crashkeep), to: false, settings: sampleSettings)!])
  rig.switches.toggle(row(.device(id: "AAAA1234"), on: false))
  #expect(
    rig.runner.commands.last
      == SettingsCommands.toggle(.device(id: "AAAA1234"), to: true, settings: sampleSettings)!)
}

@MainActor
@Test func aRowStaysPendingUntilItsToolAnswersAfterTheCommand() {
  let rig = Rig()
  rig.switches.toggle(row(.agent(.crashsieve), on: true))
  #expect(rig.switches.isPending(.agent(.crashsieve)))
  #expect(!rig.switches.isPending(.agent(.crashkeep)))
  #expect(rig.refreshed.isEmpty)
  // A second click while pending runs nothing more.
  rig.switches.toggle(row(.agent(.crashsieve), on: true))
  #expect(rig.runner.commands.count == 1)
  rig.runner.answer(worked)
  #expect(rig.refreshed == [.crashsieve])
  // Still pending, and still refusing a click, until crashsieve's fresh answer is shown.
  #expect(rig.switches.isPending(.agent(.crashsieve)))
  rig.switches.toggle(row(.agent(.crashsieve), on: true))
  #expect(rig.runner.commands.count == 1)
  rig.answered()
  #expect(!rig.switches.isPending(.agent(.crashsieve)))
  #expect(rig.switches.failure(.agent(.crashsieve)) == nil)
  #expect(rig.quits == 0)
}

@MainActor
@Test func aDeviceSwitchWaitsForDevicepullsAnswer() {
  let rig = Rig()
  rig.switches.toggle(row(.device(id: "AAAA1234"), on: false))
  rig.runner.answer(worked)
  #expect(rig.refreshed == [.devicepull])
  #expect(rig.switches.isPending(.device(id: "AAAA1234")))
  rig.answered()
  #expect(!rig.switches.isPending(.device(id: "AAAA1234")))
}

@MainActor
@Test func aFailureLeavesTheRowsLineAndClearsPendingAtOnce() {
  let rig = Rig()
  let failed = CommandOutcome.exited(code: 2, output: Data("launchctl refused\n".utf8))
  rig.switches.toggle(row(.agent(.devicepull), on: false))
  rig.runner.answer(failed)
  #expect(rig.switches.failure(.agent(.devicepull)) == SettingsCommands.failure(for: failed))
  #expect(!rig.switches.isPending(.agent(.devicepull)))
  // The switch is still read afresh, though nothing waits on the answer.
  #expect(rig.refreshed == [.devicepull])
  rig.answered()
  #expect(!rig.switches.isPending(.agent(.devicepull)))
}

@MainActor
@Test func aFailedMenubarOffNeitherQuitsNorWaits() {
  let rig = Rig()
  rig.switches.toggle(row(.agent(.menubar), on: true))
  rig.runner.answer(.timedOut)
  #expect(rig.quits == 0)
  #expect(rig.refreshed.isEmpty)
  #expect(rig.loginRefreshes == 1)
  #expect(!rig.switches.isPending(.agent(.menubar)))
  #expect(rig.switches.failure(.agent(.menubar)) == SettingsCommands.failure(for: .timedOut))
  rig.answered()
  #expect(!rig.switches.isPending(.agent(.menubar)))
}

@MainActor
@Test func aSuccessfulMenubarOffQuitsTheApp() {
  let rig = Rig()
  rig.switches.toggle(row(.agent(.menubar), on: true))
  #expect(
    rig.runner.commands
      == [SettingsCommands.toggle(.agent(.menubar), to: false, settings: sampleSettings)!])
  rig.runner.answer(worked)
  #expect(rig.quits == 1)
  #expect(rig.loginRefreshes == 0)
}

@MainActor
@Test func aSuccessfulMenubarOnRefreshesOverridesAndDoesNotQuit() {
  let rig = Rig()
  let offLogin = SwitchRow(id: .agent(.menubar), title: "Start at login", isOn: false)
  rig.switches.toggle(offLogin)
  #expect(
    rig.runner.commands
      == [SettingsCommands.toggle(.agent(.menubar), to: true, settings: sampleSettings)!])
  rig.runner.answer(worked)
  #expect(rig.quits == 0)
  #expect(rig.loginRefreshes == 1)
  #expect(rig.switches.isPending(.agent(.menubar)))
  rig.answered()
  #expect(!rig.switches.isPending(.agent(.menubar)))
  #expect(rig.switches.failure(.agent(.menubar)) == nil)
}

@MainActor
@Test func eachChangeTheRowsShowIsPublished() {
  let rig = Rig()
  let switches = rig.switches
  switches.toggle(row(.agent(.crashkeep), on: true))
  let afterToggle = rig.publishes
  #expect(afterToggle > 0)
  rig.runner.answer(.timedOut)
  let afterFailure = rig.publishes
  #expect(afterFailure > afterToggle)
  switches.toggle(row(.agent(.crashsieve), on: true))
  rig.runner.answer(worked)
  let beforeAnswer = rig.publishes
  rig.answered()
  rig.answered()
  #expect(rig.publishes > beforeAnswer)
}

@MainActor
@Test func aSeenFailureClearsWhenTheMenuOpensAgain() {
  let rig = Rig()
  rig.switches.toggleSection()
  rig.switches.toggle(row(.agent(.crashkeep), on: true))
  rig.runner.answer(.timedOut)
  rig.switches.menuOpened()
  #expect(rig.switches.failure(.agent(.crashkeep)) != nil)
  rig.switches.menuClosed()
  rig.switches.menuOpened()
  #expect(rig.switches.failure(.agent(.crashkeep)) == nil)
}

@MainActor
@Test func aNewToggleClearsTheRowsOldFailure() {
  let rig = Rig()
  rig.switches.toggle(row(.agent(.crashkeep), on: true))
  rig.runner.answer(.timedOut)
  rig.switches.toggle(row(.agent(.crashkeep), on: true))
  #expect(rig.switches.failure(.agent(.crashkeep)) == nil)
}

@MainActor
@Test func withoutSettingsAToggleRunsNothing() {
  let runner = HeldRunner()
  let switches = SettingsSwitchState(
    settings: nil, runner: runner, refresh: { _, _ in }, refreshLogin: { _ in }, quit: {})
  #expect(!switches.canSwitch)
  #expect(Rig().switches.canSwitch)
  switches.toggle(row(.agent(.crashkeep), on: true))
  #expect(runner.commands.isEmpty)
  #expect(!switches.isPending(.agent(.crashkeep)))
}

@MainActor
@Test func eachToolAnswersForItsOwnSwitches() {
  #expect(SettingsSwitchState.tool(answering: .agent(.crashsieve)) == .crashsieve)
  #expect(SettingsSwitchState.tool(answering: .device(id: "AAAA1234")) == .devicepull)
  #expect(SettingsSwitchState.tool(answering: .agent(.menubar)) == nil)
}

@MainActor
@Test func theSectionOpensAndShutsAndSaysSo() {
  let rig = Rig()
  #expect(!rig.switches.sectionOpen)
  rig.switches.toggleSection()
  #expect(rig.switches.sectionOpen)
  #expect(rig.publishes == 1)
  rig.switches.toggleSection()
  #expect(!rig.switches.sectionOpen)
}

/// A switch command can outlast the menu, and the section may be shut when its line
/// arrives: a line never drawn is never counted as seen.
@MainActor
@Test func aFailureIsSeenOnlyOnceTheMenuClosedWithTheSectionOpen() {
  let rig = Rig()
  rig.switches.toggle(row(.agent(.crashkeep), on: true))
  rig.runner.answer(.timedOut)
  rig.switches.menuOpened()
  rig.switches.menuClosed()
  rig.switches.menuOpened()
  #expect(rig.switches.failure(.agent(.crashkeep)) == SettingsCommands.failure(for: .timedOut))
  rig.switches.toggleSection()
  rig.switches.menuClosed()
  #expect(rig.switches.failure(.agent(.crashkeep)) != nil)
  rig.switches.menuOpened()
  #expect(rig.switches.failure(.agent(.crashkeep)) == nil)
}

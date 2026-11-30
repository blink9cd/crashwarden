import Foundation
import Testing

@testable import MenubarCore

/// The controller's fakes, kept together so one test can drive them all.
@MainActor
private final class Rig {
  let runner = FakeRunner()
  let clock = FakeClock()
  let files = FakeFileReader()
  /// The wall-clock time the controller reads.
  var date = Sample.now

  init() {
    files.files[Sample.settings().waitingFile] = .data(Sample.waiting())
  }

  /// A controller over these fakes, loaded with `settings`.
  func controller(_ settings: SettingsLoad = .loaded(Sample.settings())) -> MenubarController {
    MenubarController(
      settings: settings, runner: runner, clock: clock, files: files,
      wallClock: { [unowned self] in self.date }, calendar: Sample.calendar)
  }
}

/// A healthy answer to whichever tool `command` asks about.
private func healthyAnswer(_ command: Command) -> CommandOutcome {
  let line = command.arguments.joined(separator: " ")
  let tool = Tool.allCases.first { line.contains($0.rawValue) } ?? .crashkeep
  return .exited(code: 0, output: Sample.status(tool.rawValue, exit: 0))
}

@MainActor
@Test func theFileIsReadOnceAtTheStartUnderItsCap() {
  let rig = Rig()
  let controller = rig.controller()
  #expect(
    rig.files.reads == [.init(path: Sample.settings().waitingFile, limit: WaitingFile.maxBytes)])
  guard case .ready(let snapshot) = controller.waiting else {
    Issue.record("the file was refused")
    return
  }
  #expect(snapshot.waitingTotal == 18)
  #expect(controller.barState == BarState(count: "18", dot: nil))
  #expect(controller.pageFile == Sample.settings().pageFile)
}

@MainActor
@Test func startingRunsEveryStatusCommand() {
  let rig = Rig()
  let controller = rig.controller()
  controller.start()
  #expect(rig.runner.commands.count == 3)
  controller.stop()
  rig.runner.answerAll(with: healthyAnswer)
  rig.clock.advance(by: HealthMonitor.intervalSeconds)
  #expect(rig.runner.commands.count == 3)
}

@MainActor
@Test func aChangeEventReReadsTheFile() {
  let rig = Rig()
  let controller = rig.controller()
  var changes = 0
  var bars: [BarState] = []
  controller.onChange = { changes += 1 }
  controller.onBarChange = { bars.append($0) }
  rig.files.files[Sample.settings().waitingFile] = .data(Sample.waiting(total: "0", rows: []))
  controller.waitingFileChanged()
  #expect(rig.files.reads.count == 2)
  #expect(changes == 1)
  #expect(controller.barState == BarState(count: nil, dot: nil))
  #expect(bars == [BarState(count: nil, dot: nil)])
  // The same answer again changes nothing on the bar, so nothing more is logged.
  controller.waitingFileChanged()
  #expect(changes == 2)
  #expect(bars.count == 1)
}

@MainActor
@Test func openingTheMenuReReadsTheFileAndAsksAfresh() {
  let rig = Rig()
  let controller = rig.controller()
  controller.start()
  rig.runner.answerAll(with: healthyAnswer)
  rig.files.files[Sample.settings().waitingFile] = .missing
  controller.menuOpened()
  #expect(rig.runner.commands.count == 6)
  #expect(controller.waiting == .missing)
  #expect(controller.barState == BarState(count: nil, dot: .unknown))
}

@MainActor
@Test func theReadUsesTheWallClockForStaleness() {
  let rig = Rig()
  let controller = rig.controller()
  rig.date = Sample.built.addingTimeInterval(WaitingFile.staleAfter + 1)
  controller.waitingFileChanged()
  #expect(controller.waiting == .stale(built: Sample.built))
  #expect(controller.barState == BarState(count: nil, dot: .unknown))
}

/// An answer like `healthyAnswer`'s, but crashsieve's is verdict "off".
private func alertsOffAnswer(_ command: Command) -> CommandOutcome {
  let line = command.arguments.joined(separator: " ")
  let tool = Tool.allCases.first { line.contains($0.rawValue) } ?? .crashkeep
  let verdict = tool == .crashsieve ? "off" : nil
  return .exited(code: 0, output: Sample.status(tool.rawValue, exit: 0, verdict: verdict))
}

@MainActor
@Test func aStaleFileLightsNoDotOnceTheAlertsAnswerOff() {
  let rig = Rig()
  rig.date = Sample.built.addingTimeInterval(WaitingFile.staleAfter + 1)
  let controller = rig.controller()
  controller.start()
  // Before crashsieve answers, the stale file is not yet excused.
  #expect(controller.barState == BarState(count: nil, dot: .unknown))
  rig.runner.answerAll(with: alertsOffAnswer)
  #expect(controller.barState == BarState(count: nil, dot: nil))
  controller.stop()
}

@MainActor
@Test func healthAnswersReachTheBarTheMenuAndTheLog() {
  let rig = Rig()
  let controller = rig.controller()
  var changes = 0
  var lights: [Light] = []
  var bars: [BarState] = []
  controller.onChange = { changes += 1 }
  controller.onLightChange = { lights.append($0.light) }
  controller.onBarChange = { bars.append($0) }
  controller.start()
  rig.runner.answerAll(with: healthyAnswer)
  #expect(changes == 3)
  #expect(lights == [.good, .good, .good])
  #expect(bars.isEmpty)
  rig.clock.advance(by: HealthMonitor.intervalSeconds)
  rig.runner.answer(containing: "devicepull", with: .timedOut)
  rig.clock.advance(by: HealthMonitor.recheckSeconds)
  rig.runner.answer(containing: "devicepull", with: .timedOut)
  #expect(bars == [BarState(count: "18", dot: .unknown)])
  let menu = controller.menu(version: "0.1.0")
  #expect(menu.health.map(\.light) == [.good, .good, .unknown])
  #expect(menu.waitingHeader == "NEEDS TRIAGE  (18)")
}

@MainActor
@Test func withoutSettingsNothingRunsAndTheMenuExplains() {
  let rig = Rig()
  let controller = rig.controller(.failed(.missing))
  controller.start()
  controller.menuOpened()
  controller.waitingFileChanged()
  controller.stop()
  #expect(rig.runner.commands.isEmpty)
  #expect(rig.files.reads.isEmpty)
  #expect(controller.pageFile == nil)
  #expect(controller.barState == BarState(count: nil, dot: .unknown))
  #expect(controller.menu(version: "0.1.0") == MenuModel.unconfigured(.missing, version: "0.1.0"))
}

@MainActor
@Test func aOneToolRefreshAsksThatToolAndCallsBackOnItsAnswer() {
  let rig = Rig()
  let controller = rig.controller()
  var answered = 0
  controller.refresh(.crashkeep) { answered += 1 }
  #expect(rig.runner.commands.map { $0.arguments.first } == ["/opt/sample/crashkeep.py"])
  rig.runner.answerAll(with: healthyAnswer)
  #expect(answered == 1)
}

@MainActor
@Test func theMenusTimesAreReadOnTheWallClockAndTheCalendar() {
  let rig = Rig()
  let controller = rig.controller()
  #expect(!controller.pullsDevices)
  controller.start()
  rig.runner.answerAll(with: healthyAnswer)
  #expect(controller.pullsDevices)
  let menu = controller.menu(version: "0.1.0")
  #expect(menu.status == [StatusLine(label: "Last checked", value: "7:08 AM")])
  #expect(menu.disabledActions.isEmpty)
  #expect(controller.menu(version: "0.1.0", checkRunning: true).disabledActions == [.check])
  #expect(!rig.controller(.failed(.missing)).pullsDevices)
}

@MainActor
@Test func withoutSettingsAOneToolRefreshCallsBackAtOnce() {
  let rig = Rig()
  let controller = rig.controller(.failed(.missing))
  var answered = 0
  controller.refresh(.crashkeep) { answered += 1 }
  #expect(answered == 1)
  #expect(rig.runner.commands.isEmpty)
}

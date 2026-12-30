import Foundation
import Testing

import struct MenubarKitCore.BarState
import struct MenubarKitCore.Command
import enum MenubarKitCore.CommandOutcome
import enum MenubarKitCore.LaunchdOverrides
import enum MenubarKitCore.Light

@testable import MenubarCore

/// The controller's fakes, kept together so one test can drive them all.
@MainActor
private final class Rig {
  let runner = FakeRunner()
  let clock = FakeClock()
  let files = FakeFileReader()
  let store = FakeAcknowledgmentStore()
  /// The wall-clock time the controller reads.
  var date = Sample.now

  init() {
    files.files[Sample.settings().waitingFile] = .data(Sample.waiting())
  }

  /// A controller over these fakes, loaded with `settings`.
  func controller(
    _ settings: SettingsLoad = .loaded(Sample.settings()), uid: UInt32 = 501
  ) -> MenubarController {
    MenubarController(
      settings: settings, runner: runner, clock: clock, files: files, uid: uid,
      wallClock: { [unowned self] in self.date }, calendar: Sample.calendar, store: store)
  }
}

/// A healthy answer to whichever tool `command` asks about, or an empty override table for
/// `launchctl print-disabled`.
private func healthyAnswer(_ command: Command) -> CommandOutcome {
  if command.executable == "/bin/launchctl" {
    return .exited(code: 0, output: Data())
  }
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
  // No agent has answered, so nothing outranks the findings' blue dot.
  #expect(controller.barState == BarState(count: "18", dot: .finding))
}

@MainActor
@Test func aConfiguredPageOpensOnlyOnceItsFileExists() {
  // A page not yet written is "no page yet", so the action is disabled until it is.
  let rig = Rig()
  let controller = rig.controller()
  #expect(controller.menu(version: "0.1.0").page == nil)
  rig.files.present.insert(Sample.settings().pageFile)
  #expect(controller.menu(version: "0.1.0").page == Sample.settings().pageFile)
  #expect(rig.files.reads.count == 1)
}

@MainActor
@Test func startingRunsEveryStatusCommandAndReadsLaunchdOverrides() {
  let rig = Rig()
  let controller = rig.controller()
  controller.start()
  #expect(rig.runner.commands.count == 4)
  #expect(rig.runner.commands.last == LaunchdOverrides.command(uid: 501))
  controller.stop()
  rig.runner.answerAll(with: healthyAnswer)
  rig.clock.advance(by: HealthMonitor.intervalSeconds)
  #expect(rig.runner.commands.count == 4)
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
  #expect(rig.runner.commands.count == 8)
  #expect(rig.runner.commands.last == LaunchdOverrides.command(uid: 501))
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
  if command.executable == "/bin/launchctl" {
    return .exited(code: 0, output: Data())
  }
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
  // Nothing waits: a count would bring the blue finding dot while every agent is healthy,
  // so an empty list keeps the bar unchanged until an agent's answer moves it.
  rig.files.files[Sample.settings().waitingFile] = .data(Sample.waiting(total: "0", rows: []))
  let controller = rig.controller()
  var changes = 0
  var lights: [Light] = []
  var bars: [BarState] = []
  controller.onChange = { changes += 1 }
  controller.onLightChange = { lights.append($0.light) }
  controller.onBarChange = { bars.append($0) }
  controller.start()
  rig.runner.answerAll(with: healthyAnswer)
  #expect(changes == 4)
  #expect(lights == [.good, .good, .good])
  #expect(bars.isEmpty)
  rig.clock.advance(by: HealthMonitor.intervalSeconds)
  rig.runner.answer(containing: "devicepull", with: .couldNotStart("gone"))
  rig.clock.advance(by: HealthMonitor.recheckSeconds)
  rig.runner.answer(containing: "devicepull", with: .couldNotStart("gone"))
  #expect(bars == [BarState(count: nil, dot: .unknown)])
  let menu = controller.menu(version: "0.1.0")
  #expect(menu.health.map(\.light) == [.good, .good, .unknown])
}

@MainActor
@Test func withoutSettingsOnlyLaunchdOverridesRunAndTheMenuExplains() {
  let rig = Rig()
  let controller = rig.controller(.failed(.missing))
  controller.start()
  controller.menuOpened()
  controller.waitingFileChanged()
  controller.stop()
  #expect(
    rig.runner.commands == [
      LaunchdOverrides.command(uid: 501), LaunchdOverrides.command(uid: 501),
    ])
  #expect(rig.files.reads.isEmpty)
  #expect(controller.menu(version: "0.1.0").page == nil)
  #expect(controller.barState == BarState(count: nil, dot: .unknown))
  #expect(controller.menu(version: "0.1.0") == MenuModel.unconfigured(.missing, version: "0.1.0"))
}

@MainActor
@Test func launchdOverridesDriveStartAtLoginAndSurviveAFailedRead() {
  let rig = Rig()
  let controller = rig.controller(.loaded(Sample.settings(menubar: true)))
  controller.start()
  let disabledText = "\"\(Layout.launchdLabel)\" => disabled\n"
  rig.runner.answer(
    containing: "print-disabled", with: .exited(code: 0, output: Data(disabledText.utf8)))
  #expect(!controller.loginOn)
  #expect(controller.menu(version: "0.1.0").settings.login?.isOn == false)
  // A failed read keeps the last known position and still calls back.
  var callbacks = 0
  controller.refreshOverrides { callbacks += 1 }
  rig.runner.answer(containing: "print-disabled", with: .timedOut)
  #expect(callbacks == 1)
  #expect(!controller.loginOn)
  // An enabled override flips Start at login back on.
  let enabledText = "\"\(Layout.launchdLabel)\" => enabled\n"
  controller.refreshOverrides { callbacks += 1 }
  rig.runner.answer(
    containing: "print-disabled", with: .exited(code: 0, output: Data(enabledText.utf8)))
  #expect(callbacks == 2)
  #expect(controller.loginOn)
  #expect(controller.menu(version: "0.1.0").settings.login?.isOn == true)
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
  #expect(controller.checkSteps == [.alertAgent])
  controller.start()
  rig.runner.answerAll(with: healthyAnswer)
  #expect(controller.checkSteps == [.devicePull, .crashkeep, .alertAgent])
  let menu = controller.menu(version: "0.1.0")
  #expect(menu.status == [StatusLine(label: "Last checked", value: "7:08 AM")])
  #expect(menu.disabledActions.isEmpty)
  #expect(controller.menu(version: "0.1.0", checkRunning: true).disabledActions == [.check])
  #expect(rig.controller(.failed(.missing)).checkSteps.isEmpty)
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

@MainActor
@Test func anUnconfiguredAppHasNothingToAcknowledge() {
  let rig = Rig()
  let controller = rig.controller(.failed(.missing))
  controller.acknowledge(.crashkeep)
  controller.undo(.crashkeep)
  #expect(controller.problems(of: .crashkeep).isEmpty)
  #expect(rig.store.kept.stored.isEmpty)
}

import Foundation
import MenubarKitCore
import Testing

@testable import MenubarCore

/// A board whose devicepull answer carries `rows`, every tool healthy.
private func devices(_ rows: [[String]], settings: MenubarSettings = Sample.settings())
  -> [SwitchRow]
{
  SettingsSection.build(board: Sample.board(devicepullRows: rows), settings: settings).devices
}

// MARK: The off light

@Test func anOffVerdictLightsNoDot() {
  let row = HealthJudge.row(
    for: .devicepull,
    outcome: .exited(code: 0, output: Sample.status("devicepull", exit: 0, verdict: "off")))
  #expect(row.light == .off)
  #expect(!row.lightsDot)
  #expect(row.report?.verdict == "off")
}

@Test func anOffRowNeverLightsTheBarsDot() {
  let board = Sample.board(off: [.crashkeep, .crashsieve, .devicepull])
  #expect(!board.needsAttention)
  #expect(
    BarState.make(
      waiting: .ready(.init(built: Sample.built, waitingTotal: 0, rows: [])),
      lights: board.rows.filter(\.isSetUp).map(\.light)
    ).dot == nil)
}

@Test(arguments: [Int32(1), 2])
func anOffVerdictAtAnotherExitCannotBeJudged(code: Int32) {
  // An off answer exits 0 by contract: one that says off at another exit contradicts itself.
  let row = HealthJudge.row(
    for: .crashkeep,
    outcome: .exited(
      code: code, output: Sample.status("crashkeep", exit: Int(code), verdict: "off")))
  #expect(row.light == .unknown)
  #expect(row.detail == "cannot judge")
  #expect(row.problem == "the answer says off but the command exited \(code)")
  #expect(row.lightsDot)
}

// MARK: Agent switches

@Test func agentSwitchesReadTheirVerdictsAndLoginReadsLaunchd() {
  let board = Sample.board(off: [.crashkeep])
  let section = SettingsSection.build(
    board: board, settings: Sample.settings(menubar: true), loginOn: true)
  #expect(
    section.agents.map(\.id) == [
      .agent(.crashkeep), .agent(.crashsieve), .agent(.devicepull),
    ])
  #expect(section.agents.first { $0.id == .agent(.crashkeep) }?.isOn == false)
  #expect(section.agents.first { $0.id == .agent(.crashsieve) }?.isOn == true)
  #expect(section.login == SwitchRow(id: .agent(.menubar), title: "Start at login", isOn: true))
  let offSection = SettingsSection.build(
    board: board, settings: Sample.settings(menubar: true), loginOn: false)
  #expect(offSection.login == SwitchRow(id: .agent(.menubar), title: "Start at login", isOn: false))
}

@Test func eachAgentSwitchHasItsTitle() {
  let section = SettingsSection.build(
    board: Sample.board(), settings: Sample.settings(menubar: true))
  #expect(section.agents.map(\.title) == ["crashkeep", "crashsieve alerts", "devicepull"])
  #expect(section.login?.title == "Start at login")
  #expect(
    AgentSwitch.allCases.map(MenuText.switchName) == [
      "crashkeep", "crashsieve alerts", "devicepull", "Start at login",
    ])
}

@Test func theMenubarSwitchHidesWithoutItsSettingsKey() {
  let section = SettingsSection.build(
    board: Sample.board(), settings: Sample.settings(menubar: false))
  #expect(section.login == nil)
}

@Test func anAgentNotYetAnsweredIsLeftOut() {
  // A row with no answer has no verdict anybody read, so its switch waits for one.
  var board = HealthBoard()
  board.record(
    HealthJudge.row(
      for: .crashsieve, outcome: .exited(code: 0, output: Sample.status("crashsieve", exit: 0))))
  board.record(HealthJudge.row(for: .devicepull, outcome: .timedOut))
  let section = SettingsSection.build(board: board, settings: Sample.settings())
  #expect(section.agents.map(\.id) == [.agent(.crashsieve)])
}

@Test func devicepullsSwitchShowsOnlyWithItsHealthRow() {
  var board = HealthBoard(tools: [.crashkeep, .crashsieve])
  for tool in [Tool.crashkeep, .crashsieve] {
    board.record(
      HealthJudge.row(
        for: tool, outcome: .exited(code: 0, output: Sample.status(tool.rawValue, exit: 0))))
  }
  let section = SettingsSection.build(board: board, settings: Sample.settingsWithoutDevicepull)
  #expect(section.agents.map(\.id) == [.agent(.crashkeep), .agent(.crashsieve)])
  #expect(section.devices.isEmpty)
}

// MARK: Device switches

@Test func deviceSwitchesComeFromDevicepullRows() {
  let board = Sample.board(devicepullRows: [
    ["device AAAA1234", "on devicectl"],
    ["device BBBB5678", "off idevicecrashreport"],
  ])
  let section = SettingsSection.build(board: board, settings: Sample.settings())
  #expect(
    section.devices == [
      SwitchRow(id: .device(id: "AAAA1234"), title: "…1234 (devicectl)", isOn: true),
      SwitchRow(id: .device(id: "BBBB5678"), title: "…5678 (idevicecrashreport)", isOn: false),
    ])
}

@Test func rowsWithoutTheDevicePrefixAreIgnored() {
  let rows = devices([
    ["archived", "12"], ["devices", "on devicectl"], ["Device CCCC0001", "on devicectl"],
    ["device CCCC0002", "on devicectl"],
  ])
  #expect(rows.map(\.id) == [.device(id: "CCCC0002")])
}

@Test(arguments: [
  "", "on", "off", "on ", "off ", "On devicectl", "onx devicectl", "maybe devicectl", "ondevicectl",
])
func aMalformedDeviceValueDropsTheDevice(value: String) {
  #expect(devices([["device DDDD0001", value]]).isEmpty)
}

@Test func aDeviceWithoutAnIDIsDropped() {
  #expect(devices([["device ", "on devicectl"]]).isEmpty)
}

@Test func aShortIDIsShownWhole() {
  #expect(devices([["device AB1", "on devicectl"]]).map(\.title) == ["AB1 (devicectl)"])
  #expect(devices([["device AB12", "on devicectl"]]).map(\.title) == ["AB12 (devicectl)"])
}

@Test func aDeviceTitleIsShownSafely() {
  // Another process wrote the row, so its route passes the display step. The sample is
  // JSON text, so the bell arrives as JSON's own escape.
  let titles = devices([["device EEEE0001", "on dev\\u0007ctl"]]).map(\.title)
  #expect(titles == ["…0001 (dev\\u0007ctl)"])
}

@Test func aDeviceLabelIsItsTitle() {
  // devicepull ends a row's value with the device's label: its name, else its type.
  let rows = devices([
    ["device AAAA1234", "on devicectl AppleTV"],
    ["device BBBB5678", "off idevicecrashreport Den TV"],
  ])
  #expect(
    rows == [
      SwitchRow(id: .device(id: "AAAA1234"), title: "AppleTV", isOn: true),
      SwitchRow(id: .device(id: "BBBB5678"), title: "Den TV", isOn: false),
    ])
}

@Test func anEmptyLabelKeepsTheIDTitle() {
  #expect(devices([["device AAAA1234", "on devicectl "]]).map(\.title) == ["…1234 (devicectl)"])
}

@Test func aDeviceLabelIsShownSafelyAndCut() {
  let bell = devices([["device AAAA1234", "on devicectl Apple\\u0007TV"]]).map(\.title)
  #expect(bell == ["Apple\\u0007TV"])
  let long = devices([["device AAAA1234", "on devicectl " + String(repeating: "x", count: 50)]])
  #expect(long.map(\.title) == [String(repeating: "x", count: SettingsSection.labelCap)])
}

@Test func theDeviceGroupIsEmptyWhenDevicepullIsNotConfigured() {
  let rows = devices(
    [["device AAAA1234", "on devicectl"]], settings: Sample.settingsWithoutDevicepull)
  #expect(rows.isEmpty)
}

@Test func theDeviceGroupIsEmptyBeforeDevicepullAnswers() {
  let section = SettingsSection.build(board: HealthBoard(), settings: Sample.settings())
  #expect(section.devices.isEmpty)
  #expect(section.agents.isEmpty)
}

@Test func devicepullHasNoSwitchUntilADeviceIsSetUp() {
  let nothingSetUp = SettingsSection.build(
    board: Sample.board(devicepullRows: [["setup", "none"]]), settings: Sample.settings())
  #expect(nothingSetUp.devices.isEmpty)
  #expect(nothingSetUp.agents.map(\.id) == [.agent(.crashkeep), .agent(.crashsieve)])
}

// MARK: Toggle commands

@Test func togglesBuildTheToolCommands() throws {
  let settings = Sample.settings(menubar: true)
  #expect(
    SettingsCommands.toggle(.agent(.crashkeep), to: false, settings: settings)?.arguments
      == [settings.tools[.crashkeep]!, "--mode", "disable"])
  #expect(
    SettingsCommands.toggle(.device(id: "AAAA1234"), to: true, settings: settings)?.arguments
      == [
        settings.tools[.devicepull]!, "--mode", "set-device", "--id", "AAAA1234", "--enabled",
        "true",
      ])
  #expect(
    SettingsCommands.toggle(.agent(.menubar), to: false, settings: Sample.settings(menubar: false))
      == nil)
  let command = try #require(
    SettingsCommands.toggle(.agent(.crashsieve), to: true, settings: settings))
  #expect(command.executable == settings.python)
  #expect(command.arguments == ["/opt/sample/crashsieve.py", "--mode", "enable"])
  #expect(command.timeoutSeconds == SettingsCommands.timeoutSeconds)
  #expect(SettingsCommands.timeoutSeconds == agentSwitchLimitSeconds)
}

@Test func theMenubarAndDeviceTogglesUseTheirOwnScripts() {
  let settings = Sample.settings(menubar: true)
  #expect(
    SettingsCommands.toggle(.agent(.menubar), to: false, settings: settings)
      == LoginToggle.command(
        python: settings.python, menubar: "/opt/sample/menubar.py", turnOn: false,
        timeoutSeconds: SettingsCommands.timeoutSeconds))
  #expect(
    SettingsCommands.toggle(.agent(.menubar), to: true, settings: settings)
      == LoginToggle.command(
        python: settings.python, menubar: "/opt/sample/menubar.py", turnOn: true,
        timeoutSeconds: SettingsCommands.timeoutSeconds))
  #expect(
    SettingsCommands.toggle(.device(id: "BBBB5678"), to: false, settings: settings)?.arguments
      == [
        "/opt/sample/devicepull.py", "--mode", "set-device", "--id", "BBBB5678", "--enabled",
        "false",
      ])
}

@Test func aToggleForAToolTheSettingsDoNotNameHasNoCommand() {
  let settings = Sample.settingsWithoutDevicepull
  #expect(SettingsCommands.toggle(.agent(.devicepull), to: true, settings: settings) == nil)
  #expect(SettingsCommands.toggle(.device(id: "AAAA1234"), to: true, settings: settings) == nil)
}

@Test func aSuccessfulToggleHasNoFailureLine() {
  #expect(SettingsCommands.failure(for: .exited(code: 0, output: Data("x".utf8))) == nil)
}

@Test(arguments: [
  (CommandOutcome.exited(code: 2, output: Data()), "Switch failed: the command exited 2"),
  (.timedOut, "Switch failed: the command timed out"),
  (
    .couldNotStart("posix_spawn: denied"),
    "Switch failed: the command could not start: posix_spawn: denied"
  ),
])
func eachFailedToggleHasItsLine(outcome: CommandOutcome, line: String) {
  #expect(SettingsCommands.failure(for: outcome) == line)
}

@Test(arguments: [
  ("refused: the plist is not installed", "refused: the plist is not installed"),
  ("\n  \nfirst line\nsecond line\n", "first line"),
  ("  padded line  \r\n", "padded line"),
  ("bell \u{7} inside", "bell \\u0007 inside"),
])
func aFailedToggleSaysTheToolsOwnFirstLine(output: String, line: String) {
  let outcome = CommandOutcome.exited(code: 2, output: Data(output.utf8))
  #expect(SettingsCommands.failure(for: outcome) == "Switch failed: \(line)")
}

@Test(arguments: [Data(), Data("\n \n\t\n".utf8), Data([0x6F, 0xFF, 0x6B])])
func aFailedToggleWithoutAnOutputLineSaysItsExitCode(output: Data) {
  // Output that is not UTF-8 text is no line at all.
  let outcome = CommandOutcome.exited(code: 3, output: output)
  #expect(SettingsCommands.failure(for: outcome) == "Switch failed: the command exited 3")
}

// MARK: The menu

@Test func theSettingsActionSitsBeforeQuit() {
  #expect(
    MenuAction.allCases == [
      .openTriage, .openSweepPage, .check, .settings, .addDevice, .quit,
    ])
  #expect(MenuAction.settings.title == "Settings")
  #expect(MenuText.agentsHeader == "AGENTS")
  #expect(MenuText.devicesHeader == "DEVICES")
  #expect(MenuAction.addDevice.title == "Add device…")
  #expect(MenuText.crashwardenHeader == "CRASHWARDEN")
}

@Test func theMenuCarriesTheSettingsSection() {
  let board = Sample.board(
    off: [.crashsieve], devicepullRows: [["device AAAA1234", "on devicectl"]])
  let settings = Sample.settings(menubar: true)
  let menu = MenuModel.build(
    version: "0.1.0", waiting: .unjudged("x"), board: board, settings: settings, loginOn: false)
  #expect(
    menu.settings == SettingsSection.build(board: board, settings: settings, loginOn: false))
  #expect(menu.settings.devices.count == 1)
  #expect(menu.settings.login?.isOn == false)
}

@Test func anUnconfiguredMenuCarriesOnlyTheLoginSwitch() {
  let menu = MenuModel.unconfigured(.missing, version: "0.1.0", loginOn: false)
  #expect(menu.settings == SettingsSection.unconfigured(loginOn: false))
  #expect(menu.settings.agents.isEmpty)
  #expect(menu.settings.devices.isEmpty)
  #expect(
    menu.settings.login == SwitchRow(id: .agent(.menubar), title: "Start at login", isOn: false))
}

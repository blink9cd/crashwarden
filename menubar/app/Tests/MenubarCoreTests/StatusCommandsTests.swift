import Foundation
import MenubarKitCore
import Testing

@testable import MenubarCore

@Test func theThreeToolsComeInTheMenusOrder() {
  #expect(Tool.allCases == [.crashkeep, .crashsieve, .devicepull])
  #expect(Tool.allCases.map(\.rawValue) == ["crashkeep", "crashsieve", "devicepull"])
}

@Test func aStatusMayTakeThirtySeconds() {
  #expect(StatusCommands.timeoutSeconds == 120)
}

@Test func eachToolRunsItsOwnStatusCommand() {
  for tool in Tool.allCases {
    #expect(
      Sample.settings().statusCommand(for: tool)
        == Command(
          executable: "/opt/sample/bin/python3",
          arguments: ["/opt/sample/\(tool.rawValue).py", "--mode", "status", "--format", "json"],
          timeoutSeconds: StatusCommands.timeoutSeconds))
  }
}

@Test func settingsWithEveryToolAskEveryTool() {
  #expect(Sample.settings().statusCommands.map(\.tool) == Tool.allCases)
}

@Test func aToolTheSettingsDoNotNameHasNoCommand() {
  let settings = Sample.settingsWithoutDevicepull
  #expect(settings.statusCommand(for: .devicepull) == nil)
  #expect(settings.statusCommands.map(\.tool) == [.crashkeep, .crashsieve])
  #expect(
    settings.statusCommands.map(\.command)
      == [Tool.crashkeep, .crashsieve].map { settings.statusCommand(for: $0) })
}

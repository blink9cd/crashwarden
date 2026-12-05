import Combine
import Foundation
import MenubarCore
import MenubarKitCore
import Testing

@testable import MenubarLive

// The live wrapper only: each change MenubarCore's `SettingsSwitchState` reports is
// published, so the views drawing it redraw. The state itself is tested in MenubarCoreTests.

/// A runner that never answers: no test here runs a process.
private final class SilentRunner: CommandRunner {
  func run(_ command: Command, done: @escaping @MainActor @Sendable (CommandOutcome) -> Void) {}
}

@MainActor
@Test func eachChangeTheStateReportsIsPublished() {
  let state = SettingsSwitchState(
    settings: nil, runner: SilentRunner(), refresh: { _, _ in }, refreshLogin: { _ in }, quit: {})
  let switches = SettingsSwitches(state: state)
  var publishes = 0
  let watch = switches.objectWillChange.sink { _ in publishes += 1 }
  state.toggleSection()
  #expect(publishes == 1)
  state.toggleSection()
  #expect(publishes == 2)
  watch.cancel()
}

import Foundation
import MenubarKitCore
import Testing

@testable import MenubarCore

@Test func theCheckKickstartsTheAlertAgentWithoutKilling() {
  let command = CheckCommands.alertCommand(uid: 501)
  #expect(command.executable == "/bin/launchctl")
  #expect(command.arguments == ["kickstart", "gui/501/local.crashsieve.alert"])
  #expect(!command.arguments.contains("-k"))
  #expect(command.timeoutSeconds == CheckCommands.timeoutSeconds)
}

@Test func aSuccessfulKickstartHasNoFailureLine() {
  for step in [CheckStep.devicePull, .alertAgent] {
    #expect(CheckCommands.failure(for: .exited(code: 0, output: Data("x".utf8)), step: step) == nil)
  }
}

@Test(arguments: [
  (
    CommandOutcome.exited(code: 113, output: Data()), CheckStep.alertAgent,
    "Check for new crashes failed: the alert agent: launchctl exited 113"
  ),
  (.timedOut, .devicePull, "Check for new crashes failed: the device pull: launchctl timed out"),
  (
    .couldNotStart("posix_spawn: denied"), .alertAgent,
    "Check for new crashes failed: the alert agent: launchctl could not start: posix_spawn: denied"
  ),
])
func eachFailedKickstartHasItsLine(outcome: CommandOutcome, step: CheckStep, line: String) {
  #expect(CheckCommands.failure(for: outcome, step: step) == line)
}

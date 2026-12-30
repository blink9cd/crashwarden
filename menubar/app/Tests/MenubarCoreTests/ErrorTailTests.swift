import Foundation
import MenubarKitCore
import Testing

@testable import MenubarCore

// The kit's runner keeps the last of a command's stderr as `errorTail`. Every place the
// core reads an outcome ignores it, so a non-empty tail draws exactly what an empty one
// does: a later edit that starts reading the tail fails here.

/// A tail a failing command might leave on stderr.
private let tail = "Traceback (most recent call last): boom"

/// The two outcomes compared: an exit with `code` and `output`, its tail empty and `tail`.
private typealias Tails = (quiet: CommandOutcome, loud: CommandOutcome)

/// An exit with `code` and `output`, once with no tail and once with `tail`.
private func bothTails(code: Int32, output: Data) -> Tails {
  (
    .exited(code: code, output: output, errorTail: ""),
    .exited(code: code, output: output, errorTail: tail)
  )
}

@Test(arguments: [Int32(0), 1, 2])
func theHealthRowIgnoresTheTail(code: Int32) {
  let answer = Sample.status("crashsieve", exit: Int(code), summary: "the list is stale")
  let outcomes = bothTails(code: code, output: answer)
  #expect(
    HealthJudge.row(for: .crashsieve, outcome: outcomes.quiet)
      == HealthJudge.row(for: .crashsieve, outcome: outcomes.loud))
}

@Test(arguments: [Int32(0), 2])
func theSwitchFailureIgnoresTheTail(code: Int32) {
  let outcomes = bothTails(code: code, output: Data("the agent is not installed\n".utf8))
  #expect(
    SettingsCommands.failure(for: outcomes.quiet) == SettingsCommands.failure(for: outcomes.loud))
}

@Test(arguments: [Int32(0), 5])
func theCheckFailureIgnoresTheTail(code: Int32) {
  let outcomes = bothTails(code: code, output: Data())
  #expect(
    CheckCommands.failure(for: outcomes.quiet, step: .devicePull)
      == CheckCommands.failure(for: outcomes.loud, step: .devicePull))
}

@Test func theRunningCheckIgnoresTheTail() {
  let outcomes = bothTails(code: 0, output: Data("\tstate = running\n".utf8))
  #expect(CheckCommands.isRunning(outcomes.quiet) == true)
  #expect(CheckCommands.isRunning(outcomes.loud) == true)
}

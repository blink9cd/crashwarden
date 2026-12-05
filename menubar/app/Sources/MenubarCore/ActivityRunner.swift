import Foundation
import MenubarKitCore

/// A command runner that holds an activity while any of its commands runs: `begin` when the
/// first starts, `end` after the last reports. The live layer passes the system's
/// activity calls, so a probe round in flight is never delayed by App Nap.
@MainActor
public final class ActivityRunner: CommandRunner {
  private let base: any CommandRunner
  private let begin: @MainActor () -> Void
  private let end: @MainActor () -> Void
  /// How many commands have started and not yet reported.
  private var inFlight = 0

  /// A runner passing each command to `base`, calling `begin` and `end` around each round.
  public init(
    wrapping base: any CommandRunner, begin: @escaping @MainActor () -> Void,
    end: @escaping @MainActor () -> Void
  ) {
    self.base = base
    self.begin = begin
    self.end = end
  }

  /// Run `command` through the wrapped runner, inside the activity.
  public func run(
    _ command: Command, done: @escaping @MainActor @Sendable (CommandOutcome) -> Void
  ) {
    if inFlight == 0 { begin() }
    inFlight += 1
    base.run(command) { [weak self] outcome in
      // The answer is handled first, so a command it starts keeps the activity held.
      done(outcome)
      self?.finished()
    }
  }

  /// One command reported: end the activity after the last.
  private func finished() {
    inFlight -= 1
    if inFlight == 0 { end() }
  }
}

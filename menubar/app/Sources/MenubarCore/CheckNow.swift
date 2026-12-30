import Foundation
import MenubarKitCore

/// The Check action, in order: devicepull's agent pulls the devices, crashkeep's copies what
/// is new into the archive, and crashsieve's alert agent sweeps it, each waited for, so the
/// check goes on until the last has really ended.
///
/// Through launchd rather than by running the tools itself, since they need the Local
/// Network and data grants their agents' launcher holds and this app does not. Each
/// step goes through the runner, each launchctl call bounded on its own, and the waits
/// through the clock, so a test drives the whole chain with no real time passing.
@MainActor
public final class CheckNow {
  /// Seconds between two reads of whether a step still runs.
  nonisolated public static let pollSeconds: Double = 2
  /// The longest a step is waited for; past it the next one starts all the same.
  nonisolated public static let maxWaitSeconds: Double = 300

  private let uid: UInt32
  private let runner: any CommandRunner
  private let clock: any MenubarClock
  /// Whether a check is in flight; a second one is not started meanwhile.
  public private(set) var isRunning = false
  /// The steps still to start.
  private var steps: [CheckStep] = []
  /// The first failed step's line, and the alert agent's own, kept until the check ends.
  private var firstFailure: String?
  private var alertFailure: String?
  /// The line of the first step not known to have ended in time, which is no failure.
  private var firstWait: String?
  /// When the wait for the running step runs out, on the clock.
  private var deadline: Double = 0
  /// Called once with the check's line, or nil, when it ends.
  private var done: (@MainActor (String?) -> Void)?

  /// Called when a check starts, to hold the activity that keeps App Nap off it.
  private let begin: @MainActor () -> Void
  /// Called when a check ends, on every path, to release that activity.
  private let end: @MainActor () -> Void

  /// A check for user `uid`, running launchctl through `runner` and waiting on `clock`,
  /// calling `begin` as each check starts and `end` as it finishes. The live layer passes
  /// the system's activity calls: with no window on screen, macOS naps a menu-bar app, and
  /// a check's two-second waits between prints would otherwise run late.
  public init(
    uid: UInt32, runner: any CommandRunner, clock: any MenubarClock,
    begin: @escaping @MainActor () -> Void, end: @escaping @MainActor () -> Void
  ) {
    self.uid = uid
    self.runner = runner
    self.clock = clock
    self.begin = begin
    self.end = end
  }

  /// Start a check of `steps`, in order, and call `done` with its line when the last has ended:
  /// the alert agent's failure when it has one, since without it nothing was swept, else the
  /// first step's to fail, else the first's to go on past its wait, else nil. Returns false,
  /// doing nothing, while a check runs.
  @discardableResult
  public func start(_ steps: [CheckStep], done: @escaping @MainActor (String?) -> Void) -> Bool {
    guard !isRunning else { return false }
    isRunning = true
    begin()
    firstFailure = nil
    alertFailure = nil
    firstWait = nil
    self.steps = steps
    self.done = done
    startNext()
    return true
  }

  /// Look at the next step's agent, then start it, or end the check when none is left. The
  /// look is what this run's exit is told apart from the last one's by.
  private func startNext() {
    guard !steps.isEmpty else {
      finish()
      return
    }
    let step = steps.removeFirst()
    runner.run(CheckCommands.printCommand(step, uid: uid)) { [weak self] look in
      self?.kickstart(step, StepRun(before: look))
    }
  }

  /// Start `step`'s agent. A launchctl that only ran out of time may still have been heard, so
  /// its run is waited for as any other. The wait begins here, afresh for each step.
  private func kickstart(_ step: CheckStep, _ run: StepRun) {
    runner.run(CheckCommands.startCommand(step, uid: uid)) { [weak self] outcome in
      guard let self else { return }
      if let failure = CheckCommands.failure(for: outcome, step: step) {
        fail(step, failure)
        return
      }
      var run = run
      run.isUnanswered = outcome == .timedOut
      deadline = clock.now + Self.maxWaitSeconds
      poll(step, run)
    }
  }

  /// Keep `step`'s failure line, and go on: what the other steps find is still worth having.
  private func fail(_ step: CheckStep, _ line: String) {
    if step == .alertAgent { alertFailure = line }
    firstFailure = firstFailure ?? line
    startNext()
  }

  /// Ask launchd whether `step`'s `run` goes on.
  private func poll(_ step: CheckStep, _ run: StepRun) {
    runner.run(CheckCommands.printCommand(step, uid: uid)) { [weak self] outcome in
      self?.polled(step, run, outcome)
    }
  }

  /// A print about `step`'s `run` ended as `outcome`. One that could not start is the step's
  /// failure, since no later one would start either, and so is a run that failed. Any that
  /// does not say the run ended is asked again after `pollSeconds`, unless that would pass the
  /// deadline: the next step then starts all the same, and the line says how this one stands.
  private func polled(_ step: CheckStep, _ run: StepRun, _ outcome: CommandOutcome) {
    var run = run
    switch run.read(outcome) {
    case .failed(let reason):
      fail(step, MenuText.checkFailed(step, reason))
    case .ended:
      startNext()
    case .goesOn(let wait):
      guard clock.now + Self.pollSeconds > deadline else {
        _ = clock.once(after: Self.pollSeconds) { [weak self] in self?.poll(step, run) }
        return
      }
      let (line, isFailure) = run.overdue(wait, step: step)
      if isFailure {
        fail(step, line)
      } else {
        firstWait = firstWait ?? line
        startNext()
      }
    }
  }

  /// The check is over: its activity is released before its line is reported.
  private func finish() {
    isRunning = false
    end()
    let line = alertFailure ?? firstFailure ?? firstWait
    let finished = done
    done = nil
    finished?(line)
  }
}

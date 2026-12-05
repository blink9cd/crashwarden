import Foundation
import MenubarKitCore

/// The Check action, in order: pull the devices through devicepull's agent and wait for
/// the pull to end, then start crashsieve's alert agent, which sweeps what was pulled.
///
/// Through launchd rather than by running devicepull itself, since the pull needs the
/// Local Network and data grants its agent's launcher holds and this app does not. Each
/// step goes through the runner, each launchctl call bounded on its own, and the waits
/// through the clock, so a test drives the whole chain with no real time passing.
@MainActor
public final class CheckNow {
  /// Seconds between two reads of whether the pull still runs.
  nonisolated public static let pollSeconds: Double = 2
  /// The longest the pull is waited for; past it the alert agent starts all the same.
  nonisolated public static let maxWaitSeconds: Double = 300

  private let uid: UInt32
  private let runner: any CommandRunner
  private let clock: any MenubarClock
  /// Whether a check is in flight; a second one is not started meanwhile.
  public private(set) var isRunning = false
  /// The pull's failure line, kept for when the alert agent's kickstart answers.
  private var pullFailure: String?
  /// When the wait for the pull runs out, on the clock.
  private var deadline: Double = 0
  /// Called once with the check's failure line, or nil, when it ends.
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

  /// Start a check, pulling the devices first when `pullDevices`, and call `done` with its
  /// failure line when it ends: the alert agent's if its kickstart failed, else the
  /// pull's, else nil. Returns false, doing nothing, while a check is already running.
  @discardableResult
  public func start(pullDevices: Bool, done: @escaping @MainActor (String?) -> Void) -> Bool {
    guard !isRunning else { return false }
    isRunning = true
    begin()
    pullFailure = nil
    self.done = done
    if pullDevices {
      deadline = clock.now + Self.maxWaitSeconds
      runner.run(CheckCommands.pullCommand(uid: uid)) { [weak self] outcome in
        self?.pullStarted(outcome)
      }
    } else {
      startAlerts()
    }
    return true
  }

  /// The pull's kickstart ended as `outcome`: wait for the pull, or keep its failure and
  /// go on.
  private func pullStarted(_ outcome: CommandOutcome) {
    if let failure = CheckCommands.failure(for: outcome, step: .devicePull) {
      pullFailure = failure
      startAlerts()
    } else {
      poll()
    }
  }

  /// Ask launchd whether the pull still runs.
  private func poll() {
    runner.run(CheckCommands.printCommand(uid: uid)) { [weak self] outcome in
      self?.polled(outcome)
    }
  }

  /// A print ended as `outcome`. A pull still running is asked about again after
  /// `pollSeconds`, unless that would pass the deadline, which is a failure. A print that
  /// timed out or could not start is the pull's failure, since launchctl itself did not
  /// answer. Any other answer, a non-zero exit or another state, ends the wait with no
  /// line: nothing more can be learned by waiting on an answer that does not say running.
  private func polled(_ outcome: CommandOutcome) {
    guard CheckCommands.isRunning(outcome) else {
      if !Self.answered(outcome) {
        pullFailure = CheckCommands.failure(for: outcome, step: .devicePull)
      }
      startAlerts()
      return
    }
    guard clock.now + Self.pollSeconds <= deadline else {
      pullFailure = MenuText.checkFailed(MenuText.pullTookTooLong)
      startAlerts()
      return
    }
    _ = clock.once(after: Self.pollSeconds) { [weak self] in self?.poll() }
  }

  /// Whether launchctl answered at all: it exited, whatever its code.
  private static func answered(_ outcome: CommandOutcome) -> Bool {
    if case .exited = outcome { return true }
    return false
  }

  /// Start crashsieve's alert agent, the check's last step.
  private func startAlerts() {
    runner.run(CheckCommands.alertCommand(uid: uid)) { [weak self] outcome in
      self?.finish(outcome)
    }
  }

  /// The alert agent's kickstart ended as `outcome`: the check is over, and its activity
  /// released before its line is reported.
  private func finish(_ outcome: CommandOutcome) {
    isRunning = false
    end()
    let line = CheckCommands.failure(for: outcome, step: .alertAgent) ?? pullFailure
    let finished = done
    done = nil
    finished?(line)
  }
}

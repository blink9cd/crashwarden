import Foundation
import MenubarKitCore

/// What a `launchctl print` of a loaded service says of its runs. The print is no documented
/// format, so a field not read is no signal, never a fault.
struct ServicePrint: Equatable, Sendable {
  /// How many times launchd has started the service.
  let runs: Int?
  /// How the last run ended: its exit, or the signal that ended it.
  let exitCode: Int?
  let signal: String?

  /// The fields of a print that ended as `outcome`, nil when it gave none.
  init?(_ outcome: CommandOutcome) {
    guard case .exited(code: 0, let output, _) = outcome,
      let text = String(bytes: output, encoding: .utf8)
    else { return nil }
    runs = Self.field("runs", in: text).flatMap(Int.init)
    // The code may be followed by its name, as in `78: EX_CONFIG`.
    exitCode = Self.field("last exit code", in: text).flatMap {
      Int($0.prefix { !($0 == ":" || $0 == " ") })
    }
    signal = Self.field("last terminating signal", in: text)
  }

  /// The value of the service's own `key`, one tab deep: a nested section's is deeper.
  private static func field(_ key: String, in text: String) -> String? {
    let start = "\t\(key) = "
    return text.split(whereSeparator: \.isNewline).first { $0.hasPrefix(start) }
      .map { $0.dropFirst(start.count).trimmingCharacters(in: .whitespaces) }
  }
}

/// One step's run, from the look before its kickstart to its end.
struct StepRun: Equatable, Sendable {
  /// Why the wait for a run goes on.
  enum Wait: Equatable, Sendable {
    /// launchd says it runs, or is being started.
    case running
    /// launchd has started nothing since the kickstart.
    case notStarted
    /// launchd has not said.
    case unknown
  }

  /// What one more print said of the run.
  enum Reading: Equatable, Sendable {
    case goesOn(Wait)
    case ended
    case failed(String)
  }

  /// The print before the kickstart, which the last run's exit is told apart from this one's
  /// by; nil when there was none to read, until the first idle one since stands in for it.
  private var before: ServicePrint?
  /// Whether `before` is such a stand-in. It may itself be from after the run, so a print that
  /// never differs from it does not say that the run never started.
  private var isLateLook = false
  /// Whether the run has been seen going: one already going at the start is the one waited for.
  private var wasSeen: Bool
  /// Whether launchctl's kickstart only ran out of time, so launchd may not have acted on it.
  var isUnanswered = false

  /// A run about to be started, over the `look` before it.
  init(before look: CommandOutcome) {
    before = ServicePrint(look)
    wasSeen = CheckCommands.isRunning(look) == true
  }

  /// What `outcome`, a print since the kickstart, says of the run.
  mutating func read(_ outcome: CommandOutcome) -> Reading {
    if case .couldNotStart(let reason) = outcome {
      return .failed(MenuText.launchctlCouldNotStart(reason))
    }
    guard let isRunning = CheckCommands.isRunning(outcome) else { return .goesOn(.unknown) }
    if isRunning {
      wasSeen = true
      return .goesOn(.running)
    }
    guard let now = ServicePrint(outcome) else {
      // No longer loaded: a run that ended took its agent along, unless none ever started.
      return isUnanswered && !wasSeen
        ? .failed(MenuText.launchctlExited(CheckCommands.absentCode)) : .ended
    }
    return ended(now)
  }

  /// What `now`, an idle service's print, says. An exit that may be an earlier run's is never
  /// taken for this one's, and neither is an idle print that may be from before the run.
  private mutating func ended(_ now: ServicePrint) -> Reading {
    if !wasSeen && before == nil {
      (before, isLateLook) = (now, true)
      return .goesOn(.unknown)
    }
    guard wasSeen || now != before else {
      if now.runs == nil { return .ended }
      return .goesOn(isLateLook ? .unknown : .notStarted)
    }
    if let signal = now.signal { return .failed(MenuText.runSignaled(signal)) }
    if let code = now.exitCode, code != 0 { return .failed(MenuText.runExited(code)) }
    return .ended
  }

  /// The line once the wait for `step`'s run is over with the run still at `wait`, and whether
  /// it is a failure: only a kickstart launchd accepted and never acted on is one.
  func overdue(_ wait: Wait, step: CheckStep) -> (line: String, isFailure: Bool) {
    switch wait {
    case .running: (MenuText.checkStillRunning(step), false)
    case .unknown: (MenuText.checkUnanswered(step), false)
    case .notStarted where isUnanswered: (MenuText.checkNotStarted(step), false)
    case .notStarted: (MenuText.checkFailed(step, MenuText.neverStarted), true)
    }
  }
}

import Foundation

// The words of the Check action's line: what failed, and what is only still going.
extension MenuText {
  /// Seconds in a minute, for a step's wait in its wording.
  private static let secondsPerMinute = 60
  /// How long a step is waited for, in words.
  private static let wait = "\(Int(CheckNow.maxWaitSeconds) / secondsPerMinute) minutes"

  /// The line a check leaves when nothing failed but something is not known to have ended.
  private static func checkGoesOn(_ words: String) -> String {
    "Check for new crashes: \(words)"
  }

  /// `step`'s run outlasted the wait, which is no failure.
  static func checkStillRunning(_ step: CheckStep) -> String {
    checkGoesOn("\(checkStepName(step)) is still running after \(wait)")
  }

  /// launchd did not say, for the whole wait, how `step`'s run stands.
  static func checkUnanswered(_ step: CheckStep) -> String {
    checkGoesOn("launchd has not said in \(wait) whether \(checkStepName(step)) ended")
  }

  /// launchd, slow to answer the kickstart, has not acted on it in the whole wait.
  static func checkNotStarted(_ step: CheckStep) -> String {
    checkGoesOn("launchd has not started \(checkStepName(step)) in \(wait)")
  }

  /// The line a check leaves when its `step` failed for `reason`, naming the step.
  public static func checkFailed(_ step: CheckStep, _ reason: String) -> String {
    "Check for new crashes failed: \(checkStepName(step)): \(reason)"
  }

  /// The name a check's line gives `step`.
  public static func checkStepName(_ step: CheckStep) -> String {
    switch step {
    case .devicePull: "the device pull"
    case .crashkeep: toolName(.crashkeep)
    case .alertAgent: "the alert agent"
    }
  }

  /// Why a step failed: launchctl exited `code`.
  public static func launchctlExited(_ code: Int32) -> String {
    "launchctl exited \(code)"
  }

  /// Why a step failed: launchctl never started, for `reason`.
  public static func launchctlCouldNotStart(_ reason: String) -> String {
    "launchctl could not start: \(reason)"
  }

  /// Why a step failed: launchd took the kickstart and never ran the agent.
  static let neverStarted = "launchd did not start it"

  /// Why a step failed: its run exited `code`.
  static func runExited(_ code: Int) -> String {
    "its run exited \(code)"
  }

  /// Why a step failed: `signal`, as launchd names it, ended its run.
  static func runSignaled(_ signal: String) -> String {
    "its run was ended by a signal, \(signal)"
  }
}

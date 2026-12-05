import Foundation
import MenubarKitCore

/// The Check action's launchctl commands: start devicepull's agent, read whether it still
/// runs, and start crashsieve's alert agent, each once, through launchd.
public enum CheckCommands {
  /// launchctl, by absolute path, so the command never depends on `PATH`.
  public static let launchctl = "/bin/launchctl"
  /// How long one launchctl call may take; launchctl answers at once when launchd is well.
  public static let timeoutSeconds: Double = 10
  /// The line of `launchctl print` giving the service's state, after its indent.
  static let statePrefix = "state = "
  /// That line's value while the service runs.
  static let runningState = "running"

  /// `launchctl kickstart gui/<uid>/<alert label>` for the user `uid`. Without `-k`, so a
  /// sweep already running is left to finish rather than killed and started over.
  public static func alertCommand(uid: UInt32) -> Command {
    launchctlCall(["kickstart", service(Layout.alertLabel, uid: uid)])
  }

  /// `launchctl kickstart gui/<uid>/<devicepull label>`, without `-k` for the same reason:
  /// a pull already running is left to finish, and is waited for.
  public static func pullCommand(uid: UInt32) -> Command {
    launchctlCall(["kickstart", service(Layout.devicepullLabel, uid: uid)])
  }

  /// `launchctl print gui/<uid>/<devicepull label>`, whose state line says whether the
  /// pull still runs.
  public static func printCommand(uid: UInt32) -> Command {
    launchctlCall(["print", service(Layout.devicepullLabel, uid: uid)])
  }

  /// Whether a print that ended as `outcome` says the service runs: it exited 0 and its
  /// first `state = ` line, the service's own ahead of any nested section's, is `running`.
  public static func isRunning(_ outcome: CommandOutcome) -> Bool {
    guard case .exited(code: 0, let output, _) = outcome,
      let text = String(bytes: output, encoding: .utf8)
    else { return false }
    let state = text.split(whereSeparator: \.isNewline)
      .map { $0.trimmingCharacters(in: .whitespaces) }
      .first { $0.hasPrefix(statePrefix) }
    return state == statePrefix + runningState
  }

  /// The menu's line for a launchctl call of `step` that ended as `outcome`, or nil when
  /// it worked.
  public static func failure(for outcome: CommandOutcome, step: CheckStep) -> String? {
    switch outcome {
    case .exited(code: 0, _, _):
      return nil
    case .exited(let code, _, _):
      return MenuText.checkFailed(step, MenuText.launchctlExited(code))
    case .timedOut:
      return MenuText.checkFailed(step, MenuText.launchctlTimedOut)
    case .couldNotStart(let reason):
      return MenuText.checkFailed(step, MenuText.launchctlCouldNotStart(reason))
    }
  }

  /// `label`'s service target in the GUI session of user `uid`.
  private static func service(_ label: String, uid: UInt32) -> String {
    "gui/\(uid)/\(label)"
  }

  /// launchctl with `arguments`, bounded by `timeoutSeconds`.
  private static func launchctlCall(_ arguments: [String]) -> Command {
    Command(executable: launchctl, arguments: arguments, timeoutSeconds: timeoutSeconds)
  }
}

/// A step of the Check action, which its failure line names.
public enum CheckStep: Sendable {
  /// Pulling the devices through devicepull's agent.
  case devicePull
  /// Starting crashsieve's alert agent.
  case alertAgent
}

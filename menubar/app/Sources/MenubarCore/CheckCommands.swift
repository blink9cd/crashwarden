import Foundation
import MenubarKitCore

/// The Check action's launchctl commands: start one step's agent, and read whether its run
/// goes on, through launchd.
public enum CheckCommands {
  /// launchctl, by absolute path, so the command never depends on `PATH`.
  public static let launchctl = "/bin/launchctl"
  /// How long one launchctl call may take, as long as launchd_agent gives one: launchd answers
  /// at once when the Mac is idle, and after tens of seconds when it is loaded.
  public static let timeoutSeconds: Double = LaunchdOverrides.timeoutSeconds
  /// The start of the line of `launchctl print` giving the service's own state. The one tab
  /// is part of it: a nested section's state line is indented deeper.
  static let statePrefix = "\tstate = "
  /// That line's values for a service with a process, or with one on its way. `xpcproxy` is
  /// the time between spawn and exec, a live pid already there; it can last over a minute.
  static let busyStates: Set<String> = ["running", "xpcproxy", "spawn scheduled"]
  /// The one value known to mean a loaded service has no process.
  static let idleState = "not running"
  /// `launchctl print`'s exit code for a service that is not loaded.
  static let absentCode: Int32 = 113

  /// `launchctl kickstart gui/<uid>/<label>` for `step`'s agent. Without `-k`, so a run
  /// already going is left to finish, and waited for, rather than killed and started over.
  public static func startCommand(_ step: CheckStep, uid: UInt32) -> Command {
    launchctlCall(["kickstart", service(step.label, uid: uid)])
  }

  /// `launchctl print gui/<uid>/<label>`, whose state line says whether `step`'s run goes on.
  public static func printCommand(_ step: CheckStep, uid: UInt32) -> Command {
    launchctlCall(["print", service(step.label, uid: uid)])
  }

  /// Whether a print that ended as `outcome` says the service runs or is being started, or
  /// nil when that is not known. Idle is matched positively, as busy is, by the rule
  /// devicepull's own `dp_pull.py` uses: the print is no documented format, so a state not
  /// known here, or none at all, is never taken for an ended run.
  public static func isRunning(_ outcome: CommandOutcome) -> Bool? {
    if case .exited(code: absentCode, _, _) = outcome { return false }
    guard case .exited(code: 0, let output, _) = outcome,
      let text = String(bytes: output, encoding: .utf8),
      let line = text.split(whereSeparator: \.isNewline).first(where: { $0.hasPrefix(statePrefix) })
    else { return nil }
    let state = line.dropFirst(statePrefix.count).trimmingCharacters(in: .whitespaces)
    if busyStates.contains(state) { return true }
    return state == idleState ? false : nil
  }

  /// The menu's line for a kickstart of `step` that ended as `outcome`, or nil when it worked,
  /// or only ran out of time, which does not say whether launchd heard it.
  public static func failure(for outcome: CommandOutcome, step: CheckStep) -> String? {
    switch outcome {
    case .exited(code: 0, _, _), .timedOut:
      return nil
    case .exited(let code, _, _):
      return MenuText.checkFailed(step, MenuText.launchctlExited(code))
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

/// A step of the Check action, which its failure line names. Each is a one-shot agent, so
/// starting it is a run that ends by itself.
public enum CheckStep: Sendable {
  /// Pulling the devices through devicepull's agent.
  case devicePull
  /// Copying new reports into the archive through crashkeep's agent.
  case crashkeep
  /// Sweeping the archive through crashsieve's alert agent.
  case alertAgent

  /// The agent's launchd label.
  var label: String {
    switch self {
    case .devicePull: Layout.devicepullLabel
    case .crashkeep: Layout.crashkeepLabel
    case .alertAgent: Layout.alertLabel
    }
  }
}
